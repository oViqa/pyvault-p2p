# PyVaultP2P

**Academic prototype**, not production software. It sends one file between two online users,
end-to-end encrypted (X25519 + HKDF-SHA256 + AES-256-GCM, with a 6-digit SAS that both users
compare). It uses direct TCP when the peers can reach each other, otherwise a live WebSocket
relay that stores nothing.

> Status (21 Dec 2026): pairing, relay, transports and a connectivity probe work and are
> tested. **Encrypted file transfer (`send` / `receive`) is not implemented yet.** See
> [docs/status.md](docs/status.md).

## Install

```
uv sync --locked            # or: python -m venv .venv && .venv/bin/pip install -e .
uv run pyvault --help
```

## Five-minute local smoke test (three terminals)

```
uv run pyvault serve                       # terminal 1
uv run pyvault probe host                  # terminal 2: prints "Room code: 123-456"
uv run pyvault probe join 123-456          # terminal 3
```

Both probe terminals print `PROBE OK path=direct ...`. Add `--transport relay` to both probe
commands to exercise the relay. The probe data is unencrypted synthetic filler.

Two networks: [docs/demo.md](docs/demo.md). Protocol: [docs/protocol.md](docs/protocol.md).
Threat model: [docs/threat_model.md](docs/threat_model.md). Costs: [docs/costs.md](docs/costs.md).

## Configuration precedence

`--server` option, then the `PYVAULT_SERVER` environment variable, then `ws://127.0.0.1:8765`.
The demo access secret comes only from a hidden prompt (`--access-prompt`) or from
`PYVAULT_DEMO_SECRET`, never from a URL or a command argument.
