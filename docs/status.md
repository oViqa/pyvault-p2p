# Status and handoff

Updated: 1 Jan 2027. The two-network test passed. The final archive is still to be made.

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

**Two-network test, 1 Jan 2027** (commit `7171b58`, details in [test_results.md](test_results.md#two-network-test)):
two computers on two different Wi-Fi networks, through the relay and a Cloudflare Quick Tunnel. Probe OK, 5 MiB
sent in both directions with matching SHA-256, and one refusal that stopped both sides (exit code 3).
The same day on Linux (WSL2): `pytest -q`: 422 passed; ruff check and mypy clean. Format, bandit, pip-audit,
Windows and the benchmarks were not rerun.

**Done:** protocol, handshake, relay, transfer, failure cases, opt-in history, three AI security reviews
with fixes, French documents, release candidate. The optional GUI is dropped.

**Next task:** make the final zip and its SHA-256:
   `git archive --format=zip --prefix=pyvault-p2p/ -o dist/pyvault-p2p.zip HEAD`

**Hiba must also check:** "Contexte" and "Objectifs" in `cahier_des_charges_fr.md` against the original
assignment, the length of the defence, and the school's rules on AI (question 18 of `soutenance_fr.md`).

**Open risks:**
- Cloudflare may be blocked on campus Wi-Fi. Fallback: another network, or the local demo.
- The memory margin is small on Linux: about 0.9 MB, or 0.6 MB with `--history`.
- The reviews were made by an AI. Nobody outside the project has reviewed the protocol adaptation (ADR-003).
- `BoundedConnection` replaces an internal method of `websockets`; rerun its tests before upgrading.

**Unverified claims:** direct transfer over a real LAN, native Windows between two computers, large files
between two networks, two people comparing the codes (one person looked at both screens).
