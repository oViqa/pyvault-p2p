# Implementation plan

| Phase | Dates | Content | Exit evidence |
|---|---|---|---|
| 0 | 21 Dec ✓ | architecture, ADRs, threat model, protocol spec, agents/skills, cost sheet | docs/, 69 tests |
| 2a | 21 Dec ✓ (pulled forward) | framing, signaling, relay, transports, fallback, probe | test_protocol/signaling/relay/transport |
| 5a | 1 Jan 2027 ✓ (postponed from 26 Dec) | real two-network probe (Hiba, docs/demo.md) | PROBE OK record in test_results |
| 1 | 22 Dec ✓ | crypto_engine, handshake, records, negative tests, design review | test_crypto, test_handshake |
| 3 | 23 Dec ✓ | file_manager streaming, digest, safe publication, peer_transfer, CLI send/receive, first RSS | 0/1/65 535/65 536/65 537/50 MB tests |
| 4 | 23 Dec ✓ (planned 25 Dec) | end-to-end over relay, timeouts, Ctrl+C, exit codes | test_failures, test_transfer, test_cli |
| 5b | 1 Jan 2027 ✓ (planned 26 Dec) | real two-network transfer, both directions. Both peers ran Linux (WSL2 and Kali), so Windows ↔ Linux was not covered. | test_results |
| 6 | 23 Dec ✓ (planned 27 Dec) | >2 GiB, two fresh-context AI security reviews and fixes, SQLite history | benchmarks, docs/security_review.md |
| 7a | 23 Dec ✓ (planned 28–29 Dec) | French docs, clean install from the zip (Linux and Windows on one PC), release candidate. The optional GUI is dropped: more risk than value before the deadline. | test_results |
| 7b | after the test of 1 Jan | record the two-network results, final archive + SHA-256 | final zip |
| — | 30 Dec | submission check only | checklist |
