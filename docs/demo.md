# Two-network test: probe, then a real transfer

Run on 1 January 2027. Results: [test_results.md](test_results.md#two-network-test).

**The probe (step 3) is connectivity evidence only.** It sends random filler frames that are **not
encrypted**, and the peer echoes them back. It proves pairing plus a live path between two
networks, not secure transfer. Never use it with real data.

Roles: **computer A** runs the service, the tunnel and the probe host. **Computer B** is on a
different network and runs the probe join. You'll need two terminals on A and one on B.

## 0. Install (both computers, free)

1. Install Python 3.12 and `uv` (https://docs.astral.sh/uv/getting-started/installation/).
2. Unzip `pyvault-p2p.zip`, then in that folder run `uv sync --locked`.
3. Check the install: `uv run pyvault --version` should print `pyvault 0.1.0`.

Only on computer A, install cloudflared (free, no account):

* Windows PowerShell: `winget install --id Cloudflare.cloudflared`
* Linux (Debian/Ubuntu): download `cloudflared-linux-amd64.deb` from
  https://github.com/cloudflare/cloudflared/releases/latest , then run
  `sudo dpkg -i cloudflared-linux-amd64.deb`

## 1. Create a demo access secret (computer A)

```
uv run python -c "import secrets; print(secrets.token_urlsafe(24))"
```

Pass it to B privately (in person, or in a private message you delete afterwards). Keep it out
of screenshots, and don't type it into commands. Both sides paste it at a hidden prompt.

## 2. Start the service and the tunnel (computer A)

Terminal 1:

```
uv run pyvault serve --public-demo --behind-cloudflare
```

Paste the secret when asked. The service listens on 127.0.0.1:8765 only.

Terminal 2:

```
cloudflared tunnel --url http://127.0.0.1:8765
```

Copy the `https://<random>.trycloudflare.com` address it prints. **Your server URL is the
same address with `wss://` instead of `https://`.** Check it from either computer:

* Linux: `curl https://<random>.trycloudflare.com/healthz`
* PowerShell: `Invoke-WebRequest https://<random>.trycloudflare.com/healthz`

The answer should be `ok`.

## 3. Run the probe

Computer A (a third terminal):

```
uv run pyvault probe host --server wss://<random>.trycloudflare.com --transport relay --access-prompt
```

It prints `Room code: 123-456`. Read the code to B.

Computer B:

```
uv run pyvault probe join 123-456 --server wss://<random>.trycloudflare.com --transport relay --access-prompt
```

Both sides should print `PROBE OK path=relay ... sha256=<same 16 hex characters>`.

## 4. Send a real file (only after PROBE OK)

Use a harmless test file of **at most 50 MB**: `--public-demo` cuts a session at 64 MiB or after
30 minutes.

```
A: uv run pyvault send demo.bin --server wss://<random>.trycloudflare.com --transport relay --access-prompt
B: uv run pyvault receive 123-456 --server wss://<random>.trycloudflare.com --transport relay --access-prompt
```

Call each other. B reads the safety code aloud, A types it, then B answers `y`, within 90 s. A prints
`SENT`, B prints `RECEIVED` with the same SHA-256, and the file is in B's `received` folder. After
100 % A may wait up to 3 minutes for B's answer on a slow connection: this is normal.

Then swap: B sends and A receives. The service and the tunnel stay on A.

## 5. Record and clean up

* Write down the date and time, the OS of each computer, both network types (for example "A:
  home Wi-Fi, B: campus Wi-Fi"), the two PROBE OK lines, the SENT and RECEIVED lines and the elapsed time. Leave the tunnel
  hostname and the secret out of the notes.
* Copy this table and fill it in:

  | Item | Computer A | Computer B |
  |---|---|---|
  | Date and time | | |
  | OS and Python version | | |
  | Network type (home, campus, phone) | | |
  | PROBE line | | |
  | Both safety codes identical? Compared how? | | |
  | File size, A → B, result and time | | |
  | File size, B → A, result and time | | |
  | One refusal (`n`): exit codes of both sides | | |

* Stop the tunnel (Ctrl+C in terminal 2), then stop the service (Ctrl+C in terminal 1). The
  tunnel URL stops working immediately.

## Troubleshooting

| Symptom | Likely cause | Try |
|---|---|---|
| `server URL must start with ws:// or wss://` | the URL still starts with `https://` | replace `https://` with `wss://` |
| `cannot reach rendezvous service` | wrong URL, tunnel stopped, campus blocks trycloudflare.com | recheck the URL; run the /healthz check; try another network |
| `rendezvous refused: access_denied` | secrets differ | paste again; regenerate if unsure |
| `rendezvous refused: room_unavailable` | typo, code already used, or more than 120 s passed | start a new `probe host` |
| `rendezvous refused: rate_limited` | more than 10 rooms in a minute | wait 1 minute |
| `relay did not pair both peers` | the other side never connected within 60 s | rerun both quickly |
| `relay connection closed` after about 64 MiB | the public-demo cap | use a smaller file |
| Windows Firewall prompt | Python opened a listener | "Cancel" is fine for relay tests |

## Optional: direct path on one LAN (same Wi-Fi)

Signaling still goes through the tunnel (wss). Only the probe data goes over the LAN. On A,
find the LAN IP (`ipconfig` / `ip -4 addr`), for example `192.168.1.20`:

```
A: uv run pyvault probe host --server wss://<random>.trycloudflare.com --transport direct --bind 192.168.1.20 --access-prompt
B: uv run pyvault probe join 123-456 --server wss://<random>.trycloudflare.com --transport direct --allow-direct-net 192.168.1.0/24 --access-prompt
```

Windows will ask to allow Python on private networks for A's listener. Allow it for private
networks only. If Wi-Fi client isolation is on, this fails with `no permitted direct candidate
was reachable`. That is the expected NAT/isolation result, so use `--transport auto` to see
the relay fallback instead.
