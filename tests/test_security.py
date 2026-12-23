"""Security properties of a whole transfer, seen from the attacker's side.

The unit tests check each rule on its own. These tests run the real sender and receiver code
against an active attacker in the middle and against a curious relay.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from pathlib import Path

import pytest
from test_handshake import MemoryTransport, both, never, no, pipe, yes
from test_transfer import make_source

from pyvault.exceptions import DeclinedError, ProtocolError
from pyvault.file_manager import SourceFile
from pyvault.handshake import run_handshake
from pyvault.peer_transfer import receive_file, send_file
from pyvault.protocol import MsgType, Role

BEFORE_APPROVAL = {MsgType.HANDSHAKE, MsgType.HANDSHAKE_COMMIT, MsgType.SAS_CONFIRM, MsgType.ABORT}


@pytest.fixture
def out(tmp_path: Path) -> Path:
    (tmp_path / "out").mkdir()
    return tmp_path / "out"


async def test_mitm_gets_nothing_when_the_users_compare_the_codes(
    tmp_path: Path, out: Path
) -> None:
    """The attacker runs one valid handshake with each victim and approves both of its own ends.

    The users read their codes to each other and answer "same code?" truthfully.
    """
    source, _ = make_source(tmp_path, 100_000)
    victim_s, evil_r = pipe()
    evil_s, victim_r = pipe()
    codes: dict[str, asyncio.Future[str]] = {
        side: asyncio.get_running_loop().create_future() for side in ("sender", "receiver")
    }

    def honest(side: str):
        async def ask(code: str) -> bool:
            codes[side].set_result(code)
            return await codes["sender"] == await codes["receiver"]

        return ask

    async def attacker(transport: MemoryTransport, role: Role) -> None:
        session = await run_handshake(transport, role)
        await session.confirm_sas(yes)

    s, r, *attacks = await both(
        send_file(victim_s, source, honest("sender")),
        receive_file(victim_r, out, honest("receiver")),
        attacker(evil_r, Role.RECEIVER),
        attacker(evil_s, Role.SENDER),
    )
    assert codes["sender"].result() != codes["receiver"].result()  # equal once in 10^6 runs
    assert all(isinstance(x, DeclinedError) for x in (s, r, *attacks))
    assert {f[0] for f in victim_s.sent + victim_r.sent} <= BEFORE_APPROVAL
    assert not list(out.iterdir())


async def test_peer_that_skips_the_confirmation_gets_nothing(tmp_path: Path) -> None:
    """A receiver cannot get the file name by asking for it before approving."""
    source, _ = make_source(tmp_path, 10)
    a, b = pipe()

    async def impatient() -> None:
        session = await run_handshake(b, Role.RECEIVER)
        await session._send(MsgType.TRANSFER_RESULT, b'{"status":"OK"}')

    s, _ = await both(send_file(a, source, never), impatient())
    assert isinstance(s, ProtocolError)
    assert {f[0] for f in a.sent} <= BEFORE_APPROVAL


async def test_what_the_relay_can_and_cannot_see(tmp_path: Path, out: Path) -> None:
    """The relay sees sizes, record types and the handshake. From the handshake it can compute
    the safety code, which is therefore not a secret: the protection is that the attacker had to
    commit before knowing it. It cannot find the name, the contents or the digest."""
    secret = b"SECRET CONTENT " * 1000
    (tmp_path / "private name.txt").write_bytes(secret)
    source = SourceFile(tmp_path / "private name.txt")
    a, b = pipe()
    shown: list[str] = []

    async def ask(code: str) -> bool:
        shown.append(code)
        return True

    s, _ = await both(send_file(a, source, ask), receive_file(b, out, yes))

    seen = b"".join(a.sent + b.sent)
    for hidden in (b"SECRET CONTENT", b"private name", s.sha256.encode(), bytes.fromhex(s.sha256)):
        assert hidden not in seen

    pk_s, n_s = (f[-32:] for f in a.sent[:2])
    pk_r, _commitment, n_r = (f[-32:] for f in b.sent[:3])
    label = b"PyVault-v2/sas"
    mac = hmac.new(n_s, label + b"\x02\x01" + pk_s + pk_r + n_r, hashlib.sha256).digest()
    code = f"{int.from_bytes(mac[:8], 'big') % 10**6:06d}"
    assert shown == [f"{code[:3]} {code[3:]}"]


@pytest.mark.parametrize("answers", [(no, no), (no, never), (never, no)])
async def test_no_answer_combination_reveals_metadata(tmp_path: Path, out: Path, answers) -> None:
    source, _ = make_source(tmp_path, 10)
    a, b = pipe()
    s, r = await both(send_file(a, source, answers[0]), receive_file(b, out, answers[1]))
    assert isinstance(s, DeclinedError) and isinstance(r, DeclinedError)
    assert {f[0] for f in a.sent + b.sent} <= BEFORE_APPROVAL
    assert not list(out.iterdir())
