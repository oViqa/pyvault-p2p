# ADR-004: Two-network demo through a Cloudflare Quick Tunnel

Date: 21 Dec 2026. Status: accepted (permitted by Hiba, by accepting the defaults on 21 Dec
2026). Use is limited to short test sessions, and each tunnel is opened only with her
go-ahead at that moment.

**Decision.** The origin stays bound to 127.0.0.1, `--public-demo` is required (access secret,
64 MiB relay cap, 2 sessions), only a small synthetic or non-sensitive fixture is used, and the
tunnel is stopped right after the test. The cloudflared binary is not bundled.
**Fallback.** A LAN direct + forced-relay demo, with cross-network delivery marked unverified.
