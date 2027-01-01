"""Handshake and SAS confirmation: success on real transports, every refusal, active attacks."""

from __future__ import annotations

import asyncio

import pytest
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from pyvault import handshake as hs
from pyvault.crypto_engine import public_bytes
from pyvault.exceptions import (
    AuthenticationError,
    ConnectivityError,
    DeclinedError,
    ExitCode,
    PeerAbortedError,
    ProtocolError,
)
from pyvault.handshake import SecureSession, run_handshake
from pyvault.protocol import (
    MsgType,
    Phase,
    Role,
    decode_frame,
    encode_commit,
    encode_frame,
    encode_handshake,
)
from pyvault.transport import RelayTransport, TcpTransport, open_listener


class MemoryTransport:
    """In-memory frame pipe with an optional hook that rewrites outgoing bodies."""

    kind = "direct"

    def __init__(self) -> None:
        self.inbox: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.peer: MemoryTransport
        self.sent: list[bytes] = []
        self.tamper = lambda body: body
        self.closed = False

    async def send_frame(self, body: bytes) -> None:
        if self.closed or self.peer.closed:
            raise ProtocolError("connection lost while sending")
        self.sent.append(body)
        self.peer.inbox.put_nowait(decode_frame(encode_frame(self.tamper(body))))

    async def receive_frame(self, timeout: float = 5) -> bytes:
        try:
            async with asyncio.timeout(timeout):
                body = await self.inbox.get()
        except TimeoutError as exc:
            raise ProtocolError("frame read timed out") from exc
        if body is None:
            raise ProtocolError("peer closed")
        return body

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.peer.inbox.put_nowait(None)


def pipe() -> tuple[MemoryTransport, MemoryTransport]:
    a, b = MemoryTransport(), MemoryTransport()
    a.peer, b.peer = b, a
    return a, b


async def shake(a, b) -> tuple[SecureSession, SecureSession]:
    return await asyncio.gather(run_handshake(a, Role.SENDER), run_handshake(b, Role.RECEIVER))


async def yes(_: str) -> bool:
    return True


async def no(_: str) -> bool:
    return False


async def never(_: str) -> bool:
    await asyncio.Event().wait()
    return True


async def both(*coros) -> list:
    # Only a guard against hanging: one fsync alone took 4 s on a busy disk.
    return await asyncio.wait_for(asyncio.gather(*coros, return_exceptions=True), 30)


# ---------------------------------------------------------------- success


async def _exercise(a, b) -> None:
    s, r = await shake(a, b)
    shown: list[str] = []

    async def ask(sas: str) -> bool:
        shown.append(sas)
        return True

    await asyncio.gather(s.confirm_sas(ask), r.confirm_sas(ask))
    assert s.confirmed and r.confirmed
    assert shown[0] == shown[1]
    assert len(shown[0]) == 7 and shown[0][3] == " " and shown[0].replace(" ", "").isdigit()
    await s.send(MsgType.METADATA, b'{"x":1}')
    assert await r.receive({MsgType.METADATA}, 2) == (MsgType.METADATA, b'{"x":1}')
    await r.send(MsgType.TRANSFER_RESULT, b"{}")
    assert await s.receive({MsgType.TRANSFER_RESULT}, 2) == (MsgType.TRANSFER_RESULT, b"{}")
    await s.close()
    await r.close()


async def test_success_in_memory_and_frame_order() -> None:
    a, b = pipe()
    await _exercise(a, b)
    assert [f[0] for f in a.sent] == [1, 1, 2, 3]  # KEY, NONCE, SAS_CONFIRM, METADATA
    assert [f[0] for f in b.sent] == [1, 8, 1, 2, 6]  # KEY, COMMIT, NONCE, SAS_CONFIRM, RESULT


async def test_success_over_tcp() -> None:
    listener = await open_listener("127.0.0.1")
    client = TcpTransport(*await asyncio.open_connection("127.0.0.1", listener.port))
    server = TcpTransport(*await listener.accepted)
    await _exercise(server, client)
    await listener.close()


async def test_success_over_relay(live) -> None:
    tokens = live.relay.issue_pair()
    a, b = await asyncio.gather(*(RelayTransport.open(live.url, t) for t in tokens))
    await _exercise(a, b)
    await asyncio.sleep(0.05)
    assert live.relay.active_sessions == 0


async def test_keys_and_nonces_are_fresh_per_attempt() -> None:
    values = set()
    for _ in range(3):
        a, b = pipe()
        await shake(a, b)
        values |= {f[-32:] for f in a.sent + b.sent}
    assert len(values) == 3 * 5


# ---------------------------------------------------------------- refusal


@pytest.mark.parametrize("sender_says,receiver_says", [(no, yes), (yes, no), (no, never)])
async def test_one_refusal_declines_both(sender_says, receiver_says) -> None:
    a, b = pipe()
    s, r = await shake(a, b)
    results = await both(s.confirm_sas(sender_says), r.confirm_sas(receiver_says))
    assert all(isinstance(x, DeclinedError) for x in results), results
    assert a.closed and b.closed and not s.confirmed and not r.confirmed


async def test_eof_and_timeout_decline() -> None:
    async def eof(_: str) -> bool:
        raise EOFError

    for ask in (eof, never):
        a, b = pipe()
        s, r = await shake(a, b)
        results = await both(s.confirm_sas(ask, timeout=0.1), r.confirm_sas(yes))
        assert all(isinstance(x, DeclinedError) for x in results), results
        assert a.closed and b.closed


async def test_truthy_non_bool_answer_is_not_approval() -> None:
    async def typed(_: str) -> bool:
        return "n"  # type: ignore[return-value]

    a, b = pipe()
    s, _ = await shake(a, b)
    with pytest.raises(DeclinedError):
        await s.confirm_sas(typed)


async def test_early_peer_confirmation_is_held() -> None:
    a, b = pipe()
    s, r = await shake(a, b)
    gate = asyncio.Event()

    async def slow(_: str) -> bool:
        await gate.wait()
        return True

    first = asyncio.create_task(s.confirm_sas(yes))
    second = asyncio.create_task(r.confirm_sas(slow))
    await asyncio.sleep(0.05)
    assert not first.done() and not s.confirmed and not r.confirmed
    gate.set()
    await asyncio.wait_for(asyncio.gather(first, second), 5)


async def test_nothing_but_confirmation_before_approval() -> None:
    a, b = pipe()
    s, r = await shake(a, b)
    with pytest.raises(ProtocolError):
        await s.send(MsgType.METADATA, b"{}")
    with pytest.raises(ProtocolError):
        await s.receive({MsgType.METADATA})
    await s._send(MsgType.METADATA, b"{}")  # a misbehaving peer that skips the confirmation
    with pytest.raises(ProtocolError, match="unexpected record type"):
        await r.confirm_sas(never)
    assert b.closed


async def test_cancellation_closes_everything() -> None:
    a, b = pipe()
    s, _ = await shake(a, b)
    task = asyncio.create_task(s.confirm_sas(never))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert a.closed
    with pytest.raises(ProtocolError, match="closed"):
        s._sealer.seal(MsgType.ABORT, b"{}")


async def test_failed_send_discards_keys() -> None:
    a, b = pipe()
    s, r = await shake(a, b)
    await asyncio.gather(s.confirm_sas(yes), r.confirm_sas(yes))
    b.closed = True
    with pytest.raises(ProtocolError, match="connection lost"):
        await s.send(MsgType.DATA_CHUNK, b"x")
    b.closed = False
    with pytest.raises(ProtocolError, match="closed"):  # never retried under the same key
        await s.send(MsgType.DATA_CHUNK, b"x")


# ---------------------------------------------------------------- active attacker


def _flip(body: bytes, i: int) -> bytes:
    out = bytearray(body)
    out[i] ^= 1
    return bytes(out)


@pytest.mark.parametrize("frame", [0, 1, 2], ids=["pk_R", "commitment", "N_R"])
async def test_tampered_receiver_frame_fails_commitment(frame: int) -> None:
    a, b = pipe()
    count = iter(range(10))
    b.tamper = lambda body: _flip(body, 20) if next(count) == frame else body
    results = await both(run_handshake(a, Role.SENDER), run_handshake(b, Role.RECEIVER))
    assert isinstance(results[0], AuthenticationError)
    assert a.closed


async def test_tampered_sender_key_fails_commitment() -> None:
    a, b = pipe()
    a.tamper = lambda body: _flip(body, 20) if body[4] == Phase.KEY else body
    results = await both(run_handshake(a, Role.SENDER), run_handshake(b, Role.RECEIVER))
    assert isinstance(results[0], AuthenticationError)


async def test_tampered_sender_nonce_breaks_confirmation() -> None:
    a, b = pipe()
    a.tamper = lambda body: _flip(body, 20) if body[:1] == b"\x01" and body[4] == 2 else body
    s, r = await shake(a, b)
    results = await both(s.confirm_sas(yes), r.confirm_sas(yes))
    assert any(isinstance(x, AuthenticationError) for x in results)
    assert not s.confirmed and not r.confirmed


async def test_full_mitm_gives_different_safety_codes() -> None:
    """An attacker running two honest handshakes cannot make the users see the same code.

    The two codes could coincide by pure chance, about once in a million runs.
    """
    s_side, mitm_r = pipe()
    mitm_s, r_side = pipe()
    victim_s, _ = await shake(s_side, mitm_r)
    _, victim_r = await shake(mitm_s, r_side)
    assert victim_s._sas != victim_r._sas


@pytest.mark.parametrize(
    "first",
    [
        encode_handshake(Role.SENDER, Phase.KEY, b"\x09" * 32),  # reflected role
        encode_handshake(Role.RECEIVER, Phase.NONCE, b"\x09" * 32),  # phase skipped
        encode_commit(bytes(32)),  # commitment before the key
        b"\x01\x03\x01\x52\x01" + bytes(32),  # other version
        b"\x01\x02\x02\x52\x01" + bytes(32),  # other suite
    ],
)
async def test_unexpected_first_frame_rejected(first: bytes) -> None:
    a, b = pipe()
    a.inbox.put_nowait(first)
    with pytest.raises(ProtocolError):
        await run_handshake(a, Role.SENDER)
    assert a.closed
    assert len(a.sent) == 1  # N_S was never revealed


@pytest.mark.parametrize(
    "second",
    [
        encode_handshake(Role.SENDER, Phase.KEY, b"\x09" * 32),  # a second key, not the nonce
        encode_handshake(Role.RECEIVER, Phase.NONCE, b"\x09" * 32),  # reflected role
        encode_commit(bytes(32)),
        b"\x01\x03\x01\x53\x02" + bytes(32),  # other version
        b"\x01\x02\x02\x53\x02" + bytes(32),  # other suite
    ],
)
async def test_receiver_rejects_an_unexpected_second_frame(second: bytes) -> None:
    a, b = pipe()
    key = public_bytes(X25519PrivateKey.generate())
    b.inbox.put_nowait(encode_handshake(Role.SENDER, Phase.KEY, key))
    b.inbox.put_nowait(second)
    with pytest.raises(ProtocolError):
        await run_handshake(b, Role.RECEIVER)
    assert b.closed
    assert [f[0] for f in b.sent] == [1, 8]  # key and commitment, but N_R was never revealed


async def test_reflected_own_public_key_rejected() -> None:
    a, b = pipe()
    task = asyncio.create_task(run_handshake(a, Role.SENDER))
    own = (await b.receive_frame())[-32:]
    await b.send_frame(encode_handshake(Role.RECEIVER, Phase.KEY, own))
    with pytest.raises(AuthenticationError, match="reflected"):
        await task


async def test_low_order_key_rejected() -> None:
    a, b = pipe()
    task = asyncio.create_task(run_handshake(b, Role.RECEIVER))
    await a.send_frame(encode_handshake(Role.SENDER, Phase.KEY, bytes(32)))
    await a.send_frame(encode_handshake(Role.SENDER, Phase.NONCE, bytes(32)))
    with pytest.raises(AuthenticationError, match="public key"):
        await task


async def test_silent_peer_times_out() -> None:
    a, _ = pipe()
    with pytest.raises(ProtocolError, match="timed out") as caught:
        await run_handshake(a, Role.SENDER, timeout=0.05)
    assert a.closed
    assert caught.value.exit_code is ExitCode.CONNECTIVITY  # silence is not an attack
    assert not isinstance(caught.value, ConnectivityError)  # and never causes a fallback


async def test_no_secret_in_errors_or_reprs() -> None:
    a, b = pipe()
    s, r = await shake(a, b)
    sas = s._sas
    assert sas is not None and sas not in repr(s)
    results = await both(s.confirm_sas(no), r.confirm_sas(yes))
    for exc in results:
        assert sas not in str(exc) and f"{sas[:3]} {sas[3:]}" not in str(exc)
    assert s._sas is None
    assert not hasattr(hs, "log")


# ---------------------------------------------------------------- security review, 22 Dec


async def confirmed_pair() -> tuple[MemoryTransport, MemoryTransport, SecureSession, SecureSession]:
    a, b = pipe()
    s, r = await shake(a, b)
    await asyncio.gather(s.confirm_sas(yes), r.confirm_sas(yes))
    return a, b, s, r


async def test_abort_is_never_returned_as_data() -> None:
    _, b, s, r = await confirmed_pair()
    await s.abort("io_error")
    with pytest.raises(PeerAbortedError):
        await r.receive({MsgType.DATA_CHUNK})
    assert b.closed


async def test_cancelled_while_waiting_still_tells_the_peer() -> None:
    """Ctrl+C between two pieces: the peer must read "stopped", not "connection lost"."""
    _, _, sender, receiver = await confirmed_pair()
    waiting = asyncio.ensure_future(receiver.receive({MsgType.DATA_CHUNK}))
    await asyncio.sleep(0.01)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    await receiver.abort("cancelled")
    with pytest.raises(PeerAbortedError):
        await sender.receive({MsgType.TRANSFER_RESULT}, 1)


async def test_forged_record_closes_the_transport() -> None:
    a, b, s, r = await confirmed_pair()
    a.tamper = lambda body: _flip(body, -1)
    await s.send(MsgType.DATA_CHUNK, b"x")
    with pytest.raises(AuthenticationError):
        await r.receive({MsgType.DATA_CHUNK})
    assert b.closed


async def test_cancelling_a_blocked_abort_still_closes() -> None:
    a, _, s, _ = await confirmed_pair()

    async def stalled(_: bytes) -> None:
        await asyncio.Event().wait()

    a.send_frame = stalled  # type: ignore[method-assign]
    task = asyncio.create_task(s.abort("declined"))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert a.closed


async def test_receiver_reveals_nonce_only_after_sender_nonce() -> None:
    a, b = pipe()
    task = asyncio.create_task(run_handshake(b, Role.RECEIVER))
    await a.send_frame(encode_handshake(Role.SENDER, Phase.KEY, b"\x09" + bytes(31)))
    await asyncio.sleep(0.02)
    assert [f[0] for f in b.sent] == [MsgType.HANDSHAKE, MsgType.HANDSHAKE_COMMIT]
    await a.send_frame(encode_handshake(Role.SENDER, Phase.NONCE, bytes(32)))
    await task
    assert b.sent[-1][4] == Phase.NONCE
