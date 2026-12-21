# Status and handoff

Updated: 21 Dec 2026, end of milestone 1.

**Last passing commands (21 Dec 2026, Linux x86_64, CPython 3.12.3):**
- `uv run pytest -q`: 69 passed
- `uv run ruff check .`: all checks passed. `uv run mypy`: no issues in 11 files.
- `uv run bandit -r src/pyvault`: no issues. `uv run pip-audit`: no known vulnerabilities (the local project itself is not on PyPI, so it is not audited).
- Manual: `pyvault serve` + `pyvault probe host/join` in relay, direct and auto modes on loopback: PROBE OK. `--public-demo` with an access secret: OK. A wrong or missing secret is refused with `access_denied`.

**Done:** pyproject and uv.lock; protocol framing; signaling v1; relay; TCP and relay transports; auto fallback; synthetic probe; threat model; protocol v2 spec; architecture diagrams; cost sheet; ADR-001 to 004; references; requirements table; CLAUDE.md; 5 agent and 8 skill definitions; two-network probe runbook (docs/demo.md). Beginner code walkthrough (docs/CODE_WALKTHROUGH.md) and development log (docs/DEVELOPMENT_LOG.md). Re-verified 21 Dec in a Claude Code session: 69 passed, static checks clean, loopback probes OK; the five project agents load as agent types.

**Next task (23 Dec, or 22 Dec once the probe test is done):** crypto_engine.py + handshake.py following docs/protocol.md §3–4, with vectors and negative tests, then the design-review checklist (security-auditor).

**Waiting on Hiba:** run docs/demo.md between two networks (22 Dec), then report the PROBE OK lines.

**Open risks:**
- Cloudflare may be blocked on campus Wi-Fi. Fallback: another network.
- RSS budget with Rich + websockets + cryptography is not measured yet (24 Dec).
- The handshake adaptation is unreviewed (ADR-003).

**Unverified claims:**
- Windows compatibility (nothing has run on Windows yet).
- Two-network reachability.
- WebSocket through a Quick Tunnel.
- Python 3.11: the full suite passes in a fresh 3.11.18 venv from the lock (69 passed). A clean install from the zip on your machines is not verified yet.
