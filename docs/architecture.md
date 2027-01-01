# Architecture

## Components

```mermaid
flowchart LR
  subgraph Sender["Sender process"]
    CLI1[cli.py] --> PT1[peer_transfer.py]
    PT1 --> HS1[handshake.py] --> CE1[crypto_engine.py]
    PT1 --> FM1[file_manager.py]
    PT1 --> TR1[transport.py] --> PR1[protocol.py]
    TR1 --> SC1[signaling_client.py]
  end
  subgraph Service["pyvault serve (one process, two handlers)"]
    SIG["/signal: signaling_server.py"]
    REL["/relay: relay.py"]
  end
  subgraph Receiver["Receiver process"]
    CLI2[cli.py] --> PT2[peer_transfer.py]
    PT2 --> TR2[transport.py]
  end
  SC1 <-->|JSON pairing only| SIG
  TR2 <-->|JSON pairing only| SIG
  TR1 <-.->|direct TCP: v2 frames| TR2
  TR1 <-->|wss: v2 frames| REL
  REL <-->|wss: v2 frames| TR2
```

All these modules exist and are tested on one computer. The relay path was also tested between two
networks ([test_results.md](test_results.md#two-network-test)). `pyvault send` and `pyvault receive` use
them.

**Website (1 Jan 2027).** With `serve --web`, the same process also serves the page in `web/`. A browser then
takes the place of a sender or receiver process: its modules in `web/js/` speak the same JSON and the same v2
frames, always through `/relay`. With `--stats`, `stats.py` writes one anonymous document per relay session to
MongoDB. Decisions: [ADR-005](decisions/ADR-005-web-client.md).

```mermaid
flowchart LR
  B["Browser: web/js"] <-->|JSON pairing only| SIG["/signal"]
  B <-->|v2 frames| REL["/relay"]
  P["Browser or command line"] <-->|JSON pairing only| SIG
  P <-->|v2 frames| REL
  REL -->|"day, outcome, size range, seconds"| DB[(MongoDB)]
```

## Trust boundaries

```mermaid
flowchart TB
  subgraph T1["Trusted: endpoint A"]
    A[Sender]
  end
  subgraph U["Untrusted"]
    N[Networks / NAT / Wi-Fi]
    CF[Cloudflare Quick Tunnel: terminates TLS]
    S[Rendezvous + relay]
  end
  subgraph T2["Trusted: endpoint B"]
    B[Receiver]
  end
  H((Humans compare SAS: authentic side channel))
  A --- N --- CF --- S
  B --- N
  A -.-> H
  B -.-> H
```

## Direct transfer

```mermaid
sequenceDiagram
  participant S as Sender
  participant RV as Rendezvous
  participant R as Receiver
  S->>S: validate file, open listener (OS port)
  S->>RV: register(caps, candidates)
  RV-->>S: registered(room 739-412)
  Note over S,R: room code read aloud or copied
  R->>RV: join(room, caps)
  RV-->>R: paired(candidates, token)
  RV-->>S: paired(token)
  R->>S: TCP connect (allowed network, 5 s)
  R->>RV: path=direct
  RV-->>S: path=direct
  S->>R: HANDSHAKE KEY pk_S
  R->>S: HANDSHAKE KEY pk_R
  R->>S: COMMIT C_R
  S->>R: NONCE N_S
  R->>S: NONCE N_R
  Note over S,R: both show SAS "NNN NNN", users compare
  S->>R: SAS_CONFIRM (seq 0)
  R->>S: SAS_CONFIRM (seq 0)
  S->>R: METADATA, DATA_CHUNK..., TRANSFER_DONE
  R->>S: TRANSFER_RESULT OK (after verified publication)
```

## Relayed transfer

The same steps, except that the receiver sends `path=relay` (direct was not attempted, not
allowed, or failed within 5 s). Both peers then open `/relay` with their own token, and the
relay forwards the identical frames. Fallback is allowed only before the first handshake byte.

## Failure paths

```mermaid
stateDiagram-v2
  [*] --> Pairing
  Pairing --> PathSelect: paired
  Pairing --> Failed: expired / refused / rate limited
  PathSelect --> Handshake: direct ok
  PathSelect --> Handshake: direct failed -> relay ok
  PathSelect --> Failed: no path
  Handshake --> SASPrompt
  Handshake --> Failed: bad commit / bad key / timeout
  SASPrompt --> Transfer: both confirmed
  SASPrompt --> Declined: "n", EOF, timeout, peer abort
  Transfer --> Verified: digest OK, published
  Transfer --> Failed: InvalidTag / counter / size / disconnect (.part deleted)
  Verified --> Unconfirmed: result lost (sender side only)
  Declined --> [*]
  Failed --> [*]
  Verified --> [*]
  Unconfirmed --> [*]
```

## Process-model notes

* One asyncio event loop per process. Blocking disk I/O runs in one worker thread, one
  operation at a time, never a task per chunk.
* The transfer engine takes callbacks (progress, confirmation) and never imports Typer,
  Rich or Qt.
* `pyvault serve` hosts both handlers on one port, which is what lets a single tunnel expose
  them. Each handler has its own size limit: 4 KiB on /signal, 65 565 B on /relay.
