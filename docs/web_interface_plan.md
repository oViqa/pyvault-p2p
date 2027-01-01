# PyVaultP2P on the web: feasibility, recommendation and plan

Draft of 1 Jan 2027, kept as design history. What was built and decided: [ADR-005](decisions/ADR-005-web-client.md).

**Labels.** [FACT] read in the source, or measured. [INFERENCE] follows from the facts but is not demonstrated. [VERIFY ✓] checked in official documentation on 1 Jan 2027, links in §13. [PROPOSAL] my recommendation. [UNKNOWN] not established.

Two things changed compared with your prompt:

1. The prompt assumed that I could not see the code. I could, so I read it. Statements about modules come from the source.
2. Two [INFERENCE] items in your specification were tested in throwaway scripts outside the repo (§13.2). Your project rule is "never claim evidence that was not produced in this repo", so treat these results as a reason to go ahead, not as project evidence. Milestones 1 and 4 reproduce them inside the repo.

---

## 13.1 Questions and provisional assumptions

### Questions

1. **Budget.** `CLAUDE.md` and `docs/costs.md` still say 0 MAD, with no trials, VPS, domain or Docker. Does that apply to the web version?
2. **Deadline and purpose.** `CLAUDE.md` gives 30 Dec 2026 as the deadline, which has passed, and `docs/status.md` says the final archive is still to be made. Has the project been submitted? Is the web version part of the graded work, a portfolio piece, or meant for real users?
3. **Deployment.** A public website, a private online demo that runs while you present, or an interface only on your own computer?
4. **CLI compatibility.** Must browser and command line exchange files in both directions?
5. **Files and devices.** What is the largest file you need? Are phones required, or a bonus?
6. **JavaScript.** How comfortable are you with it? Any framework preference?
7. **End-to-end encryption.** Must it stay real between the two devices? (Assumed yes.) Is it acceptable that website users must trust whoever delivers the page? See §13.9: this is the central question.
8. **Protocol.** Must wire v2 stay byte-for-byte identical? (Assumed yes. I found no reason to change it for a first version.)
9. **Visual reference.** Your design brief mentions an *attached* palette image. I received only the colour codes. Is there an image?

Questions that can wait: language of the interface (French or English), logo, name of the public address.

### Assumptions used below

| # | Assumption | Influence on the decision |
|---|---|---|
| A1 | End-to-end encryption and the human code comparison are kept | **Very high**: eliminates Option C |
| A2 | Two people should be able to use it without installing Python | **Very high**: this is what separates A from B |
| A3 | Zero cost | High: limits hosting to a demonstration or to small volumes |
| A4 | Wire v2 is unchanged and the CLI keeps working | High: favours A over D |
| A5 | 50 MiB is enough for a first version | Medium: allows a much simpler receiver |
| A6 | Desktop first, phones tested afterwards | Medium |
| A7 | You are new to JavaScript and must be able to defend every line | Medium: no framework, no build step |

---

## 13.2 Understanding the existing architecture

```
 SENDER COMPUTER                    SERVICE (pyvault serve)               RECEIVER COMPUTER
 ┌────────────────────┐            ┌────────────────────────┐            ┌────────────────────┐
 │ cli.py             │            │ signaling_server.py    │            │ cli.py             │
 │ peer_transfer.py   │◀─/signal──▶│  rooms, rate limits    │◀─/signal──▶│ peer_transfer.py   │
 │ handshake.py       │            │  /healthz              │            │ handshake.py       │
 │ crypto_engine.py   │◀─/relay───▶│ relay.py               │◀─/relay───▶│ crypto_engine.py   │
 │ file_manager.py    │  encrypted │  forwards frames,      │  encrypted │ file_manager.py    │
 │ KEYS + PLAINTEXT   │            │  has no keys           │            │ KEYS + PLAINTEXT   │
 └─────────┬──────────┘            └────────────────────────┘            └─────────┬──────────┘
           └───────────────────── direct TCP (when reachable) ─────────────────────┘
                 The two people compare the safety code by voice or in person
```

Your program has two halves. The **endpoints** hold keys and files. The **service** introduces them and forwards sealed records. A browser can only replace an endpoint, so the question is how much of the endpoint must be rewritten.

| Part | Status for a browser |
|---|---|
| `signaling_server.py`, `relay.py` | [FACT] Reusable as they are, apart from the Origin rule and page delivery |
| `/signal` messages, wire v2 frames | [FACT] Language-neutral. They are the contract between Python and JavaScript |
| `protocol.py`, `crypto_engine.py`, `handshake.py`, `peer_transfer.py`, `signaling_client.py`, `RelayTransport` | Logic is independent of the CLI, but the code is Python: needs a **compatible reimplementation** |
| `file_manager.py` | Tied to the filesystem (`Path`, `os.link`, `fsync`): needs a **new design** in a browser. Only the name rules carry over |
| `TcpTransport`, direct mode | Not possible in an ordinary web page (§13.3) |
| `cli.py`, `history.py`, `diagnostics.py` | Stay CLI-only |

### What I measured on 1 Jan 2027

Headless Chrome 158 on your WSL2 machine, over loopback. Scripts kept outside the repo.

| Test | Result |
|---|---|
| Your vectors in Chrome: pk_S, pk_R, Z, C_R, TH, SAS, k_s2r, k_r2s, both frames | [FACT] All identical |
| Chrome ↔ **unmodified Python engine**, real signaling and relay, both directions, 0, 65 537 and 5 242 880 bytes | [FACT] 6 of 6: same safety code, same SHA-256, status OK |
| Service with an allow-list of origins | [FACT] CLI accepted, listed site accepted, other sites and `null` refused with 403 |
| All-zero X25519 public key | [FACT] Chrome rejects it by itself. Keep your own check anyway |
| Encrypting 100 MiB in 64 KiB records, one at a time | [FACT] About 0.5 s. Encryption will not be the bottleneck |

**What this does not show:** Firefox, Safari, phones, a tunnel, two machines, hostile input, or cancellation. The test script approved the code automatically, had no interface, and only the allow-list parameter of the server was changed at run time.

### Corrections to the specification

- [FACT] `--public-demo` **refuses any address except loopback** (`cli.py`, `serve`). That suits a tunnel but blocks it on a cloud host, which must listen on an external interface.
- [FACT] The relay byte cap counts frames in **both directions**. A file of exactly 64 MiB needs 67,138,560 bytes of chunk frames and exceeds the 67,108,864 cap. The practical limit is just under 64 MiB.
- [FACT] `exceptions.py` also exists and is missing from your module list.

---

## 13.3 Feasibility comparison

**A** browser client speaking wire v2. **B** local web interface on the Python engine. **C** remote Python does the encryption. **D** WebRTC. **E** [PROPOSAL] the files of A, but delivered from the user's own computer by the installed package.

| Criterion | A | B | C | D | E |
|---|---|---|---|---|---|
| Difficulty | Medium | Medium | Low–medium | High | A, plus a small addition |
| Python reused | Service entirely | Nearly everything | Nearly everything | Signaling ideas only | As A |
| New code | JS endpoint + UI | Local API + its protection + UI | Upload/download + UI | JS endpoint + new signaling + ICE + UI | Local launcher |
| Installation | **None** | Both users | None | None | Users who want it |
| Browsers | Chrome/Edge 133, Firefox 130, Safari 17 or later | Any recent | Any | Wide | As A |
| Phones | Probable, untested | No, in practice | Yes | Probable, untested | No |
| Works with the CLI | **Yes, demonstrated** | Yes | Yes | No, CLI needs a new transport | Yes |
| End-to-end encryption | Yes, if the delivered page is honest | **Yes, unchanged** | **No** | As A | Yes |
| Safety-code check | Kept, same condition | Kept | Loses its meaning: it authenticates two servers | Can be kept | Kept |
| Change in trust | Page host joins the trusted parties | Local web surface added | Server sees everything | As A | Almost none |
| Direct peer-to-peer | No | **Yes** | No | Often, never guaranteed | No |
| Needs the relay | Always | Only as fallback | Always | TURN as fallback | Always |
| Server sees plaintext | No, if the page is honest | No | **Yes** | No, if the page is honest | No |
| Server sees metadata | IP, timing, sizes | Same, less in direct mode | Everything, file names included | IP, timing; less if direct | As A |
| Large files | Needs extra work | **Yes, already tested to 2,100 MiB** | Limited by the server | Needs extra work | As A |
| Memory | Bounded by file cap at first | Under 50 MB engine | Server-side load | As A | As A |
| Hosting | Page + service | Service | Strong server | Page + signaling + TURN | Service |
| Possible costs | Relay bandwidth | Relay bandwidth | Storage + bandwidth | TURN bandwidth | Relay bandwidth |
| Main technical risk | Buffering, saving files | File picker gives no path; packaging | Cleanup, load | NAT variety, testing | Two delivery modes |
| Main security risk | Tampered page | Other sites calling the local service | Server compromise | As A | Local port |
| Academic value | **High**: interoperability and trust analysis | Good | Low | High but risky | High |
| Public product later | Good, with audit and paid relay | Weak: installation | Unacceptable here | Good | Good complement |

### Why some rows look this way

**Raw TCP.** [VERIFY ✓] Chrome's Direct Sockets API is documented for Isolated Web Apps, a special packaged type of app. Ordinary pages have HTTP, WebSocket and WebRTC. So **every transfer with a browser on either side uses the relay**, and the relay operator pays for the bandwidth.

**Option B is less simple than it looks.** [FACT] `SourceFile` opens a real path, but a browser file picker gives the page the content, not the path. You would need to stream the file from the page into Python, type paths by hand, or open a native dialog. In the send direction this is feasible without touching the engine's logic, because `_stream` uses only `name`, `size`, `read_chunk()` and `digest()`. And 127.0.0.1 is not protection: any website you visit can try to reach local ports. B needs a random per-launch token, plus strict `Host` and `Origin` checks. Chrome 142+ also adds a permission prompt for public sites that reach local addresses [VERIFY ✓], which is a helpful second layer but specific to some browsers.

**Option C** protects the file on the two network legs but the server reads it. It must not be called end-to-end encrypted.

**Option D** solves connectivity, not trust. WebRTC uses ICE (tries possible paths), STUN (discovers your public address) and TURN (a relay when nothing else works). Wire v2 frames could travel in a data channel, and the safety code could stay, since DTLS fingerprints pass through the untrusted signaling server. But [FACT] your signaling rejects unknown message types, so the protocol would need extending, and the CLI would need a WebRTC library. Cloudflare's TURN costs $0.05/GB when used alone [VERIFY ✓], so it does not remove relay costs.

---

## 13.4 Recommendation and minimum viable product

**[PROPOSAL] Choose Option A, and design it so that E is a small later addition.**

Why A:

- It is the only option that gives your stated ideal: open a page, no terminal, no installation.
- The largest risk, compatibility with your engine, has been tried and works.
- The service needs a very small change. The CLI needs none.
- It gives you something strong to defend: two independent implementations of one protocol that verify each other, and an honest analysis of what moving to the web does to trust.

What it costs you:

- **The page host becomes trusted.** Today a malicious service cannot read files. With A, whoever delivers the JavaScript can.
- A second implementation of security-critical code must be maintained.
- No direct mode, so all traffic uses the relay.

E answers the first point: the same files, installed from your package and opened from `127.0.0.1`, so no website chooses the code.

Why the others rank lower: B requires installation by both people; D costs the most work and breaks CLI compatibility; C loses the main property of the project.

| Your answer | New recommendation |
|---|---|
| "Only on my own computer" or "installing is fine" | B |
| "Files of several GB" | B, or A with the later large-file milestone |
| "The page host must never be trusted" | B or E |
| "Deadline within days" | Keep the CLI as the submission, show A as a prototype |

**Minimum version**

- Send and receive one file up to **50 MiB**, through the relay, browser ↔ browser and browser ↔ CLI.
- Room code, safety code, two explicit approvals, progress, SHA-256 check, save, cancel, clear errors.
- No runtime JavaScript dependency.
- Chrome or Edge, plus Firefox, on desktop.

**Why 50 MiB.** [VERIFY ✓] MDN states that the WebSocket API "has no way to apply backpressure" for incoming messages: if data arrives faster than the page handles it, memory grows. Wire v2 has no flow-control message either. With a 50 MiB cap, checked against the metadata before any chunk is accepted, the worst case is bounded by the file itself. It also fits under the public-demo relay cap.

**Later:** files over 50 MiB, phones, local delivery (E), French/English, several languages of error text. **Not planned:** accounts, file storage on the server, resuming, multiple files.

---

## 13.5 Proposed architecture

```
   ┌── TRUSTED: sender's device ──┐                          ┌─ TRUSTED: receiver's device ─┐
   │ Browser tab                  │                          │ Browser tab  (or the CLI)    │
   │  UI ─ session ─ Web Crypto   │                          │  UI ─ session ─ Web Crypto   │
   │  plaintext: selected file    │                          │  plaintext: memory, then the │
   │  keys: tab memory only       │                          │  file the user saves         │
   └──┬────────────▲──────────────┘                          └──────────────▲───────────┬───┘
      │            │ HTML/CSS/JS over HTTPS                                 │           │
      │            │  ══ must be honest ══                                  │           │
      │       ┌────┴────────────────────────────────────────────────────────┴───┐       │
      │       │ PAGE DELIVERY   conditionally trusted: see §13.9                │       │
      │       └─────────────────────────────────────────────────────────────────┘       │
      │ wss                                                                         wss │
   ┌──▼─────────────────────────────────────────────────────────────────────────────────▼───┐
   │ UNTRUSTED: tunnel  ──▶  pyvault serve:  /signal (pairing)  /relay (sealed records)     │
   │ no keys, no plaintext, no disk                                                         │
   └────────────────────────────────────────────────────────────────────────────────────────┘
          people compare the safety code by voice: the only channel the server cannot touch
```

Nothing is installed by users. You host the page and one service process. They can be the same process at first.

### Life of one transfer

1. The page loads and checks for a secure context and X25519. If missing, it says which browser version is needed.
2. **Sender** picks a file. The name and size are checked locally. Nothing is sent.
3. `register` → the page shows the room code and a 120 s countdown.
4. **Receiver** enters the code → `join` → `paired` → `path: relay`. Both open `/relay` and authenticate.
5. The handshake runs. Both pages show the **safety code** and the instruction to compare it by voice.
6. Each person approves or refuses, within 90 s. Only when **both** have approved is the metadata sent.
7. Receiver checks metadata: exact keys, name rules, size ≤ 50 MiB. It then shows the name and size.
8. Chunks flow. The sender pauses when `bufferedAmount` exceeds a limit.
9. `TRANSFER_DONE` → the receiver compares SHA-256. Only then does a Save button appear, and `OK` goes back.
10. Both pages drop the keys and show the result.

| Interruption | Behaviour |
|---|---|
| Code refused | Encrypted ABORT, both stop, no file name was revealed |
| Cancel | ABORT, sockets closed, chunks discarded |
| Tab closed or refreshed | Sockets close, the other side reports a lost connection. No resume |
| SHA-256 differs | `HASH_MISMATCH`, data discarded, Save never appears |
| Room expired, wrong code | Plain message and a way to start again |
| Result never arrives | Sender shows "sent, not confirmed: ask them", as `DeliveryUnconfirmedError` does today |

[PROPOSAL] One semantic difference: in the CLI, `OK` means the file is published on disk. In a browser the page cannot know whether the user finished saving. `OK` from a browser would mean "received completely and verified". Document this.

---

## 13.6 Technology selection

| Technology | Needed? | Reason |
|---|---|---|
| HTML, CSS, JavaScript modules | Yes | Seven states and one flow do not justify a framework. What you write is what runs, which also makes the page easier to inspect |
| Web Crypto | Yes | The browser's own X25519, HKDF, HMAC, SHA-256, AES-GCM |
| `websockets` (already installed) | Yes | [FACT] It already answers `/healthz` over HTTP in `process_request`, so it can also return a fixed set of files. No FastAPI or Flask needed |
| Instrument Sans, Funnel Display | Yes, for the design | [VERIFY ✓] Both OFL-1.1. Host the files yourself: no request to a font service |
| `node --test` | Development | Included in your Node 22. Tests the pure modules |
| TypeScript | Optional | Useful, but adds a build step. JSDoc comments give editor help without one |
| `@noble/hashes` 2.5.1 (MIT, no dependencies) | Only above 50 MiB | [VERIFY ✓] Web Crypto's `digest` needs all data at once; this library hashes in steps. Its documentation cites a Cure53 audit of **version 1.0.0 in 2022**, so the current version is not what was audited |
| React, Vue, GSAP, Three.js | No | The reference site uses GSAP. CSS and the browser's own animation API cover what we need |

### Browser compatibility

[VERIFY ✓] MDN browser-compat-data 8.1.14 (17 Dec 2026). "Current" is the release it listed.

| Feature | Chrome / Edge | Firefox | Safari (macOS, iOS) | Android Chrome |
|---|---|---|---|---|
| Current version | 159 | 162 | 27.3 | 159 |
| X25519 in Web Crypto | 133 | 130 | 17 | 133 |
| 64-bit integers (`setBigUint64`) | 67 / 79 | 68 | 15 | 67 |
| Private file storage (OPFS) | 86 | 111 | 15.2 | 109 |
| Direct write to OPFS from a worker | 102 | 111 | 15.2 | 109 |
| `showSaveFilePicker` | 86 | **No** | **No** | 132 |
| `WebSocketStream` (real backpressure) | 124 | **No** | **No** | 124 |
| `backdrop-filter` (glass effect) | 76 / 79 | 103 | 18 | 76 |

The dataset has no separate entry for HKDF, HMAC or AES-GCM. I confirmed them in Chrome 158 only. Web Crypto requires a **secure context**: HTTPS, `localhost` or `127.0.0.1`. A page opened as `http://192.168.x.x` will not work.

### Saving files

| Method | Support | Save only after verification | Use |
|---|---|---|---|
| Blob + download link | All | Yes: create the link after the check | **First version.** Name conflicts are handled by the browser |
| `showSaveFilePicker` | Chromium only | Yes, if called after the check | Optional improvement. The user can choose to replace a file |
| OPFS, then export | All, varying | Yes | Large files. Needs quota checks and cleanup at startup |

None reproduces your current `publish()` exactly: `fsync`, mode 0600 and a guaranteed no-overwrite are not available to a web page.

### Sequence numbers

JavaScript numbers are exact only up to 2^53. Use `view.setBigUint64(offset, BigInt(seq))`, which is big-endian by default, and compare the received value as a `BigInt`, before converting. Your limit of 2^20 + 16 records is far below the danger zone, but a hostile peer can send any 64-bit value.

---

## 13.7 Exact project changes

```
pyvault-p2p/
├── src/pyvault/
│   ├── signaling_server.py     MODIFY  origins, fixed page files
│   ├── cli.py                  MODIFY  two options on `serve`
│   ├── (every other module)    UNCHANGED
│   ├── web_files.py            NEW     loads page files once, sets security headers
│   └── web/                    NEW
│       ├── index.html  styles.css  fonts/
│       └── js/
│           ├── bytes.js        concat, integers, hex
│           ├── crypto.js       formulas of §6.3 and §6.4
│           ├── frames.js       encode and strict parsing
│           ├── signaling.js    /signal client
│           ├── relay.js        /relay transport, bounded queues
│           ├── session.js      handshake, confirmation, counters
│           ├── transfer.js     send and receive one file
│           ├── names.js        file name rules
│           ├── ui.js           states and accessibility
│           └── strands.js      background animation (optional at run time)
├── tests/
│   ├── test_signaling.py       EXTEND
│   ├── test_web_files.py       NEW
│   ├── test_browser_interop.py NEW     real browser ↔ Python engine
│   └── web/*.test.js           NEW     node --test
├── pyproject.toml              MODIFY  a `browser` pytest marker
└── docs/  threat_model.md, requirements.md  UPDATE;  decisions/ADR-005-web-client.md  NEW
```

### Modified Python files

**`signaling_server.py`** (pairing, rate limits, `/healthz`, process start)

- `start_server` and `run_forever` get two optional parameters: allowed web origins, and the prepared page files. Defaults reproduce today's behaviour.
- `origins=[None]` becomes `origins=[None, *web_origins]`. `None` means "no Origin header", which is what the CLI sends.
- `process_request` looks up the path in a **dictionary prepared at startup**. It never builds a filesystem path from a request, so path traversal cannot occur.
- Must not change: message formats, room logic, 404 for other paths, size limits, refusal of browsers by default.
- Tests: keep `test_browser_origin_is_refused` as it is. Add: listed origin accepted on both paths; similar-looking origins and `null` refused; page paths return 404 without the option.

**`cli.py`** (commands)

- `serve` gets `--web` (serve the page) and `--web-origin URL` (repeatable, must be `https://` or loopback).
- Must not change: every existing command, `--public-demo` rules, exit codes.

With a Quick Tunnel the address is random, so start the tunnel first, read the address, then start `serve --web --web-origin https://…`.

**What Origin does and does not do.** It stops *another website* from using your service through a visitor's browser. A script can send any Origin or none, so it is not authentication. The access secret and limits still matter.

No further source files are needed from you.

---

## 13.8 Step-by-step roadmap

Before starting: make the final CLI archive and tag it, so that the web work cannot affect the submission.

Every milestone ends with the complete existing test suite still passing, plus ruff, mypy and bandit.

| # | Objective and concepts | Files | How to test → expected result | Likely failures | Done when |
|---|---|---|---|---|---|
| 1 | **Crypto in a real browser.** Typed arrays, promises, secure context | `bytes.js`, `crypto.js` | Page on `localhost` prints each vector → all match in Chrome **and** Firefox | Importing raw private keys: wrap in PKCS#8; text not encoded to bytes | You can explain each formula and every line is PASS |
| 2 | **Frames.** DataView, big-endian, strict parsing | `frames.js` | `node --test` with both supplied frames, each size limit ±1, truncated input → accepted or refused exactly as `protocol.py` | Off by 4 on length; views that share a buffer | Same accept/refuse list in Python and JS |
| 3 | **Service opens to one website.** HTTP, Origin, CSP | `signaling_server.py`, `web_files.py`, `cli.py` | pytest → CLI works, listed origin works, others get 403 | Trailing slash in the origin; wrong MIME type for `.js` | New tests pass, default behaviour unchanged |
| 4 | **Pairing, relay, handshake.** State machines | `signaling.js`, `relay.js`, `session.js` | Browser ↔ Python engine → both safety codes equal | Messages arriving before a handler is attached; sending `leave` too early | Equal codes in both roles; altered commitment refused |
| 5 | **Safety-code screen.** Human factors, focus | `ui.js`, `session.js` | Approve/approve continues. Any refusal or 90 s timeout stops both → no metadata sent | Enter key from the previous screen approving by accident | Both approvals are required in a recorded test |
| 6 | **One-chunk file, then many.** File API, backpressure, cancellation | `transfer.js`, `names.js` | Sizes 0, 1, 65 535, 65 536, 65 537, 5 MiB, 50 MiB in both directions → SHA-256 equal | Not listening for an early refusal while sending; a cap checked too late | All sizes pass; over 50 MiB refused before data |
| 7 | **Verify, then save.** Blob URLs | `transfer.js`, `ui.js` | Altered digest → no Save button, sender sees the reason | URL not released; chunks kept after an error | Failure leaves no reference to the data |
| 8 | **Hostile and broken peers** | tests | Python peer sends bad names, counters, sizes, or disconnects → clean error, keys dropped | Errors swallowed in callbacks | Each case of `test_transfer.py` and `test_failures.py` that applies has a browser version |
| 9 | **Complete design** (§ Design direction) | `styles.css`, `strands.js`, `ui.js` | Keyboard only, screen reader, reduced motion, 360 px wide, performance recording during a transfer | Animation competing with the transfer | Checklist passes |
| 10 | **Browser ↔ browser, two networks** | docs | Two computers through a tunnel, two people comparing by voice | Campus network blocking the tunnel | Recorded in `test_results.md` |
| 11 | *Later:* large files with OPFS, worker, step-by-step hash | new | 1 GiB with measured memory | Quota, leftover files | Memory stays flat on supported browsers |

Milestone 11 cannot simply lift the cap. Without incoming backpressure, a slow disk still lets memory grow. Options are `WebSocketStream` on Chromium only, or a flow-control message, which is a **protocol change needing your approval**.

**Small example, milestone 6: outgoing backpressure**

```js
// ws.send() never waits: it only adds to a queue. So we watch the queue.
async function sendBounded(ws, frame, limit = 512 * 1024) {
  while (ws.bufferedAmount > limit) {
    if (ws.readyState !== WebSocket.OPEN) throw new Error("connection lost");
    await new Promise((r) => setTimeout(r, 5));
  }
  ws.send(frame);
}
```

The real version also needs your 60 s send deadline.

---

## 13.9 Security assessment

### The trust model changes

| | Today (CLI) | A, hosted page | E, page from the installed package |
|---|---|---|---|
| Who supplies the code that encrypts | You install it once | **The web host, on every visit** | You install it once |
| Who must be trusted | Two devices, two people | + page host, + TLS terminator in front of it, + browser extensions | + browser extensions |
| Plaintext | Both devices | Both devices (tab memory) | Same |
| Keys | Process memory | Tab memory, non-extractable Web Crypto keys | Same |
| Can the service falsify the safety code? | No | **Yes, if it also delivers the page** | No |

**Why the safety code does not solve this.** The comparison detects someone in the *middle*. If the page itself is malicious, it is at the *end*: it can show matching codes and still send your file elsewhere.

**HTTPS protects** the page between the TLS server and the browser. **It does not protect** against the server, or whoever terminates TLS, choosing to send bad code. With a Quick Tunnel, Cloudflare terminates TLS. Today `threat_model.md` rightly lists the tunnel as untrusted. If the page also goes through it, **the tunnel becomes trusted**.

Realistic mitigations, from weakest to strongest:

1. Strict Content Security Policy, no third-party scripts, small readable source. Helps against injection, **not** against a malicious host.
2. Host the page separately from the relay, for example on GitHub Pages. The relay and tunnel then cannot alter it. Trust moves to GitHub and your account.
3. Deliver the page from the installed package (E), or use the CLI.

Still unresolved: an ordinary visitor has no practical way to check that the page they received is the one you published.

### Guarantees

| Guarantee | Hosted A |
|---|---|
| Relay and network cannot read or alter files unnoticed | **Preserved**, given an honest page |
| Nothing about the file is sent before two approvals | **Preserved**, given an honest page |
| File offered only after SHA-256 matches | **Preserved**, given an honest page |
| A malicious service cannot read files | **Conditional**: only if it does not deliver the page |
| A malicious tunnel cannot read files | **Conditional**: same |
| Never overwrites, private permissions, flushed to disk | **Lost**: the browser decides |
| Direct path without a relay | **Lost** with a browser on either side |

### Threats

| Threat | Where | Consequence | Mitigation | What remains |
|---|---|---|---|---|
| Tampered JavaScript | Page delivery | Plaintext stolen, false code | Separate host, local delivery, CLI | Not solved for hosted pages |
| XSS through a file name or error | `ui.js` | Same as above | `textContent` only, never `innerHTML`; CSP with no inline script; Trusted Types where supported | A bug in our own code |
| Another site using the service | `/signal`, `/relay` | Abuse through visitors | Exact Origin list | Scripts outside browsers can forge it |
| Another site calling a local service (B, E) | Local port | Actions without consent | Bind to loopback, per-launch token, `Host` and `Origin` checks | Malware on the device |
| Local API without authorisation (B) | Local port | Other local users send files | Same token, never logged | Same-user programs |
| Secrets exposed | UI, logs | Service abuse | Access secret in a password field, sent only in `access`; never in a URL | Browser password managers, extensions |
| Keys stored | Session | Later recovery | Non-extractable keys, memory only, no `localStorage` | JavaScript cannot guarantee erasure, and nor can Python |
| Plaintext left behind | Tab memory, downloads | Local disclosure | Drop references on every exit path | OS swap, crash reports |
| Temporary files | OPFS, later only | Leftovers | Delete at start and end | Crash before cleanup |
| Hostile file names | `names.js` | Misleading extension | Same rules as `check_name`, same test list | Browser may rename again |
| Overwriting | Saving | Lost file | Ordinary download, renamed by the browser | Browser-dependent |
| Relay abuse | Service | Bandwidth used up | Access secret, caps, short life | Anyone with the secret |
| Resource exhaustion | Service | Demo unavailable | Existing limits. Page files are small and fixed | [FACT] Plain HTTP requests are not counted in the 256 connection limit |
| Rate limits behind a proxy | Service | All users share one limit: 10 rooms/min, 20 joins/min | Accept for a demo. Later, read a client-address header only from a known proxy | One user can block others |
| Memory growth | Receiving tab | Tab crash | 50 MiB cap on **announced and received** bytes | A malicious relay can still flood the socket: denial of service |
| Accidental approval | Safety screen | MITM accepted | No default focus on Approve, no shortcut, ignore earlier key presses | People who click without comparing |
| Refresh, closed tab | Tab | Transfer lost | Warning before leaving, clear message to the peer | No resume, by design |
| Supply chain | Libraries | Malicious code in the page | Zero runtime libraries at first. Later: one, pinned, copied into the repo with its hash | Development tools |

Three different claims, to be kept apart in your defence:

- **Interoperability:** both implementations agree. The vectors and transfers show this.
- **Correctness:** it refuses what it should. Negative tests show part of this.
- **Cryptographic assurance:** the handshake resists attack. **Neither of the above shows it.** There is still no proof and no professional audit.

---

## 13.10 Hosting and deployment

[VERIFY ✓] Official pages read on 1 Jan 2027. "Unknown" means I did not establish it.

| Option | Role | Free terms | WebSocket and time limits | Notes |
|---|---|---|---|---|
| **Cloudflare Quick Tunnel** | Page + service, from your PC | No account or card. "For testing and development", no uptime guarantee | 200 requests in flight, then 429. Max connection time: unknown | **You have already used it successfully.** New address each run |
| **GitHub Pages** | Page only | Soft 100 GB/month, site ≤ 1 GB | No server code | Not for commercial SaaS or sensitive transactions such as passwords. Check that this fits your use |
| **Cloudflare Pages** | Page only | 500 builds/month, 25 MiB per file | Service would still be elsewhere | |
| **Render Free** | Service | 750 h/month, **5 GB outbound/month**. Without a payment method, free services are suspended when it is used up; with one, extra is billed ($0.15/GB) | No fixed maximum. Sleeps after 15 min without traffic, about 1 min to wake | Forgets rooms when it sleeps. 5 GB is about 100 transfers of 50 MiB. Needs a change to `--public-demo` |
| **Tailscale Funnel** | Page + service, from your PC | All plans, in beta | Bandwidth limits that cannot be configured; amounts unknown | Stable address, account needed |
| **Oracle Always Free** | Everything | 1 GB micro VM, 10 TB outbound/month | You control them | Idle machines may be reclaimed. Card requirement: unknown. You administer a server. Your rules exclude VPS |
| **Cloudflare Durable Objects** | Service | 100,000 requests/day; 20 incoming WebSocket messages count as 1 | | Would require rewriting the service in JavaScript |
| **Fly.io** | Service | No standing free allowance found on the pricing page | | $0.02/GB in Europe |
| **Koyeb** | Service | Unknown: page refused access | | |

**Conclusion.** The *page* can be hosted permanently at no cost. I did **not** find a permanent free home for the *relay* that is dependable. Relaying costs bandwidth, and someone pays.

[PROPOSAL]
- **Demonstration:** everything in one `pyvault serve --web` behind a Quick Tunnel, 0 MAD. State openly that the tunnel is then trusted for page delivery.
- **Better demonstration:** page on GitHub Pages, service behind the tunnel. The page must then ask for the service address, since it changes each time.
- **Permanent, small:** Render Free, accepting sleep and 5 GB, without a payment method so that it stops instead of charging.

**One instance only.** Rooms live in memory, so a restart forgets them, and two instances would not see each other's rooms. One instance is sufficient: the limits of 64 rooms and 2–8 relay sessions are reached long before the process is the constraint.

---

## 13.11 Testing and acceptance

Auto = runs with pytest or `node --test`. Manual = people or several devices.

| Test | Expected | Type |
|---|---|---|
| Existing suite | 422 pass on Linux, no test weakened | Auto |
| CLI ↔ CLI | Unchanged | Auto |
| Vectors, in each target browser | Identical | Auto in Chrome, manual elsewhere |
| Browser → CLI, CLI → browser, browser ↔ browser | Same code, same SHA-256 | Auto |
| 0, 1, 65 535, 65 536, 65 537 bytes | 0, 1, 1, 1, 2 chunks, files identical | Auto |
| 5 MiB, 50 MiB | Identical | Auto |
| 50 MiB + 1 byte | Refused: sender before pairing, receiver at metadata | Auto |
| Wrong or expired room | Clear message, no handshake | Auto |
| Code refused by either side | Both stop, no file name visible to the peer | Auto |
| Altered commitment, tag or counter | Session ends, keys dropped | Auto |
| Invalid metadata, hostile names | Refused, name not displayed | Auto |
| Wrong digest | No Save button, sender informed | Auto |
| Disconnect at each stage | Error on both sides within the timeout | Auto |
| Cancel during transfer | Both informed, data dropped | Auto |
| Relay cap, third session in demo mode | Clear error | Auto |
| Origin variants | Only the exact one accepted | Auto |
| Slow network (browser throttling) | Sender queue stays near its limit | Semi-auto |
| Memory at 50 MiB | Measured and recorded | Semi-auto |
| Two networks, two people, by voice | Transfer succeeds, codes compared aloud | Manual |
| Firefox, Safari, Android, iPhone | Recorded per version | Manual |
| Keyboard, screen reader, reduced motion | Every state usable | Manual |

**Enough to claim interoperability:** the vectors match; transfers succeed in both directions and both roles at every boundary size; both sides refuse the same malformed frames; and the record names the browser version and commit. Claim it only for those versions.

---

## Design direction

### What makes the reference work

I inspected almury.vercel.app at nine scroll positions on desktop and three on mobile, its styles and its script.

| Aspect | Observed |
|---|---|
| Fonts | **Funnel Display 600** for titles and numbers, **Instrument Sans 400/500/600** for the rest |
| Title | 93 px at 1280 wide, 67 px at 390 wide; line height 1.0; letter spacing −0.032 em |
| Section title / body | 66 px, −0.03 em / 19 px, line height 1.45 |
| Buttons | Full pill, 26 px radius, one clear action per scene |
| Motion | GSAP with pinned scrolling, plus springs (most common: stiffness 190, damping 25). UI transitions 0.1–0.5 s, easing `cubic-bezier(.2,.8,.2,1)` |
| Structure | One object, the band, continues and transforms from scene to scene. A thin segmented progress strip at the bottom |
| Reduced motion | Supported |

**An important difference from your brief.** The reference has **no gradients, glass or glow**. It is flat colour with hard edges. Its fluidity comes from *continuity*: nothing disappears, it becomes the next thing. So I would take the continuity, type and timing from the reference, and keep mesh gradients to one slow background layer and glass to one panel at a time. Using all the effects everywhere would lose the quality you admire.

Two habits not to copy: it disables text selection (our codes must be selectable) and it needs several viewport heights of scrolling (our flow is a tool, so it advances by action, not by scroll).

### PyVaultP2P's own idea: two strands

Two strands of light, lavender for you and pink for the other person. Their position always tells the true state of the session.

| State | Strands | Main content |
|---|---|---|
| Start | Apart, slow drift | "Send a file, and only they can open it." Send / Receive |
| File chosen | Yours gathers around the file | Name, size, "Create a room" |
| Waiting | Yours reaches out, the other side is empty | **Room code**, large, labelled "Share this to connect", countdown |
| Connecting | The second strand arrives | "Connected. Checking the line." |
| **Safety code** | Parallel, **visibly not touching**, almost still | **Safety code**, "Say it out loud. Is theirs the same?" *They match* / *They don't match* |
| You approved | Yours leans in and waits | "Waiting for them" |
| Transfer | Joined. The joined length is the progress | Percentage in Funnel Display, size, speed, Cancel |
| Verified | Settles into one closed line | "Received and verified", Save |
| Refused or failed | Separate cleanly, no shaking or flashing | What happened, whether anything was saved, what to do |

The strands join **only after both approvals**. The image never claims more safety than the protocol has established.

Rules for the safety-code screen, where security comes before decoration:

- Room code and safety code never look alike: different label, colour, format (`739-412` / `058 964`) and never on one screen.
- Digits appear at once, with fixed-width figures. No counting or scrambling effect, since someone may read them too early.
- The two answers have equal size. Neither is focused by default.
- No glass or moving background behind the digits.

### Colours, with measured contrast

| Role | Colour | Contrast on #150A35 |
|---|---|---|
| Background | `#150A35`; raised `#1E1148`; high `#2A1A5E` | |
| Text | `#F5F7FC` | 17.4 |
| Secondary text | `#B9B2D9` | 9.3 |
| Primary action, you | `#A577FF` | 5.9 |
| The other person | `#FFCCFA` | 13.6 |
| Links, information | `#7FA2FF` | 7.6 |
| Gradient only | `#6D5BFF`, `#4F7BFF` | 4.1, 5.0: not for small text |
| Success / error | `#8FF0D0` / `#FF8FA3` | 13.8 / 8.6, always with icon and words |

**Buttons in lavender need dark text** (`#150A35`, 5.9). White on lavender is only 2.9 and fails the WCAG minimum of 4.5.

### Performance and access

- Animate `transform` and `opacity` only. One canvas for the strands, limited pixel density, paused when the tab is hidden.
- Progress updates at most once per frame, however fast chunks arrive.
- Target 60 FPS **during** a transfer, measured on a mid-range phone. If it cannot be met, the background becomes static first.
- `prefers-reduced-motion`: strands become still images, and states cross-fade.
- State changes announced to screen readers. Progress announced every 10%, not every chunk.
- Fonts and scripts come from our own origin, so the strict CSP stays intact.

---

## 13.12 Unknowns and verification checklist

**Blockers: needed before choosing finally**
- Your answers to questions 1, 2, 3, 5 and 7.
- Is the CLI version submitted or frozen?

**Before the first public demonstration**
- Firefox and Safari: crypto and a complete transfer.
- Browser through a tunnel, between two networks.
- ADR-005 and an updated threat model stating that the page host is trusted.

**Can wait**
- Phones. A likely problem: calling someone to compare codes puts the browser in the background on the same phone, and the 90 s limit continues.
- Maximum connection time through a Quick Tunnel; Oracle's card requirement; Koyeb's limits.
- OPFS behaviour and real quotas for large files.
- Whether the built wheel contains `web/` ([INFERENCE] yes, because Hatch packages `src/pyvault`; check by listing its contents).
- Limiting plain HTTP requests.

**Unresolved security questions**
- No visitor-level way to check a hosted page.
- No formal proof or professional audit of the handshake.
- Whether real people compare codes carefully on a web page.

**Never tested:** everything under "What this does not show" in §13.2, plus a direct connection on a real LAN and many simultaneous users.

---

## 13.13 Immediate next step

1. Answer the questions in §13.1.
2. Make the final CLI archive and tag the commit.
3. Do **milestone 1**: a page on `localhost` that prints PASS or FAIL for each of your vectors.

You need no additional files. Write `bytes.js` and `crypto.js` from the formulas in `docs/protocol.md`, one formula at a time, in this order: public keys, Z, C_R, TH, SAS, keys, frames. When one fails, the previous lines tell you where to look.

**Success:** every vector is PASS in Chrome and in Firefox, and you can explain from memory why the sender reveals its nonce only after receiving C_R.

---

## Sources (read 1 Jan 2027)

- Browser data: [MDN browser-compat-data](https://github.com/mdn/browser-compat-data) · [SubtleCrypto.digest](https://developer.mozilla.org/en-US/docs/Web/API/SubtleCrypto/digest) · [WebSocket](https://developer.mozilla.org/en-US/docs/Web/API/WebSocket) · [Secure contexts](https://developer.mozilla.org/en-US/docs/Web/Security/Secure_Contexts) · [Storage quotas](https://developer.mozilla.org/en-US/docs/Web/API/Storage_API/Storage_quotas_and_eviction_criteria)
- Origin header: [RFC 6455](https://www.rfc-editor.org/rfc/rfc6455.txt): "sent by all browser clients"
- Chrome: [Direct Sockets](https://developer.chrome.com/docs/iwa/direct-sockets) · [Local Network Access](https://developer.chrome.com/blog/local-network-access)
- Hosting: [Quick Tunnels](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/) · [GitHub Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits) · [Cloudflare Pages limits](https://developers.cloudflare.com/pages/platform/limits/) · [Render Free](https://render.com/docs/free) · [Render WebSockets](https://render.com/docs/websocket) · [Render bandwidth](https://render.com/docs/outbound-bandwidth) (seen through search results) · [Tailscale Funnel](https://tailscale.com/kb/1223/funnel) · [Oracle Always Free](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) · [Durable Objects](https://developers.cloudflare.com/durable-objects/platform/pricing/) · [Fly.io](https://fly.io/docs/about/pricing/) · [Cloudflare TURN](https://developers.cloudflare.com/realtime/turn/)
- Library: [@noble/hashes](https://github.com/paulmillr/noble-hashes)
- Design: [almury.vercel.app](https://almury.vercel.app/)

Statements about WebRTC in §13.3, other than the TURN price, come from general knowledge and still need checking if Option D is chosen.
