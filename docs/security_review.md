# Security reviews

> **AI reviews, not a professional audit.** No person has reviewed this code for security.

| Date | Reviewer | Scope | Independent of the author? |
|---|---|---|---|
| 22 Dec 2026 | Claude Code, the session that wrote the code | handshake, crypto, network (commit `65a5dd4`) | no |
| 23 Dec 2026 | Two `security-auditor` agents with fresh context and read-only access | A: files, transfer, commands. B: handshake, crypto, network (commit `0962198`) | partly: they had not written the code, but they are the same kind of AI |
| 1 Jan 2027 | One agent with the `security-auditor` instructions, fresh context, read-only | everything, mostly the code never reviewed before: website, statistics, hosting on Vercel, typed safety code (commit `e85dfff`) | partly, as above |

**Result:** no critical or high finding in any review, and no break of the handshake, the keys or the
records. The 23 Dec reviewers only read the code. Each finding was then checked, and fixed with a test
that failed before the fix, unless the table says otherwise.

**Not covered:** the drawing code of the website (`scene.js`, `reel.js`, `strands.js`) was being edited during the last
review. It handles no data of the user.

## Review of 1 January 2027

No way around the safety code, no nonce reuse and no path for unencrypted data was found. The reviewer only read the code.
Every finding was then checked and fixed. The tests fail or hang on the code before the fix.

| # | Severity | Problem | Fix | Test |
|---|---|---|---|---|
| F1 | Medium | On Vercel, one visitor could open all 256 connections and shut everybody else out. | At most 32 for each visitor, as in `pyvault serve`. Vercel may run several instances, and each one counts for itself: of 100 connections at once from one computer, the live site refused 11 | `test_one_visitor_cannot_take_every_connection` |
| F2 | Low | A double click started two sessions over each other. One of them could no longer be cancelled. | The second is ignored | `test_a_double_click_starts_one_session` |
| F3 | Low | Cancelling after the last piece said "No file was saved", although the other side could already have the file. | "Sent, but not confirmed" | `test_cancel_after_the_last_piece_tells_the_truth` |
| F4 | Low | A click just after a refusal could replace the message with "Waiting for them". | The question ends with the session | `test_a_late_click_cannot_hide_the_refusal` |
| F5 | Low | When one person left before the other reached the relay, one of the two relay places stayed taken for up to 60 s. | Freed at once | `test_a_lonely_leg_frees_its_slot`, `test_a_lonely_relay_leg_frees_its_slot` |
| I1 | Info | Endless empty messages from a dishonest service could fill the memory of the tab. | Every message counts for at least 128 bytes | "unread data is bounded" |
| I2 | Info | An error code such as `constructor` stopped the error page from appearing. | Only our own codes are looked up | `test_a_strange_error_code_is_still_an_error` |
| I3 | Info | If the host reported a lost visitor as an error, the connection waited for a deadline. | Treated as closed | `test_a_host_error_ends_the_connection` |
| I4 | Info | On Vercel, message size before reading and ping floods are in the hands of the host. | **Accepted**, documented in `vercel_app.py` | none |
| I5 | Info | A comment promised too much: a flood of silent sockets can still keep visitors out. | Comment corrected, **accepted** | none |
| I6 | Info | `web_demo.sh` passed the database password and the access secret to the tunnel program. | Removed from its environment | none |

Remaining: after Ctrl+C at the very end, the command line says only "cancelled". The limits listed below still apply.

## Reviews of 23 December

### A. Files, transfer, commands

| # | Severity | Problem | Fix | Test |
|---|---|---|---|---|
| A1 | Medium | Text chosen by the server (error code, room code) reached the terminal unchecked and could clear it or fake a message. | Codes and room are checked; every error text is made printable | `test_errors_cannot_control_the_terminal`, tests in `test_signaling` and `test_transport` |
| A2 | Low | Ctrl+C while the `.part` file was being created left it behind. | Created inside the cleanup block; a second Ctrl+C waits too | `test_cancel_while_the_part_file_is_created` |
| A3 | Low | After the last chunk, an abort or a damaged result was reported as a failure although the file could be saved. | "Not confirmed" (exit 8); the receiver is told the path | `test_cancel_while_publishing_tells_the_truth`, `test_tampered_result_is_unconfirmed` |
| A4 | Low | A file name missing from the output encoding (Arabic, with cp1252) crashed the command. | Escaped instead | `test_name_that_the_output_encoding_lacks` |
| A5 | Low | Closing the terminal or SIGTERM left partial data on disk. | Same cleanup as Ctrl+C on POSIX | `test_stop_signals_clean_up_like_ctrl_c` |
| A6 | Low | Blank characters and long runs of spaces could hide the real extension; `-rf` was accepted as a name. | Refused; a leading `-` gets the prefix `_` | `test_unsafe_names_rejected`, `test_a_name_cannot_look_like_an_option` |
| A7 | Low | An approved but malicious peer can nearly fill the disk (up to 64 GiB). | **Accepted**: the size is shown and Ctrl+C deletes the partial file | none |

### B. Handshake, crypto, network

| # | Severity | Problem | Fix | Test |
|---|---|---|---|---|
| B1 | Medium | If both peers stopped reading, a relay slot was held forever. | Deadline on sending, and a session lifetime | two-way flood and slow-drip tests in `test_relay` |
| B2 | Medium | A client that sent pings and never read the answers made the service store them without limit. Reproduced: more than 4 MiB in about 15 s, and empty pings froze the whole service. | Connection cut above 262 260 unread bytes; answers sent in one write | `test_ping_flood_cannot_grow_the_write_buffer` |
| B3 | Low | Abandoned pairings kept a relay slot for 60 s. | Freed when the pair leaves | `test_relay_slot_is_released_when_the_pair_leaves` |
| B4 | Low | A malicious server could move a `--transport direct` sender to the relay. | Refused | `test_transport` (new parameter, so the attack itself was not run before the fix) |
| B5 | Low | A remote server could make the receiver connect to services on its own computer. | Loopback only with a local server or explicit permission | `test_transport` |
| B6 | Low | Malformed server messages crashed the client. | Clean error | `test_transport`, `test_signaling` |
| B7 | Low | Wrong demo secrets were not counted, one IPv6 user could use many addresses, and web pages could reach the service. | Separate limiter, /64 counting, `Origin` refused. The limiter does not stop guessing; the length of the secret does. | `test_signaling` |
| B8 | Low | **The documents said that the relay cannot see the safety code. It can compute it.** The design does not need it to be secret. | Documents corrected | `test_what_the_relay_can_and_cannot_see` |
| B9 | Info | Exit codes for a silent peer and for relay limits; `::1` refused; connections not closed on cancellation; relay token visible in a debug text. | Fixed | `test_silent_peer_times_out`, `test_relay`, `test_transport` |

### Accepted or remaining

* Only a person outside the project can give an independent opinion on the protocol adaptation (ADR-003).
* A malicious server can still exhaust a client's memory with a ping flood. It learns nothing from it.
* `BoundedConnection` replaces an internal method of `websockets`. Rerun its tests when upgrading.
* The output folder must not be shared with other users. On Windows, received files get the permissions
  of the folder and no "downloaded from the internet" mark. Closing the window there can leave a
  `.part` file.
* After a power cut just after "RECEIVED", the final file name might be lost on some file systems.
* With a remote `ws://` server, room codes and relay tokens are readable on the network. Use `wss://`.

---

## Self-review of 22 December

The rest of this page is the first review, as written then, with its open points closed later.

**Scope:** `src/pyvault` at commit `65a5dd4`, tests, `uv.lock`, logging, `docs/threat_model.md`,
`docs/protocol.md`, ADR-003. File transfer was not in scope: it did not exist on 22 Dec.

### Tool results

| Command | Result |
|---|---|
| `uv run bandit -q -r src/pyvault` | no issues |
| `uv run pip-audit` | no known vulnerabilities (the local project is not on PyPI, not audited) |
| `uv run ruff check .` | all checks passed |

### Handshake checklist (ADR-003)

| Check | Result | Evidence |
|---|---|---|
| Receiver commits before it learns N_S; sender reveals N_S only after C_R | OK | `test_success_in_memory_and_frame_order`, `test_unexpected_first_frame_rejected` |
| Receiver reveals N_R only after N_S | OK | `test_receiver_reveals_nonce_only_after_sender_nonce` |
| Commitment covers both public keys, constant-time comparison | OK | `test_commitment_rejects_any_substitution`, `test_tampered_*` |
| Fixed-width encoding, distinct labels, version and suite in TH | OK | `test_key_schedule_matches_spec_recomputed_with_stdlib` |
| Fresh keys and nonces per attempt; low-order and reflected keys rejected | OK | `test_keys_and_nonces_are_fresh_per_attempt`, `test_low_order_*`, `test_reflected_*` |
| (key, nonce) used at most once; counter checked before decrypting | OK | `test_failed_send_discards_keys`, `test_counter_checked_before_decrypting` |
| Nothing but SAS_CONFIRM or ABORT before both approvals; no skip option | OK | `test_nothing_but_confirmation_before_approval`, `test_eof_and_timeout_decline` |
| No secret in reprs, logs or exception messages | OK | `test_no_secret_in_errors_or_reprs`, search for log and print calls |

"OK" means that the code matches the specification. It is not a proof that the adapted protocol
is secure, and no attack probability is claimed for it.

### Findings

No critical or high finding. All seven below were reproduced before the fix, then fixed and
covered by a regression test.

| # | Severity | Where | Problem and impact | Fix | Regression test |
|---|---|---|---|---|---|
| 1 | Medium | `transport.py` | Sending had no deadline. A peer that stopped reading blocked the sender forever. | 60 s deadline per frame | `test_peer_that_stops_reading_cannot_block_send_or_close` |
| 2 | Medium | `transport.py` | `TcpTransport.close()` waited for unsent data, so the same peer also blocked closing. | 5 s, then hard close | same test |
| 3 | Medium | `signaling_client.py` | The demo access secret was sent over `ws://` to remote hosts, readable on the network. | Refused unless `wss://` or loopback | `test_access_secret_never_sent_in_cleartext` |
| 4 | Medium | `signaling_server.py` | No limit on open connections before admission (400 accepted in the test). | 256 for the whole service | `test_connection_cap_covers_unauthenticated_clients` |
| 5 | Medium | `handshake.py` | `receive()` returned an ABORT like normal data. A caller ignoring the type could have written it to a file. | Raises `PeerAbortedError` | `test_abort_is_never_returned_as_data` |
| 6 | Low | `handshake.py` | After a forged record the keys were dropped but the connection stayed open, unlike the spec. | `receive()` closes on any failure | `test_forged_record_closes_the_transport` |
| 7 | Low | `signaling_client.py` | `ws://127.0.0.1:80@other-host` was taken for a loopback address. Found by reading the URL code. | Real URL parsing | `test_access_secret_never_sent_in_cleartext` |

Also fixed: cancelling `abort()` while it was blocked could skip closing the connection
(`test_cancelling_a_blocked_abort_still_closes`). Found by reading, not reproduced first.

### Open points

| Severity | Point | Plan |
|---|---|---|
| Fixed 23 Dec | If path selection failed after a direct connection was accepted, that connection was not closed explicitly. | `test_accepted_connection_closed_if_path_selection_fails` |
| Low | Anyone who can reach the direct listener can take its only slot. This blocks the transfer; the SAS check still protects the content. | accepted, documented |
| Low | One client can use up the connection cap. This blocks the service but exposes nothing. | accepted for a short demo |
| Fixed 23 Dec | A slow receiver triggered the WebSocket keepalive and cut the relay transfer after about 40 s (reproduced at 128 KB/s). | `test_keepalive_does_not_cut_a_slow_receiver`, `test_receiver_paused_for_45_s_with_real_timeouts` (slow) |
| Fixed 23 Dec | A peer that stopped reading could block `RelayTransport.close()` and keep a relay slot: closing and sending the error message had no deadline. Same kind of problem as findings 1 and 2, missed on the relay path. | `test_stalled_peer_cannot_block_relay_send_or_close` |
| Done 23 Dec | File names, sizes, paths and disk handling | review A above |

## Fixes of 1 Jan 2027, before hosting the website

Made by Claude Code after a review of the service and the website by an AI assistant. This is **not** an
independent audit, and the website has still had none.

| Severity | Problem | Fix | Regression test |
|---|---|---|---|
| Medium | The 256 limit counted only after the WebSocket handshake. 200 silent sockets were all kept open (measured), which could use up the open files of the process. | At most 64 unfinished handshakes, the oldest is cut (64 kept in the same measurement); 5 s instead of 10 s for the handshake and for the first message; 32 connections per address | `test_silent_sockets_do_not_keep_honest_clients_out`, `test_one_address_cannot_take_every_connection` |
| Medium | Behind a tunnel all visitors shared one rate limit, so one person could block the others. | `--behind-cloudflare`: count by Cloudflare's visitor address, believed only from this computer | `test_a_visitor_behind_the_tunnel_has_an_own_rate_limit`, `test_the_address_header_counts_only_from_this_computer` |
| High | People could approve the safety code without comparing it. | The sender, whose file is at stake, must type the code that the receiver reads aloud, and never sees it. | `test_the_sender_cannot_approve_without_the_code`, `test_a_wrong_safety_code_never_sends` |
| Medium | A received file can be harmful. | The page says that nothing was scanned, with a stronger warning for programs. | `test_a_program_comes_with_a_warning` |

Still open, and not fixable in this code:

* **The host of the website chooses its JavaScript.** Comparing codes cannot detect that. For a sensitive
  file, use the command line or run the site on your own computer. The page says so.
* The receiver still answers with a button. Somebody who says "it matches" without listening can receive a
  file from the wrong person, but cannot make the sender approve.
* Many different addresses together can still fill the service.
* The adapted safety-code protocol has no formal proof (ADR-003). It needs an expert.
* A modified client can make a session count as "finished". Statistics are not evidence of anything.
