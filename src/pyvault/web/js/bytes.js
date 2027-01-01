// Small helpers for exact byte layouts. All integers on the wire are big-endian.

const encoder = new TextEncoder();
export const utf8 = (text) => encoder.encode(text);

export function concat(...parts) {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const part of parts) {
    out.set(part, at);
    at += part.length;
  }
  return out;
}

export function u32(value) {
  const out = new Uint8Array(4);
  new DataView(out.buffer).setUint32(0, value);
  return out;
}

// Sequence numbers are 64-bit. A JavaScript number is exact only up to 2^53, so they are BigInt.
export function u64(value) {
  const out = new Uint8Array(8);
  new DataView(out.buffer).setBigUint64(0, value);
  return out;
}

export const readU32 = (b, at = 0) => new DataView(b.buffer, b.byteOffset, b.length).getUint32(at);
export const readU64 = (b, at = 0) => new DataView(b.buffer, b.byteOffset, b.length).getBigUint64(at);

export const hex = (b) => Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");

// Looks at every byte, so the time does not tell where the first difference is.
export function equal(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}
