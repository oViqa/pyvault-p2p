# Security review

> **Same-session AI self-review, not a professional audit.** Date: 22 Dec 2026. The reviewer
> (Claude Code) also wrote the handshake code, so this is not an independent review. An
> independent pass with fresh context is still recommended before release.

**Scope:** `src/pyvault` at commit `65a5dd4`, tests, `uv.lock`, logging, `docs/threat_model.md`,
`docs/protocol.md`, ADR-003. File transfer is not in scope: it does not exist yet.

## Tool results

| Command | Result |
|---|---|
| `uv run bandit -q -r src/pyvault` | no issues |
| `uv run pip-audit` | no known vulnerabilities (the local project is not on PyPI, not audited) |
| `uv run ruff check .` | all checks passed |

## Handshake checklist (ADR-003)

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

## Findings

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

## Open points

| Severity | Point | Plan |
|---|---|---|
| Fixed 23 Dec | If path selection failed after a direct connection was accepted, that connection was not closed explicitly. | `test_accepted_connection_closed_if_path_selection_fails` |
| Low | Anyone who can reach the direct listener can take its only slot. This blocks the transfer; the SAS check still protects the content. | accepted, documented |
| Low | One client can use up the connection cap. This blocks the service but exposes nothing. | accepted for a short demo |
| Fixed 23 Dec | A slow receiver triggered the WebSocket keepalive and cut the relay transfer after about 40 s (reproduced at 128 KB/s). | `test_keepalive_does_not_cut_a_slow_receiver`, `test_receiver_paused_for_45_s_with_real_timeouts` (slow) |
| Fixed 23 Dec | A peer that stopped reading could block `RelayTransport.close()` and keep a relay slot: closing and sending the error message had no deadline. Same kind of problem as findings 1 and 2, missed on the relay path. | `test_stalled_peer_cannot_block_relay_send_or_close` |
| To check | File names, sizes, paths and disk handling | written and tested on 23 Dec (`test_file_manager`, `test_transfer`), **not reviewed yet**; 27 Dec |
