# ADR-003: SAS authentication adapted from Bluetooth Numeric Comparison

Date: 21 Dec 2026. Status: accepted for implementation, same-session self-review done on
22 Dec (docs/security_review.md); an independent review is still open.

**Context.** We need human-verifiable authentication without accounts, passwords or
persistent identities. Showing a truncated hash of unauthenticated ECDH is not acceptable,
because an active attacker can grind keys until the two SAS values collide.

**Options.** (a) Hash of the ECDH transcript only (rejected). (b) A PAKE (SPAKE2/CPace): it
needs a shared password, and the `cryptography` library has no PAKE. (c) ZRTP-style hash
commitment (RFC 6189 §4.4.1.1). (d) Bluetooth SSP / LE Secure Connections Numeric Comparison:
public keys, then a commitment to the responder's nonce, then the nonce reveals, then a 6-digit
value. Its security was analysed by Lindell (CT-RSA 2009).

**Decision.** (d), with these adaptations, each of which needs review: X25519 instead of P-256;
HMAC-SHA256 instead of AES-CMAC in f4/g2; HKDF-SHA256 with a transcript hash instead of f5; an
AEAD SAS_CONFIRM in place of the f6 DHKey check; TCP/WSS transport instead of the Bluetooth
link.

**Consequences.** We claim the same structure, not the same proven bound. No numerical attack
probability is stated for our protocol. It is human-assisted session authentication, with no
durable identity.
