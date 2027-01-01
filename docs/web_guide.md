# The website: guide

Send one file between two browsers, or between a browser and the command line. Nobody needs an
account, and the encryption is the same as in the command line (wire v2).

## Run it on this computer

MongoDB must be installed once. `scripts/mongo_local.py` looks for `mongod` in the PATH, then in
`~/.local/opt/mongodb-linux-*/bin`. To install it there without administrator rights, download the
"tgz" for your system from <https://www.mongodb.com/try/download/community>, check its SHA-256 and
unpack it in `~/.local/opt`.

```bash
uv sync --locked --group dev
scripts/web_demo.sh            # starts MongoDB and the website
```

Open <http://localhost:8765/> in **two windows**. Send in one, receive in the other. Ctrl+C stops the
website, and `uv run python scripts/mongo_local.py stop` stops the database.

Without a database: `uv run pyvault serve --web`.

## Run it between two computers

```bash
scripts/web_demo.sh tunnel     # needs cloudflared
```

1. The script prints an `https://….trycloudflare.com` address. Open it on both computers.
2. Both people type the access secret (the `PYVAULT_DEMO_SECRET` line in `.env`). Share it privately.
3. The receiver reads the safety code **aloud** and the sender types it. Do not use the chat where you shared the room code.
4. Press Ctrl+C right after the test. The address changes every time.

The page then travels through Cloudflare, so for that test Cloudflare is trusted to deliver it
unchanged. See [threat_model.md](threat_model.md#the-website-changes-who-must-be-trusted).

A browser can also exchange with the command line:
`pyvault receive 739-412 --server wss://….trycloudflare.com --access-prompt`.

## What a browser needs

Chrome or Edge 133, Firefox 130, Safari 17, or newer, on `https://` or on this computer. Only
Chrome has been tested. Files: one at a time, up to 50 MiB.

## What MongoDB stores

One document per session that went through the relay, for 90 days:

```json
{"_id": "<random>", "day": "2027-01-01", "outcome": "finished", "size": "10_to_50_mib", "seconds": 3}
```

* `finished`: a result record went through. The result is encrypted, so this does **not** mean
  "verified". `stopped`: someone refused, cancelled or left. `cut`: a limit or invalid data.
* The database refuses any other field. There is no name, file, hash, code, address or exact time.
* If MongoDB stops, transfers continue and the page says that statistics are unavailable.

## A permanent address (not done)

Nothing here is deployed permanently. It would need:

* a small server that stays on, with a reverse proxy for HTTPS, for example Caddy, in front of
  `pyvault serve --public-demo --web --web-origin https://your.domain --stats`. The service listens
  on 127.0.0.1, so the proxy must run on the same machine and pass WebSockets;
* `PYVAULT_MONGO_URI` for a database that the server can reach, for example MongoDB Atlas
  (`mongodb+srv://` addresses are accepted, but this was not tested);
* **one** instance only: rooms are kept in memory;
* somebody who pays for the traffic, because every browser transfer uses the relay.

Behind a proxy all visitors share one address, so the limits (10 rooms and 20 joins per minute)
apply to everybody together.
