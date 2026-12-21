---
name: network-programming
description: Use for TCP, WebSocket, rendezvous room lifecycle, relay or NAT-traversal changes in PyVaultP2P.
---
1. Update the sequence diagram in docs/architecture.md and the limits in docs/protocol.md §5–6.
2. Every await on the network needs a deadline, and every queue a bound. Use compression=None.
3. Cleanup paths: rooms, tokens, listeners (never await Server.wait_closed while a session is using an accepted socket), tasks.
4. Tests run on 127.0.0.1 with port 0 and use ServerLimits with small timeouts.
5. Real two-network tests follow docs/demo.md, need Hiba's go-ahead for the tunnel, and use only synthetic data.
Pitfalls: trusting candidate IPs from signaling; falling back after the handshake; assuming the WebSocket source port is the TCP listener.
