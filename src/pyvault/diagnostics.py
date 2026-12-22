"""Connectivity probe (synthetic echo). NOT a file transfer and NOT encrypted.

It proves that two devices can pair through the rendezvous and exchange binary frames over
the chosen path (direct or relay). The payload is random filler shaped like DATA_CHUNK frames
so the relay's frame checks apply. Use it only with this synthetic data.
"""

from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .config import CHUNK_SIZE
from .exceptions import IntegrityError
from .protocol import MsgType, protected_header
from .signaling_client import SignalingClient
from .transport import (
    DirectListener,
    Mode,
    open_listener,
    parse_networks,
    receiver_establish,
    sender_caps,
    sender_establish,
)

Report = Callable[[str], None]


@dataclass
class ProbeResult:
    path: str
    frames: int
    bytes_each_way: int
    rtt_first_ms: float
    elapsed_s: float
    digest: str


def _synthetic(i: int, size: int) -> bytes:
    return protected_header(MsgType.DATA_CHUNK, i) + os.urandom(size) + bytes(16)


async def probe_host(
    server: str,
    mode: Mode,
    frames: int,
    size: int,
    bind_host: str,
    advertise: str | None,
    access: str | None,
    report: Report,
    on_room: Callable[[str], None],
) -> ProbeResult:
    size = max(1, min(size, CHUNK_SIZE))
    listener: DirectListener | None = None
    caps = sender_caps(mode)
    candidates = []
    if "direct" in caps:
        listener = await open_listener(bind_host)
        adv = advertise or bind_host
        if adv not in ("0.0.0.0", "::"):  # noqa: S104 # nosec B104 - we refuse to advertise it
            candidates.append({"host": adv, "port": listener.port})
    try:
        async with SignalingClient(server, access) as sig:
            room = await sig.register(caps, candidates)
            on_room(room)
            pair = await sig.wait_paired()
            report("paired; waiting for the peer's path decision")
            transport = await sender_establish(sig, pair, listener, server)
            listener = None  # sender_establish closed it
            await sig.leave()
        report(f"path established: {transport.kind}")
        h = hashlib.sha256()
        t0 = time.perf_counter()
        rtt = 0.0
        try:
            for i in range(frames):
                body = _synthetic(i, size)
                h.update(body)
                t_send = time.perf_counter()
                await transport.send_frame(body)
                echo = await transport.receive_frame(timeout=30)
                if i == 0:
                    rtt = (time.perf_counter() - t_send) * 1000
                if echo != body:
                    raise IntegrityError("echo differs from what was sent")
        finally:
            await transport.close()
        elapsed = time.perf_counter() - t0
        return ProbeResult(transport.kind, frames, frames * len(body), rtt, elapsed, h.hexdigest())
    finally:
        if listener is not None:
            await listener.close()


async def probe_join(
    server: str,
    room: str,
    mode: Mode,
    frames: int,
    direct_nets: Sequence[str],
    access: str | None,
    report: Report,
) -> ProbeResult:
    nets = parse_networks(direct_nets)
    async with SignalingClient(server, access) as sig:
        pair = await sig.join(room, sender_caps(mode))
        report("paired; choosing a path")
        transport = await receiver_establish(sig, pair, mode, server, nets)
        await sig.leave()
    report(f"path established: {transport.kind}")
    h = hashlib.sha256()
    total = 0
    t0 = time.perf_counter()
    try:
        for _ in range(frames):
            body = await transport.receive_frame(timeout=30)
            h.update(body)
            total += len(body)
            await transport.send_frame(body)
    finally:
        await transport.close()
    return ProbeResult(transport.kind, frames, total, 0.0, time.perf_counter() - t0, h.hexdigest())
