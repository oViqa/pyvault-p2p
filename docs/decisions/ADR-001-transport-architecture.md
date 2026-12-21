# ADR-001: Direct TCP first, live WebSocket relay as fallback, one service process

Date: 21 Dec 2026. Status: accepted (architecture approved by Hiba on 21 Dec 2026).

**Context.** Two users on different home or campus networks are usually both behind NAT or
CGNAT. Port forwarding, router changes and paid TURN servers are all excluded, and so is any
paid hosting.

**Options.** (a) Direct TCP only. (b) UDP hole punching. (c) Direct TCP when reachable, plus a
self-hosted WSS relay exposed through a free temporary tunnel. (d) A third-party P2P service.

**Decision.** (c). One `pyvault serve` process hosts `/signal` and `/relay` on one port, so a
single Quick Tunnel exposes both. The receiver tries allowed direct candidates for 5 s and
otherwise uses the relay. Both paths carry identical v2 frames.

**Cost.** 0 MAD. **Consequences.** Cross-network transfers will almost always be relayed. The
relay operator (us) and the tunnel provider are untrusted, so end-to-end security must come
from the handshake. UDP hole punching cannot give us TCP and is deferred (see README).
