// One file over a confirmed session. Same order and checks as peer_transfer.py.
import { hex, utf8 } from "./bytes.js";
import { withTimeout } from "./channel.js";
import { sha256 } from "./crypto.js";
import { isProtocolError, VaultError } from "./errors.js";
import { CHUNK_SIZE, Type } from "./frames.js";
import { checkName } from "./names.js";

export const MAX_FILE = 50 * 1024 * 1024;
const MAX_TRANSFER_MS = 24 * 3600 * 1000;
const RESULT_MS = 180_000;
const REASON_MS = 2_000;
const DRAIN_MS = 5_000;
const IDLE_BYTES = 512 * 1024;

export const chunkCount = (size) => Math.ceil(size / CHUNK_SIZE);

// ---------------------------------------------------------------- control messages

const encode = (fields) => utf8(JSON.stringify(fields));
// JSON allows only these four as white space; \s and trim() would accept many more.
const MEMBER = /[ \t\n\r]*("(?:[^"\\\u0000-\u001f]|\\.)*")[ \t\n\r]*:[ \t\n\r]*("(?:[^"\\\u0000-\u001f]|\\.)*"|0|[1-9][0-9]{0,15})[ \t\n\r]*/uy;

// Strict JSON: one flat object with exactly these fields and types. JSON.parse alone would accept
// duplicate keys and could not tell 1 from 1.0.
export function decodeControl(plaintext, fields) {
  const bad = () => new VaultError("protocol", "malformed control message");
  try {
    const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
    const text = decoder.decode(plaintext).replace(/^[ \t\n\r]+|[ \t\n\r]+$/g, "");
    if (text[0] !== "{" || text.at(-1) !== "}") throw bad();
    const inner = text.slice(1, -1);
    const out = new Map();
    for (let at = 0; ; at++) {
      MEMBER.lastIndex = at;
      const match = MEMBER.exec(inner);
      if (!match) throw bad();
      const [name, value] = [JSON.parse(match[1]), JSON.parse(match[2])];
      if (out.has(name) || typeof value !== fields[name]) throw bad();
      if (typeof value === "number" && !Number.isSafeInteger(value)) throw bad();
      out.set(name, value);
      at = MEMBER.lastIndex;
      if (at === inner.length) break;
      if (inner[at] !== ",") throw bad();
    }
    if (out.size !== Object.keys(fields).length) throw bad();
    return Object.fromEntries(out);
  } catch {
    throw bad();
  }
}

export function parseMetadata(plaintext) {
  const m = decodeControl(plaintext, { filename: "string", size: "number", total_chunks: "number" });
  if (m.total_chunks !== chunkCount(m.size)) throw new VaultError("protocol", "inconsistent size");
  return m;
}

export function parseDone(plaintext) {
  const m = decodeControl(plaintext, { sha256: "string", size: "number", chunks: "number" });
  if (!/^[0-9a-f]{64}$/.test(m.sha256)) throw new VaultError("protocol", "malformed digest");
  return m;
}

// ---------------------------------------------------------------- sender

// Resolves only once the receiver has confirmed a verified copy.
export async function sendFile(session, { name, bytes }, progress) {
  const digest = hex(await sha256(bytes));
  let answered = false;
  // Listening from the start lets the receiver stop a transfer early.
  const answer = session.receive([Type.TRANSFER_RESULT], MAX_TRANSFER_MS)
    .then((record) => ({ record }), (error) => ({ error }))
    .finally(() => (answered = true));
  const size = bytes.length;
  const chunks = chunkCount(size);
  let doneSent = false;
  const wait = (ms, otherwise) => withTimeout(answer, ms, () => otherwise);
  let verdict;
  try {
    await session.send(Type.METADATA, encode({ filename: name, size, total_chunks: chunks }));
    for (let at = 0; at < size && !answered; at += CHUNK_SIZE) {
      await session.send(Type.DATA_CHUNK, bytes.subarray(at, at + CHUNK_SIZE));
      progress(Math.max(0, Math.min(at + CHUNK_SIZE, size) - session.transport.unsent), size);
    }
    if (!answered) {
      doneSent = true; // from here on the receiver might have the file
      await session.send(Type.TRANSFER_DONE, encode({ sha256: digest, size, chunks }));
      while (!answered && session.transport.unsent > 0) { // show what really left
        progress(Math.max(0, size - session.transport.unsent), size);
        await Promise.race([answer, new Promise((r) => setTimeout(r, 50))]);
      }
      progress(size, size);
    }
    verdict = await wait(RESULT_MS, new VaultError("unconfirmed"));
  } catch (e) {
    if (!isProtocolError(e)) throw e;
    // The receiver may have stopped on purpose: prefer its reason to "connection lost".
    verdict = await wait(REASON_MS, doneSent ? new VaultError("unconfirmed") : e);
  }
  if (verdict.error) {
    const known = isProtocolError(verdict.error) || verdict.error.code === "authentication";
    throw doneSent && known ? new VaultError("unconfirmed") : verdict.error;
  }
  const { status } = decodeControl(verdict.record.plaintext, { status: "string" });
  if (status !== "OK") {
    const codes = { HASH_MISMATCH: "damaged", SIZE_MISMATCH: "damaged", IO_ERROR: "peer_disk", REJECTED: "rejected" };
    throw new VaultError(Object.hasOwn(codes, status) ? codes[status] : "protocol");
  }
  if (!doneSent) throw new VaultError("protocol", "confirmed a file that was not fully sent");
  return { size, digest };
}

// ---------------------------------------------------------------- receiver

// Returns the bytes only after the SHA-256 matched. Until then nothing leaves this function.
export async function receiveFile(session, { onMetadata, progress }) {
  const meta = parseMetadata((await session.receive([Type.METADATA])).plaintext);
  try {
    checkName(meta.filename);
    if (meta.size > MAX_FILE) throw new VaultError("too_large");
  } catch (e) {
    await refuse(session, "REJECTED");
    throw e;
  }
  onMetadata(meta);
  const bytes = new Uint8Array(meta.size);
  let received = 0;
  progress(0, meta.size);
  while (received < meta.size) {
    const { plaintext } = await session.receive([Type.DATA_CHUNK]);
    if (plaintext.length !== Math.min(CHUNK_SIZE, meta.size - received)) {
      throw new VaultError("protocol", "unexpected chunk size");
    }
    bytes.set(plaintext, received);
    received += plaintext.length;
    progress(received, meta.size);
  }
  const done = parseDone((await session.receive([Type.TRANSFER_DONE])).plaintext);
  if (done.size !== meta.size || done.chunks !== meta.total_chunks) {
    await refuse(session, "SIZE_MISMATCH");
    throw new VaultError("damaged");
  }
  const digest = hex(await sha256(bytes));
  if (digest !== done.sha256) {
    await refuse(session, "HASH_MISMATCH");
    throw new VaultError("damaged");
  }
  let acknowledged = true;
  try {
    await session.send(Type.TRANSFER_RESULT, encode({ status: "OK" }));
  } catch (e) {
    if (!isProtocolError(e)) throw e;
    acknowledged = false; // the file itself is complete and verified
  }
  return { name: meta.filename, bytes, digest, acknowledged };
}

// Tell the sender why, then throw away what is still on its way.
async function refuse(session, status) {
  try {
    await session.send(Type.TRANSFER_RESULT, encode({ status }));
    await session.transport.drain(DRAIN_MS);
  } catch (e) {
    if (!isProtocolError(e)) throw e;
  }
}

// Everything a session may have waiting: a whole file, its records' overhead, and some margin.
export const INBOX_FOR_FILE = MAX_FILE + chunkCount(MAX_FILE) * 192 + IDLE_BYTES;
