// Wire v2 frame layout (docs/protocol.md). Same rules as protocol.py: no crypto here.
//
//   frame = uint32(body length) || body      body = type || ...
import { concat, readU32, readU64, u32, u64 } from "./bytes.js";
import { VaultError } from "./errors.js";

export const CHUNK_SIZE = 65_536;
export const TAG_SIZE = 16;
export const HEADER_SIZE = 9; // type (1) + sequence number (8)
export const MAX_CONTROL = 4_096;
export const MAX_BODY_SIZE = HEADER_SIZE + CHUNK_SIZE + TAG_SIZE; // 65,561
export const VERSION = 2;
export const SUITE = 1;

export const Type = Object.freeze({
  HANDSHAKE: 1, SAS_CONFIRM: 2, METADATA: 3, DATA_CHUNK: 4,
  TRANSFER_DONE: 5, TRANSFER_RESULT: 6, ABORT: 7, HANDSHAKE_COMMIT: 8,
});
export const Role = Object.freeze({ SENDER: 0x53, RECEIVER: 0x52 });
export const Phase = Object.freeze({ KEY: 1, NONCE: 2 });
export const CONFIRMED = new TextEncoder().encode("CONFIRMED");

const bad = (why) => new VaultError("protocol", why);

export function bodyBounds(type) {
  const overhead = HEADER_SIZE + TAG_SIZE;
  switch (type) {
    case Type.HANDSHAKE: return [37, 37];
    case Type.HANDSHAKE_COMMIT: return [33, 33];
    case Type.SAS_CONFIRM: return [overhead + 9, overhead + 9];
    case Type.DATA_CHUNK: return [overhead + 1, overhead + CHUNK_SIZE];
    case Type.METADATA:
    case Type.TRANSFER_DONE:
    case Type.TRANSFER_RESULT:
    case Type.ABORT: return [overhead + 2, overhead + MAX_CONTROL];
    default: throw bad("unknown message type");
  }
}

export function checkBody(body) {
  if (body.length === 0) throw bad("empty frame body");
  const [low, high] = bodyBounds(body[0]);
  if (body.length < low || body.length > high) throw bad("frame size inconsistent with type");
  return body;
}

export const encodeFrame = (body) => concat(u32(checkBody(body).length), body);

// The relay carries exactly one complete frame per WebSocket message.
export function decodeFrame(frame) {
  if (frame.length < 5) throw bad("frame too short");
  if (readU32(frame) !== frame.length - 4) throw bad("frame length prefix mismatch");
  return checkBody(frame.subarray(4));
}

export function encodeHandshake(role, phase, value) {
  if (value.length !== 32) throw new RangeError("handshake value must be 32 bytes");
  return concat([Type.HANDSHAKE, VERSION, SUITE, role, phase], value);
}

// Returns the 32-byte value, only if everything else is exactly what we expect at this step.
export function parseHandshake(body, role, phase) {
  if (body.length !== 37 || body[0] !== Type.HANDSHAKE) throw bad("malformed handshake");
  if (body[1] !== VERSION) throw bad("unsupported wire version");
  if (body[2] !== SUITE) throw bad("unsupported cipher suite");
  if (body[3] !== role || body[4] !== phase) throw bad("unexpected handshake message");
  return body.slice(5);
}

export const encodeCommit = (commitment) => concat([Type.HANDSHAKE_COMMIT], commitment);

export function parseCommit(body) {
  if (body.length !== 33 || body[0] !== Type.HANDSHAKE_COMMIT) throw bad("malformed commitment");
  return body.slice(1);
}

export const recordHeader = (type, seq) => concat([type], u64(seq));

export function splitRecord(body) {
  checkBody(body);
  if (body[0] === Type.HANDSHAKE || body[0] === Type.HANDSHAKE_COMMIT) {
    throw bad("expected a protected record");
  }
  return { type: body[0], seq: readU64(body, 1), ciphertext: body.subarray(HEADER_SIZE) };
}
