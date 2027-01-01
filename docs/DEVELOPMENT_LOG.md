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

## M3 — File transfer   (23 Dec 2026)

**Goal:** `pyvault send` and `pyvault receive`.

**Done:** `file_manager.py`, `peer_transfer.py`, both commands, `benchmarks/measure_transfer.py`.
Pairing code shared by the probe and the transfer moved to `transport.py` (`host_session`,
`join_session`). Ctrl+C at the safety code question now tells the other side. Closed the open point
about an accepted direct connection.

**Verification (WSL2, CPython 3.12, and Windows 11, CPython 3.12.16; one computer):**

| Case | Result |
|---|---|
| Linux: full suite, 4 runs | 250 passed each time; ruff, format, mypy, bandit clean |
| Windows: full suite | 241 passed, 5 skipped (need Linux features); the terminal tests are Linux only |
| Windows console <-> WSL terminal, relay, 5 MiB, each side as sender | same safety codes, same bytes, exit 0 |
| Refusal on either side; Ctrl+C on Windows | nothing saved, both sides stop |

| Transfer (Linux, `benchmarks/measure_transfer.py`) | Time | Peak RSS sender / receiver |
|---|---|---|
| 50 MiB relay | 0.65 s | 48 099 328 / 48 799 744 B |
| 50 MiB direct | 0.60 s | 47 996 928 / 48 558 080 B |
| 500 MiB relay | 6.16 s | 48 480 256 / 48 857 088 B |
| 500 MiB direct | 8.09 s | 48 496 640 / 48 701 440 B |

Memory is under the 50 000 000 B limit and does not grow with the file, but the margin is only
about 1.1 MB. Speeds are loopback numbers from single runs, not network speeds. In these automated
runs a script compared the safety codes, not two people.

**Known difference:** on Windows, Ctrl+C at the safety code question exits with 3, not 130.

**Not proven:** two computers, two networks, a tunnel, a slow receiver, files over 500 MiB.

**Next:** M4 end-to-end failures.

---

## M4 — End-to-end failures   (23 Dec 2026)

**Goal:** slow receiver, stalled peer, killed service, Ctrl+C during a transfer.

**Done:** `tests/test_failures.py` (11 tests). They were written before the fixes. Problems found:

| Problem | Seen before the fix | Fix |
|---|---|---|
| WebSocket keepalive cut relay transfers to a slow receiver | at 128 KB/s, dead after about 40 s | late pongs no longer close a relay leg |
| `RelayTransport.close()` and the relay's error message had no deadline | still blocked after 8 s, relay slot not freed | 5 s limit, then hard close |
| The sender waited 60 s for the result, but about 10 MB can still be on the way | at 64 KB/s the result came after 84.6 s | 180 s |
| A lost connection exited with 5 (authentication) | killed service: 5 and 5 | `ConnectionLostError`, exit 4, still no fallback |
| Memory over the limit after 2 GiB: the default thread pool grew to about 20 threads | sender 50 790 400 B at 2 100 MiB, direct | one disk thread |

**Verification (WSL2, CPython 3.12):** 262 passed, including the slow test (receiver paused for
45 s with the real timeouts); ruff, format, mypy, bandit clean; pip-audit no known vulnerabilities.
One CLI test failed once while two 2 GiB benchmarks were running (15 s limit for the prompt); it
passed in every later run.

| Transfer after the fixes (relay and direct at the same time) | Time | Peak RSS sender / receiver |
|---|---|---|
| 2 100 MiB relay | 45.21 s | 48 488 448 / 49 049 600 B |
| 2 100 MiB direct | 46.31 s | 48 173 056 / 48 365 568 B |

| Windows, after the fixes | Time | Peak working set sender / receiver |
|---|---|---|
| 2 100 MiB relay (`benchmarks/measure_windows.py`) | 33.91 s | 40 423 424 / 40 755 200 B |
| 2 100 MiB direct | 29.29 s | 40 198 144 / 40 775 680 B |

The times are slow because the runs shared the disk. Use the M3 table for speed. The Windows
script calls the transfer engine directly, without the prompt and the progress line.

**Windows 11, CPython 3.12.16, same PC:** 250 passed, 8 skipped (Linux only), slow test included;
mypy clean. Windows <-> WSL2 over the relay, 5 MiB, each side as sender: same SHA-256. That check
used the transfer engine with automatic approval, not two people at the prompt.

**Not proven:** two computers, two networks, a tunnel.

**Next:** two-network test (M5).

---

## M6 — Security reviews, fixes, history   (23 Dec 2026, planned 27 Dec)

**Goal:** a review by someone who did not write the code, and the opt-in history.

**Done:** two fresh-context AI reviews (read-only): 3 medium, 13 low and some info findings, no critical
or high one. All are fixed except one accepted risk; the list is in `docs/security_review.md`. New
`history.py` and `tests/test_security.py`. The most instructive problem: a client sending empty pings
without reading the answers froze the whole service.

**A wrong claim corrected:** the documents said the relay cannot see the safety code. It can compute it.
The design does not depend on hiding it.

**Verification (one computer):**

| Case | Result |
|---|---|
| WSL2, CPython 3.12.14: full suite with the slow test | 422 passed; ruff, format, mypy, bandit clean; pip-audit no known vulnerabilities |
| WSL2, CPython 3.11.18, clean copy: full suite with the slow test | 422 passed |
| Windows 11, CPython 3.12.16: full suite with the slow test | 397 passed, 13 skipped (Linux only); mypy clean |

| 2 100 MiB transfer | Time | Peak memory sender / receiver |
|---|---|---|
| Linux relay | 35.99 s | 48 664 576 / 49 061 888 B |
| Linux direct | 28.20 s | 48 488 448 / 48 689 152 B |
| Windows relay | 21.20 s | 40 697 856 / 41 050 112 B |
| Windows direct | 27.62 s | 40 284 160 / 41 988 096 B |

With `--history`, a Linux peer needs up to about 0.5 MB more: 49 377 280 B at worst (500 MiB relay).

---

## M7 — Release candidate   (23 Dec 2026, planned 28–29 Dec)

**Done:** French documents (`cahier_des_charges_fr.md`, `soutenance_fr.md`, `guide_utilisateur_fr.md`),
`test_results.md`, clean install from the zip. No GUI: it was optional and adds risk.

**Verification:** from the zip alone, `uv sync --locked` and `pyvault --version` work on WSL2 and Windows.
In the fresh Windows install 396 tests passed and 13 were skipped (slow test left out). A 5 MiB file
with an Arabic name went Windows <-> WSL2 over the relay in both directions with the same SHA-256
(transfer engine with automatic approval, not two people).

**Not proven:** two physical computers, two networks, a tunnel. The final archive is made after that test.

---

## M5 — Two-network test   (1 Jan 2027, planned 26 Dec)

**Goal:** a real transfer between two computers on two networks, in both directions, and one refusal.

**Setup:** commit `7171b58` on A. A: WSL2 on Windows 11, CPython 3.12.14, with the service and a Cloudflare Quick
Tunnel (cloudflared 2026.12.2). B: Kali Linux in a Hyper-V virtual machine on another PC, CPython 3.12.16. Two
different Wi-Fi networks. Relay transport. No code was changed for the test.

**Verification:** the full table is in [test_results.md](test_results.md#two-network-test).

| Case | Result |
|---|---|
| Probe | PROBE OK on both, same SHA-256 |
| 5 MiB A → B, then B → A | SENT / RECEIVED, same SHA-256 on both sides, exit 0 |
| Refusal (`n` on A, `y` on B) | exit 3 on both, no file sent |
| Full suite before the test (WSL2, CPython 3.12.14) | 422 passed; ruff check and mypy clean |

**Problems found:** none in the code. The first rooms expired because nobody joined within 120 s. The first
refusal run became an ordinary transfer because `y` was typed on both sides.

**Who did what:** Claude Code ran the commands on A and typed the answers after Hiba had compared the codes. Hiba
ran B and looked at both screens.

**Not proven:** a direct connection on a real LAN, native Windows between two computers, large files between two
networks, two people comparing the codes.

---

## 1 Jan 2027: website and MongoDB

**Built:** a browser client for wire v2 (`src/pyvault/web/`), `serve --web` and `--stats`, `scripts/`. The
protocol did not change. Why: [ADR-005](decisions/ADR-005-web-client.md). Results:
[test_results.md](test_results.md#website).

**Problems found and fixed:** the JavaScript parser accepted white space that Python refuses; a hidden tab sent at
about 1 MB/s; statistics stopped at the second start, because the restricted database user may not change
collection rules.

**Who did what:** Claude Code wrote and tested the code. Hiba made the decisions and reported that the website
works on this computer. No complete transfer made by hand was recorded. Hiba chose to skip the test between two computers.

**Not proven:** other browsers than Chrome, real phones, two computers, the tunnel part of `web_demo.sh`.
