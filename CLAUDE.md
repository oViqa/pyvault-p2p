# PyVaultP2P: notes for Claude sessions

Academic prototype (ENSA cybersecurity project). It sends one file end-to-end encrypted, over
direct TCP or a live WebSocket relay. Website deadline: 1 Jan 2027, 23:00 (Africa/Casablanca). Budget: 0 MAD.
Current status and handoff: [docs/status.md](docs/status.md). The spec is the project's master
prompt. Protocol: [docs/protocol.md](docs/protocol.md).

## Commands
- `uv sync --locked --group dev` installs everything.
- `uv run pytest -q -m "not slow and not external"` runs the fast offline suite.
- `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run bandit -q -r src/pyvault` runs the static checks.
- `uv run pip-audit` checks for CVEs (needs network; record "not run" if offline).
- `uv run pyvault serve`, then `uv run pyvault probe host` and `uv run pyvault probe join CODE`, runs a local smoke test.
- `scripts/web_demo.sh` runs the website with MongoDB on http://localhost:8765/ (`tunnel` needs the go-ahead below).
- `node --test tests/web/*.test.mjs` runs the JavaScript tests (also part of pytest). `-m browser` needs Chrome, `-m mongo` needs mongod.

## Security constraints (never relax)
- Use only `cryptography` primitives: X25519, HKDF-SHA256, AESGCM, HMAC. No home-made crypto.
- Never log or print keys, the shared secret, the SAS, tokens, the demo secret or file contents.
- No plaintext fallback, no `--yes` or skip-verification flag, and no relay fallback after the handshake starts.
- Bounded reads everywhere: no `read_bytes()`, unbounded `read()`, unbounded queues or chunk lists.
- Validate the length before reading a body. Check the exact counter before decrypting. Authenticate before acting on data.
- Signaling never carries handshake bytes, file names, sizes, hashes or keys.
- Website: no inline code, no third-party script, `textContent` only, no browser storage. wire v2 in `web/js` must match Python.
- MongoDB holds only day, outcome, size range and seconds. Never add a field without an ADR.

## Module ownership (one writer per file)
| Owner role | Files |
|---|---|
| lead | config.py, protocol.py, exceptions.py, pyproject.toml, docs/protocol.md, docs/decisions |
| crypto-engineer | crypto_engine.py, handshake.py, tests/test_crypto.py, tests/test_handshake.py |
| network-engineer | signaling_server.py, signaling_client.py, relay.py, transport.py, diagnostics.py, network tests |
| application-engineer | peer_transfer.py, file_manager.py, history.py, cli.py, stats.py, web_files.py, web/ |
| qa-docs | tests/test_security.py, benchmarks/, README.md, docs/*.md (except protocol), French docs |
| security-auditor | read-only; writes only docs/security_review.md through the lead |

## Test groups
The default suite is fast and offline. `-m slow` covers large files and benchmarks. `-m
external` needs a tunnel or a second device and never runs by default.

## No-cost policy
No paid services, trials, VPS, Docker, domains or metered data. Cloudflare Quick Tunnel only
for short tests, and only with Hiba's go-ahead each time.

## Definition of done (per change)
Tests for the success path and the failure path, ruff + mypy + bandit clean, the docs table
updated, and docs/status.md updated with the last passing command. Never claim evidence that
was not produced in this repo.
