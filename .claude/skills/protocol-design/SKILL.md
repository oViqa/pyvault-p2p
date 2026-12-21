---
name: protocol-design
description: Use when changing PyVault frame layouts, message types, sequence rules or state transitions.
---
1. Edit docs/protocol.md first: the layout table, the size bounds, the state table, and the compatibility note (v2 only).
2. Update protocol.py `body_bounds` and the encode/parse helpers. The lead owns this file.
3. Add parser tests for fragmentation, coalescing, truncation, zero/oversize lengths, unknown types, type-size mismatch and timeouts.
4. Run `uv run pytest -q tests/test_protocol.py`.
Pitfall: silently changing the meaning of an existing type ID.
