# PyVault wire v2 and signaling v1

Status: **frozen for implementation on 21 Dec 2026** (approved architecture, ADR-002/003).
Framing, signaling and relay are implemented and tested. Handshake and records were
implemented on 22 Dec (`handshake.py`, `crypto_engine.py`); self-review: docs/security_review.md.
File transfer was implemented on 23 Dec (`peer_transfer.py`, `file_manager.py`). Nothing in this document claims a security proof for the
adapted handshake (see ADR-003).

## 1. Original requirements and approved changes

| Original five-frame design | Problem | v2 decision |
|---|---|---|
| `0x01` plaintext + 32-byte public key | No version, suite, role or commitment. A short hash of unauthenticated ECDH lets an active attacker search for SAS collisions. | `0x01 HANDSHAKE` (37 bytes, KEY and NONCE phases) + `0x08 HANDSHAKE_COMMIT`. |
| `0x02` encrypted `CONFIRMED` | Order and counters unspecified. | `0x02 SAS_CONFIRM`, seq 0 in each direction, both required before metadata. |
| `0x03` JSON with precomputed hash | Forces a second full file read before sending. | `0x03 METADATA` has no digest. Digest moves to `0x05 TRANSFER_DONE` (one pass). |
| `0x04` 8-byte sequence + chunk | Only data records were sequenced. | One counter per direction covering **every** encrypted record. |
| `0x05` OK / HASH_MISMATCH | Mixed sender completion and receiver verdict. | `0x05 TRANSFER_DONE` (S to R), `0x06 TRANSFER_RESULT` (R to S), `0x07 ABORT`. |
| "Zero knowledge" server | Not a formal zero-knowledge property. | Described as data minimisation with no server-side storage. |

v2 is **not** compatible with a five-frame implementation, and only v2 gets implemented.

## 2. Outer frame

```
frame = uint32_be(body_length) || body          body_length excludes the 4 prefix bytes
```

| Body type | Exact layout | Size (bytes) |
|---|---|---|
| `0x01 HANDSHAKE` | `type ‖ ver(=2) ‖ suite(=1) ‖ role ‖ phase ‖ value_32` | 37 |
| `0x08 HANDSHAKE_COMMIT` | `type ‖ commitment_32` | 33 |
| `0x02 SAS_CONFIRM` | `type ‖ seq_u64 ‖ AESGCM("CONFIRMED") ‖ tag_16` | 34 |
| `0x04 DATA_CHUNK` | `type ‖ seq_u64 ‖ ct(1..65 536) ‖ tag_16` | 26 to 65 561 |
| `0x03/05/06/07` control | `type ‖ seq_u64 ‖ ct(2..4 096 JSON) ‖ tag_16` | 27 to 4 121 |

* role: `0x53` "S" (sender) or `0x52` "R" (receiver). phase: `1` KEY, `2` NONCE.
* Maximum body 65 561 and maximum frame 65 565 bytes (full chunk: 1 + 8 + 65 536 + 16).
* TCP reader (`protocol.read_frame`): `readexactly(4)`, reject 0 or > 65 561, `readexactly(1)`
  for the type, check the length against that type's bounds, then read the rest. One deadline
  covers the whole frame. Sending a frame also has a 60 s deadline. EOF or
  a missed deadline is a `ConnectionLostError`, a kind of `ProtocolError`: the session ends, with
  no fallback.
* Relay: exactly one complete frame per binary WebSocket message (`protocol.decode_frame`).
  Text after admission is a violation. No base64.

## 3. Handshake (adapted Bluetooth Numeric Comparison, ADR-003)

```
#  dir   frame                       content
1  S→R   HANDSHAKE KEY               pk_S
2  R→S   HANDSHAKE KEY               pk_R
3  R→S   HANDSHAKE_COMMIT            C_R = HMAC-SHA256(key=N_R, "PyVault-v2/commit" ‖ pk_R ‖ pk_S)
4  S→R   HANDSHAKE NONCE             N_S          (only after S holds C_R)
5  R→S   HANDSHAKE NONCE             N_R          (only after R holds N_S)
6  S verifies C_R (hmac.compare_digest). Both compute SAS, TH and keys.
7  Users compare six digits. Each side sends SAS_CONFIRM only after local "y".
```

* Each side checks that the peer's role is the opposite role (anti-reflection) and that version
  and suite match exactly. There is no negotiation: v2/suite 1 or abort. Version and suite are
  also inside TH, so a downgrade would change the keys and make SAS_CONFIRM fail.
* Public keys are raw 32-byte X25519. `X25519PublicKey.from_public_bytes` checks the length.
  An all-zero shared secret aborts. A peer key equal to our own key (reflection) also aborts;
  this check was added on 22 Dec and changes no bytes on the wire.
* `N_S` and `N_R` are fresh 32-byte `secrets.token_bytes` values. Each attempt also uses a fresh
  key pair.

Fixed-width byte strings (no JSON, no incidental ordering):

```
TH   = SHA-256("PyVault-v2/transcript" ‖ ver ‖ suite ‖ 0x53 ‖ pk_S ‖ 0x52 ‖ pk_R ‖ C_R ‖ N_S ‖ N_R)
SAS  = int.from_bytes(HMAC-SHA256(key=N_S, "PyVault-v2/sas" ‖ ver ‖ suite ‖ pk_S ‖ pk_R ‖ N_R)[0:8], "big") mod 10^6
k_s2r = HKDF-SHA256(IKM=Z, salt=N_S ‖ N_R, info="PyVault-v2/key/s2r" ‖ TH, L=32)
k_r2s = HKDF-SHA256(IKM=Z, salt=N_S ‖ N_R, info="PyVault-v2/key/r2s" ‖ TH, L=32)
```

The SAS is displayed as `NNN NNN` (a space, never the room code's hyphen). The bias of
`2^64 mod 10^6` is below 2^-44. The SAS is derived with a different construction from the
traffic keys, and the SAS value itself is never used as a key.

## 4. Records

```
nonce(12) = direction_4 ‖ seq_u64_be         direction S→R = b"S2ER", R→S = b"R2ES"
AAD (53)  = "PV2" ‖ ver_u8 ‖ TH_32 ‖ direction_4 ‖ body_len_u32_be ‖ type_u8 ‖ seq_u64_be
```

* AES-256-GCM, 16-byte tag. Every record is encrypted exactly once. Each direction has its own
  counter, starting at 0, covering SAS_CONFIRM, METADATA, DATA, DONE, RESULT and ABORT.
* The receiver checks `seq == expected` **before** decrypting, decrypts and authenticates, and
  only then changes state, writes data or increments the counter. InvalidTag or a wrong counter
  closes the session. A failed send discards the keys. Nothing is ever retried under the same key.
* Caps per direction: at most 2^20 + 16 records and 64 GiB of payload. These sit far below
  AES-GCM limits (the 96-bit nonce is never repeated, and 2^20 records is well inside the usual
  2^32-invocation guidance). The session aborts before a cap is reached.

Example for a 65 537-byte file:

```
S→R seq 0 SAS_CONFIRM      R→S seq 0 SAS_CONFIRM      (either order, both before metadata)
S→R seq 1 METADATA {"filename":"demo.bin","size":65537,"total_chunks":2}
S→R seq 2 DATA_CHUNK 65 536 B
S→R seq 3 DATA_CHUNK 1 B
S→R seq 4 TRANSFER_DONE {"sha256":"<64 hex>","size":65537,"chunks":2}
R→S seq 1 TRANSFER_RESULT {"status":"OK"}      (only after verified publication)
```

Control JSON is UTF-8 and at most 4 096 bytes. Duplicate keys, unknown keys, booleans used as
integers, non-finite numbers and negative values are rejected. TRANSFER_RESULT status is one
of `OK`, `HASH_MISMATCH`, `SIZE_MISMATCH`, `IO_ERROR` or `REJECTED`. ABORT carries
`{"code": <short code>}` only. The receiver may send a result other than `OK` at any time after
METADATA; the sender then stops. A zero-byte file has zero chunks and the SHA-256 of b"".

## 5. Signaling v1 (`/signal`, JSON text, at most 4 096 bytes, `"v": 1`)

| Message | Direction | Fields |
|---|---|---|
| register | S → server | `caps` ⊆ {direct, relay}, optional `candidates` [{host: IP literal, port}] (≤ 4), optional `access` |
| registered | server → S | `room` (6 digits), `expires_in` |
| join | R → server | `room`, `caps`, optional `access` |
| paired | server → both | `peer_caps`, `relay_token` (role-specific or null), plus `candidates` to R |
| path | R → server → S | `path` ∈ {direct, relay} |
| leave | either | (none) |
| error | server → client | `code`: bad_message, unsupported_version, unexpected_type, too_large, access_denied, rate_limited, server_busy, room_unavailable, wrong_instance, expired, timeout, too_many_messages |

Defaults: a room lives 300 s unpaired (290 s on Vercel, which cuts every connection at 300 s), there are at most 64 rooms, and each address may make
10 registers and 20 joins per 60 s (the rate table tracks at most 1 024 addresses; an IPv6 address counts as its /64). Wrong demo
secrets are counted separately (10 per 60 s, then `rate_limited`), and a right secret is never refused
because of them. Requests with an `Origin` header (web pages) get HTTP 403, unless `serve --web` lists that exact origin. The whole
service accepts at most 256 open WebSockets, and 32 per address (not counted for loopback), else `server_busy`. At most 64
sockets may be open without a finished WebSocket handshake: one more cuts the oldest of them. The handshake and then the
first message have 5 s each. With `serve --behind-cloudflare`, the address is the one in `CF-Connecting-IP`, believed
only from a loopback connection. Clients send `access` only over
`wss://` or to loopback. A joined
room is deleted immediately (consumed). A paired session lasts at most 30 min, and each peer
may forward at most 8 control messages. The server revokes the relay tokens when the
receiver chooses `direct`, or when the pairing ends, unless a relay leg is already connected. Unknown
or used codes all return the same `room_unavailable`.

**Several instances.** A host like Vercel can run several copies of the service, which do not share rooms. There, an unknown
room on `/signal` and an unknown token on `/relay` get `wrong_instance` instead. The client closes that connection and opens a
new one, which can reach another copy: at most 12 times to join and 24 times for the relay, 0.3 s apart. Each join still
counts for the rate limit, which is 120 per minute there instead of 20: ten wrong codes. This happens before any handshake byte. `pyvault serve` never sends this code.

Each send and close of the server waits at most 5 s. A connection (`/signal` or `/relay`) with more
than 262 260 bytes of unread output is cut. Clients do not trust the server's texts: a room code must
be six digits, and an error code is shown only if it matches `[a-z_]{1,40}`. A sender in direct-only
mode refuses the path `relay`. The default direct networks (loopback) apply only when the server URL
is loopback too; otherwise the user must allow a network.

## 6. Relay (`/relay`)

The first message is the text `{"v":1,"type":"relay_auth","token":"..."}`, sent within 5 s.
Tokens are 32 random bytes (urlsafe), single-use, bound to one session and role, and expire
after 60 s. When both legs have joined, each leg receives `{"v":1,"type":"relay_ready"}`. After
that, only binary frames are accepted, each checked with `decode_frame`. Further limits: 8 GiB
per session (64 MiB with `--public-demo`), 8 concurrent sessions (2 in public demo), a 120 s
idle timeout (also for a blocked send), a lifetime of 24 h (30 min in public demo) and a 4-message receive queue per leg. Sends await the write buffer, which gives
backpressure. WebSocket pings are sent, but a late pong does not close a relay leg: behind a slow
receiver the pong waits in the same queue as the data. The frame deadlines and the idle timeout
detect a dead peer instead. Closing waits at most 5 s. When either leg closes, both close. The relay never dials out.

Error codes: bad_relay_message, timeout, peer_absent, idle_timeout, byte_cap, session_expired. The last
three go to both legs. After `relay_ready`, a client treats a well-formed error as a lost connection
(exit 4) and any other text as a protocol violation (exit 5). Neither causes a fallback.

## 7. State tables

Sender: `LISTEN?` → `REGISTERED` → `PAIRED` → `PATH` → `HS_KEY_SENT` → `HS_WAIT_COMMIT` →
`HS_NONCE_SENT` → `HS_DONE` → `SAS_PROMPT` → `CONFIRM_SENT` → `CONFIRMED` (peer's confirm
received) → `STREAMING` → `DONE_SENT` → `WAIT_RESULT` → `VERIFIED` | `MISMATCH` |
`UNCONFIRMED` (result lost).
Receiver: `JOINED` → `PATH` → `HS_KEY` → `COMMIT_SENT` → `HS_DONE` (after N_S, send N_R) →
`SAS_PROMPT` → `CONFIRMED` → `META` → `RECEIVING` → `VERIFY` → `PUBLISHED` → `RESULT_SENT`.

| State | Allowed input | Deadline | Failure cleanup |
|---|---|---|---|
| HS_* | only the next handshake frame of the expected phase and role | 30 s total | close transport, drop keys |
| SAS_PROMPT | local y/N, peer SAS_CONFIRM may arrive early and is held, no metadata | 90 s | ABORT, close |
| CONFIRMED (R) | METADATA seq 1 only | 60 s | ABORT, close |
| RECEIVING | DATA_CHUNK with exact next seq and size, or TRANSFER_DONE after the last chunk | 60 s per frame | delete own `.part`, ABORT |
| WAIT_RESULT (S) | TRANSFER_RESULT | 180 s (longer than the relay idle timeout, because the last chunks may still be on their way) | report "delivery unconfirmed", also after an ABORT or a damaged result: the file may already be saved |
| Room | register → waiting (300 s) → paired (consumed) → forwarding (≤ 30 min) | see §5 | remove room, revoke tokens |
| Relay leg | auth (5 s) → waiting peer (token life) → pumping (idle or blocked send 120 s; at most 24 h, public demo 30 min) | see §6 | close both legs, drop session |

File rules of the receiver: only a plain file name is accepted (at most 240 UTF-8 bytes, no path
separators, control, formatting or known blank characters, no three spaces in a row, no Windows
device names), else `REJECTED`. Look-alike letters cannot be excluded. A leading dot or hyphen gets
the prefix `_`. A name that exists gets ` (1)`, ` (2)`…

## 8. CLI exit codes

0 success · 2 usage · 3 declined (SAS refused, EOF, timeout, or `history clear` not confirmed) · 4 connectivity, including a connection
lost during the session · 5 authentication or protocol violation, or stopped by the other side · 6 integrity · 7 file I/O or safety · 8 delivery unconfirmed · 130 Ctrl+C, SIGTERM or a closed terminal.
