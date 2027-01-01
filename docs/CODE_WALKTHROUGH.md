# PyVaultP2P code walkthrough (for a Python beginner)

Written 21 Dec 2026 against commit `f7bcec5`. Every line number below points at that version of
the code. If a file changes, re-check the numbers. (Updated 23 Dec 2026 for `send` / `receive`:
line numbers and sections 1.3, 1.4 and 4.9 to 4.12.)

This guide explains **what exists today**. It does not describe planned modules as if they
existed. Section 1 says exactly what is done, what is partial and what is only planned.

---

## 0. The big picture in one minute

Goal of the finished project: Alice sends one file to Bob, end-to-end encrypted, even if they
are on different networks.

Two problems have to be solved before encryption even matters:

1. **How do Alice and Bob find each other?** They don't know each other's IP address, and home
   routers (NAT) usually block incoming connections.
2. **How do the bytes travel?** Either straight from Alice to Bob (direct TCP), or through a
   middleman server that forwards them (the relay).

What we have built so far solves exactly those two problems. Think of it as **the postal
system**, built before the **locked box** (encryption) and the **letter** (the file).

```
            ┌───────────────────── pyvault serve ─────────────────────┐
            │  /signal  = the "meeting desk" (rooms + 6-digit codes)  │
            │  /relay   = the "forwarding counter" (copies bytes)     │
            │  /healthz = "are you open?" -> ok                       │
            └─────────────────────────────────────────────────────────┘
                 ▲   JSON pairing messages only     ▲
                 │                                  │
           Alice (host)  ════ direct TCP ════   Bob (join)
                         (or through /relay if direct fails)
```

Analogy: the rendezvous is a café's reception desk. Alice says "I'm waiting for someone", gets
ticket **739-412**, and tells Bob the number over the phone. Bob walks in and says "739-412".
The desk introduces them and tears up the ticket so no one else can use it. After that, Alice
and Bob either talk directly (direct TCP), or pass notes through a waiter (relay) who carries
notes without reading them. The notes are sealed: only Alice and Bob have the key.

---

## 1. Status: what is really done (checked 21 Dec 2026)

Evidence produced on 21 Dec 2026 (Linux/WSL2, CPython 3.12):
`uv run pytest -q -m "not slow and not external"` → **69 passed**; ruff, ruff format, mypy and
bandit clean; manual probes on loopback in direct, relay, auto and `--public-demo` modes all
printed `PROBE OK`, and a wrong secret was refused with `access_denied` (exit code 4). A second
manual run by the author also gave `PROBE OK path=direct`.

### 1.1 Implemented and verified (automated tests + manual run)

| Feature | Where | Evidence |
|---|---|---|
| Binary framing: 4-byte length, type, size bounds, bounded reads with timeouts | `protocol.py` | `tests/test_protocol.py` (incl. Hypothesis fuzz) |
| Fixed-width handshake and commitment *encoders/parsers* (bytes only, no crypto) | `protocol.py` | `test_handshake_encoding_is_fixed_width`, `test_handshake_rejects_...` |
| Rendezvous rooms: 6-digit codes, one-time use, expiry, room cap, rate limits | `signaling_server.py` | `tests/test_signaling.py` |
| Strict JSON message validation (unknown keys, duplicates, wrong version, binary) | `signaling_server.py` | `test_malformed_messages_rejected` (11 cases) |
| Candidate address filtering (no 0.0.0.0, multicast, hostnames…) | `signaling_server.py`, `transport.py` | `test_bad_candidates_rejected`, `test_allowed_candidates_policy` |
| Demo access secret, compared in constant time | `signaling_server.py`, `cli.py` | `test_access_secret_enforced` + manual run |
| Relay: single-use tokens, two legs, byte cap, idle timeout, capacity, cleanup | `relay.py` | `tests/test_relay.py` |
| Direct TCP and relay transports with the same interface | `transport.py` | `tests/test_transport.py` |
| Auto mode: direct first, relay fallback *before* any handshake | `transport.py` | `test_auto_falls_back_to_relay_when_direct_unreachable` |
| Connectivity probe (synthetic, **unencrypted** echo) | `diagnostics.py` | `test_probe_paths` + manual runs |
| CLI `serve`, `probe host`, `probe join` | `cli.py` | `tests/test_cli.py` (argument and error exits, since 22 Dec) + manual runs |

### 1.2 Implemented but not tested (or only by hand)

- **The CLI's success paths** (`probe host` / `probe join` printing `PROBE OK`) and Ctrl+C are
  only checked by hand. Usage and error exit codes are tested in `tests/test_cli.py`.
- **Two different networks** through the Cloudflare tunnel: run by hand on 1 Jan 2027 (probe and 5 MiB files,
  `docs/test_results.md`). No automated test covers it.
- **LAN direct mode** with `--bind`, `--advertise`, `--allow-direct-net`: never run on a real LAN.
- **Windows**: the tests and transfers with WSL2 on the same PC pass (22–23 Dec); a separate
  Windows PC was never tried.
- **IPv6** direct candidates: the code accepts them, no test uses them.
- `proxy_setting()` in `signaling_client.py` (proxy bypass for loopback): no test.

### 1.3 Added after 21 Dec

| File | Purpose | Explained here |
|---|---|---|
| `crypto_engine.py` | X25519 key exchange, HKDF key derivation, AES-256-GCM records | not yet |
| `handshake.py` | commitment, nonce exchange, 6-digit SAS that both humans compare | not yet |
| `file_manager.py` | read the file in 64 KiB chunks, SHA-256, safe `.part` writing | section 4.11 |
| `peer_transfer.py` | the session: handshake → SAS → metadata → chunks → result | section 4.12 |
| `history.py` | opt-in record of past transfers, without names, codes or addresses | section 2.12 |
| `pyvault send` / `pyvault receive` | the real commands | section 4.10 |

### 1.4 Not written yet

| Planned file | Purpose | Planned date |
|---|---|---|
| `gui.py` | optional PySide6 GUI (**no GUI exists**) | 28–29 Dec, if time |

### 1.5 Missing or not working well

Nothing is broken in the code that exists. Rough edges found while testing:

- If a joiner is refused (wrong secret), the host is not told; it waits until the room expires
  (up to 300 s) and then prints `rendezvous refused: expired`.
- `pyvault serve` prints `cancelled` when stopped with Ctrl+C. Harmless, just looks like an error.
- The README smoke test shows `123-456` as an example code, which is easy to copy literally.
  Use the code your own `probe host` prints.

---

## 2. Python concepts you will meet (read once, come back when needed)

Short explanations, each tied to where it appears in this project.

### 2.1 Modules, packages and imports
A `.py` file is a **module**. A folder with `__init__.py` is a **package**. Our package is
`src/pyvault/`. Inside it, `from .config import CHUNK_SIZE` means "from the module `config` in
**this same package** (the dot), import the name `CHUNK_SIZE`".

### 2.2 Type hints
`def resolve_server(cli_value: str | None) -> str:` reads as "takes a string or `None`, returns a
string". Python does **not** enforce hints at runtime; the tool `mypy` checks them before you run
anything. `from __future__ import annotations` (top of every file) lets you use the modern
`str | None` syntax everywhere.

### 2.3 Bytes versus strings
- `str` is text: `"hello"`. It is made of characters.
- `bytes` is raw data: `b"hello"` or `b"\x00\xff"`. It is made of numbers 0–255.

Networks and encryption work on **bytes**. JSON messages are **text** (`str`). Converting:
`"é".encode("utf-8") == b"\xc3\xa9"` and `b"\xc3\xa9".decode("utf-8") == "é"`. Indexing bytes
gives an int: `b"\x04abc"[0] == 4`. Our framing uses exactly that to read the message type.

### 2.4 `struct`: turning numbers into fixed bytes
`struct.Struct("!I").pack(5)` gives `b"\x00\x00\x00\x05"`: an unsigned 32-bit integer (`I`) in
network byte order (`!` = big-endian). We use it for the 4-byte frame length and the 8-byte
sequence number (`!Q`).

### 2.5 Classes, `@dataclass` and `frozen=True`
A class bundles data and behaviour. `@dataclass` writes the boring `__init__` for you:

```python
@dataclass(frozen=True)
class PairInfo:
    peer_caps: list[str]
    relay_token: str | None
    candidates: list[dict[str, Any]]
```
`PairInfo(["relay"], "tok", [])` now works. `frozen=True` makes it read-only after creation,
so nothing can change it by accident.

### 2.6 Enums (`IntEnum`)
`class MsgType(IntEnum): DATA_CHUNK = 0x04` gives the number 4 a readable name. `MsgType(4)` is
`MsgType.DATA_CHUNK`, and `MsgType(0x99)` raises `ValueError`. That's how unknown types get
rejected.

### 2.7 Exceptions and an exception hierarchy
`raise ProtocolError("frame too short")` stops the current function and jumps to the nearest
`except` that matches. Because `SignalingError` inherits from `ConnectivityError`, an
`except ConnectivityError:` also catches signaling errors. `raise X from exc` keeps the original
error attached for debugging. `from None` hides it.

### 2.8 Context managers (`with` and `async with`)
`with open(f) as fh:` guarantees cleanup (closing the file) even if an error happens. Our
`SignalingClient` is an **async** context manager: `async with SignalingClient(url) as sig:`
opens the WebSocket in `__aenter__` and always closes it in `__aexit__`.
`async with asyncio.timeout(5):` is a context manager that cancels the inside if it takes over
5 seconds.

### 2.9 `async` / `await` (instead of threads)
The prompt mentions threads and queues. **This project uses `asyncio`, not threads.** Why: one
program waits on many network connections at once, and asyncio does that with a single thread.

Analogy: a waiter (the **event loop**) serves many tables. When a table is "reading the menu"
(waiting for network data), the waiter doesn't stand there; they go serve another table. `await`
is the moment a function says "I'm waiting, go do something else and come back".

- `async def f():` defines a **coroutine**, a function that can pause.
- `await reader.readexactly(4)` pauses until 4 bytes arrive.
- `asyncio.run(main())` starts the event loop (in `cli.py`).
- `asyncio.Event` is a flag one task waits on (`await ev.wait()`) and another sets (`ev.set()`).
- `asyncio.Future` is a box that will contain a result later.
- `asyncio.Queue(maxsize=4)` is a **bounded** queue: the 5th `put` waits. Bounded queues are a
  security rule here (no unlimited memory growth).

### 2.10 Security-related standard modules
- `secrets` creates unpredictable random values (room codes, relay tokens). **Never `random`**,
  which is predictable.
- `hmac.compare_digest(a, b)` compares secrets in constant time, so an attacker can't learn how
  many characters matched by measuring the time.
- `ipaddress` parses and classifies IP addresses (`is_multicast`, `is_loopback`…).
- `json` parses text into dicts. Our parser adds extra checks (see `parse_signal`).

### 2.11 Sockets, TCP and WebSockets
- **TCP** is a reliable byte stream between two programs. It has **no message boundaries**: if
  you send 10 bytes then 20, the other side may receive 5, then 25. That's why we add a length
  prefix to every frame.
- **WebSocket** runs on top of HTTP/TCP and **does** keep message boundaries. It works through
  tunnels and proxies that only allow web traffic, which is why the relay uses it.
- In Python: `asyncio.open_connection(host, port)` gives a `(reader, writer)` pair for TCP; the
  `websockets` library gives a connection with `send()` and `recv()`.

### 2.12 A small database (`history.py`)
SQLite is a complete database in one file, included in Python. `history.py` uses it only if you pass
`--history`. Values go through `?` placeholders, never into the SQL text, so they cannot change the
query. Each write is a **transaction**: it happens completely or not at all.

---

## 3. How the files depend on each other

```
cli.py ──► peer_transfer.py ──► handshake.py ──► crypto_engine.py
  │              └──► file_manager.py (disk)
  │
cli.py ──► diagnostics.py ──► transport.py ──► signaling_client.py ──► signaling_server.py*
  │                │                │                                   (*only for parse_signal)
  │                │                └────► protocol.py ──► config.py, exceptions.py
  │                └──► protocol.py
  └──► signaling_server.py (serve) ──► relay.py ──► protocol.py
```

- `config.py` and `exceptions.py` depend on nothing in the project. Everyone imports them.
- `protocol.py` only knows byte layouts.
- `signaling_server.py` + `relay.py` run **on the server** (`pyvault serve`).
- `signaling_client.py` + `transport.py` + `diagnostics.py` run **on the peers**.
- `cli.py` is the front door that turns your typed command into function calls.

---

## 4. File by file

### 4.1 `__init__.py` and `__main__.py`

- **What:** `__init__.py` marks `src/pyvault/` as a package and stores `__version__ = "0.1.0"`.
  `__main__.py` lets you run `python -m pyvault`; it just calls `cli.main()`.
- **Why:** packaging convention. `pyvault --version` reads the version from here.
- **Execution:** `uv run pyvault ...` runs the `pyvault` script that `pyproject.toml` declares
  (`pyvault = "pyvault.cli:main"`), which calls `main()` in `cli.py`.

---

### 4.2 `config.py`: all the numbers in one place

- **What:** constants (sizes, limits, timeouts, default server URL) and the `ServerLimits` class.
- **Why:** one place for every limit makes them easy to review and keeps them identical to
  `docs/protocol.md`. Security bugs often hide in inconsistent limits.
- **How:** key values ([config.py:16-22](../src/pyvault/config.py#L16-L22)):

```python
CHUNK_SIZE = 65_536                      # 64 KiB of file data per frame (later)
TAG_SIZE = 16                            # AES-GCM authentication tag size
LENGTH_PREFIX_SIZE = 4                   # the uint32 length before every frame
PROTECTED_HEADER_SIZE = 1 + 8            # type byte + 8-byte sequence number
MAX_BODY_SIZE = PROTECTED_HEADER_SIZE + CHUNK_SIZE + TAG_SIZE  # 65,561
```
  `65_536` is just `65536`; underscores make big numbers readable. `MAX_BODY_SIZE` is computed
  from the parts, so it can't drift if one part changes.

  `ServerLimits` ([config.py:74-91](../src/pyvault/config.py#L74-L91)) is a frozen dataclass
  with defaults. Real use: `ServerLimits()`. Tests: `ServerLimits(room_lifetime_s=0.2)` so a test
  of room expiry takes 0.2 s instead of 300 s. That's **dependency injection**: pass settings in
  instead of hard-coding them.

  `resolve_server()` ([config.py:94-101](../src/pyvault/config.py#L94-L101)) decides the server
  URL: the `--server` option if given, else `$PYVAULT_SERVER`, else `ws://127.0.0.1:8765`.
- **Interactions:** imported by almost every module.
- **Concepts:** constants (UPPER_CASE by convention), `@dataclass(frozen=True)`, default values,
  `os.environ.get`.

---

### 4.3 `exceptions.py`: the error family tree

- **What:** our own exception classes, each mapped to a CLI exit code.
- **Why:** callers can react to the *kind* of failure. Most importantly, **only a
  `ConnectivityError` may trigger the relay fallback**. A protocol or authentication error must
  stop everything (a security rule: an attacker must not be able to force a "downgrade").
- **How** ([exceptions.py:8-33](../src/pyvault/exceptions.py#L8-L33)):

```python
class ExitCode(IntEnum):
    OK = 0; USAGE = 2; DECLINED = 3; CONNECTIVITY = 4; AUTHENTICATION = 5; ...

class PyVaultError(Exception):
    exit_code: ExitCode = ExitCode.INTERNAL     # default: 70

class ConnectivityError(PyVaultError):
    exit_code = ExitCode.CONNECTIVITY           # 4

class SignalingError(ConnectivityError):         # inherits exit code 4
    """Rendezvous refused or failed."""
```
  Each class overrides `exit_code`, a **class attribute**. `cli._run()` catches any
  `PyVaultError`, prints it and exits with `exc.exit_code`. That's why a wrong secret
  (`SignalingError`) gave **exit code 4** in our test.
- **Tree:**
```
PyVaultError (70)
├── UsageError (2)
├── ConnectivityError (4)
│   └── SignalingError (4)
├── ProtocolError (5)
├── AuthenticationError (5)
├── DeclinedError (3)
├── IntegrityError (6)
├── FileSafetyError (7)
└── DeliveryUnconfirmedError (8)
```
- **Concepts:** inheritance, class attributes, `IntEnum`.

---

### 4.4 `protocol.py`: the shape of every message on the wire

- **What:** how a message is laid out as bytes, and strict checks when reading one. It **never**
  encrypts and never touches files.
- **Why:** TCP is a byte stream with no boundaries (see 2.11). We need a way to cut it into
  messages ("frames"), and we must reject anything malformed **before** spending memory on it.
- **Frame layout:**

```
┌──────────────┬──────┬──────────────────────────────────────┐
│ length (4 B) │ type │ rest of body                         │
│  big-endian  │ (1B) │                                      │
└──────────────┴──────┴──────────────────────────────────────┘
                └──────────── body = `length` bytes ─────────┘
```

- **How, piece by piece:**

  `MsgType` ([protocol.py:39-47](../src/pyvault/protocol.py#L39-L47)) names the 8 message types.
  `body_bounds(type_byte)` ([89-98](../src/pyvault/protocol.py#L89-L98)) returns the minimum and
  maximum legal body size for a type. A HANDSHAKE is always exactly 37 bytes; a DATA_CHUNK is
  between 26 and 65 561 bytes.

  The most important function, line by line: `read_frame`
  ([protocol.py:130-149](../src/pyvault/protocol.py#L130-L149)):

```python
async def read_frame(reader, timeout=FRAME_READ_TIMEOUT_S) -> bytes:
    try:
        async with asyncio.timeout(timeout):              # 1. whole read has a deadline
            prefix = await reader.readexactly(4)          # 2. read exactly the 4-byte length
            (length,) = _LEN.unpack(prefix)               # 3. bytes -> int (big-endian uint32)
            if length == 0 or length > MAX_BODY_SIZE:     # 4. reject absurd lengths EARLY
                raise ProtocolError("invalid frame length")
            first = await reader.readexactly(1)           # 5. read only the type byte
            lo, hi = body_bounds(first[0])                # 6. legal sizes for that type
            if not lo <= length <= hi:                    # 7. length must fit the type
                raise ProtocolError("frame size inconsistent with type")
            rest = await reader.readexactly(length - 1)   # 8. only now read the body
    except asyncio.IncompleteReadError as exc:            # peer hung up mid-frame
        raise ConnectionLostError(...) from exc
    except TimeoutError as exc:                           # peer too slow / silent
        raise ConnectionLostError("frame read timed out") from exc
    return first + rest
```
  Why this order matters: imagine an attacker sends a length of 4 000 000 000. A naive reader
  would try to read 4 GB and run out of memory. We check the length (step 4) and the type
  (step 7) **before** reading the body (step 8). This is the project rule "validate the length
  before reading a body".

  `(length,) = ...`: `unpack` returns a tuple; the trailing comma unpacks its single element.

  `decode_frame(frame)` ([118-127](../src/pyvault/protocol.py#L118-L127)) does the same checks
  for a frame that already arrived whole (WebSocket messages keep their boundaries).

  `encode_handshake` / `parse_handshake` ([164-186](../src/pyvault/protocol.py#L164-L186)) build
  and check the fixed 37-byte handshake body: type, version, suite, role, phase, 32-byte value.
  Unknown version or suite → rejected. `handshake.py` uses them (since 22 Dec).

  `protected_header` / `split_protected` ([204-216](../src/pyvault/protocol.py#L204-L216)) build
  and split `type ‖ seq` headers for future encrypted records.
- **Interactions:** used by `transport.py` (send/receive frames), `relay.py` (checks every
  forwarded message) and `diagnostics.py` (builds filler frames).
- **Concepts:** `struct`, bytes indexing, `IntEnum`, `frozenset`, async functions, exception
  chaining.
- **Example:** a DATA_CHUNK body made of `protected_header(MsgType.DATA_CHUNK, 0)` (9 bytes:
  type `0x04` + 8-byte sequence) + 3 data bytes + 16 tag bytes is 28 bytes long, so
  `encode_frame(body)` returns `b"\x00\x00\x00\x1c" + body` (0x1c = 28).

---

### 4.5 `signaling_server.py`: the meeting desk (`/signal`)

- **What:** the server code that creates rooms, hands out 6-digit codes and introduces two
  peers. It also starts the whole web server, routing `/signal`, `/relay` and `/healthz`.
- **Why:** peers don't know each other's address. The desk lets them meet using a short code a
  human can read aloud. It **never sees** keys, file names, sizes or contents (by design).
- **How, the important parts:**

  **Room codes** ([61-75](../src/pyvault/signaling_server.py#L61-L75)):
```python
def new_room_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"   # 0..999999, padded: 7 -> "000007"
```
  `secrets` makes codes unguessable. `:06d` keeps leading zeroes. `normalize_room_code` accepts
  `739412`, `739-412` or `739 412` and rejects anything else (even full-width digits like `７`).

  **Strict message parsing**, `parse_signal`
  ([96-121](../src/pyvault/signaling_server.py#L96-L121)). Every incoming JSON message must:
  be text not binary, be ≤ 4096 bytes, be valid JSON, have no duplicate keys (`_no_duplicates`
  is plugged into `json.loads` via `object_pairs_hook`), have `"v": 1` exactly (and `True`
  doesn't count, see `type(...) is not int`), have a known `type`, and contain exactly the
  allowed fields. Anything else → a generic error code. Why so strict: "parse, don't guess".
  Lenient parsers are a classic source of vulnerabilities.

  **Candidates** ([135-156](../src/pyvault/signaling_server.py#L135-L156)): the host may
  advertise up to 4 `{host, port}` addresses for direct mode. Only numeric IPs are allowed; no
  hostnames, `0.0.0.0`, multicast or broadcast. Otherwise a malicious peer could make the other
  side connect somewhere unexpected.

  **Access secret** ([159-167](../src/pyvault/signaling_server.py#L159-L167)) uses
  `hmac.compare_digest` (constant time, see 2.10).

  **Rate limiter** ([190-211](../src/pyvault/signaling_server.py#L190-L211)): a sliding window
  per address. Each address has a `deque` (a fast double-ended list) of timestamps; old ones
  drop off the left, new ones go on the right. The table is an `OrderedDict` capped at
  `max_entries`: when full, the oldest address is evicted, so memory can't grow without bound.

  **The pairing logic.** `Rendezvous.handle` ([281-305](../src/pyvault/signaling_server.py#L281-L305))
  waits ≤ 10 s for the first message, then sends `register` to `_sender` and `join` to
  `_receiver`.

  `_sender` ([307-344](../src/pyvault/signaling_server.py#L307-L344)) creates the `Room`, sends
  back `registered` with the code, then waits for `room.paired` (an `asyncio.Event`) for at most
  the room lifetime (300 s). If time runs out → `expired`.

  `_receiver` ([346-382](../src/pyvault/signaling_server.py#L346-L382)), the critical lines:
```python
room = self.rooms.get(code)
# Atomic check-and-claim: no await between the lookup and the claim.
if room is None or room.paired.is_set():
    raise BadMessage("room_unavailable")
del self.rooms[code]           # consumed: the code can never be joined again
```
  Why "no await" matters: asyncio only switches tasks at an `await`. With no `await` between
  "is the room free?" and "take it", two joiners arriving at the same moment cannot both win.
  `test_two_simultaneous_joiners_exactly_one_wins` proves it.

  Then it asks the relay for a token pair (if both sides allow relay), sets `room.paired`
  (which wakes up `_sender`), and both sides enter `_forward_session`: a small loop that passes
  at most 8 tiny control messages (`path`, `leave`) between the peers.

  **Routing** ([470-506](../src/pyvault/signaling_server.py#L470-L506)): `process_request` runs
  for every HTTP request before the WebSocket upgrade. `/healthz` → `ok`; `/signal` or `/relay`
  → continue as WebSocket; anything else → **404 not found**. That's why a browser shows
  "not found" at `http://127.0.0.1:8765/`.

  **Starting** ([509-541](../src/pyvault/signaling_server.py#L509-L541)): `serve(...)` from the
  `websockets` library with `compression=None` (compression on encrypted data is useless and can
  leak information), `max_size` = one frame, `max_queue=4` (bounded), and no `Server:` header.
  `BoundedConnection` cuts a client that sends pings but never reads the answers. Before this, the
  answers piled up in memory, and a flood of empty pings froze the whole service.
- **Interactions:** `cli.serve` calls `run_forever`; it uses `relay.RelayRegistry`; the client
  imports `parse_signal` so both sides validate with the same code.
- **Concepts:** dataclasses with `field(default_factory=...)`, `asyncio.Event`, `deque`,
  `OrderedDict`, f-strings, closures (`_make_router` returns two inner functions that remember
  `rendezvous` and `relay`).

---

### 4.6 `signaling_client.py`: the peer side of the meeting desk

- **What:** what Alice's and Bob's programs use to talk to `/signal`.
- **Why:** hides JSON and WebSocket details behind simple methods: `register`, `join`,
  `wait_paired`, `send_path`, `wait_path`, `leave`.
- **How:** `SignalingClient` is an async context manager
  ([65-102](../src/pyvault/signaling_client.py#L65-L102)):

```python
async with SignalingClient(server, access) as sig:   # __aenter__: open the WebSocket
    room = await sig.register(caps, candidates)       # send "register", get the code
    pair = await sig.wait_paired()                    # wait for "paired"
# leaving the block runs __aexit__: the WebSocket is closed, even after an error
```
  `_send` ([104-111](../src/pyvault/signaling_client.py#L104-L111)) adds the access secret only to
  `register`/`join`. `_recv` ([113-126](../src/pyvault/signaling_client.py#L113-L126)) waits with
  a timeout, validates with the same `parse_signal` as the server, and turns a server `error`
  message into `SignalingError("rendezvous refused: <code>")`. That's the text you saw for
  `access_denied`.

  `PairInfo` is the result of pairing: the peer's capabilities, your relay token (or `None`)
  and the direct candidates.

  `proxy_setting` ([48-50](../src/pyvault/signaling_client.py#L48-L50)): if your system has a
  web proxy configured, loopback traffic skips it; other traffic uses it.
- **Interactions:** used by `transport.py` and `diagnostics.py`.
- **Concepts:** `__aenter__`/`__aexit__`, `@property`, `**fields` (collect keyword arguments
  into a dict).

---

### 4.7 `relay.py`: the forwarding counter (`/relay`)

- **What:** when a direct connection is impossible, both peers connect *out* to the relay, and
  it copies frames from one to the other.
- **Why:** most home routers block incoming connections, but outgoing ones are almost always
  allowed. If both sides connect out to the same server, they can talk.
- **What the relay can and can't see** (see the docstring): it sees sizes, timing, types and
  counters. It cannot see keys, file names or contents, because those are inside AES-GCM records. It
  **can compute the safety code** from the handshake. That is not a problem: the code is not a
  password. It works because an attacker must choose its values before knowing the code, and because
  you compare it outside the network. The relay stores nothing on disk.
- **How:**

  **Tokens** ([101-113](../src/pyvault/relay.py#L101-L113)): at pairing time the rendezvous calls
  `issue_pair()`, which creates a session and two random tokens (one for each peer). Each token
  is **single use** and valid for 60 s. At most 8 sessions at once (2 in `--public-demo`).

  **A leg connecting**, `handle` ([124-165](../src/pyvault/relay.py#L124-L165)):
  1. Wait ≤ 10 s for the first message: `{"v":1,"type":"relay_auth","token":"..."}`.
  2. `_admit` ([167-186](../src/pyvault/relay.py#L167-L186)) checks the token and **removes it**
     (`self._tokens.pop(...)`), so it can't be reused.
  3. Wait until the other leg also arrives (or the token lifetime runs out → `peer_absent`).
  4. Send `relay_ready`, then pump frames.
  5. `finally:` whatever happened, close both legs and delete the session. `close_ws` waits at
     most 5 s, so a peer that stopped reading can't keep the slot.

  `conn.ping_timeout = None`: the library normally closes a connection when a "pong" is late.
  Behind a slow receiver the pong waits in the same queue as the data, so this used to cut
  healthy transfers after about 40 s.

  **Pumping**, `_pump` ([188-214](../src/pyvault/relay.py#L188-L214)), line by line:
```python
while not sess.done.is_set():
    idle_left = idle_timeout - (now - sess.last_activity)
    if idle_left <= 0: raise SessionLimit(...)     # nobody spoke for 120 s -> close
    msg = await src.recv()                          # (with timeout = idle_left)
    if isinstance(msg, str): raise ProtocolError   # text is forbidden after admission
    decode_frame(msg)                               # must be a well-formed PyVault frame
    sess.bytes_forwarded += len(msg)
    if sess.bytes_forwarded > cap: raise SessionLimit("byte_cap")
    sess.last_activity = now
    await dst.send(msg)                             # waits if the receiver is slow
```
  The last line gives **backpressure**: if Bob reads slowly, `send` waits, so the relay doesn't
  pile up gigabytes in memory. That `send` has the same 120 s limit: without it, two peers that both
  stop reading would keep the relay slot forever. A session also ends after 24 h in any case.

  The relay **never connects anywhere by itself**; it only accepts connections. So a client can't
  use it to attack another host.
- **Interactions:** created by `signaling_server.start_server`; tokens issued during pairing;
  `transport.RelayTransport` is the client side.
- **Concepts:** dictionaries as registries, `dict.pop(key, None)`, `try/finally` for cleanup,
  loops with deadlines.

---

### 4.8 `transport.py`: one interface, two roads

- **What:** two classes that both offer `send_frame()`, `receive_frame()`, `close()` and `kind`:
  `TcpTransport` (direct) and `RelayTransport` (via `/relay`). Plus the logic that decides which
  one to use.
- **Why:** the future encrypted session shouldn't care how bytes travel. Same methods, same
  frames, whichever road.
- **How:**

  `Transport(Protocol)` ([53-58](../src/pyvault/transport.py#L53-L58)) is a typing
  **Protocol**: a description of "anything that has these methods". mypy checks that both
  classes fit it. (This is "duck typing" made checkable: if it quacks like a transport…)

  `TcpTransport.send_frame` ([68-77](../src/pyvault/transport.py#L68-L77)) writes
  `encode_frame(body)` then `await writer.drain()`, which waits until the OS has room again
  (backpressure). An `asyncio.Lock` makes sure two tasks never interleave half-frames.

  `RelayTransport.open` ([103-134](../src/pyvault/transport.py#L103-L134)) connects to `/relay`,
  sends `relay_auth`, and waits for `relay_ready`. Any failure becomes a `ConnectivityError`.
  Then each frame is one WebSocket binary message.

  **Candidate policy**, `allowed_candidates` ([197-218](../src/pyvault/transport.py#L197-L218)):
  the joiner only tries addresses **inside networks you explicitly allowed** (default: loopback
  only, `127.0.0.0/8` and `::1`). On a LAN you pass `--allow-direct-net 192.168.1.0/24`. This
  stops a malicious host from making you connect to, say, your router's admin page. With a remote
  server even loopback must be allowed explicitly.

  **Listener**, `open_listener` ([242-260](../src/pyvault/transport.py#L242-L260)): the host
  opens a TCP server on port `0` (the OS picks a free port), accepts **exactly one** connection,
  and closes any extra ones.

  **Choosing the road.** The **joiner decides**, the host follows:

  `receiver_establish` ([304-336](../src/pyvault/transport.py#L304-L336)), simplified:
```python
if mode in ("auto", "direct") and host offers direct:
    for host, port in allowed_candidates(...):       # ≤ 5 s in total
        try: reader, writer = await asyncio.open_connection(host, port)
        except OSError: continue                     # try the next candidate
        await sig.send_path("direct")                # tell the host
        return TcpTransport(reader, writer)
    if mode == "direct": raise ConnectivityError     # no fallback in direct-only mode
await sig.send_path("relay")                          # auto: fall back to the relay
return await RelayTransport.open(server, token)
```
  `sender_establish` ([267-301](../src/pyvault/transport.py#L267-L301)) waits for that `path`
  message, then either takes the accepted TCP connection or opens its own relay leg. Its
  `finally:` always closes the unused listener.

  **The fallback rule:** fallback to the relay happens **only here**, before any handshake byte.
  Once a transport is returned, any failure ends the session. That's why an attacker who breaks
  the connection mid-transfer can't push you onto a different path.
- **Concepts:** `typing.Protocol`, `Literal["auto","direct","relay"]`, `@classmethod`
  (`RelayTransport.open` builds an instance asynchronously), `asyncio.Lock`, `try/except/continue`.

---

### 4.9 `diagnostics.py`: the connectivity probe

- **What:** `probe_host` and `probe_join`: pair, establish a path, send 16 random 64 KiB frames,
  echo them back, compare SHA-256.
- **Why:** to prove pairing and transport work between two machines **before** any crypto
  exists. It is **not encrypted** and **not a file transfer**. Never use real data with it.
- **How:**

  `_synthetic(i, size)` ([34-35](../src/pyvault/diagnostics.py#L34-L35)) makes a fake DATA_CHUNK:
  a real header, `os.urandom(size)` random bytes, and 16 zero bytes where a tag would go. It
  looks like a real frame so the relay's checks apply.

  `probe_host` ([38-68](../src/pyvault/diagnostics.py#L38-L68)): call
  `transport.host_session` (open a listener if direct is allowed → `register` → print the code →
  `wait_paired` → `sender_establish`), then for each frame:
  send, receive the echo, check it's identical, hash it. The first round trip is timed (that's
  `first_rtt_ms`).

  `probe_join` ([71-92](../src/pyvault/diagnostics.py#L71-L92)): `transport.join_session`
  (`join` → `receiver_establish`) → receive each frame, hash it, send it back.

  Both print `sha256=<first 16 hex chars>`. If they match, the same bytes went both ways.
- **Concepts:** `hashlib.sha256()` with `.update()` (incremental hashing, the same technique
  `file_manager.py` uses on big files), `time.perf_counter()` (a precise clock that never jumps
  backwards), callbacks (`report`, `on_room` are functions passed in, so this module doesn't
  depend on the CLI).

---

### 4.10 `cli.py`: the front door

- **What:** turns `pyvault serve`, `send`, `receive`, `probe host` and `probe join` into calls to
  the engine modules. Built with **Typer**.
- **Why:** a thin layer. All logic lives in the engine modules, so a GUI can reuse them later.
- **How:**

  Typer reads the **function signature** to build the command line
  ([137-149](../src/pyvault/cli.py#L137-L149)):
```python
@app.command()                       # decorator: "this function is a command"
def serve(
    host: Annotated[str, typer.Option(help="Interface to bind.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="TCP port.")] = 8765,
    public_demo: Annotated[bool, typer.Option("--public-demo", ...)] = False,
) -> None:
```
  The parameter `port: int = 8765` automatically becomes `--port 8765`, converted to `int`.
  `probe_app` is a sub-group, which is why the command is `pyvault probe host`, not
  `pyvault host` (which fails with "No such command 'host'").

  `_run(coro)` ([87-95](../src/pyvault/cli.py#L87-L95)) starts asyncio and converts errors:
```python
try:
    asyncio.run(_stoppable(coro))  # a closed terminal then stops the program like Ctrl+C
except PyVaultError as exc:
    typer.secho(f"error: {exc}", fg="red", err=True)     # red text on stderr
    raise typer.Exit(int(exc.exit_code)) from None        # e.g. 4 for connectivity
except KeyboardInterrupt:                                  # Ctrl+C
    typer.secho("cancelled", fg="yellow", err=True)       # the "cancelled" you saw
    raise typer.Exit(130) from None
```

  `_access_secret` ([98-103](../src/pyvault/cli.py#L98-L103)) takes the demo secret from a hidden
  prompt (`getpass`) or `$PYVAULT_DEMO_SECRET`, **never from a command argument**, because
  arguments end up in shell history and in process lists other users can see.

  `serve --public-demo` ([155-168](../src/pyvault/cli.py#L155-L168)) refuses to bind anything but
  loopback (the tunnel is the only way in), requires a secret ≥ 20 characters, and lowers the
  relay cap to 64 MiB, 30 minutes and 2 sessions.

  Imports like `from .diagnostics import probe_host` are **inside** the functions: the code is
  loaded only when that command runs, so `pyvault --help` stays fast.
- **Concepts:** decorators, `Annotated[...]`, nested functions (`async def go()` inside a
  command), keyword defaults, `getpass`.

  `_ask_safety_code` ([279-309](../src/pyvault/cli.py#L279-L309)) shows the six digits and waits
  for `y`. It reads the keyboard in a **daemon thread**, so if Bob refuses, Alice's program can end
  even though her question is still open. Keys typed before the code appeared are thrown away, and
  `_require_terminal` refuses a piped answer (`echo y | pyvault send ...`), because that would skip
  the human check.

---

### 4.11 `file_manager.py`: the disk

- **What:** `SourceFile` reads the file to send; `PartFile` writes the received file.
- **Why:** the receiver must not trust the sender's file name, size or contents.
- **How:**

  `check_name` ([47-60](../src/pyvault/file_manager.py#L47-L60)) accepts only a plain name: no `/`, `\`,
  `..`, control characters, or names like `NUL` that are special on Windows.

  `SourceFile.read_chunk` ([74-116](../src/pyvault/file_manager.py#L74-L116) for the class) returns at most
  64 KiB, updates the SHA-256, and fails if the file changed while it was being sent.

  `PartFile` ([138-215](../src/pyvault/file_manager.py#L138-L215)) writes to a hidden `.pyvault-<random>.part`.
  `publish` gives it the final name. If `demo.pdf` exists, the new one becomes `demo (1).pdf`:
  nothing is overwritten. `discard` deletes the `.part` after any failure.
- **Concepts:** `pathlib.Path`, incremental hashing, atomic operations, file permissions.

---

### 4.12 `peer_transfer.py`: one whole transfer

- **What:** `send_file` and `receive_file` run the complete session on a connection that exists.
- **How:**

  `send_file` ([165-186](../src/pyvault/peer_transfer.py#L165-L186)): handshake → safety code → name and
  size → chunks → SHA-256 → wait for the answer. It listens for that answer during the whole
  transfer, so a full disk at the receiver stops the sender at once.

  `receive_file` ([247-279](../src/pyvault/peer_transfer.py#L247-L279)) and `_save`
  ([282-322](../src/pyvault/peer_transfer.py#L282-L322)): check the name and free space, write each chunk,
  compare size and SHA-256, publish, and only then answer `OK`.

  `_decode` ([95-114](../src/pyvault/peer_transfer.py#L95-L114)) is a strict JSON reader: exactly the expected
  keys and types, or the session ends.

  If everything was sent but no answer arrives, the sender says **"not confirmed"** (exit code 8)
  instead of guessing.
- **Concepts:** `run_in_executor` with one worker thread (disk work must not block the event loop), `asyncio.shield`,
  `try/finally` for cleanup.

---

## 5. Concrete walkthrough: what happens when you run the probe

Three terminals, same machine.

**Terminal 1, `uv run pyvault serve`**
1. `cli.serve()` builds `ServerLimits()`, prints the banner, calls `_run(run_forever(...))`.
2. `start_server` creates a `RelayRegistry` and a `Rendezvous` and listens on 127.0.0.1:8765.
3. It waits for connections forever.

**Terminal 2, `uv run pyvault probe host`**
1. `cli.probe_host_cmd`: server URL = `ws://127.0.0.1:8765`, mode `auto` → caps
   `["direct", "relay"]`.
2. `diagnostics.probe_host` opens a TCP listener on 127.0.0.1, random port (say 41234).
3. `SignalingClient` opens a WebSocket to `/signal` and sends
   `{"v":1,"type":"register","caps":["direct","relay"],"candidates":[{"host":"127.0.0.1","port":41234}]}`.
4. Server `_sender` validates, creates room `848189`, replies `registered`.
5. The host prints **`Room code: 848-189`** and waits in `wait_paired()`.

**Terminal 3, `uv run pyvault probe join 848-189`**
1. `normalize_room_code("848-189")` → `"848189"`.
2. The client sends `{"v":1,"type":"join","room":"848189","caps":["direct","relay"]}`.
3. Server `_receiver` claims the room (deleting the code), issues 2 relay tokens, sets
   `paired`, replies with the host's caps, candidates and Bob's relay token. `_sender` wakes up
   and sends `paired` to the host with Alice's token.
4. `receiver_establish`: 127.0.0.1 is inside the default allowed networks →
   `open_connection("127.0.0.1", 41234)` succeeds → sends `{"type":"path","path":"direct"}`.
   The server sees `direct` and **revokes** the unused relay tokens.
5. Host side: `sender_establish` receives `path: direct` and takes the accepted TCP connection.
6. Both print `path established: direct` and send `leave` to the rendezvous.
7. The host sends frame 0 (65 561 bytes); the joiner reads it with `read_frame`, hashes it and
   sends it back; the host checks `echo == body`. Repeated 16 times.
8. Both print `PROBE OK path=direct frames=16 bytes_each_way=1048976 ... sha256=8ac86e45...`.
   `1048976 = 16 × 65 561`.

With `--transport relay` on both, step 4 becomes: send `path: relay`, then both call
`RelayTransport.open` with their token; the relay pairs the two legs and `_pump` copies each
frame across.

---

## 6. The tests, and how to read them

| File | What it proves | Example |
|---|---|---|
| `tests/conftest.py` | fixtures: `live` starts a real server on a random port per test | `make_server(ServerLimits(...))` |
| `tests/test_protocol.py` | framing rejects bad input; fragmented/coalesced TCP data still parses | sending one byte at a time |
| `tests/test_signaling.py` | rooms, expiry, rate limits, 11 malformed messages, access secret | two joiners, exactly one wins |
| `tests/test_relay.py` | tokens single-use, forwarding, caps, idle timeout, cleanup | text after admission closes both |
| `tests/test_transport.py` | direct, relay, auto, fallback, no fallback in direct-only | advertising an unused address forces relay |

A **fixture** is a function pytest runs before a test to give it something ready to use.
`async def test_...(live)` means "give me a running server". `@pytest.mark.parametrize` runs one
test many times with different inputs. `@given(st.binary(...))` (Hypothesis) generates hundreds
of random inputs to check that `decode_frame` never crashes.

Run one file: `uv run pytest -q tests/test_relay.py`. Run one test:
`uv run pytest -q tests/test_relay.py::test_byte_cap`. See names: `uv run pytest -q --collect-only`.

---

## 7. What to study next (before 23 Dec)

1. `async`/`await` basics: write a 10-line script with `asyncio.sleep` and two tasks.
2. `bytes`, `struct.pack`, `struct.unpack`: encode and decode a frame by hand.
3. Read `docs/protocol.md` §3–4 (handshake and records): that's tomorrow's code.
4. The `cryptography` library pages for `X25519PrivateKey`, `HKDF` and `AESGCM`.
