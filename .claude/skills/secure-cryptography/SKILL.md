---
name: secure-cryptography
description: Checklist before changing the PyVault handshake, KDF, SAS, nonces, AAD or record encryption.
---
1. Reread docs/protocol.md §3–4 and ADR-003, then state which invariant the change touches.
2. Use only `cryptography` (X25519, HKDF, AESGCM, HMAC), `secrets` and `hmac.compare_digest`.
3. Keep fixed-width transcript fields, distinct HKDF labels per output, and the nonce = direction ‖ seq.
4. Add deterministic vectors from synthetic fixed inputs, and negative tests for a tampered ciphertext, AAD, tag, key, nonce, commitment, role and version.
5. Run `uv run pytest -q tests/test_crypto.py tests/test_handshake.py`.
References: RFC 7748, RFC 5869, NIST SP 800-38D, RFC 6189 §4.4.1.1, Lindell CT-RSA 2009.
Pitfalls: reusing a nonce after a failed send; decrypting before the counter check; logging secrets; claiming a proven bound.
