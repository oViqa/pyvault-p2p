---
name: architecture-design
description: Write an architecture decision record before changing module boundaries, dependencies, requirements or deployment for PyVaultP2P.
---
Inputs: the proposed change and the requirement it serves.
1. Read docs/architecture.md, docs/costs.md and the existing docs/decisions/ADR-*.md.
2. List 2–3 options, each with its cost (must stay 0 MAD), its security impact and its effect on the deadline.
3. Write docs/decisions/ADR-NNN-<slug>.md covering context, options, decision, cost and consequences.
4. Update the affected diagrams and the requirements table.
Pitfalls: adding a paid or account-gated service; adding a second protocol version.
Acceptance: the ADR exists, the diagrams match, and Hiba approved any material scope change.
