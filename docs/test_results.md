# Test results

Results recorded in [status.md](status.md) and [DEVELOPMENT_LOG.md](DEVELOPMENT_LOG.md), or produced
during the documentation pass of 23 Dec 2026. The rows marked "M6" or "M7" are for the code after the security reviews; the others are for older
commits. Nothing here is estimated.

**Except for the [two-network test](#two-network-test), all of these results come from one computer**
(Windows 11 and its WSL2). See [Not run](#not-run).

Values: PASS, FAIL, BLOCKED, NOT RUN.

## Automated tests

| Date (2026) | OS, Python | Command | Result | Source |
|---|---|---|---|---|
| 21 Dec | Linux x86_64, 3.12.3 | `uv run pytest -q` | PASS: 69 passed | log, M1 |
| 21 Dec | Linux, 3.11.18, new environment from the lock file | full suite | PASS: 69 passed. Repeated on 23 Dec, see below. | log, M1.1 |
| 22 Dec | WSL2, 3.12 | `uv run pytest -q` | PASS: 131 passed | log, M2 |
| 22 Dec | Windows 11, 3.12.16 | `pytest -q` | PASS: 131 passed | log, first Windows run |
| 22 Dec | WSL2 and Windows 11 | full suite | PASS: 142 passed on each | log, M2.1 |
| 23 Dec | WSL2, 3.12 | full suite, 4 runs | PASS: 250 passed each time | log, M3 |
| 23 Dec | Windows 11, 3.12.16 | full suite | PASS: 241 passed, 5 skipped | log, M3 |
| 23 Dec | WSL2, 3.12 | `uv run pytest -q` (slow test included) | PASS: 262 passed. One CLI test failed once while two 2 GiB benchmarks were running, and passed in every later run. | log, M4 |
| 23 Dec | Windows 11, 3.12.16 | `python -m pytest -q` (slow test included) | PASS: 250 passed, 8 skipped | status, log M4 |
| 23 Dec | WSL2 (Ubuntu 24.04), 3.12.14 | `uv run pytest -q -m "not slow and not external"` | PASS: 261 passed, 1 deselected, 27.85 s | documentation pass, commit `0962198` |
| 23 Dec | WSL2, 3.11.18, clean copy | `uv run -p 3.11 pytest -q -m "not slow and not external"` | PASS: 345 passed (after the file and command fixes, before the network fixes) | log, M6 |
| 23 Dec | WSL2, 3.12.14 | `uv run pytest -q` (slow test included) | PASS: 422 passed | log, M6 |
| 23 Dec | WSL2, 3.11.18, clean copy, final code | `uv run -p 3.11 pytest -q` (slow test included) | PASS: 422 passed | log, M6 |
| 23 Dec | Windows 11, 3.12.16 | `python -m pytest -q` (slow test included) | PASS: 397 passed, 13 skipped | log, M6 |
| 23 Dec | Windows 11, fresh install from the zip | `python -m pytest -q -m "not slow"` | PASS: 396 passed, 13 skipped | log, M7 |
| 1 Jan 2027 | WSL2, 3.12.14, commit `7171b58` | `pytest -q` (slow test included) | PASS: 422 passed, 91.61 s | log, M5 |

**Skipped on Windows:** tests that need Linux features. The real-command tests
([test_cli_transfer.py](../tests/test_cli_transfer.py)) need pseudo-terminals, and the whole module
counts as one skip.

**Deselected in the fast suite:** `test_receiver_paused_for_45_s_with_real_timeouts`
([test_failures.py](../tests/test_failures.py)), marked `slow`. It passed in the full M4 runs.

No test carries the `external` marker yet, so no automated test covers a tunnel or a second device.

## Static checks

| Date (2026) | OS | Command | Result | Source |
|---|---|---|---|---|
| 23 Dec | WSL2 | `uv run ruff check .` | PASS | documentation pass, `0962198` |
| 23 Dec | WSL2 | `uv run ruff format --check .` | PASS: 29 files | documentation pass, `0962198` |
| 23 Dec | WSL2 | `uv run mypy` | PASS: 15 source files | documentation pass, `0962198` |
| 23 Dec | WSL2 | `uv run bandit -q -r src/pyvault` | PASS: exit 0 | documentation pass, `0962198` |
| 23 Dec | WSL2 | `uv run pip-audit` | PASS: no known vulnerabilities (the project itself is not on PyPI, so it is not audited) | status |
| 23 Dec | Windows 11 | `python -m mypy` | PASS | status |

## Manual and scripted transfers

| Date (2026) | OS | Case | Result | Source |
|---|---|---|---|---|
| 21 Dec | WSL2 | `pyvault probe` in relay, direct and auto modes (unencrypted test data) | PASS: PROBE OK | status |
| 21 Dec | WSL2 | `--public-demo` with a correct secret, then a wrong or missing one | PASS: accepted, then `access_denied` | status |
| 22 Dec | Windows 11 and WSL2, same PC | Probe: relay and direct in both directions, auto | PASS: PROBE OK | status, log |
| 22 Dec | Windows 11 and WSL2, same PC | Handshake and one 64 KiB encrypted record over the relay, both directions | PASS (approved by a script) | log |
| 23 Dec | Windows console and WSL terminal, same PC | `send` / `receive`, relay, 5 MiB, each side as sender | PASS: same codes, same bytes, exit 0 (codes compared by a script) | log, M3 |
| 23 Dec | Same | Refusal on either side; Ctrl+C on Windows | PASS: nothing saved, both sides stop | log, M3 |
| 23 Dec | Windows 11 and WSL2, same PC | After M4: relay, 5 MiB, each side as sender | PASS: same SHA-256 (transfer engine with automatic approval) | log, M4 |
| 23 Dec | Fresh installs from the zip, Windows 11 and WSL2, same PC | Relay, 5 MiB, Arabic file name, each side as sender | PASS: same SHA-256 (automatic approval) | log, M7 |
| 23 Dec | Windows 11 | `pyvault history list` and `clear` | PASS | M6 |

### Documentation pass

Date: 23 Dec 2026. OS: WSL2 (Ubuntu 24.04), CPython 3.12.14. The commands ran on pseudo-terminals from
a clean export of commit `0962198`. A script compared the safety codes and typed the answers, not two
people. The transfer rows used a 5 MiB random file.

| Command or case | Result | Exit codes |
|---|---|---|
| `uv sync --locked`, `uv run pyvault --version` | PASS: `pyvault 0.1.0` | 0 |
| `uv run pyvault serve`, `send`, `receive --out` (auto) | PASS: `path=direct`, same SHA-256 | 0 and 0 |
| Same with `--transport relay` | PASS: `path=relay`, saved as `demo (1).bin` | 0 and 0 |
| Room code used a second time | PASS: `room_unavailable` | 4 |
| Receiver answers `n` | PASS: both sides stop, nothing saved | 3 and 3 |
| Ctrl+C on the sender at the safety code question | PASS: nothing saved | sender 130, receiver 3 |
| No answer to the safety code question for 90 s | PASS: both sides stop | 3 and 3 |
| Nobody joins the room for 120 s | PASS: `expired` | 4 |
| `serve --public-demo` on loopback, relay, wrong secret | PASS: `access_denied` | 4 |
| `serve --public-demo` on loopback, relay, right secret | PASS: file received, secret never printed | 0 and 0 |
| `probe host` and `probe join` (auto) | PASS: PROBE OK, `path=direct` | 0 and 0 |
| Missing file | PASS: refused before pairing | 7 |
| Malformed room code; port already in use; answer sent through a pipe | PASS: refused | 2 |
| Service not running; server URL in `https://` | PASS: refused | 4 |
| Three attack tests from [soutenance_fr.md](soutenance_fr.md) | PASS: 3 passed | 0 |
| Commit `275bb77`: demo parts A to E of [soutenance_fr.md](soutenance_fr.md) again | PASS: same outcomes | as above |
| Commit `275bb77`: `uv run pytest -q tests/test_security.py` ([test_security.py](../tests/test_security.py)) | PASS: 6 passed | 0 |

## Two-network test

1 January 2027, commit `7171b58` on computer A, procedure of [demo.md](demo.md).

| Item | Computer A | Computer B |
|---|---|---|
| System | WSL2 (Ubuntu 24.04) on a Windows 11 PC, CPython 3.12.14 | Kali Linux in a Hyper-V virtual machine on another PC, CPython 3.12.16 |
| Network | Wi-Fi | a different Wi-Fi (the connection of its host PC) |
| Role | service, Cloudflare Quick Tunnel, and one peer | the other peer |

All runs used `--transport relay`. Times are UTC.

| Time | Case | Result on A | Result on B |
|---|---|---|---|
| 13:41 | Probe (unencrypted filler, 1 048 976 bytes each way) | PROBE OK, 6.52 s, first round trip 511.8 ms, `sha256=49fbc5968836a074...` | PROBE OK, 5.89 s, same SHA-256 |
| 13:51 | 5 MiB, A → B | SENT, exit 0 | RECEIVED, exit 0, `83ebf1ed6b0f2889...` on both sides |
| 13:53 | 5 MiB, B → A | RECEIVED, exit 0 | SENT, exit 0, `14c354a582993430...` on both sides |
| 13:54 | Meant as a refusal, but `y` was typed on both sides | SENT, exit 0 | RECEIVED, exit 0: an ordinary third transfer |
| 13:56 | Refusal: `y` on B, `n` on A | `safety code refused`, exit 3 | `the other side refused or stopped`, exit 3, nothing received |

How to read these results:

- The safety codes matched in every run. **One person looked at both screens**, so this is not a test with two
  people.
- On A, the commands were started by an AI assistant (Claude Code). It typed `y` only after Hiba had compared the
  codes. In the last run Hiba had approved on B by mistake, so the assistant typed `n` on A.
- The duration of a transfer includes the time spent comparing codes, so no network speed is given.
- The tunnel and the relay ran on A's side. Only one 5 MiB size was tried.

## Memory and speed

Limit (NFR4): 50 000 000 bytes of peak RSS per peer. The Python baseline is **included**.

**Linux**, [measure_transfer.py](../benchmarks/measure_transfer.py): an external `psutil` monitor on
the real commands, 23 Dec 2026, WSL2, CPython 3.12.

| Command arguments | Time | Peak RSS sender / receiver (bytes) | Result |
|---|---|---|---|
| `--mib 50 --mode relay` | 0.65 s | 48 099 328 / 48 799 744 | PASS |
| `--mib 50 --mode direct` | 0.60 s | 47 996 928 / 48 558 080 | PASS |
| `--mib 500 --mode relay` | 6.16 s | 48 480 256 / 48 857 088 | PASS |
| `--mib 500 --mode direct` | 8.09 s | 48 496 640 / 48 701 440 | PASS |
| `--mib 2100 --mode relay` | 45.21 s | 48 488 448 / **49 049 600** | PASS |
| `--mib 2100 --mode direct` | 46.31 s | 48 173 056 / 48 365 568 | PASS |

Before the M4 fix, a 2 100 MiB direct transfer reached 50 790 400 bytes on the sender: **FAIL**, then
fixed (log, M4; `test_disk_work_uses_one_thread`).

**Windows 11**, [measure_windows.py](../benchmarks/measure_windows.py), 23 Dec 2026, CPython 3.12.16.

| Command arguments | Time | Peak working set sender / receiver (bytes) | Result |
|---|---|---|---|
| `2100 relay` | 33.91 s | 40 423 424 / 40 755 200 | PASS |
| `2100 direct` | 29.29 s | 40 198 144 / **40 775 680** | PASS |

**After the security fixes (M6)**, same scripts, 23 Dec 2026:

| System, arguments | Time | Peak sender / receiver (bytes) | Result |
|---|---|---|---|
| Linux, `--mib 2100 --mode relay` | 35.99 s | 48 664 576 / **49 061 888** | PASS |
| Linux, `--mib 2100 --mode direct` | 28.20 s | 48 488 448 / 48 689 152 | PASS |
| Windows, `2100 relay` | 21.20 s | 40 697 856 / 41 050 112 | PASS |
| Windows, `2100 direct` | 27.62 s | 40 284 160 / **41 988 096** | PASS |

With `--history` on Linux, the worst peak was 49 377 280 bytes (500 MiB, relay): PASS, about 0.6 MB below
the limit.

How to read these numbers:

- They are loopback speeds from single runs, **not network speeds**. The two 2 100 MiB Linux runs
  shared the disk at the same time.
- The Linux monitor reads the RSS about every 10 ms, so it can miss a very short peak.
- On Windows each process reads its own peak. That script calls the transfer engine directly, without
  the safety code prompt or the progress line, so the two tables are not directly comparable.
- The benchmarks were not repeated during the documentation pass.

## Website

1 Jan 2027, WSL2 (Ubuntu 24.04), CPython 3.12.14, Node 22.23, Chrome, MongoDB 8.0.40, one computer,
branch `web-client`.

| Check | Result |
|---|---|
| All Python tests, run in four parallel parts (slow test, browser and MongoDB tests included) | PASS: 466 (26 + 24 + 355 + 61) |
| The same on CPython 3.11.18, from a clean copy of the archive (commit `59825a9`) | PASS: 466 (26 + 24 + 416) |
| JavaScript tests, `node --test tests/web/*.test.mjs` | PASS: 18 |
| ruff check, ruff format, mypy, bandit, pip-audit | PASS (the project itself is not on PyPI, so it is not audited) |
| Chrome to Chrome: 0, 1, 65 535, 65 536, 65 537 bytes, 5 and 50 MiB | PASS: equal codes, equal SHA-256 of the saved file |
| Chrome to the Python engine, and back: the same sizes up to 5 MiB | PASS |
| Refusal on each side, cancel, closed tab, 50 MiB + 1 byte, wrong room, early Enter key | PASS |
| MongoDB stopped and started again: the service goes on, records are written once | PASS |
| Access secret on the page: wrong, then right | PASS (scripted) |
| Layout of every screen at 1280 x 800 and 360 x 740 | looked at in screenshots, by Claude Code |
| Keyboard from start to the join form, reduced motion, names of controls | PASS (scripted) |
| Frame rate of the first page | 60 FPS, no slow frame in 240 (headless Chrome) |
| Frame rate while receiving 30 to 40 MiB on loopback | mostly 60 FPS, single frames up to 150 ms |

**After the redesign of the pages, same day, same computer** (CPython 3.12 only; 3.11 was
not rerun):

| Check | Result |
|---|---|
| All Python tests, in parallel parts (slow, browser and MongoDB tests included) | PASS: 505 (37 browser + 26 + 442), after the fixes below |
| The same suite run again by another Claude Code session | 499 of 500, before the fix of the exit code below |
| JavaScript tests, ruff check, ruff format, mypy, bandit | PASS |
| Every screen at 1440 x 860 and 390 x 800, and with reduced motion at 1440 x 860 | looked at in screenshots, by Claude Code |
| Frame rate of the film at 8 places, headless Chrome **without a graphics card**, smallest picture | 57 to 61 FPS at five places; 42 on the title, 19 and 15 in the room-code part |
| Frame rate of the film on a real graphics card (AMD Radeon 780M, Chrome on Windows 11, 1896 x 981), scrolled from top to bottom in 12 s | median 8.3 ms per frame (about 120 FPS), 99 % under 9 ms, worst 50 ms, in 1 431 frames (with the three new scenes) |
| The same with the sharper picture (3792 pixels wide, 2 for each CSS pixel), same computer | median 8.3 ms per frame, 99 % under 9 ms, worst 59 ms, 2 of 1426 frames over 25 ms |

Found and fixed on the way: statistics stopped at the second start, because the restricted database
user may not change collection rules. The tests now use the same restricted user.

## The website on Vercel, 1 Jan 2027

Both sides of every transfer ran on one computer, so this is not a test between two people or two networks.

| Check | Result |
|---|---|
| Chrome to Chrome, 5 MiB, on each site | PASS: equal SHA-256, 6.0 s (v1) and 12.7 s (v2), no script error |
| Chrome to Chrome, 50 MiB, v2 | PASS: equal SHA-256, 82 s |
| Command-line engine to itself, 1 MiB, 5 times on each site | PASS, 10 of 10: no pair landed on two instances |
| The same in the minutes after the deployment of the 5-minute room code | **v2: 8 of 11 transfers failed**, v1: 10 of 10 passed. Probable cause: two instances at once, and rooms are not shared between them |
| A few minutes later, without any change | PASS: 14 of 14 on v2 and 9 of 9 on v1, one Chrome transfer of 5 MiB on each included |
| Joining a room that is 4 min 47 s old, 5 MiB | PASS on both sites |
| Nobody joins | PASS on both sites: `expired` after 290 s |
| Three rooms opened at the same moment on each site | **4 of 6 transfers failed** (`bad_relay_message`, `room_unavailable`). Same cause: several instances |
| The same after the fix (the client connects again) | PASS: 15 of 15 on v2 and 12 of 12 on v1, each in at most 5.4 s, with 51 and 44 reconnections |
| Chrome to Chrome, 5 MiB, and five command-line transfers on each site, after the fix | PASS: 12 of 12 |
| Join limit with a different false `X-Real-IP` in each request | the false addresses are ignored: `rate_limited` after 20 joins |
| Strict headers and HTTPS | present on both |

## Two defects fixed on 1 Jan 2027

* **Exit code after Ctrl+C on the receiver.** The sender sometimes ended with 4 (connection lost) instead of 5 (stopped by the
  other side): 1 time in 48 repeats. When Ctrl+C arrived between two pieces, the receiver closed its session before it could
  send ABORT. `test_cancelled_while_waiting_still_tells_the_peer` fails on the old code and passes now. The command-line case
  passed 14 times out of 14 after the change.
* **Two people on two copies of the service (Vercel).** Rooms are not shared between copies, so some transfers failed (table
  above). The client now connects again until it reaches the right copy. `test_two_people_on_two_instances_find_each_other`
  reproduces it with two copies behind a random router.

The second fix first had a side effect, found by another Claude Code session: one wrong room code used 12 of the 20 joins allowed per
minute. The limit on Vercel is now 120, and the test makes eight wrong tries in a row.

**Flash while the page loads (v2), reported by Hiba and fixed the same day.** Until the script ran, all scenes and the dashboard were
visible on top of each other. The style sheet now hides them from the first paint; `test_nothing_overlaps_before_the_script_runs`
fails on the old code. Compared in pictures of a slowed page load, by Claude Code. `v1` does not have the problem.

## Not run

| Case | Status | Reason |
|---|---|---|
| Website in Firefox, Safari, on a real phone, or with a screen reader | NOT RUN | Only Chrome on this computer |
| Website between two computers, or through a tunnel | NOT RUN | Skipped by decision of Hiba, 1 Jan 2027 |
| Direct transfer over a real LAN | NOT RUN | The two computers were on different networks |
| Native Windows between two computers | NOT RUN | Both peers of the two-network test ran Linux |
| Large files between two networks | NOT RUN | Only 5 MiB was tried; `--public-demo` stops a session at 64 MiB |
| Two people comparing the safety codes, each at their own computer | NOT RUN | One person looked at both screens |
| Clean install from the zip on another machine | NOT RUN | Done only on this PC (WSL2 and Windows) |
| Professional security audit | NOT RUN | Not planned. All three reviews were made by an AI ([security_review.md](security_review.md)). |
