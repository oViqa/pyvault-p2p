# Requirements and traceability

Status legend: IMPL+VER (implemented and verified), IMPL (implemented, unverified), PART
(partial), TODO, BLOCKED, DEFERRED.

| ID | Requirement | Module | Tests / evidence | Status (22 Dec) |
|---|---|---|---|---|
| FR1 | Sender validates path, registers a fresh room, waits for one receiver | signaling_server, signaling_client | test_signaling::test_pairing_consumes_room, test_two_simultaneous_joiners_exactly_one_wins, test_room_expires | PART: rooms done, file validation 24 Dec |
| FR2 | Receiver joins with code, chooses a working path, saves verified file | transport | test_transport::test_probe_paths, test_auto_falls_back_to_relay_when_direct_unreachable | PART: path done, saving 24 Dec |
| FR3 | Matching SAS and two approvals before any metadata | handshake, peer_transfer | test_handshake::test_nothing_but_confirmation_before_approval, test_one_refusal_declines_both | PART: handshake done, peer_transfer 24 Dec |
| FR4 | 65 536-byte chunks, bounded final chunk, backpressure | protocol, transport | test_protocol::test_full_chunk_sizes_match_spec | PART |
| FR5 | Incremental SHA-256 both sides, verify before publication | file_manager | planned | TODO 24 Dec |
| NFR1 | Discovery metadata-minimised; relay stores nothing | signaling_server, relay | test_signaling (schema), test_relay | IMPL+VER (local) |
| NFR2 | Fresh X25519 per attempt, separated HKDF directional keys | crypto_engine | test_crypto::test_key_schedule_matches_spec_recomputed_with_stdlib, test_handshake::test_keys_and_nonces_are_fresh_per_attempt | IMPL+VER (local), design review pending |
| NFR3 | AES-256-GCM, unique nonces, authenticated 8-byte sequence, enforced order | crypto_engine | test_crypto::test_record_layout_matches_spec, test_replay_and_gap_rejected, test_counter_checked_before_decrypting | IMPL+VER (local), design review pending |
| NFR4 | Peak RSS < 50 000 000 B per headless peer | benchmarks | planned | TODO 24/27 Dec |
