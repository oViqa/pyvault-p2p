# Status and handoff

Updated: 22 Dec 2026, crypto milestone (M2) implemented and self-reviewed.

**Last passing commands (22 Dec 2026, Linux x86_64 / WSL2):**
- `uv run pytest -q`: 142 passed
- `uv run ruff check .`, `uv run ruff format --check .`: clean. `uv run mypy`: no issues in 13 files.
- `uv run bandit -q -r src/pyvault`: no issues. `uv run pip-audit`: no known vulnerabilities (the local project itself is not on PyPI, so it is not audited).
- `pyvault serve` + `probe host/join` in relay, direct and auto modes on loopback: PROBE OK.

**Windows 11 check (22 Dec 2026, CPython 3.12.16, same PC as WSL2):**
- `python -m pytest -q`: 142 passed. `python -m mypy`: no issues.
- Windows <-> WSL2 probes: relay in both directions, direct in both directions, auto: PROBE OK.
- Handshake and one encrypted 64 KiB record over the relay, each side as sender once: OK.
- This is one computer with a virtual network, **not** the two-network test.

**Earlier manual checks (21 Dec 2026):**
- Manual: `pyvault serve` + `pyvault probe host/join` in relay, direct and auto modes on loopback: PROBE OK. `--public-demo` with an access secret: OK. A wrong or missing secret is refused with `access_denied`.

**Done:** pyproject and uv.lock; protocol framing; signaling v1; relay; TCP and relay transports; auto fallback; synthetic probe; threat model; protocol v2 spec; architecture diagrams; cost sheet; ADR-001 to 004; references; requirements table; CLAUDE.md; 5 agent and 8 skill definitions; two-network probe runbook (docs/demo.md). Beginner code walkthrough (docs/CODE_WALKTHROUGH.md) and development log (docs/DEVELOPMENT_LOG.md). Re-verified 21 Dec in a Claude Code session: 69 passed, static checks clean, loopback probes OK; the five project agents load as agent types.

**Also done (22 Dec):** crypto_engine.py and handshake.py following docs/protocol.md §3–4, with vectors and negative tests. Tested in memory, over loopback TCP and through a local relay. No CLI command uses them yet.

**Security self-review (22 Dec):** docs/security_review.md. Seven findings (5 medium, 2 low), all fixed and tested. Not independent: the same session wrote the code.

**Next task:** file_manager.py + peer_transfer.py + `send`/`receive` (24 Dec).

**Waiting on Hiba:** run docs/demo.md between two networks (postponed on 22 Dec: a second computer was not available), then report the PROBE OK lines.

**Open risks:**
- Cloudflare may be blocked on campus Wi-Fi. Fallback: another network.
- RSS budget with Rich + websockets + cryptography is not measured yet (24 Dec).
- The handshake adaptation only had a same-session self-review (ADR-003). An independent pass is still open.

**Unverified claims:**
- Windows on a separate physical PC (so far only this PC's Windows 11 and its WSL2, see below).
- Two-network reachability.
- WebSocket through a Quick Tunnel.
- Python 3.11: the full suite passes in a fresh 3.11.18 venv from the lock (69 passed). A clean install from the zip on your machines is not verified yet.
