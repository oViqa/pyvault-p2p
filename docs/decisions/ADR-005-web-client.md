# ADR-005: A browser client and anonymous statistics

Date: 1 Jan 2027. Status: accepted by Hiba (1 Jan 2027). Not reviewed by anyone outside the project.

**Context.** People should be able to use PyVaultP2P without installing it, and the project needs a
real database. The comparison of the options is in [web_interface_plan.md](../web_interface_plan.md).

**Decision 1: the browser is an endpoint.** JavaScript modules in `src/pyvault/web/` implement
wire v2 with the browser's Web Crypto. Nothing changed in the protocol, so browsers and the command line
work together. The Python service only pairs and relays, as before. Encrypting on the server was
rejected: it would no longer be end-to-end.

* No framework, no build step and no third-party script: the code that runs is the code in the repo.
* Only the exact origins given at start may connect. Without `--web`, web pages are still refused.
* One file, at most 50 MiB. Browsers cannot slow down a WebSocket sender, and Web Crypto hashes
  only complete data, so the file is kept in memory until it is verified.
* `OK` from a browser means "complete and verified", not "saved to disk": a page cannot know that.

**Decision 2: MongoDB for anonymous statistics only.** Written by the service, not by the page: a page
could send false numbers. Off by default. Fields and limits: [web_guide.md](../web_guide.md).
The service's database user has `readWrite` on one database and cannot change the collection's rules.

**Consequences.**
* Whoever delivers the page becomes trusted ([threat_model.md](../threat_model.md)). This is the
  main weakness of the website, and comparing safety codes does not remove it.
* There are now two implementations of security-critical code. Shared test vectors, a shared list of
  file names and tests with a real Chrome keep them together.
* A browser never uses the direct path, so its transfers always use the relay.

## Update, 1 Jan 2027: a hosted copy on Vercel

Hiba asked for a permanent address. The free plan of Vercel runs Python functions that accept WebSockets, so the whole
service runs there through a small ASGI adapter (`src/pyvault/vercel_app.py`). Rooms, tokens, limits and pages are
the same code. No dependency was added to the product; `uvicorn` is used only by the tests.

Accepted consequences: Vercel can change the page (threat model) and a connection lasts at most 300 s. When several
instances run, a client connects again until it reaches the one that knows its room ([protocol.md](../protocol.md) §5). A
shared store such as Redis would avoid that, but it would hold room codes and relay tokens outside the process. An access secret stays mandatory, as for every public service.
