# Status and handoff

Updated: 1 Jan 2027. The website works on one computer (branch `web-client`). The command-line version
before it is tagged `v0.1.0-cli`.

**Two versions of the website, 1 Jan 2027:** branch `v1` has the first design (ribbons), branch `v2` the one with light
fibres and a dashboard. Both have the same service and the same security fixes: bounded idle connections, visitor
addresses behind Cloudflare, a safety code that the sender must type, a warning on received files, and all findings of the review of 1 Jan 2027
([security_review.md](security_review.md)). Both can run on Vercel (`app.py`, `vercel.json`).

Last passing commands on CPython 3.12, Linux (WSL2): all `pytest` tests in parallel parts (500 on `v1`, 504 on `v2`),
JavaScript tests, ruff, mypy, bandit, pip-audit, and a local `vercel build`. Python 3.11 and Windows not rerun.

**Room code valid for 5 minutes, 1 Jan 2027:** it was 2 minutes. On Vercel it is 4 min 50 s, because Vercel cuts every
connection at 5 minutes.

**Online since 1 Jan 2027** (Vercel, free plan): <https://p2p-vault-v1.vercel.app> from branch `v1` and
<https://p2p-vault-v2.vercel.app> from branch `v2`. Both ask for the access secret (`PYVAULT_DEMO_SECRET` in `.env`).
Deployed with the Vercel command line; a push to GitHub does **not** deploy by itself. Checked the same day from one
computer: see [test_results.md](test_results.md).

**Website** ([web_guide.md](web_guide.md), [ADR-005](decisions/ADR-005-web-client.md)): last passing commands on
1 Jan 2027, Linux (WSL2): `pytest` 466 passed on 3.12 and 3.11 (in parallel parts), `node --test tests/web/*.test.mjs` 18 passed,
ruff, mypy, bandit and pip-audit clean. Chrome only. Hiba reported that it works on this computer; the recorded transfers were
all scripted. The test between two computers was skipped by decision of Hiba, so `scripts/web_demo.sh tunnel` has never been run. No permanent hosting.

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
with fixes, French documents, release candidate. The optional desktop GUI is dropped; the website replaces it.

**Final zip with the website:**
   `git archive --format=zip --prefix=pyvault-p2p/ -o dist/pyvault-p2p-web.zip HEAD`

**Hiba must also check:** "Contexte" and "Objectifs" in `cahier_des_charges_fr.md` against the original
assignment, the length of the defence, and the school's rules on AI (question 18 of `soutenance_fr.md`).

**Open risks:**
- Cloudflare may be blocked on campus Wi-Fi. Fallback: another network, or the local demo.
- The memory margin is small on Linux: about 0.9 MB, or 0.6 MB with `--history`.
- The reviews were made by an AI. Nobody outside the project has reviewed the protocol adaptation (ADR-003).
- `BoundedConnection` replaces an internal method of `websockets`; rerun its tests before upgrading.

**Unverified claims:** direct transfer over a real LAN, native Windows between two computers, large files
between two networks, two people comparing the codes (one person looked at both screens).
