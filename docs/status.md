# Status and handoff

Updated: 27 Dec 2026. Everything that can be done on one computer is done. The two-network test is not.

**Last passing commands (23 Dec 2026, one PC; details in [test_results.md](test_results.md)):**
- Linux (WSL2): `uv run pytest -q`: 422 passed on CPython 3.12.14 and on 3.11.18.
- Windows 11, CPython 3.12.16: `python -m pytest -q`: 397 passed, 13 skipped (Linux only).
- `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run bandit -q -r src/pyvault`: clean.
  `uv run pip-audit`: no known vulnerabilities (the project itself is not on PyPI, so it is not audited).
- Peak memory with 2 100 MiB: 49.1 MB on Linux, 42.0 MB on Windows (limit 50 MB).
- Install from the zip alone, and a transfer Windows <-> WSL2 in both directions: OK. **This is not the
  two-network test.**

**Checked again on 27 Dec 2026** (Linux, WSL2, commit `ef957f4`): 421 fast tests and 1 slow test passed; ruff, mypy and
bandit clean; `pip-audit`: no known vulnerabilities. Windows and the benchmarks were not rerun.

**Done:** protocol, handshake, relay, transfer, failure cases, opt-in history, three AI security reviews
with fixes, French documents, release candidate. The optional GUI is dropped.

**Next task (planned for 26 Dec, no result recorded yet; needs Hiba and a second computer on another network):**
1. Follow [demo.md](demo.md) and fill in its table.
2. Copy the results into `test_results.md`, `DEVELOPMENT_LOG.md` (M5), `requirements.md`, `README.md` and
   the French documents, which all say "non vérifié" today.
3. Make the final zip and its SHA-256:
   `git archive --format=zip --prefix=pyvault-p2p/ -o dist/pyvault-p2p.zip HEAD`

**Hiba must also check:** "Contexte" and "Objectifs" in `cahier_des_charges_fr.md` against the original
assignment, the length of the defence, and the school's rules on AI (question 18 of `soutenance_fr.md`).

**Open risks:**
- Cloudflare may be blocked on campus Wi-Fi. Fallback: another network, or the local demo.
- The memory margin is small on Linux: about 0.9 MB, or 0.6 MB with `--history`.
- The reviews were made by an AI. Nobody outside the project has reviewed the protocol adaptation (ADR-003).
- `BoundedConnection` replaces an internal method of `websockets`; rerun its tests before upgrading.

**Unverified claims:** two physical computers, two networks, WebSocket through a Quick Tunnel, direct
transfer over a real LAN, two people comparing the codes.
