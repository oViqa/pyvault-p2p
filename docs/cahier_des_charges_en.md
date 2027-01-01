# Project specification: PyVaultP2P

English translation of [cahier_des_charges_fr.md](cahier_des_charges_fr.md).

Status on 1 January 2027. Academic cybersecurity project (ENSA). Website due on 1 January 2027.

> Academic prototype. It has not had a professional security audit.

The requirements come from [requirements.md](requirements.md) and use the same identifiers.
**Not verified** marks anything that has not been tested.

## 1. Context and problem

Two people want to exchange a file. They are often behind a NAT or a CGNAT, so a direct connection
between their computers is often impossible
([ADR-001](decisions/ADR-001-transport-architecture.md)). They then need an intermediary, and that
intermediary cannot be trusted ([threat_model.md](threat_model.md)).

The problem is therefore: **how can a file be sent over an untrusted network and an untrusted relay,
without an account or a password, while keeping confidentiality, integrity and an authentication that
both people can verify?**

## 2. Objectives

1. Transfer a file, end-to-end encrypted, between two computers.
2. Let both people verify that no attacker sits between them.
3. Work over a direct connection, or through a relay that stores nothing.
4. Handle large files with bounded memory.
5. Cost nothing (0 MAD).

## 3. Scope

**Included**

- A single service, `pyvault serve`, with the rendezvous (`/signal`) and the relay (`/relay`):
  [signaling_server.py](../src/pyvault/signaling_server.py), [relay.py](../src/pyvault/relay.py).
- The commands `pyvault send` and `pyvault receive`, for one file per session:
  [cli.py](../src/pyvault/cli.py).
- A connectivity probe, `pyvault probe`. It sends synthetic, **unencrypted** data and transfers no
  file: [diagnostics.py](../src/pyvault/diagnostics.py).
- An optional local history, off by default (`--history`). It keeps the time, direction, result, size,
  path type and duration. It keeps no file name, digest, code or address:
  [history.py](../src/pyvault/history.py), `test_history_holds_nothing_private`
  ([test_cli_transfer.py](../tests/test_cli_transfer.py)).
- A website, `pyvault serve --web`: browser to browser, or browser with the command line, with the same
  protocol v2, up to 50 MiB: [web_guide.md](web_guide.md), [ADR-005](decisions/ADR-005-web-client.md).
- Optional anonymous statistics in MongoDB (`--stats`): day, outcome, size range and duration of relay
  sessions, for 90 days: [stats.py](../src/pyvault/stats.py).

**Out of scope**

- A desktop application. It was optional and was dropped; the website replaces it.
- Permanent hosting of the website, and user accounts.
- Resuming an interrupted transfer: any error ends the session
  ([peer_transfer.py](../src/pyvault/peer_transfer.py)).
- Permanent identities, anonymity and full resistance to traffic analysis
  ([threat_model.md](threat_model.md), "Out of scope").
- Protecting a computer that is already compromised, and guaranteed availability (same source).
- NAT traversal by UDP hole punching, deferred in ADR-001.

## 4. Functional requirements

"Verified (local)" means tested on a single computer. It proves nothing about two networks.

| ID | Requirement | Module | Evidence | Status |
|---|---|---|---|---|
| FR1 | The sender validates the file path, creates a new room and waits for a single receiver. | [signaling_server.py](../src/pyvault/signaling_server.py), [signaling_client.py](../src/pyvault/signaling_client.py) | [test_signaling.py](../tests/test_signaling.py): `test_pairing_consumes_room`, `test_two_simultaneous_joiners_exactly_one_wins`, `test_room_expires`; [test_cli_transfer.py](../tests/test_cli_transfer.py): `test_missing_file_fails_before_pairing` | Verified (local) |
| FR2 | The receiver enters the code, chooses a network path that works and saves the verified file. | [transport.py](../src/pyvault/transport.py), [peer_transfer.py](../src/pyvault/peer_transfer.py), [file_manager.py](../src/pyvault/file_manager.py) | [test_transfer.py](../tests/test_transfer.py): `test_transfer_over_real_transports`; [test_transport.py](../tests/test_transport.py): `test_probe_paths`, `test_auto_falls_back_to_relay_when_direct_unreachable` | Verified (local) |
| FR3 | The safety codes (SAS) match and both people approve before any metadata is sent. | [handshake.py](../src/pyvault/handshake.py), [peer_transfer.py](../src/pyvault/peer_transfer.py) | [test_handshake.py](../tests/test_handshake.py): `test_nothing_but_confirmation_before_approval`, `test_one_refusal_declines_both`; [test_transfer.py](../tests/test_transfer.py): `test_refused_code_reveals_nothing` | Verified (local) |
| FR4 | The file is split into chunks of 65,536 bytes, the last chunk is bounded, and the rate adapts to the receiver (backpressure). | [protocol.py](../src/pyvault/protocol.py), [transport.py](../src/pyvault/transport.py) | [test_protocol.py](../tests/test_protocol.py): `test_full_chunk_sizes_match_spec`; [test_transfer.py](../tests/test_transfer.py): `test_edge_sizes`, `test_50_mb` | Verified (local) |
| FR5 | Both sides compute the SHA-256 as the data flows. The file is verified before it is published. | [file_manager.py](../src/pyvault/file_manager.py), [peer_transfer.py](../src/pyvault/peer_transfer.py) | [test_transfer.py](../tests/test_transfer.py): `test_wrong_digest_or_size`; [test_file_manager.py](../tests/test_file_manager.py) | Verified (local) |
| WEB1 | The browser is compatible with protocol v2, in both directions. | [web/js](../src/pyvault/web/js/) | [test_browser_interop.py](../tests/test_browser_interop.py) | Verified (local, Chrome) |
| WEB2 | In the browser too: two approvals before the metadata, and "Save" only after the SHA-256 check. | [web/js](../src/pyvault/web/js/) | [exchange.test.mjs](../tests/web/exchange.test.mjs) | Verified (local, Chrome) |
| WEB3 | Statistics are anonymous, and a MongoDB outage stops no transfer. | [stats.py](../src/pyvault/stats.py) | [test_stats.py](../tests/test_stats.py) | Verified (local) |

## 5. Non-functional requirements

| ID | Requirement | Module | Evidence | Status |
|---|---|---|---|---|
| NFR1 | The rendezvous receives as little metadata as possible. The relay stores nothing. | [signaling_server.py](../src/pyvault/signaling_server.py), [relay.py](../src/pyvault/relay.py) | [test_signaling.py](../tests/test_signaling.py) (message schema), [test_relay.py](../tests/test_relay.py) | Verified (local) |
| NFR2 | A new X25519 key pair for each attempt, and one key derived with HKDF for each direction. | [crypto_engine.py](../src/pyvault/crypto_engine.py) | [test_crypto.py](../tests/test_crypto.py): `test_key_schedule_matches_spec_recomputed_with_stdlib`; [test_handshake.py](../tests/test_handshake.py): `test_keys_and_nonces_are_fresh_per_attempt` | Verified (local) |
| NFR3 | AES-256-GCM, unique nonces, an authenticated 8-byte sequence number, enforced order. | [crypto_engine.py](../src/pyvault/crypto_engine.py) | [test_crypto.py](../tests/test_crypto.py): `test_record_layout_matches_spec`, `test_replay_and_gap_rejected`, `test_counter_checked_before_decrypting` | Verified (local) |
| NFR4 | Less than 50,000,000 bytes of resident memory (peak RSS) per peer, without a graphical interface. | [benchmarks/](../benchmarks/) | Worst case measured, 2,100 MiB file: 49,061,888 bytes (Linux) and 41,988,096 bytes (Windows). See [test_results.md](test_results.md#memory-and-speed). | Verified (local), small margin on Linux |

## 6. Constraints

- **Budget: 0 MAD.** No VPS, domain name, Docker, paid API or free trial ([costs.md](costs.md)).
- **Deadline:** 30 December 2026 for the command line, 1 January 2027 for the website.
- **Language:** Python 3.11 or later ([pyproject.toml](../pyproject.toml)), and JavaScript without a framework for the website.
- **Cryptography:** only the primitives of the `cryptography` library, no home-made algorithm
  ([crypto_engine.py](../src/pyvault/crypto_engine.py)).
- **No weaker mode:** no unencrypted sending, no option to skip the verification
  ([cli.py](../src/pyvault/cli.py)). An answer sent through a pipe is refused
  ([test_cli.py](../tests/test_cli.py): `test_piped_answer_is_refused`).

## 7. Chosen architecture

```
Sender ──── pairing JSON ────▶ /signal ◀──── pairing JSON ──── Receiver
Sender ◀════════════ direct TCP: v2 frames ════════════▶ Receiver
Sender ◀═══ v2 frames ═══▶ /relay ◀═══ v2 frames ═══▶ Receiver   (if direct fails)
```

`/signal` and `/relay` run in the same process and on the same port. Both paths carry the same
encrypted frames. Diagrams: [architecture.md](architecture.md). Frame format:
[protocol.md](protocol.md).

### Decisions and rejected alternatives

| Decision | Rejected alternatives | Reason |
|---|---|---|
| [ADR-001](decisions/ADR-001-transport-architecture.md): direct TCP, then a WebSocket relay | direct TCP only; UDP hole punching; third-party P2P service | Direct alone often fails behind a NAT. UDP hole punching does not provide TCP. |
| [ADR-002](decisions/ADR-002-wire-v2.md): protocol v2 | the original five-frame format | The original format had no commitment and no version, and numbered only the data. |
| [ADR-003](decisions/ADR-003-sas-authentication.md): a short code compared by the two people, adapted from Bluetooth Numeric Comparison | truncated fingerprint of the ECDH exchange; PAKE; ZRTP-style commitment | With a simple fingerprint, an active attacker can search for a collision. A PAKE needs a shared password, and `cryptography` does not provide one. The ADR also compares ZRTP, without recording a reason for rejecting it. |
| [ADR-004](decisions/ADR-004-zero-cost-demo.md): temporary Cloudflare tunnel for the demonstration | paid hosting | Zero budget. Fallback: a local demonstration. |
| [ADR-005](decisions/ADR-005-web-client.md): the browser encrypts by itself, MongoDB for statistics | encryption by the server; a framework or third-party script | Encryption by the server would no longer be end-to-end. |

## 8. Threat model (summary)

Full version: [threat_model.md](threat_model.md). Both computers are assumed to be sound. The network,
the rendezvous, the relay and the tunnel are **not** trusted.

| Attacker | Protection | Residual risk |
|---|---|---|
| Passive observer | Contents and metadata encrypted with AES-256-GCM | Sees IP addresses, timing and the approximate size. |
| Active attacker (man in the middle) | Commitment before reveal, SAS comparison, exact counters | The protection depends on an honest comparison. No proven bound is claimed for our adaptation. |
| Malicious rendezvous | No key in the signaling; direct networks explicitly allowed | Denial of service. It knows who talks to whom, and when. |
| Malicious relay or tunnel | End-to-end encryption | Denial of service, traffic analysis. |
| Someone who guesses the room code | One-time code, 300 s, rate limiting, then the SAS | Can take the receiver's place, but still needs the sender's approval. |
| Malicious authenticated peer | Strict validation of the name, sizes and order | Can send a dangerous but well-formed file. |
| Host of the web page, or a tunnel that carries it | None for a hosted page. On your own computer, you are the host. | **It can change the page's code and read the file.** Comparing the codes does not detect it. |

## 9. Actual schedule

Sources: [DEVELOPMENT_LOG.md](DEVELOPMENT_LOG.md), [implementation_plan.md](implementation_plan.md) and
the Git history.

| Date | Work | Status |
|---|---|---|
| 21 Dec | Design, ADRs, threat model, protocol specification (M0) | Done |
| 21 Dec | Rendezvous, relay, transports, probe (M1, ahead of schedule) | Done |
| 22 Dec | Fixes, crypto engine and handshake (M2), first Windows run, self-review (M2.1) | Done |
| 23 Dec | File transfer (M3), failure cases and memory above 2 GiB (M4, planned for the 25th) | Done |
| 23 Dec | Security reviews, fixes and history (M6, planned for the 27th) | Done |
| 23 Dec | French documents, clean install from the zip on this PC (M7, planned for the 28th–29th) | Done. The final archive is rebuilt after the two-network test. |
| 26 Dec | Test between two networks (M5). The probe was planned for the 22nd, but no second computer was available. | Done on 1 January 2027, through the relay |
| 1 Jan | Website, MongoDB, tests in Chrome, archive with the website | Done, on one computer |

## 10. Acceptance criteria

| Criterion | Requirements | Evidence | Result |
|---|---|---|---|
| A file arrives identical, directly and through the relay | FR1, FR2, FR5 | `test_transfer_over_real_transports`, `test_send_and_receive` | PASS (local) |
| A refusal on one side stops both and saves nothing | FR3 | `test_one_refusal_declines_both`, `test_refused_code_reveals_nothing` | PASS |
| Edge sizes are correct (0, 1, 65,535, 65,536, 65,537 bytes, 50 MB) | FR4 | `test_edge_sizes`, `test_50_mb` | PASS |
| A modified chunk is never saved | FR5, NFR3 | `test_tampered_chunk_saves_nothing` | PASS |
| A full man in the middle produces two different codes | FR3 | `test_full_mitm_gives_different_safety_codes` | PASS |
| Peak memory stays below 50,000,000 bytes | NFR4 | [test_results.md](test_results.md#memory-and-speed) | PASS (local) |
| Transfer between two computers and two networks | FR2 | [test_results.md](test_results.md#two-network-test), procedure: [demo.md](demo.md) | PASS on 1 January 2027 (relay, 5 MiB, both directions) |
| A file arrives identical between two browsers, and between a browser and the Python engine | WEB1, WEB2 | `test_browser_interop.py` | PASS (local, Chrome) |

## 11. Limits

- **Website:** tested only in Chrome, on one computer. **Not verified**: Firefox, Safari, a real phone, two
  computers. Its code has had no separate security review.
- The two-network test used the relay, two Linux systems and 5 MiB files. One person compared the codes on
  both screens. **Not verified**: a direct connection on a real local network, native Windows between two
  computers, large files between two networks ([status.md](status.md)).
- The protocol adaptation has **no security proof** (ADR-003).
- The [security reviews](security_review.md) were made by an AI: a self-review on 22 December, then two
  reviews on 23 December by agents that had not written the code. They found no critical or high
  problem. This is not a professional audit.
- An approved but malicious peer can nearly fill the disk: this is an accepted risk.
- The memory margin is small on Linux: 49.1 MB for a limit of 50 MB.
- Python does not guarantee that keys are erased from memory
  ([crypto_engine.py](../src/pyvault/crypto_engine.py)).
- The relay limits a session to 8 GiB, or to 64 MiB with `--public-demo`
  ([config.py](../src/pyvault/config.py)).
