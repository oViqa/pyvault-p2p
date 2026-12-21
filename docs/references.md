# References

Accessed 21 Dec 2026 unless noted. A standard describes a design; it is not evidence that our
code conforms to it.

| Reference | Sections | Supports |
|---|---|---|
| RFC 7748, Elliptic Curves for Security (X25519) https://www.rfc-editor.org/rfc/rfc7748.html | §5, §6.1 (all-zero check) | key exchange, ADR-003 |
| RFC 5869, HKDF https://www.rfc-editor.org/rfc/rfc5869.html | §2, §3.1 (salt), §3.2 (info) | key schedule |
| NIST SP 800-38D, GCM | §8.2.1 deterministic nonce construction, §8.3 invocation limit | records, counters |
| RFC 6189, ZRTP https://www.rfc-editor.org/rfc/rfc6189.html | §4.4.1.1 hash commitment, §7 SAS | commit-then-reveal rationale |
| Bluetooth Core Specification v5.x: LE Secure Connections pairing (Vol 3, Part H) and the crypto toolbox functions f4, f5, f6, g2. Exact section numbers to be checked against the current PDF before citing in the report. | Numeric Comparison | ADR-003 basis |
| Y. Lindell, "Comparison-Based Key Exchange and the Security of the Numeric Comparison Mode in Bluetooth v2.1", CT-RSA 2009, LNCS 5473 https://link.springer.com/chapter/10.1007/978-3-642-00862-7_5 | whole paper | security analysis of the structure we adapt |
| S. Vaudenay, "Secure Communications over Insecure Channels Based on Short Authenticated Strings", CRYPTO 2005 | SAS-based authentication | background |
| RFC 5128, P2P across NATs https://www.rfc-editor.org/rfc/rfc5128.html | §3, §4 (TCP) | why direct often fails, ADR-001 |
| cryptography: X25519, HKDF, AESGCM https://cryptography.io/en/stable/ (installed 51.0.1) | hazmat APIs | implementation |
| Python asyncio streams https://docs.python.org/3/library/asyncio-stream.html | readexactly, drain; Server.wait_closed changed in 3.12 | framing, listener fix |
| websockets 17.4 docs, memory and buffers https://websockets.readthedocs.io/en/stable/topics/memory.html | max_size, max_queue, write_limit, compression | relay limits |
| Cloudflare Quick Tunnels https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/ (page dated 21 Dec 2026) | limitations: no uptime guarantee, 200 in-flight requests, random hostname | ADR-004, costs |
| Cloudflare WebSockets https://developers.cloudflare.com/network/websockets/ | WebSocket proxying | ADR-004 (to recheck on test day) |
| Claude Code subagents https://code.claude.com/docs/en/sub-agents (fetched 21 Dec) | frontmatter: name, description, tools, disallowedTools, model | .claude/agents |
| Claude Code skills https://code.claude.com/docs/en/skills (fetched 21 Dec) | frontmatter: name, description, when_to_use, allowed-tools | .claude/skills |
