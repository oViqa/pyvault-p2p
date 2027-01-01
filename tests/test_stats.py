"""Statistics with a real MongoDB: what is stored, what is refused, and what an outage does."""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("pymongo")
from pymongo import MongoClient
from pymongo.errors import PyMongoError, WriteError

from pyvault import stats as stats_module
from pyvault.exceptions import UsageError
from pyvault.relay import SessionSummary
from pyvault.stats import QUEUE_SIZE, StatsStore, size_range, to_document

MIB = 2**20


def _mongod() -> str | None:
    local = sorted(Path("~/.local/opt").expanduser().glob("mongodb-linux-*/bin/mongod"))
    return shutil.which("mongod") or (str(local[-1]) if local else None)


@dataclass
class Mongo:
    """A throw-away database on a free port. It never touches the one used for real.

    Like the real one, it asks for passwords, and the service's user has only "readWrite".
    """

    folder: Path
    port: int
    process: subprocess.Popen[bytes] | None = field(default=None)

    @property
    def uri(self) -> str:
        return f"mongodb://app:app@127.0.0.1:{self.port}/admin"

    @property
    def admin(self) -> str:
        return f"mongodb://root:root@127.0.0.1:{self.port}/admin"

    def create_users(self) -> None:
        with MongoClient("127.0.0.1", self.port) as client:
            client.admin.command("createUser", "root", pwd="root", roles=["root"])
        roles = [{"role": "readWrite", "db": db} for db in ("rules", "outage", "other")]
        with MongoClient(self.admin) as client:
            client.admin.command("createUser", "app", pwd="app", roles=roles)

    def start(self) -> None:
        self.process = subprocess.Popen(
            [str(_mongod()), "--dbpath", str(self.folder), "--port", str(self.port)]
            + [
                "--bind_ip",
                "127.0.0.1",
                "--nounixsocket",
                "--auth",
                "--wiredTigerCacheSizeGB",
                "0.25",
            ],
            stdout=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                with MongoClient("127.0.0.1", self.port, serverSelectionTimeoutMS=300) as client:
                    client.admin.command("ping")
                return
            except PyMongoError:
                continue
        raise RuntimeError("mongod did not start")

    def stop(self) -> None:
        if self.process is not None:
            self.process.terminate()
            self.process.wait(20)
            self.process = None


@pytest.fixture(scope="module")
def mongo(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Mongo]:
    if _mongod() is None:
        pytest.skip("mongod is not installed")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = Mongo(tmp_path_factory.mktemp("mongo"), port)
    server.start()
    server.create_users()
    yield server
    server.stop()


async def _until(store: StatsStore, **want: object) -> dict[str, object]:
    for _ in range(600):
        now = json.loads(store.snapshot())
        if all(now.get(k) == v for k, v in want.items()):
            return now
        await asyncio.sleep(0.02)
    raise AssertionError(f"still {store.snapshot()!r}")


def test_document_holds_nothing_that_identifies() -> None:
    a, b = (to_document(SessionSummary("finished", 5 * MIB, 3.6)) for _ in range(2))
    assert a.keys() == {"_id", "day", "outcome", "size", "seconds"}
    assert (a["outcome"], a["size"], a["seconds"]) == ("finished", "1_to_10_mib", 4)
    day = a["day"]
    assert (day.hour, day.minute, day.second, day.microsecond) == (0, 0, 0, 0)
    assert isinstance(a["_id"], str) and len(a["_id"]) == 32 and a["_id"] != b["_id"]


def test_size_ranges() -> None:
    assert [size_range(n * MIB) for n in (0, 1, 2, 10, 11, 50, 52)] == [
        "under_1_mib",
        "under_1_mib",
        "1_to_10_mib",
        "1_to_10_mib",
        "10_to_50_mib",
        "10_to_50_mib",
        "over_50_mib",
    ]


@pytest.mark.mongo
async def test_record_totals_and_database_rules(mongo: Mongo) -> None:
    async with StatsStore(mongo.uri, "rules") as store:
        await _until(store, status="ok", total=0)
        store.record(SessionSummary("finished", 5 * MIB, 2))
        store.record(SessionSummary("stopped", 300, 1))
        now = await _until(store, total=2)
        assert now["outcomes"] == {"finished": 1, "stopped": 1, "cut": 0}
        assert now["recent"] == 2
    with MongoClient(mongo.admin) as client:
        table = client.rules.sessions
        good = to_document(SessionSummary("cut", 1, 1))
        for bad in (
            {**good, "ip": "192.0.2.1"},
            {**good, "outcome": "verified"},
            {**good, "size": 12345},
            {k: v for k, v in good.items() if k != "_id"},  # an ObjectId contains the time
        ):
            with pytest.raises(WriteError):
                table.insert_one(bad)
        indexes = table.index_information()
        assert indexes["day_1"]["expireAfterSeconds"] == 90 * 86_400
        table.insert_one({**good, "day": datetime(2020, 1, 1, tzinfo=UTC)})
    async with StatsStore(mongo.uri, "rules") as again:  # existing collection, same rules
        assert (await _until(again, status="ok", total=3))["recent"] == 2


@pytest.mark.mongo
async def test_collection_without_our_rules_is_not_used(mongo: Mongo) -> None:
    with MongoClient(mongo.admin) as client:
        client.other.create_collection("sessions")
        async with StatsStore(mongo.uri, "other") as store:
            store.record(SessionSummary("finished", 1, 1))
            await asyncio.sleep(0.5)
            assert json.loads(store.snapshot()) == {"status": "unavailable"}
        assert client.other.sessions.count_documents({}) == 0


@pytest.mark.mongo
async def test_outage_never_reaches_the_service(
    mongo: Mongo, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(stats_module, "REFRESH_S", 0.1)
    monkeypatch.setattr(stats_module, "RETRY_S", 0.1)
    monkeypatch.setattr(stats_module, "OPERATION_TIMEOUT_MS", 300)
    async with StatsStore(mongo.uri, "outage") as store:
        await _until(store, status="ok")
        await asyncio.to_thread(mongo.stop)
        try:
            started = time.perf_counter()
            for _ in range(3):
                store.record(SessionSummary("finished", 1, 1))
            assert time.perf_counter() - started < 0.05  # recording never waits
            await _until(store, status="unavailable")
        finally:
            await asyncio.to_thread(mongo.start)
        await _until(store, status="ok", total=3)  # kept during the outage, written once each
    assert len([r for r in caplog.records if r.name == "pyvault.stats"]) == 1


async def test_queue_is_bounded_and_address_stays_private(caplog: pytest.LogCaptureFixture) -> None:
    store = StatsStore("mongodb://user:hunter2@127.0.0.1:1")
    for _ in range(QUEUE_SIZE + 10):
        store.record(SessionSummary("finished", 1, 1))
    assert json.loads(store.snapshot()) == {"status": "unavailable"}
    await store.__aexit__()
    for bad in ("nonsense", "mongodb://u:hunter2@[", "mongodb://u:hunter2@h:bad"):
        with pytest.raises(UsageError) as caught:
            StatsStore(bad)
        assert "hunter2" not in str(caught.value)
    assert "hunter2" not in caplog.text
