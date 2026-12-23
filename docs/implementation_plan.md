# Implementation plan

| Phase | Dates | Content | Exit evidence |
|---|---|---|---|
| 0 | 21 Dec ✓ | architecture, ADRs, threat model, protocol spec, agents/skills, cost sheet | docs/, 69 tests |
| 2a | 21 Dec ✓ (pulled forward) | framing, signaling, relay, transports, fallback, probe | test_protocol/signaling/relay/transport |
| 5a | postponed to 26 Dec | real two-network probe (Hiba, docs/demo.md) | PROBE OK record |
| 1 | 22 Dec ✓ | crypto_engine, handshake, records, negative tests, design review | test_crypto, test_handshake |
| 3 | 23 Dec ✓ | file_manager streaming, digest, safe publication, peer_transfer, CLI send/receive, first RSS | 0/1/65 535/65 536/65 537/50 MB tests |
| 4 | 23 Dec ✓ (planned 25 Dec) | end-to-end over relay, timeouts, Ctrl+C, exit codes | test_failures, test_transfer, test_cli |
| 5b | 26 Dec | real two-network transfer, both directions, Windows ↔ Linux | redacted evidence |
| 6 | 27 Dec | >2 GiB, security review, SQLite history | benchmarks, docs/security_review.md |
| 7 | 28–29 Dec | GUI if feasible, French docs, clean install, archive + SHA-256 | release candidate |
| — | 30 Dec | submission check only | checklist |
