"""Anonymous statistics about relay sessions, in MongoDB. Off unless ``serve --stats`` is used.

Privacy: one document says on which day a session took place, how it ended, in which size range it
was and how many seconds it took. There is no field for anything else, and the database refuses
documents that have one. In particular the id is random: a normal ObjectId contains the exact time.
Documents expire after 90 days.

Honesty: the service cannot read the encrypted result. "finished" means that a result record went
through the relay, not that the file was verified.

Availability: transfers never wait for the database. Records go through a small bounded queue, and
if the database is away for long the newest ones are dropped.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
from datetime import UTC, datetime, time, timedelta
from typing import Any

from pymongo import AsyncMongoClient
from pymongo.errors import CollectionInvalid, ConfigurationError, DuplicateKeyError, PyMongoError
from pymongo.errors import InvalidURI as InvalidMongoURI

from .exceptions import UsageError
from .relay import SessionSummary

log = logging.getLogger("pyvault.stats")

DATABASE = "pyvault"
COLLECTION = "sessions"
KEEP_DAYS = 90
RECENT_DAYS = 14
QUEUE_SIZE = 256
REFRESH_S = 10.0
RETRY_S = 2.0
OPERATION_TIMEOUT_MS = 3_000

MIB = 2**20
SIZES = ("under_1_mib", "1_to_10_mib", "10_to_50_mib", "over_50_mib")
OUTCOMES = ("finished", "stopped", "cut")

SCHEMA: dict[str, Any] = {
    "$jsonSchema": {
        "bsonType": "object",
        "additionalProperties": False,
        "required": ["_id", "day", "outcome", "size", "seconds"],
        "properties": {
            "_id": {"bsonType": "string"},
            "day": {"bsonType": "date"},
            "outcome": {"enum": list(OUTCOMES)},
            "size": {"enum": list(SIZES)},
            "seconds": {"bsonType": "int", "minimum": 0},
        },
    }
}


def size_range(count: int) -> str:
    """Encrypted bytes relayed in both directions, as a range: an exact size could be a clue."""
    for limit, name in zip((1, 10, 50), SIZES, strict=False):
        # 1/64 more: headers and the handshake must not push a 50 MiB file into the next range.
        if count <= limit * MIB + limit * MIB // 64:
            return name
    return SIZES[-1]


def _today() -> datetime:
    return datetime.combine(datetime.now(UTC).date(), time(), UTC)


def to_document(summary: SessionSummary) -> dict[str, Any]:
    return {
        "_id": secrets.token_hex(16),
        "day": _today(),
        "outcome": summary.outcome,
        "size": size_range(summary.bytes_relayed),
        "seconds": max(0, round(summary.seconds)),
    }


class StatsStore:
    """Use as ``async with StatsStore(uri) as stats``."""

    def __init__(self, uri: str, database: str = DATABASE) -> None:
        if not uri.startswith(("mongodb://", "mongodb+srv://")):  # else it is read as a host name
            raise UsageError("the MongoDB address must start with mongodb://")
        try:
            self._client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(
                uri,
                tz_aware=True,
                serverSelectionTimeoutMS=OPERATION_TIMEOUT_MS,
                timeoutMS=OPERATION_TIMEOUT_MS,
                maxPoolSize=4,
            )
        except (InvalidMongoURI, ConfigurationError, ValueError):
            # The original message could repeat the password.
            raise UsageError("the MongoDB address is not valid") from None
        self._db = self._client[database]
        self._sessions = self._db[COLLECTION]
        self._queue: asyncio.Queue[SessionSummary] = asyncio.Queue(QUEUE_SIZE)
        self._snapshot: dict[str, Any] = {"status": "unavailable"}
        self._worker: asyncio.Task[None] | None = None
        self._ready = False
        self._reported = False

    async def __aenter__(self) -> StatsStore:
        self._worker = asyncio.create_task(self._work())
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)
        await self._client.close()

    # -- used by the service: never blocks, never raises ------------------------------------
    def record(self, summary: SessionSummary) -> None:
        with contextlib.suppress(asyncio.QueueFull):
            self._queue.put_nowait(summary)

    def snapshot(self) -> bytes:
        return json.dumps(self._snapshot, separators=(",", ":")).encode("ascii")

    # -- background ---------------------------------------------------------------------------
    async def _work(self) -> None:
        pending: dict[str, Any] | None = None
        while True:
            try:
                if not self._ready:
                    await self._prepare()
                if pending is not None:
                    # Retrying is safe: if the first try did arrive, its id already exists.
                    with contextlib.suppress(DuplicateKeyError):
                        await self._sessions.insert_one(pending)
                    pending = None
                self._snapshot = await self._totals()
                self._reported = False
            except PyMongoError as exc:
                self._ready = False
                self._snapshot = {"status": "unavailable"}
                if not self._reported:  # once per outage; the type only, never the address
                    log.warning("statistics database unavailable (%s)", type(exc).__name__)
                    self._reported = True
                await asyncio.sleep(RETRY_S)
                continue
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(REFRESH_S):
                    pending = to_document(await self._queue.get())

    async def _prepare(self) -> None:
        try:
            await self._db.create_collection(COLLECTION, validator=SCHEMA)
        except CollectionInvalid:
            # It exists. Our database user may not change its rules, which is intended, so only
            # check them: without them we would not store anything.
            if (await self._sessions.options()).get("validator") != SCHEMA:
                raise ConfigurationError("the sessions collection has other rules") from None
        await self._sessions.create_index("day", expireAfterSeconds=KEEP_DAYS * 86_400)
        self._ready = True

    async def _totals(self) -> dict[str, Any]:
        group = {
            "_id": {"day": "$day", "outcome": "$outcome", "size": "$size"},
            "count": {"$sum": 1},
        }
        outcomes, sizes = dict.fromkeys(OUTCOMES, 0), dict.fromkeys(SIZES, 0)
        recent, first_recent = 0, _today() - timedelta(days=RECENT_DAYS - 1)
        async for row in await self._sessions.aggregate([{"$group": group}]):
            key, count = row["_id"], row["count"]
            outcomes[key["outcome"]] += count
            sizes[key["size"]] += count
            if key["day"] >= first_recent:
                recent += count
        return {
            "status": "ok",
            "total": sum(outcomes.values()),
            "outcomes": outcomes,
            "sizes": sizes,
            "recent": recent,
            "recent_days": RECENT_DAYS,
            "keep_days": KEEP_DAYS,
        }
