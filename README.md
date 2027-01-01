````
██████╗ ██╗   ██╗██╗   ██╗ █████╗ ██╗   ██╗██╗  ████████╗        ██████╗ ██████╗ ██████╗
██╔══██╗╚██╗ ██╔╝██║   ██║██╔══██╗██║   ██║██║  ╚══██╔══╝        ██╔══██╗╚════██╗██╔══██╗
██████╔╝ ╚████╔╝ ██║   ██║███████║██║   ██║██║     ██║           ██████╔╝ █████╔╝██████╔╝
██╔═══╝   ╚██╔╝  ╚██╗ ██╔╝██╔══██║██║   ██║██║     ██║           ██╔═══╝ ██╔═══╝ ██╔═══╝
██║        ██║    ╚████╔╝ ██║  ██║╚██████╔╝███████╗██║           ██║     ███████╗██║
╚═╝        ╚═╝     ╚═══╝  ╚═╝  ╚═╝ ╚═════╝ ╚══════╝╚═╝           ╚═╝     ╚══════╝╚═╝
````

# PyVaultP2P

**Send one file between two computers, end-to-end encrypted, over a direct connection or a live
relay that stores nothing.** Written in Python with `asyncio`, `websockets` and `cryptography`,
with a website in plain JavaScript.

[**Live site**](https://p2p-vault-v2.vercel.app) (asks for an access secret) ·
[**GitHub**](https://github.com/oViqa/pyvault-p2p) ·
[Install](#install) · [Command line](#send-a-file-one-machine) · [Protocol](docs/protocol.md) ·
[Threat model](docs/threat_model.md) · [Tests](docs/test_results.md)

![Home page of the website: Send a file. Only they can open it.](docs/images/home.webp)

> **Academic prototype, not production software.** ENSA cybersecurity project, 2026-2027. It has had AI
> security reviews, never a professional audit. 505 automated tests pass. See [what works today](#what-works-today).

## The website

Scrolling plays the steps of a transfer, drawn live with WebGL, and ends in the dashboard.

![Six scenes: send a file, find each other, make the same key, check out loud, encrypt in pieces, check the fingerprint](docs/images/film.webp)

| | |
|---|---|
| ![Dashboard](docs/images/dashboard.webp) **Dashboard.** Send on the left, receive on the right. | ![Room code](docs/images/room-code.webp) **Room code.** Six digits bring two browsers together, once, for up to five minutes. |
| ![Safety code](docs/images/safety-code.webp) **Safety code.** One person reads it aloud, the other types it. A difference means that someone may be in between. | ![Refused](docs/images/refused.webp) **Refused.** After three wrong codes everything stops, and no file is saved. |
| ![Transfer](docs/images/transfer.webp) **Transfer.** Every piece is encrypted in the tab before it leaves. | ![Verified](docs/images/verified.webp) **Verified.** "Save file" appears only when the SHA-256 fingerprint matches. |

<details>
<summary>On a phone screen, and in the terminal</summary>

![Four screens at phone size](docs/images/phone.webp)

![A complete transfer with pyvault send and pyvault receive](docs/images/terminal.webp)
</details>

## How it works

```
            ┌───────────────────── pyvault serve ─────────────────────┐
            │  /signal  = meeting desk: rooms and 6-digit codes       │
            │  /relay   = forwarding counter: copies frames, stores   │
            │             nothing                                     │
            │  /healthz = health check, answers "ok"                  │
            └─────────────────────────────────────────────────────────┘
                 ▲   JSON pairing messages only     ▲
                 │                                  │
           Sender (host)  ════ direct TCP ════  Receiver (join)
                         (or through /relay if direct fails)
```

1. The sender asks the service for a room and gets a code such as `739-412`.
2. The sender tells the receiver the code (aloud, by message…).
3. The receiver joins with the code. The room is consumed and can never be reused.
4. The receiver tries a direct TCP connection; if that fails, both connect to the relay.
5. Both sides run an X25519 handshake. The receiver reads a 6-digit safety code (SAS) aloud and the
   sender types it. Then the file travels in AES-256-GCM encrypted 64 KiB chunks and is verified with SHA-256.

The service never sees keys, file names, sizes or contents. The relay only forwards frames.

## What works today

| Feature | Status |
|---|---|
| Binary framing with strict, bounded parsing | ✅ implemented and tested |
| Rendezvous: one-time 6-digit rooms, expiry, rate limits, strict JSON | ✅ implemented and tested |
| Live relay: single-use tokens, byte cap, idle timeout, cleanup | ✅ implemented and tested |
| Direct TCP and relay transports, auto fallback before any handshake | ✅ implemented and tested |
| Demo access secret for a public tunnel | ✅ implemented and tested |
| Connectivity probe (`pyvault probe`): synthetic, **unencrypted** data | ✅ works on one machine and between two networks |
| Windows 11 (test suite, and transfers with WSL2 on the same PC) | ✅ verified 22–23 Dec |
| Two computers on different networks, through the relay and a Cloudflare tunnel | ✅ verified 1 Jan 2027 (two Linux systems, 5 MiB files) |
| Direct connection between two computers on a real LAN | ⏳ not verified yet |
| Handshake, SAS, encryption (`crypto_engine.py`, `handshake.py`) | ✅ implemented and tested |
| File transfer, `send` / `receive`: no overwriting, saved only after SHA-256 check | ✅ works on one machine and between two networks |
| Memory below 50 MB per peer (files up to 2 100 MiB, Linux and Windows) | ✅ measured 23 Dec |
| Opt-in local history (`--history`, `pyvault history list`), without names, codes or addresses | ✅ implemented and tested |
| Website (`serve --web`): browser to browser, and browser with the command line, up to 50 MiB | ✅ works in Chrome, on one machine and on the live site. Firefox and Safari: ⏳ not verified |
| The same website on Vercel, free plan ([v2](https://p2p-vault-v2.vercel.app), and [v1](https://p2p-vault-v1.vercel.app) with the first design) | ✅ online since 1 Jan 2027, 50 MiB transfer verified |
| Anonymous session statistics in MongoDB (`--stats`) | ✅ implemented and tested |

## Install

Requires Python ≥ 3.11 and [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
git clone https://github.com/oViqa/pyvault-p2p.git
cd pyvault-p2p
uv sync --locked
uv run pyvault --version        # pyvault 0.1.0
```

## Use the website

```bash
scripts/web_demo.sh             # website and MongoDB, on http://localhost:8765/
```

Open it in two windows, send in one and receive in the other. Setup, use between two computers and
what the database stores: [docs/web_guide.md](docs/web_guide.md).

**Know the limit:** whoever hosts the page chooses the code that encrypts your file. Comparing safety
codes cannot detect a dishonest page. On your own computer that is you.

## Send a file (one machine)

Use three terminals, all in this folder:

```bash
uv run pyvault serve                    # terminal 1: the service
uv run pyvault send myfile.pdf          # terminal 2: prints a room code
uv run pyvault receive XXX-XXX          # terminal 3: use the code from terminal 2
```

The receiver's terminal shows a **safety code**. They read it aloud, in person or by phone. The sender types
the six digits they hear, and the receiver then answers `y`. The
file is saved in `received/` (change it with `--out`). An existing file is never overwritten.

Both commands need a real terminal. A piped answer is refused, because it would skip the check.

## Test the connection only

The probe proves that two peers can pair and exchange data. It sends random filler, **not
encrypted and not a file**.

`pyvault serve` keeps its terminal busy, so use **three terminals**:

```bash
# terminal 1: the service (Ctrl+C to stop)
uv run pyvault serve

# terminal 2: the host; it prints "Room code: XXX-XXX"
uv run pyvault probe host

# terminal 3: the joiner; use the code terminal 2 printed
uv run pyvault probe join XXX-XXX
```

Both sides print `PROBE OK path=direct ... sha256=<same value>`. Matching hashes mean the same
bytes went both ways.

<details>
<summary>Same thing from a single terminal</summary>

```bash
uv run pyvault serve > /tmp/pv-serve.log 2>&1 &
sleep 2
uv run pyvault probe host > /tmp/pv-host.log 2>&1 &
sleep 2
CODE=$(grep -oE '[0-9]{3}-[0-9]{3}' /tmp/pv-host.log | head -1)
uv run pyvault probe join "$CODE"
cat /tmp/pv-host.log
pkill -f "pyvault serve"
```
</details>

**Force the relay:** add `--transport relay` to **both** `probe` commands. You should see
`path=relay`.

**With an access secret** (how the public demo runs):

```bash
uv run python -c "import secrets; print(secrets.token_urlsafe(24))"   # make a secret
uv run pyvault serve --public-demo --behind-cloudflare                 # asks for it
uv run pyvault probe host --transport relay --access-prompt
uv run pyvault probe join XXX-XXX --transport relay --access-prompt
```

The secret is only accepted at a hidden prompt or from `PYVAULT_DEMO_SECRET`, never as a
command argument. A wrong secret is refused with `rendezvous refused: access_denied`.

**Two networks:** expose the service with a free Cloudflare Quick Tunnel and pass
`--server wss://<random>.trycloudflare.com`. Step by step: [docs/demo.md](docs/demo.md).

### Commands

```
pyvault serve [--host 127.0.0.1] [--port 8765] [--public-demo] [--behind-cloudflare]
pyvault send FILE [--server URL] [--transport auto|direct|relay] [--access-prompt]
                  [--history] [--bind IP] [--advertise IP]
pyvault receive CODE [--out FOLDER] [--server URL] [--transport auto|direct|relay]
                     [--access-prompt] [--history] [--allow-direct-net CIDR]...
pyvault history list [--limit N]
pyvault history clear
pyvault probe host [--server URL] [--transport auto|direct|relay] [--access-prompt]
                   [--bind IP] [--advertise IP] [--frames N] [--size BYTES]
pyvault probe join CODE [--server URL] [--transport auto|direct|relay] [--access-prompt]
                        [--allow-direct-net CIDR]...
```

Server URL precedence: `--server`, then `PYVAULT_SERVER`, then `ws://127.0.0.1:8765`.

Exit codes: 0 success, 2 usage, 3 safety code refused, 4 connection failed or lost, 5 protocol or
authentication error or stopped by the other side, 6 damaged file, 7 file or disk, 8 sent but not confirmed, 130 Ctrl+C (on Windows, Ctrl+C at the
safety code question counts as "no": 3).

### Common mistakes

| You see | Cause |
|---|---|
| `No such command 'host'` | It's `pyvault probe host`, not `pyvault host` |
| `rendezvous refused: room_unavailable` | Wrong code, already used, or more than 300 s old |
| `cannot reach rendezvous service` | `pyvault serve` isn't running, or the address is wrong |
| `server URL must start with ws:// or wss://` | Use `wss://` instead of `https://` |
| `cannot listen on ... address already in use` | Another `pyvault serve` is running: `pkill -f "pyvault serve"` |
| Browser shows `not found` at `http://127.0.0.1:8765/` | Normal without `--web`: it's a WebSocket service. Start the website with `scripts/web_demo.sh` |

## Development

```bash
uv sync --locked --group dev
uv run pytest -q -m "not slow and not external"        # fast offline suite
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run bandit -q -r src/pyvault
```

Test markers: `slow` (large files, benchmarks) and `external` (needs a tunnel or a second
device) are skipped by default.

## Branches

| Branch | Content |
|---|---|
| `main` | The current version, the same as `v2` |
| `v2` | Website with light fibres and a dashboard, online at <https://p2p-vault-v2.vercel.app> |
| `v1` | Website with the first design, online at <https://p2p-vault-v1.vercel.app> |

## Project layout

```
src/pyvault/
  config.py            limits, timeouts, defaults
  exceptions.py        error families and exit codes
  protocol.py          wire v2 frame layout and bounded parsing
  signaling_server.py  /signal rendezvous + web server routing
  signaling_client.py  peer side of signaling
  crypto_engine.py     X25519, commitment, SAS, key derivation, AES-GCM records
  handshake.py         key exchange, SAS confirmation, secure session
  relay.py             /relay token-gated frame forwarder
  file_manager.py      chunked reading, safe names, .part files, publishing
  peer_transfer.py     one whole encrypted transfer
  transport.py         direct TCP and relay transports, path selection
  diagnostics.py       connectivity probe (unencrypted)
  cli.py               the `pyvault` command
  web_files.py, web/   the website: page, styles, JavaScript client
  vercel_app.py        the same service for Vercel (started by app.py)
  stats.py             anonymous session statistics in MongoDB
scripts/               start the website and a local MongoDB
tests/                 unit tests, whole transfers, and the real commands on pseudo-terminals
benchmarks/            peak memory and speed of real processes
docs/                  design, protocol, threat model, decisions, guides
```

## Documentation

| Document | What's in it |
|---|---|
| [docs/CODE_WALKTHROUGH.md](docs/CODE_WALKTHROUGH.md) | **Start here:** beginner-friendly, file-by-file explanation of the code |
| [docs/DEVELOPMENT_LOG.md](docs/DEVELOPMENT_LOG.md) | What was built, when, why, and how it was verified |
| [docs/architecture.md](docs/architecture.md) | Components, trust boundaries, sequence diagrams |
| [docs/web_guide.md](docs/web_guide.md) | The website: run it, what it stores, its limits |
| [docs/protocol.md](docs/protocol.md) | Wire protocol v2 specification |
| [docs/threat_model.md](docs/threat_model.md) | Attackers, assets and mitigations |
| [docs/decisions/](docs/decisions/) | Architecture decision records |
| [docs/security_review.md](docs/security_review.md) | AI security reviews: findings, fixes, accepted risks |
| [docs/test_results.md](docs/test_results.md) | Every recorded test and measurement, and what was not run |
| [docs/cahier_des_charges_fr.md](docs/cahier_des_charges_fr.md) | Project specification (French), [English version](docs/cahier_des_charges_en.md) |
| [docs/guide_utilisateur_fr.md](docs/guide_utilisateur_fr.md) | User guide (French), [English version](docs/guide_utilisateur_en.md) |
| [docs/soutenance_fr.md](docs/soutenance_fr.md) | Defence guide: plan, demo, likely questions (French) |
| [docs/demo.md](docs/demo.md) | Two-network demo runbook |
| [docs/status.md](docs/status.md) | Current status and open risks |
| [docs/costs.md](docs/costs.md) | Why it costs nothing to run |

## Security design (summary)

- Only standard primitives from `cryptography`: X25519, HKDF-SHA256, AES-256-GCM, HMAC.
- No plaintext fallback and no "skip verification" option; relay fallback only before the
  handshake starts.
- Every read is bounded and has a deadline; lengths are validated before a body is read.
- Signaling carries no handshake bytes, file names, sizes, hashes or keys.

This is an academic project and has not had a professional security audit.

## License

MIT (declared in `pyproject.toml`).
