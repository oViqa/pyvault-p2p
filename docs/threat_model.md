# Threat model (academic prototype)

Written on 21 Dec 2026, before the handshake implementation, as required by the spec. Every
"Evidence" entry points to a test that exists, or is marked *planned* with its target date.

## Assets

1. File contents and metadata (name, size, digest).
2. Session secrets: X25519 private keys, shared secret Z, k_s2r and k_r2s. The SAS is **not** a
   secret: anyone who sees the handshake can compute it (`test_what_the_relay_can_and_cannot_see`).
   Its protection is the commitment order and an authentic comparison. It is still never logged.
3. The integrity of the received file and of the output directory.
4. Availability of the small rendezvous/relay service during a demo.
5. The user's privacy in local history: no names, digests, paths, codes, SAS, IPs or tokens are stored (`test_history_holds_nothing_private`).

## Trust boundaries

```
[Sender process] ─┬─ signaling (ws/wss) ─▶ [Rendezvous] ◀─ signaling ─┬─ [Receiver process]
                  ├─ TCP (direct) ───────────────────────────────────┤
                  └─ wss ─▶ [Tunnel/TLS terminator] ─▶ [Relay] ◀──────┘
   trusted endpoint          untrusted network + untrusted services           trusted endpoint
Human channel (in person or by phone): the users compare the SAS. Assumed authentic.
```

## Adversaries and what each can see or do

| Adversary | Sees | Can do | Mitigation | Evidence | Residual risk |
|---|---|---|---|---|---|
| Passive network observer | IPs, ports, timing, frame sizes, total volume ≈ file size | record traffic | AES-256-GCM records; metadata is encrypted | `test_crypto` | traffic analysis reveals approximate size and timing |
| Active network attacker (MITM) | as above | modify, drop, replay, reorder, inject, substitute keys | commit-then-reveal SAS; AEAD with exact counters; TH in AAD | `test_handshake`, `test_crypto`, `test_security` | two codes can match by coincidence, since there are 10^6 values; no bound is claimed for our adaptation |
| Malicious rendezvous | room codes, caps, candidates, relay tokens, client IPs | pair the wrong peers, swap candidates, DoS | SAS does not trust the server; candidate allow-list, loopback only with a local server; direct-only mode refuses a relay path; server texts checked before display; no keys in signaling | `test_signaling`, `test_transport` | DoS, including a ping flood against a client; learns who talks to whom and when |
| Malicious relay / tunnel (Cloudflare) | public keys, commitment, nonces, ciphertext sizes, timing, IPs | same as active MITM | same as MITM; outer TLS is not relied on for end-to-end security | `test_relay` + handshake tests | as MITM |
| Unintended room joiner (guessed or stolen code) | its own session | join first | one-time code, 300 s, rate limits, SAS mismatch | `test_signaling` | gets the room if faster, but cannot pass SAS without the user's "y" |
| Malicious authenticated peer | everything it is sent | send oversized, lying or malformed metadata, a wrong digest or a hostile file name | strict metadata validation, size caps, disk preflight, safe basename, no auto-open | `test_transfer` (hostile names, metadata, sizes, order, digest) | can still send a harmful but well-formed file, and one large enough (up to 64 GiB) to nearly fill the disk: the size is shown and Ctrl+C deletes the partial file |
| Local filesystem hazards | — | symlink redirection, name collisions, races | exclusive `.part` in the trusted dir, no-clobber publish | `test_file_manager` | a `.part` file stays after a power cut, SIGKILL, or closing the window on Windows; the output folder must not be shared with other users; on Windows, files get the folder's permissions and no "downloaded from the internet" mark; no secure erasure |

## Message-level threats

| Threat | Control |
|---|---|
| modification / bit flip | GCM tag. InvalidTag closes the session. |
| duplicate / replay | Exact expected `seq`, checked before decrypting. Keys are per session. |
| truncation | TRANSFER_DONE carries size and chunk count. A missing final record means failure and the `.part` is deleted. |
| reordering / gaps | Exact counter. Type-state table. |
| delay / stall | Deadlines on every read and send, on closing and on the SAS prompt. |
| disconnect mid-transfer | Session terminated. No resumption. No partial output. |
| reflection | Role byte checked. Direction constants differ, so the nonces differ per direction. |
| downgrade | No negotiation. Version and suite are in TH, which is part of the AAD. |
| memory exhaustion | Length validated before the read. Bounded queues (websockets max_queue = 4). One chunk in flight. The service cuts a connection with more than 262 260 bytes of unread output (`test_ping_flood_cannot_grow_the_write_buffer`). |
| disk exhaustion | Free-space preflight with a margin. A disk-full error deletes the `.part`. |
| abuse of a public demo | Access secret in the first message, 64 MiB and 30 min per relay session, 2 sessions, rate limits, only listed browser origins, short tunnel lifetime. Guessing the secret is prevented by its length (20 characters or more), not by the limiter. |

## The website changes who must be trusted

Added on 1 Jan 2027 (ADR-005). With the command line, each person installs the code once. With the
website, **the host sends the code at every visit**.

| | Command line | Website on this computer | Website through a tunnel or a host |
|---|---|---|---|
| Who supplies the code | you | you | the host, and whoever ends TLS in front of it |
| Can the service read files or fake the code? | no | no | **yes, by changing the page** |

Comparing safety codes finds somebody in the *middle*. A dishonest page is at the *end*: it can show
matching codes and still leak the file. HTTPS does not help if the host or the tunnel is the
attacker. Visitors have no practical way to check the page. The page says this openly.

| Threat to the website | Control | Evidence | Residual risk |
|---|---|---|---|
| Changed JavaScript from the host or tunnel | run it on your own computer, or use the command line | none | **not solved for a hosted page** |
| Script injection through a file name or an error | `textContent` only, strict CSP, Trusted Types, no inline code | `test_page_has_no_inline_code_and_no_html_sinks` | a bug in our own code |
| Another website uses the service | exact origin list | `test_only_the_exact_origin_may_connect` | programs outside a browser can send any origin |
| Reading server files through a URL | fixed dictionary of paths | `test_only_listed_paths_exist` | none known |
| Approval by accident or without comparing | answers inactive for 0.9 s, no default button; the sender types the code that the receiver reads aloud and never sees it | `test_an_early_enter_key_does_not_approve`, `test_a_wrong_safety_code_never_sends` | a receiver who says "it matches" without listening |
| Memory exhaustion in the tab | 50 MiB limit on announced and received data, bounded inbox | `exchange.test.mjs`, `test_too_large_files` | the tab can be closed by the browser |
| Plaintext left behind | memory only, no browser storage | `test_page_has_no_inline_code_and_no_html_sinks` | swap, crash reports, the browser's download folder |
| Statistics identify someone | day, outcome, size range and seconds only, refused otherwise | `test_record_totals_and_database_rules` | with very few sessions, somebody who knows the day could guess who it was |

**On Vercel** (`src/pyvault/vercel_app.py`): Vercel hosts the page and ends TLS, so it is in the third column
above: it must be trusted not to change the page. It also sees visitors' addresses and, like any relay, sizes and times.
An access secret is required. Rooms live in the memory of one instance. Vercel can run several: then a client connects again, a limited
number of times, until it reaches the one that knows its room.
For that, each address may make 120 joins per minute and instance there, not 20. A lucky guess still needs the access secret and then
fails at the safety code. A connection ends after at most 300 s, so a room there lives 290 s.

Lost in a browser, compared with the command line: private file permissions, flushing to disk, the
guarantee of never overwriting (the browser decides), and the direct path.

## Assumptions

* Both endpoints run unmodified code on uncompromised machines.
* The users really compare all six digits over an authentic channel and answer honestly.
* The OS CSPRNG (`secrets`, `os.urandom`) and the `cryptography` library are correct.

## Out of scope

Endpoint malware, coerced acceptance, a compromised comparison channel, anonymity, full
traffic-analysis resistance, guaranteed availability, persistent identities, and secure
erasure of Python memory (references are dropped promptly, but erasure is not guaranteed).
