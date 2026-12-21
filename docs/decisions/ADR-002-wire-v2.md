# ADR-002: PyVault wire v2 replaces the five-frame design

Date: 21 Dec 2026. Status: accepted (approved with defaults on 21 Dec 2026: exact original
format not required).

**Decision.** Add the handshake commitment and phases, one counter over all records, the
digest moved to TRANSFER_DONE, and separate RESULT and ABORT records. See docs/protocol.md §1.
**Consequences.** Not compatible with a five-frame peer. Only one protocol version is
implemented.
