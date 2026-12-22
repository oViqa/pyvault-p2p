# Development log

A permanent journal of what was done, why, and how it was checked. Add a new entry at the end
of each milestone or work session. Never record a result that was not actually produced.

**Sources for the entries below:** git history (`git log`), `docs/status.md`,
`docs/implementation_plan.md`, and the review session of 21 Dec 2026. Work done before the
first commit is only known through those files; earlier chat history is not available.

Entry template:

```
## Mn — <name>                       (<date>)
Goal / Done / Files / Decisions and why / Verification (command → result, who, OS) /
Problems found / Still open / Next
```

---

## M0 — Design and specification          (21 Dec 2026, commit `35e0a86`)

**Goal:** decide *what* to build and *how it stays secure and free* before writing any
transfer code.

**Done:**
- Architecture with component, trust-boundary and sequence diagrams (`docs/architecture.md`).
- Threat model (`docs/threat_model.md`).
- Wire protocol v2 specification: framing, handshake, SAS, records, signaling, relay
  (`docs/protocol.md`).
- Four architecture decision records:
  - ADR-001 transport architecture: direct TCP with a live WebSocket relay fallback.
  - ADR-002 wire v2.
  - ADR-003 SAS authentication: users compare a 6-digit code.
  - ADR-004 zero-cost demo: a Cloudflare Quick Tunnel, no VPS.
- Cost sheet (`docs/costs.md`), requirements and traceability table
  (`docs/requirements.md`), references, implementation plan.
- Claude Code setup: `CLAUDE.md`, 5 agent definitions and 8 skill checklists under `.claude/`.

**Key decisions and why:**
- *Direct first, relay as fallback, never after the handshake starts.* Most networks block
  incoming connections, so a relay is needed. Allowing a switch mid-session would let an
  attacker force a path change.
- *Signaling sees no file data.* The meeting server only pairs peers, which keeps what it can
  learn to a minimum.
- *Only the `cryptography` library's standard primitives* (X25519, HKDF-SHA256, AES-256-GCM,
  HMAC). Home-made crypto is a classic failure.
- *0 MAD budget:* a temporary Quick Tunnel instead of paid hosting.

**Verification:** documents only; reviewed for consistency with the code in M1.

---

## M1 — Networking layer (phase 2a, pulled forward)   (21 Dec 2026, commit `c23c4e5`)

**Goal:** two peers can find each other and exchange binary frames, directly or through the
relay, before any cryptography exists.

**Done (files):**

| File | Role |
|---|---|
| `config.py` | all limits and timeouts, `ServerLimits` |
| `exceptions.py` | error families and exit codes |
| `protocol.py` | frame layout, size bounds, bounded reads, handshake byte layouts |
| `signaling_server.py` | rooms, 6-digit codes, rate limits, strict JSON, web routing |
| `signaling_client.py` | peer side of signaling |
| `relay.py` | token-gated two-leg relay with caps and timeouts |
| `transport.py` | `TcpTransport`, `RelayTransport`, candidate policy, path selection |
| `diagnostics.py` | unencrypted synthetic echo probe |
| `cli.py` | `pyvault serve`, `pyvault probe host`, `pyvault probe join` |
| `tests/` | 69 tests: protocol, signaling, relay, transport |

**Key decisions and why:**
- *`asyncio` instead of threads:* one thread can wait on many sockets; it's simpler to bound and
  test.
- *Validate length and type before reading a body:* prevents memory exhaustion from a forged
  length.
- *Rooms consumed on pairing, atomic claim:* a code can be used exactly once, even if two
  people join at the same instant.
- *Receiver only connects to explicitly allowed networks:* a malicious peer can't redirect it
  to an arbitrary host.
- *Relay tokens single-use and short-lived; relay never connects outward.*
- *`compression=None` on WebSockets:* compression doesn't help encrypted data and can leak
  information.
- *Demo secret only from a hidden prompt or environment variable:* never in shell history.

**Verification** (recorded in `docs/status.md`, 21 Dec, Linux x86_64, CPython 3.12.3):
`uv run pytest -q` → 69 passed; ruff, mypy, bandit clean; pip-audit no known vulnerabilities;
manual loopback probe in relay, direct and auto modes → PROBE OK; `--public-demo` wrong or
missing secret → `access_denied`.

---

## M1.1 — Python 3.11 compatibility check     (21 Dec 2026, commit `f7bcec5`)

**Done:** full suite in a fresh Python 3.11.18 virtual environment from the lock file → 69
passed (per `docs/status.md`). A clean install from the zip on the demo machines is still
unverified.

---

## Session — Review, re-verification and beginner documentation   (21 Dec 2026)

**Goal:** confirm the state independently and understand the code.

**Done:**
- Re-ran everything on Hiba's machine (Linux/WSL2, CPython 3.12) with Claude Code:
  - `uv sync --locked --group dev` → OK
  - `uv run pytest -q -m "not slow and not external"` → **69 passed in 2.8 s**
  - `uv run ruff check .` → all checks passed; `uv run ruff format --check .` → 44 files
    already formatted
  - `uv run mypy` → no issues in 11 source files
  - `uv run bandit -q -r src/pyvault` → exit 0 (only warnings about `nosec` comments)
  - `pip-audit` → **not run** in this session (needs network)
- Manual loopback runs (Claude Code):

  | Scenario | Result |
  |---|---|
  | auto (default) | `PROBE OK path=direct`, first RTT 0.7 ms |
  | `--transport relay` | `PROBE OK path=relay`, first RTT 2.0 ms |
  | `serve --public-demo`, same secret everywhere | `PROBE OK path=relay` |
  | `--public-demo`, wrong secret on join | join: `rendezvous refused: access_denied`, exit 4 |
  | `--public-demo`, no secret on host | host: `access_denied` |
  | `GET /`, `/healthz`, `/signal`, `/relay` | 404, 200 `ok`, 426, 426 (expected) |

- **Hiba ran the probe herself:** `pyvault probe join 848-189` → `PROBE OK path=direct
  frames=16 bytes_each_way=1048976 elapsed_s=0.01`.
- Confirmed the five project agents load in Claude Code (they appear as available agent types).
  This closes the "agents loading" open question in `docs/status.md`.
- Wrote `docs/CODE_WALKTHROUGH.md` (file-by-file beginner guide with the feature status table)
  and this log.

**Problems found (none in the code's security properties):**
- Pasting all three smoke-test commands into one terminal doesn't work: `serve` keeps the
  terminal busy. Use separate terminals or run it in the background.
- The README example code `123-456` was copied literally. Always use the printed code.
- `pyvault host` → "No such command": the correct form is `pyvault probe host`.
- A refused joiner doesn't notify the host; the host waits until the room expires (≤ 120 s).
- `serve` prints `cancelled` on Ctrl+C (cosmetic).
- Skills refer to files not created yet (`docs/test_results.md`, `docs/soutenance_fr.md`,
  `tests/test_security.py`, `benchmarks/`).

**Still open:** two-network probe (`docs/demo.md`), Windows run, CLI automated tests.

**Next:** M2.

---

## Session — Review and hardening fixes   (22 Dec 2026)

**Goal:** review the M1 code and fix what is wrong before the crypto milestone.

**Fixed (each reproduced first):**
- An access value containing a lone surrogate (`"\ud800"`) raised `UnicodeEncodeError` in the
  server instead of answering `access_denied`. It never granted access.
- `--transport` typos, `serve --public-demo --host localhost` and a busy port printed a Python
  traceback with exit code 1. They now print a short error and exit 2.
- `websockets>=14` was too low: 14 has no `proxy` argument, and before 16 the attribute that
  sets the 4 096-byte signaling limit has another name, so that limit would silently not apply.
  Now `>=16`. The locked version (17.4) was never affected.
- Older Typer versions show local variables in tracebacks by default, which could print the
  demo secret. Now disabled explicitly. The locked version already hid them.
- `ruff format --check .` failed on the walkthrough's code snippets; Markdown is now excluded.

**Files:** `cli.py`, `signaling_server.py`, `pyproject.toml`, `uv.lock`, `tests/test_cli.py`
(new), `tests/test_signaling.py`, docs.

**Verification:** `uv run pytest -q` → 81 passed; ruff, format, mypy, bandit clean; pip-audit no
known vulnerabilities; loopback probes in relay, direct and auto modes → PROBE OK (WSL2).

**Still open:** two-network probe (`docs/demo.md`), Windows run.

**Next:** M1.2 probe, then M2.

---

## M2 — Crypto engine and handshake   (22 Dec 2026, one day early; review pending)

**Goal:** implement `docs/protocol.md` §3-4 before file transfer. The two-network probe was
postponed (no second computer available); it tests the transport and does not affect this code.

**Done:** `crypto_engine.py` (X25519, commitment, transcript, SAS, HKDF, AES-GCM records),
`handshake.py` (key exchange, SAS confirmation, `SecureSession`), 50 tests.

**Decisions and why:**
- Any failure destroys the key of that direction, so nothing is retried under the same nonce.
- The peer's answer is read while the local prompt is open, so a refusal closes the prompt.
- Added a check that the peer did not send back our own public key. No wire change.

**Verification:** `uv run pytest -q` → 131 passed (WSL2, CPython 3.12). The key schedule is
recomputed in the tests with `hashlib`/`hmac` only; X25519 and HKDF use RFC 7748 §6.1 and
RFC 5869 A.1 vectors. Full handshakes run in memory, over loopback TCP and through a local relay.

**Problems found:** when the peer refused just before our own "yes" was sent, we reported a lost
connection instead of a refusal. Fixed; it was never accepted as a confirmation.

**Still open:** design review (ADR-003), two-network probe, Windows run.

**Next:** design review, then M3.

---

## Session — First Windows run   (22 Dec 2026)

**Goal:** run PyVault on Windows and between Windows and Linux while no second PC is available.

**Verification (Windows 11 build 26300, CPython 3.12.16; WSL2, CPython 3.12; one computer):**

| Case | Result |
|---|---|
| Windows: `pytest -q` / `mypy` | 131 passed / no issues |
| Relay probe, Windows host, then WSL host | `PROBE OK path=relay`, same digest on both sides |
| Direct probe, WSL host, then Windows host | `PROBE OK path=direct`, same digest on both sides |
| Auto probe, Windows host | `PROBE OK path=direct` |
| Handshake + one 64 KiB encrypted record over the relay, both directions | OK |

The handshake cases used a throwaway script that approves automatically; no person compared
the safety codes.

**Problems found:** `first_rtt_ms` showed 0.0 on Windows because `time.monotonic()` is coarse
there. The probe now uses `time.perf_counter()`.

**Not proven:** two computers, two networks, NAT or a tunnel.

---

## M2.1 — Security self-review   (22 Dec 2026)

**Goal:** run the ADR-003 checklist on the networking and crypto code.

**Done:** `docs/security_review.md`. The handshake matches the specification. Seven findings
around it (5 medium, 2 low), all reproduced, fixed and covered by tests.

**Verification:** 142 passed on WSL2 and on Windows 11; ruff, format, mypy, bandit clean;
pip-audit no known vulnerabilities.

**Still open:** independent review, two-network probe, and the open points in the review.

**Next:** M3 file transfer.

---

## Upcoming milestones (from `docs/implementation_plan.md`, not done yet)

| Milestone | Date | Content | Exit evidence |
|---|---|---|---|
| M1.2 two-network probe | 22 Dec | Hiba runs `docs/demo.md` across two networks | two PROBE OK lines recorded here |
| M2 crypto | 23 Dec | `crypto_engine.py`, `handshake.py`, vectors, negative tests, design review | `tests/test_crypto.py`, `tests/test_handshake.py` |
| M3 file transfer | 24 Dec | `file_manager.py`, `peer_transfer.py`, `send`/`receive`, first RSS | edge-size tests 0 / 1 / 65 535 / 65 536 / 65 537 B / 50 MB |
| M4 end-to-end | 25 Dec | relay transfer, timeouts, Ctrl+C, exit codes | `test_transfer`, `test_cli` |
| M5 real networks | 26 Dec | two networks, both directions, Windows ↔ Linux | redacted evidence |
| M6 hardening | 27 Dec | > 2 GiB, memory, slow reader, security review, SQLite history | benchmarks, `docs/security_review.md` |
| M7 release | 28–29 Dec | GUI if feasible, French docs, clean install, archive + SHA-256 | release candidate |
| Submission | 30 Dec | final checklist | — |
