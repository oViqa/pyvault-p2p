# Requirements and traceability

Status legend: IMPL+VER (implemented and verified), IMPL (implemented, unverified), PART
(partial), TODO, BLOCKED, DEFERRED.

| ID | Requirement | Module | Tests / evidence | Status (1 Jan 2027) |
|---|---|---|---|---|
| FR1 | Sender validates path, registers a fresh room, waits for one receiver | signaling_server, signaling_client | test_signaling::test_pairing_consumes_room, test_two_simultaneous_joiners_exactly_one_wins, test_room_expires, test_cli_transfer::test_missing_file_fails_before_pairing | IMPL+VER (local) |
| FR2 | Receiver joins with code, chooses a working path, saves verified file | transport, peer_transfer, file_manager | test_transfer::test_transfer_over_real_transports, test_transport::test_probe_paths, test_auto_falls_back_to_relay_when_direct_unreachable; [two-network test](test_results.md#two-network-test) | IMPL+VER (local; two networks through the relay) |
| FR3 | Matching SAS and two approvals before any metadata | handshake, peer_transfer | test_handshake::test_nothing_but_confirmation_before_approval, test_one_refusal_declines_both, test_transfer::test_refused_code_reveals_nothing, test_cli_transfer | IMPL+VER (local) |
| FR4 | 65 536-byte chunks, bounded final chunk, backpressure | protocol, transport | test_protocol::test_full_chunk_sizes_match_spec, test_transfer::test_edge_sizes, test_50_mb | IMPL+VER (local) |
| FR5 | Incremental SHA-256 both sides, verify before publication | file_manager, peer_transfer | test_transfer::test_wrong_digest_or_size, test_file_manager | IMPL+VER (local) |
| NFR1 | Discovery metadata-minimised; relay stores nothing | signaling_server, relay | test_signaling (schema), test_relay | IMPL+VER (local) |
| NFR2 | Fresh X25519 per attempt, separated HKDF directional keys | crypto_engine | test_crypto::test_key_schedule_matches_spec_recomputed_with_stdlib, test_handshake::test_keys_and_nonces_are_fresh_per_attempt | IMPL+VER (local), AI-reviewed |
| NFR3 | AES-256-GCM, unique nonces, authenticated 8-byte sequence, enforced order | crypto_engine | test_crypto::test_record_layout_matches_spec, test_replay_and_gap_rejected, test_counter_checked_before_decrypting | IMPL+VER (local), AI-reviewed |
| NFR4 | Peak RSS < 50 000 000 B per headless peer | benchmarks | benchmarks/measure_transfer.py: 49.1 MB (Linux) and 42.0 MB (Windows) worst case at 2 100 MiB (DEVELOPMENT_LOG, M6) | IMPL+VER (local) |
| WEB1 | Browser client compatible with wire v2, in both directions | web/js, web_files, signaling_server | test_browser_interop, tests/web/protocol.test.mjs | IMPL+VER (local, Chrome only) |
| WEB2 | Both approvals before metadata, and Save only after the SHA-256 check | web/js/session, transfer | tests/web/exchange.test.mjs, test_browser_interop | IMPL+VER (local, Chrome only) |
| WEB3 | Anonymous statistics in MongoDB, which never affect a transfer | stats, relay | test_stats, test_web_files::test_session_summaries | IMPL+VER (local) |
| WEB4 | Responsive, keyboard use, reduced motion | web/ | manual checks in test_results.md | IMPL+VER (Chrome, 1280 and 360 px) |
