# Cost sheet (target: 0 MAD)

Checked 21 Dec 2026; website rows added 1 Jan 2027. Hosted terms change, so recheck them on the day of use.

| Component | Essential? | Account / card | Quota or limit | Licence | Privacy implication | Fallback |
|---|---|---|---|---|---|---|
| CPython 3.11/3.12 | yes | none | — | PSF | local | — |
| cryptography | yes | none | — | Apache-2.0 / BSD | local | — |
| websockets | yes | none | — | BSD-3 | local | — |
| typer, rich | yes | none | — | MIT | local | argparse + plain print |
| pytest, pytest-asyncio, hypothesis | dev | none | — | MIT / Apache / MPL-2.0 | local | — |
| psutil | dev (benchmarks) | none | — | BSD-3 | local | /proc on Linux only |
| ruff, mypy, bandit, pip-audit | dev | none | pip-audit queries the PyPI/OSV vulnerability DB over the network | MIT / Apache | sends package names and versions only | run when online, otherwise record "not run" |
| uv | dev | none | — | MIT / Apache | downloads from PyPI | `python -m venv` + `pip install -e .` |
| Git (local) | yes | none | — | GPL-2.0 (tool only) | local | — |
| MongoDB Community 8.0 | optional (`--stats`) | none | this computer's disk | SSPL-1.0: free to use, source available, not an OSI open-source licence | local, 127.0.0.1 only; anonymous session statistics | website without `--stats` |
| PyMongo | optional (`--stats`) | none | — | Apache-2.0 | local | website without `--stats` |
| Funnel Display, Instrument Sans | website | none | — | OFL-1.1, texts included | served by us, no request to a font service | system fonts |
| Chrome, Node.js | website use, tests | none | — | proprietary, free of charge / MIT | local | tests are skipped without them |
| cloudflared Quick Tunnel | optional demo | **no account, no card** | no uptime guarantee; 200 in-flight requests; random hostname per run | Apache-2.0 client; the hosted capacity is free, not open source | Cloudflare terminates TLS, so it sees signaling JSON (room codes, tokens, candidates, access secret) plus ciphertext sizes and timing. It never sees keys or plaintext. | LAN demo + any earlier real evidence |
| Existing home Wi-Fi / campus Wi-Fi | demo | existing | whatever is included today | — | the provider sees IP metadata | the other network |
| Phone hotspot | optional | existing plan only | **no new data charges**; small fixture only | — | carrier sees metadata | skip |
| GitHub private repo | optional | existing account | free plan; Actions not used | — | code leaves the machine | local Git + zip |
| Claude (this assistant) | dev aid | existing plan | counts against your plan's usage, no extra money | — | code shared with the assistant | — |

Never used: paid VPS, domain, cloud credits, paid APIs, Docker, metered overage, trials.
