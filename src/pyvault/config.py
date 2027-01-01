"""Shared constants and limits for PyVault wire v2 and signaling v1.

The lead engineer owns this file. Every limit here is referenced from docs/protocol.md;
change both together.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

# ---------------------------------------------------------------- wire protocol v2
WIRE_VERSION = 2
SUITE_X25519_HKDF_SHA256_AES256GCM = 1

CHUNK_SIZE = 65_536
TAG_SIZE = 16
LENGTH_PREFIX_SIZE = 4
PROTECTED_HEADER_SIZE = 1 + 8  # type_u8 || seq_u64_be
MAX_BODY_SIZE = PROTECTED_HEADER_SIZE + CHUNK_SIZE + TAG_SIZE  # 65,561
MAX_FRAME_SIZE = LENGTH_PREFIX_SIZE + MAX_BODY_SIZE  # 65,565
MAX_CONTROL_PLAINTEXT = 4_096  # METADATA, TRANSFER_DONE, TRANSFER_RESULT, ABORT

# Per-direction session caps, far below AES-GCM per-key limits (see docs/protocol.md).
MAX_RECORDS_PER_DIRECTION = 2**20 + 16
MAX_PAYLOAD_BYTES = 2**20 * CHUNK_SIZE  # 64 GiB

# ---------------------------------------------------------------- signaling v1
SIGNAL_VERSION = 1
SIGNAL_PATH = "/signal"
RELAY_PATH = "/relay"
MAX_SIGNAL_MESSAGE = 4_096
ROOM_UNPAIRED_LIFETIME_S = 300.0  # PAIRING_MS in web/js/pairing.js must stay longer
SESSION_LIFETIME_S = 30 * 60.0
MAX_ROOMS = 64
MAX_CONNECTIONS = 256  # open WebSockets on the whole service, admitted or not
MAX_CONNECTIONS_PER_ADDRESS = 32  # never applied to loopback, which a tunnel shares
MAX_PENDING_HANDSHAKES = 64  # open sockets that have not finished the WebSocket handshake
OPEN_TIMEOUT_S = 5.0  # for that handshake
FIRST_MESSAGE_TIMEOUT_S = 5.0  # then for the first message, on /signal and on /relay
# A host like Vercel can run several copies of the service, which do not share their rooms. A client
# that reaches the wrong copy gets this code and connects again, a limited number of times.
WRONG_INSTANCE = "wrong_instance"
JOIN_TRIES = 12
RELAY_TRIES = 24
RETRY_DELAY_S = 0.3
RATE_WINDOW_S = 60.0
MAX_REGISTER_PER_WINDOW = 10
MAX_JOIN_PER_WINDOW = 20
MAX_ACCESS_FAILURES_PER_WINDOW = 10  # wrong demo secrets, counted apart from the other limits
MAX_RATE_ENTRIES = 1_024
MAX_CANDIDATES = 4
RELAY_TOKEN_BYTES = 32
RELAY_TOKEN_LIFETIME_S = 60.0
RELAY_IDLE_TIMEOUT_S = 120.0
RELAY_SESSION_LIFETIME_S = 24 * 3600.0  # absolute; same as the engine's longest transfer
PUBLIC_DEMO_RELAY_LIFETIME_S = SESSION_LIFETIME_S  # in --public-demo mode
RELAY_MAX_QUEUE = 4  # websockets incoming queue (messages) per leg
DEFAULT_RELAY_BYTE_CAP = 8 * 2**30  # per session, local default
PUBLIC_DEMO_RELAY_BYTE_CAP = 64 * 2**20  # per session in --public-demo mode
MAX_CONCURRENT_RELAY_SESSIONS = 8
# Bytes the service may hold for a client that does not read. Forwarding needs about 100 KiB (one
# frame above the 32 KiB limit of websockets), so a slow receiver never reaches this.
MAX_WRITE_BUFFER = 4 * MAX_FRAME_SIZE

# ---------------------------------------------------------------- timeouts (seconds)
HANDSHAKE_TIMEOUT_S = 30.0
SAS_CONFIRM_TIMEOUT_S = 90.0
DIRECT_CONNECT_TIMEOUT_S = 5.0
FRAME_READ_TIMEOUT_S = 60.0
FRAME_SEND_TIMEOUT_S = 60.0  # a peer that stops reading must not block the sender forever
CLOSE_TIMEOUT_S = 5.0
# The last chunks may still be buffered on a slow path when the sender starts to wait, so this
# must be longer than the relay's idle timeout.
RESULT_TIMEOUT_S = RELAY_IDLE_TIMEOUT_S + 60.0
PAIRING_WAIT_S = ROOM_UNPAIRED_LIFETIME_S

# ---------------------------------------------------------------- endpoints
DEFAULT_SERVER = "ws://127.0.0.1:8765"
SERVER_ENV = "PYVAULT_SERVER"
MONGO_URI_ENV = "PYVAULT_MONGO_URI"  # contains a password: environment only, never an option
DEMO_SECRET_ENV = "PYVAULT_DEMO_SECRET"  # noqa: S105 # nosec B105 - env var name, not a secret


@dataclass(frozen=True)
class ServerLimits:
    """Limits applied by the rendezvous/relay process. Tests inject smaller values."""

    room_lifetime_s: float = ROOM_UNPAIRED_LIFETIME_S
    session_lifetime_s: float = SESSION_LIFETIME_S
    max_rooms: int = MAX_ROOMS
    max_connections: int = MAX_CONNECTIONS
    max_connections_per_address: int = MAX_CONNECTIONS_PER_ADDRESS
    max_pending_handshakes: int = MAX_PENDING_HANDSHAKES
    rate_window_s: float = RATE_WINDOW_S
    max_register_per_window: int = MAX_REGISTER_PER_WINDOW
    max_join_per_window: int = MAX_JOIN_PER_WINDOW
    max_access_failures_per_window: int = MAX_ACCESS_FAILURES_PER_WINDOW
    max_rate_entries: int = MAX_RATE_ENTRIES
    relay_token_lifetime_s: float = RELAY_TOKEN_LIFETIME_S
    relay_idle_timeout_s: float = RELAY_IDLE_TIMEOUT_S
    relay_session_lifetime_s: float = RELAY_SESSION_LIFETIME_S
    relay_byte_cap: int = DEFAULT_RELAY_BYTE_CAP
    max_relay_sessions: int = MAX_CONCURRENT_RELAY_SESSIONS
    several_instances: bool = False  # True: an unknown room or token may belong to another copy


PUBLIC_DEMO_LIMITS = ServerLimits(
    relay_byte_cap=PUBLIC_DEMO_RELAY_BYTE_CAP,
    max_relay_sessions=2,
    relay_session_lifetime_s=PUBLIC_DEMO_RELAY_LIFETIME_S,
)
SAFETY_CODE_TRIES = 3  # typing mistakes; another try gives an attacker nothing
CLOUDFLARE_IP_HEADER = "CF-Connecting-IP"
MIN_SECRET_LEN = 20  # of the access secret that protects a public service


def resolve_server(cli_value: str | None) -> str:
    """Precedence: explicit CLI option, then PYVAULT_SERVER, then the local default."""
    if cli_value:
        return cli_value.rstrip("/")
    env = os.environ.get(SERVER_ENV, "").strip()
    if env:
        return env.rstrip("/")
    return DEFAULT_SERVER
