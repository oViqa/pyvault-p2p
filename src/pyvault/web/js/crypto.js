// The cryptography of wire v2, with the browser's own Web Crypto. Same formulas as
// crypto_engine.py, nothing home-made. Key objects are non-extractable: even our own code
// cannot read the bytes of a key once it is made.
import { concat, equal, readU64, u32, u64, utf8 } from "./bytes.js";
import { VaultError } from "./errors.js";
import {
  CHUNK_SIZE, HEADER_SIZE, MAX_CONTROL, Role, SUITE, TAG_SIZE, Type, VERSION,
  recordHeader, splitRecord,
} from "./frames.js";

const subtle = globalThis.crypto.subtle;
const VER_SUITE = Uint8Array.of(VERSION, SUITE);
const MAX_RECORDS = 2n ** 20n + 16n;

export const S2R = utf8("S2ER");
export const R2S = utf8("R2ES");

function fixed(...values) {
  if (values.some((v) => v.length !== 32)) throw new RangeError("expected 32-byte values");
  return concat(...values);
}

export const sha256 = async (data) => new Uint8Array(await subtle.digest("SHA-256", data));
export const randomNonce = () => crypto.getRandomValues(new Uint8Array(32));

async function hmac(key, data) {
  const k = await subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await subtle.sign("HMAC", k, data));
}

// ---------------------------------------------------------------- key agreement

export async function generateKeyPair() {
  const pair = await subtle.generateKey({ name: "X25519" }, false, ["deriveBits"]);
  return {
    privateKey: pair.privateKey,
    publicKey: new Uint8Array(await subtle.exportKey("raw", pair.publicKey)),
  };
}

export async function sharedSecret(privateKey, peerPublic) {
  let z;
  try {
    const peer = await subtle.importKey("raw", peerPublic, { name: "X25519" }, false, []);
    z = new Uint8Array(await subtle.deriveBits({ name: "X25519", public: peer }, privateKey, 256));
  } catch {
    throw new VaultError("authentication", "invalid peer public key");
  }
  // Browsers must refuse this themselves. Checking again costs nothing.
  if (z.every((b) => b === 0)) throw new VaultError("authentication", "invalid peer public key");
  return z;
}

// ---------------------------------------------------------------- commitment, safety code, keys

export const commitment = (nR, pkR, pkS) =>
  hmac(fixed(nR), concat(utf8("PyVault-v2/commit"), fixed(pkR, pkS)));

export async function verifyCommitment(cR, nR, pkR, pkS) {
  if (!equal(cR, await commitment(nR, pkR, pkS))) {
    throw new VaultError("authentication", "handshake commitment does not match");
  }
}

export const transcriptHash = (pkS, pkR, cR, nS, nR) =>
  sha256(concat(
    utf8("PyVault-v2/transcript"), VER_SUITE,
    [Role.SENDER], fixed(pkS), [Role.RECEIVER], fixed(pkR), fixed(cR, nS, nR),
  ));

export async function computeSas(pkS, pkR, nS, nR) {
  const mac = await hmac(fixed(nS), concat(utf8("PyVault-v2/sas"), VER_SUITE, fixed(pkS, pkR, nR)));
  return String(readU64(mac) % 1_000_000n).padStart(6, "0");
}

export async function deriveKeys(z, nS, nR, th, extractable = false) {
  const base = await subtle.importKey("raw", z, "HKDF", false, ["deriveKey"]);
  const expand = (label, usage) => subtle.deriveKey(
    { name: "HKDF", hash: "SHA-256", salt: fixed(nS, nR), info: concat(utf8(label), fixed(th)) },
    base, { name: "AES-GCM", length: 256 }, extractable, usage,
  );
  return {
    s2r: await expand("PyVault-v2/key/s2r", ["encrypt", "decrypt"]),
    r2s: await expand("PyVault-v2/key/r2s", ["encrypt", "decrypt"]),
  };
}

// ---------------------------------------------------------------- records

// One direction: one key and one counter over every record, so a nonce is never used twice.
class RecordState {
  #key;
  #direction;
  #th;
  seq = 0n;

  constructor(key, direction, th) {
    this.#key = key;
    this.#direction = direction;
    this.#th = fixed(th);
  }

  destroy() {
    this.#key = null;
  }

  key() {
    if (!this.#key) throw new VaultError("protocol", "secure session is closed");
    if (this.seq >= MAX_RECORDS) throw new VaultError("protocol", "record limit reached");
    return this.#key;
  }

  params(type, bodyLength, seq) {
    return {
      name: "AES-GCM",
      tagLength: 128,
      iv: concat(this.#direction, u64(seq)),
      additionalData: concat(
        utf8("PV2"), [VERSION], this.#th, this.#direction, u32(bodyLength), [type], u64(seq),
      ),
    };
  }
}

export class Sealer extends RecordState {
  async seal(type, plaintext) {
    const limit = type === Type.DATA_CHUNK ? CHUNK_SIZE : MAX_CONTROL;
    if (plaintext.length < 1 || plaintext.length > limit) throw new RangeError("record size");
    const key = this.key();
    const seq = this.seq++; // before encrypting, without any await: this nonce is now spent
    try {
      const params = this.params(type, HEADER_SIZE + plaintext.length + TAG_SIZE, seq);
      const sealed = new Uint8Array(await subtle.encrypt(params, key, plaintext));
      return concat(recordHeader(type, seq), sealed);
    } catch (e) {
      this.destroy();
      throw e;
    }
  }
}

export class Opener extends RecordState {
  async open(body) {
    const key = this.key();
    try {
      const { type, seq, ciphertext } = splitRecord(body);
      if (seq !== this.seq) throw new VaultError("authentication", "unexpected record counter");
      this.seq++;
      let plaintext;
      try {
        plaintext = await subtle.decrypt(this.params(type, body.length, seq), key, ciphertext);
      } catch {
        throw new VaultError("authentication", "record authentication failed");
      }
      return { type, plaintext: new Uint8Array(plaintext) };
    } catch (e) {
      this.destroy(); // any failure closes this direction for good
      throw e;
    }
  }
}
