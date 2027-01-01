"""Commit-then-reveal handshake, human SAS confirmation and the resulting secure session.

    session = await run_handshake(transport, Role.SENDER)
    await session.confirm_sas(ask)          # both users must approve
    await session.send(MsgType.METADATA, ...)

Security invariants (docs/protocol.md §3 and §7):
* The receiver commits to N_R before it sees N_S; the sender verifies that commitment before it
  computes a SAS. Neither side can therefore pick its nonce after seeing the other one.
* Before both users approve, only SAS_CONFIRM and ABORT can be sent or accepted.
* There is no way to skip the confirmation. EOF, "no" and a timeout all decline.
* A failed handshake, confirmation or receive, including cancellation, drops the keys and closes
  the transport. A failed send makes further sends impossible; the caller must then close.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
from collections.abc import Awaitable, Callable, Collection

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from .config import FRAME_READ_TIMEOUT_S, HANDSHAKE_TIMEOUT_S, SAS_CONFIRM_TIMEOUT_S
from .crypto_engine import (
    DIRECTION_R2S,
    DIRECTION_S2R,
    RecordOpener,
    RecordSealer,
    commitment,
    compute_sas,
    derive_keys,
    public_bytes,
    shared_secret,
    transcript_hash,
    verify_commitment,
)
from .exceptions import (
    AuthenticationError,
    ConnectionLostError,
    DeclinedError,
    PeerAbortedError,
    ProtocolError,
)
from .protocol import (
    HANDSHAKE_VALUE_SIZE,
    SAS_CONFIRM_PLAINTEXT,
    MsgType,
    Phase,
    Role,
    encode_commit,
    encode_handshake,
    parse_commit,
    parse_handshake,
)
from .transport import Transport

ABORT_SEND_TIMEOUT_S = 2.0

AskUser = Callable[[str], Awaitable[bool]]
"""Shows the SAS ("NNN NNN") and returns True only if the user says that both sides match."""


class SecureSession:
    """Encrypted, ordered records over one transport. Created only by ``run_handshake``."""

    def __init__(
        self, transport: Transport, role: Role, sealer: RecordSealer, opener: RecordOpener, sas: str
    ) -> None:
        self.role = role
        self._transport = transport
        self._sealer, self._opener = sealer, opener
        self._sas: str | None = sas
        self._confirmed = False
        self._send_lock = asyncio.Lock()  # records reach the transport in counter order

    @property
    def confirmed(self) -> bool:
        return self._confirmed

    # -- records ---------------------------------------------------------------------------
    async def send(self, t: MsgType, plaintext: bytes) -> None:
        if not self._confirmed or t is MsgType.SAS_CONFIRM:
            raise ProtocolError("record type not allowed in this state")
        await self._send(t, plaintext)

    async def receive(
        self, expected: Collection[MsgType], timeout: float = FRAME_READ_TIMEOUT_S
    ) -> tuple[MsgType, bytes]:
        """Return the next authenticated record; its type must be in ``expected``.

        An ABORT raises PeerAbortedError, so it can never be mistaken for data. Every failure
        closes the session, except a cancellation: then the caller still has to tell the peer
        with ``abort``, which closes it.
        """
        if not self._confirmed or MsgType.SAS_CONFIRM in expected:
            raise ProtocolError("record type not allowed in this state")
        try:
            return await self._receive(expected, timeout)
        except asyncio.CancelledError:
            raise
        except BaseException:
            await self.close()
            raise

    async def _send(self, t: MsgType, plaintext: bytes) -> None:
        async with self._send_lock:
            body = self._sealer.seal(t, plaintext)
            try:
                await self._transport.send_frame(body)
            except BaseException:  # unknown how much was sent: never continue with this key
                self._sealer.destroy()  # receiving stays possible, to read the peer's ABORT
                raise

    async def _receive(
        self, expected: Collection[MsgType], timeout: float
    ) -> tuple[MsgType, bytes]:
        try:
            t, plaintext = self._opener.open(await self._transport.receive_frame(timeout))
            if t is MsgType.ABORT:
                raise PeerAbortedError("the other side stopped the session")
            if t not in expected:
                raise ProtocolError("unexpected record type")
            return t, plaintext
        except asyncio.CancelledError:  # maybe in the middle of a frame: never read again
            self._opener.destroy()
            raise
        except BaseException:
            self._drop_keys()
            raise

    # -- confirmation ----------------------------------------------------------------------
    async def confirm_sas(self, ask: AskUser, timeout: float = SAS_CONFIRM_TIMEOUT_S) -> None:
        """Ask the local user, exchange SAS_CONFIRM, and return only when both sides approved.

        The peer's answer is read while the local prompt is open, so an early confirmation is
        held and a refusal closes the prompt immediately.
        """
        if self._sas is None:
            raise ProtocolError("SAS confirmation already used")
        shown, self._sas = f"{self._sas[:3]} {self._sas[3:]}", None
        peer = asyncio.ensure_future(self._peer_confirmation(timeout + 1))
        local = asyncio.ensure_future(ask(shown))
        try:
            async with asyncio.timeout(timeout):
                await asyncio.wait({peer, local}, return_when=asyncio.FIRST_COMPLETED)
                if peer.done():
                    peer.result()  # raises if the peer refused or misbehaved
                if await local is not True:
                    raise DeclinedError("safety code refused")
                try:
                    await self._send(MsgType.SAS_CONFIRM, SAS_CONFIRM_PLAINTEXT)
                except ProtocolError:
                    await peer  # if the peer refused and left, report that instead
                    raise
                await peer
            self._confirmed = True
        except EOFError:
            await self.abort("declined")
            raise DeclinedError("no answer to the safety code question") from None
        except TimeoutError:
            await self.abort("timeout")
            raise DeclinedError("safety code was not confirmed in time") from None
        except DeclinedError:
            await self.abort("declined")
            raise
        except asyncio.CancelledError:  # Ctrl+C at the prompt: tell the peer
            await self.abort("cancelled")
            raise
        except BaseException:
            await self.close()
            raise
        finally:
            peer.cancel()
            local.cancel()
            await asyncio.gather(peer, local, return_exceptions=True)

    async def _peer_confirmation(self, timeout: float) -> None:
        try:
            _, plaintext = await self._receive({MsgType.SAS_CONFIRM}, timeout)
        except PeerAbortedError:
            raise DeclinedError("the other side refused or stopped") from None
        if plaintext != SAS_CONFIRM_PLAINTEXT:
            self._drop_keys()
            raise AuthenticationError("invalid confirmation record")

    # -- termination -----------------------------------------------------------------------
    async def abort(self, code: str) -> None:
        """Best effort: tell the peer why, then close. ``code`` must be a fixed short code."""
        try:
            with contextlib.suppress(ProtocolError, TimeoutError):
                async with asyncio.timeout(ABORT_SEND_TIMEOUT_S):
                    await self._send(MsgType.ABORT, json.dumps({"code": code}).encode("ascii"))
        finally:  # also when cancelled while the peer is not reading
            await self.close()

    async def close(self) -> None:
        self._drop_keys()
        await self._transport.close()

    def _drop_keys(self) -> None:
        self._sealer.destroy()
        self._opener.destroy()
        self._sas = None


# ---------------------------------------------------------------- key exchange


async def run_handshake(
    transport: Transport, role: Role, timeout: float = HANDSHAKE_TIMEOUT_S
) -> SecureSession:
    """Run steps 1-6 of docs/protocol.md §3. One deadline covers the whole exchange."""
    try:
        async with asyncio.timeout(timeout):
            if role is Role.SENDER:
                return await _sender(transport, timeout)
            return await _receiver(transport, timeout)
    except TimeoutError:
        await transport.close()
        raise ConnectionLostError("handshake timed out") from None
    except BaseException:
        await transport.close()
        raise


async def _read_value(transport: Transport, peer: Role, phase: Phase, timeout: float) -> bytes:
    msg = parse_handshake(await transport.receive_frame(timeout))
    if msg.role is not peer or msg.phase is not phase:
        raise ProtocolError("unexpected handshake message")
    return msg.value


def _check_not_own(own: bytes, peer: bytes) -> None:
    if own == peer:
        raise AuthenticationError("peer reflected our own public key")


async def _sender(transport: Transport, timeout: float) -> SecureSession:
    private = X25519PrivateKey.generate()
    pk_s = public_bytes(private)
    n_s = secrets.token_bytes(HANDSHAKE_VALUE_SIZE)

    await transport.send_frame(encode_handshake(Role.SENDER, Phase.KEY, pk_s))
    pk_r = await _read_value(transport, Role.RECEIVER, Phase.KEY, timeout)
    _check_not_own(pk_s, pk_r)
    c_r = parse_commit(await transport.receive_frame(timeout))
    await transport.send_frame(encode_handshake(Role.SENDER, Phase.NONCE, n_s))  # after C_R only
    n_r = await _read_value(transport, Role.RECEIVER, Phase.NONCE, timeout)
    verify_commitment(c_r, n_r, pk_r, pk_s)
    return _finish(transport, Role.SENDER, private, pk_s, pk_r, c_r, n_s, n_r)


async def _receiver(transport: Transport, timeout: float) -> SecureSession:
    private = X25519PrivateKey.generate()
    pk_r = public_bytes(private)
    n_r = secrets.token_bytes(HANDSHAKE_VALUE_SIZE)

    pk_s = await _read_value(transport, Role.SENDER, Phase.KEY, timeout)
    _check_not_own(pk_r, pk_s)
    c_r = commitment(n_r, pk_r, pk_s)
    await transport.send_frame(encode_handshake(Role.RECEIVER, Phase.KEY, pk_r))
    await transport.send_frame(encode_commit(c_r))
    n_s = await _read_value(transport, Role.SENDER, Phase.NONCE, timeout)
    await transport.send_frame(encode_handshake(Role.RECEIVER, Phase.NONCE, n_r))  # after N_S only
    return _finish(transport, Role.RECEIVER, private, pk_s, pk_r, c_r, n_s, n_r)


def _finish(
    transport: Transport,
    role: Role,
    private: X25519PrivateKey,
    pk_s: bytes,
    pk_r: bytes,
    c_r: bytes,
    n_s: bytes,
    n_r: bytes,
) -> SecureSession:
    th = transcript_hash(pk_s, pk_r, c_r, n_s, n_r)
    peer_public = pk_r if role is Role.SENDER else pk_s
    keys = derive_keys(shared_secret(private, peer_public), n_s, n_r, th)
    sas = compute_sas(pk_s, pk_r, n_s, n_r)
    if role is Role.SENDER:
        sealer = RecordSealer(keys.s2r, DIRECTION_S2R, th)
        opener = RecordOpener(keys.r2s, DIRECTION_R2S, th)
    else:
        sealer = RecordSealer(keys.r2s, DIRECTION_R2S, th)
        opener = RecordOpener(keys.s2r, DIRECTION_S2R, th)
    return SecureSession(transport, role, sealer, opener, sas)
