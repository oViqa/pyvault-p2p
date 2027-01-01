// Layouts and cryptography of wire v2 against the vectors of the Python code. The private keys
// and nonces are public test values: never use them for real data.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { concat, hex } from "../../src/pyvault/web/js/bytes.js";
import * as c from "../../src/pyvault/web/js/crypto.js";
import * as f from "../../src/pyvault/web/js/frames.js";
import { checkName } from "../../src/pyvault/web/js/names.js";
import { normalizeRoom, parseService } from "../../src/pyvault/web/js/pairing.js";
import { decodeControl, parseDone, parseMetadata } from "../../src/pyvault/web/js/transfer.js";

const fill = (n) => new Uint8Array(32).fill(n);
const bytes = (h) => Uint8Array.from(h.match(/../g), (x) => parseInt(x, 16));
const code = (want) => (e) => e.code === want;
const text = (s) => new TextEncoder().encode(s);
const PKCS8 = bytes("302e020100300506032b656e04220420"); // wrapper for a raw X25519 private key
const key = (n) => crypto.subtle.importKey("pkcs8", concat(PKCS8, fill(n)), "X25519", false, ["deriveBits"]);
const raw = async (k) => hex(new Uint8Array(await crypto.subtle.exportKey("raw", k)));

const pkS = bytes("7b4e909bbe7ffe44c465a220037d608ee35897d31ef972f07f74892cb0f73f13");
const pkR = bytes("0faa684ed28867b97f4a6a2dee5df8ce974e76b7018e3f22a1c4cf2678570f20");
const [nS, nR] = [fill(0x33), fill(0x44)];
const TH = bytes("abf183b358d8f3d00549b3f5cc685a1f295f3f9cf7c559cc4f9444ae4fc22cc6");

async function keys(extractable) {
  return c.deriveKeys(await c.sharedSecret(await key(0x11), pkR), nS, nR, TH, extractable);
}

test("test vectors", async () => {
  const z = await c.sharedSecret(await key(0x11), pkR);
  assert.equal(hex(z), "9e004098efc091d4ec2663b4e9f5cfd4d7064571690b4bea97ab146ab9f35056");
  assert.equal(hex(await c.sharedSecret(await key(0x22), pkS)), hex(z));
  const cR = await c.commitment(nR, pkR, pkS);
  assert.equal(hex(cR), "3924f783b93dd093b6940e66ca3d2fb1c5901c59097cf03d8ec16bb26afa5293");
  assert.equal(hex(await c.transcriptHash(pkS, pkR, cR, nS, nR)), hex(TH));
  assert.equal(await c.computeSas(pkS, pkR, nS, nR), "058964");
  const k = await keys(true);
  assert.equal(await raw(k.s2r), "461d09b6c2320a09dce98d6d98c5069ae307ab6a91e94079ba701b52e4cdad26");
  assert.equal(await raw(k.r2s), "10b815d7487f90b24bc863fa861a581e7b69044849c8de0d3b10ea73b5a2a1a9");
});

test("complete frames match, and keys cannot be exported", async () => {
  const { s2r } = await keys(false);
  await assert.rejects(crypto.subtle.exportKey("raw", s2r));
  const sealer = new c.Sealer(s2r, c.S2R, TH);
  const first = f.encodeFrame(await sealer.seal(f.Type.SAS_CONFIRM, f.CONFIRMED));
  assert.equal(hex(first), "00000022020000000000000000bd7839f871a4aacfa543d07d897c279ffe5d0072ffdd804ec5");
  const second = f.encodeFrame(await sealer.seal(f.Type.DATA_CHUNK, text("hello")));
  assert.equal(hex(second), "0000001e040000000000000001ec7e458919f2ff40e38021d5bb42c0e47c26eece4d");
  const opener = new c.Opener(s2r, c.S2R, TH);
  await opener.open(f.decodeFrame(first));
  const { plaintext } = await opener.open(f.decodeFrame(second));
  assert.deepEqual(plaintext, text("hello"));
});

test("any changed bit, wrong counter or wrong direction closes the session for good", async () => {
  const { s2r } = await keys(false);
  const good = await new c.Sealer(s2r, c.S2R, TH).seal(f.Type.DATA_CHUNK, text("x"));
  for (let i = 0; i < good.length; i++) {
    const body = good.slice();
    body[i] ^= 1;
    const opener = new c.Opener(s2r, c.S2R, TH);
    await assert.rejects(opener.open(body));
    await assert.rejects(opener.open(good), code("protocol")); // even the right one, afterwards
  }
  await assert.rejects(new c.Opener(s2r, c.R2S, TH).open(good), code("authentication"));
  await assert.rejects(new c.Opener(s2r, c.S2R, fill(1)).open(good), code("authentication"));
  const replay = new c.Opener(s2r, c.S2R, TH);
  await replay.open(good);
  await assert.rejects(replay.open(good), code("authentication"));
  const high = good.slice();
  high[1] = 0xff; // above 2^53: must stay exact
  await assert.rejects(new c.Opener(s2r, c.S2R, TH).open(high), code("authentication"));
});

test("hostile keys and commitments are refused", async () => {
  await assert.rejects(c.sharedSecret(await key(0x11), fill(0)), code("authentication"));
  const cR = await c.commitment(nR, pkR, pkS);
  await c.verifyCommitment(cR, nR, pkR, pkS);
  cR[31] ^= 1;
  await assert.rejects(c.verifyCommitment(cR, nR, pkR, pkS), code("authentication"));
});

test("frame sizes: each limit is accepted, one byte beyond is refused", () => {
  const limits = { 1: [37, 37], 2: [34, 34], 3: [27, 4121], 4: [26, 65561], 5: [27, 4121], 6: [27, 4121], 7: [27, 4121], 8: [33, 33] };
  const body = (type, n) => {
    const b = new Uint8Array(n);
    b[0] = type;
    return b;
  };
  for (const [type, [low, high]] of Object.entries(limits)) {
    for (const n of [low, high]) assert.equal(f.decodeFrame(f.encodeFrame(body(+type, n))).length, n);
    for (const n of [low - 1, high + 1]) assert.throws(() => f.checkBody(body(+type, n)), code("protocol"));
  }
  for (const type of [0, 9, 255]) assert.throws(() => f.checkBody(body(type, 40)), code("protocol"));
  const frame = f.encodeFrame(body(8, 33));
  for (const bad of [frame.subarray(0, 36), concat(frame, [0]), new Uint8Array(0), new Uint8Array(4)]) {
    assert.throws(() => f.decodeFrame(bad), code("protocol"));
  }
});

test("handshake bodies are parsed strictly", () => {
  const ok = f.encodeHandshake(f.Role.SENDER, f.Phase.KEY, pkS);
  assert.deepEqual(f.parseHandshake(ok, f.Role.SENDER, f.Phase.KEY), pkS);
  for (let i = 0; i < 5; i++) {
    const bad = ok.slice();
    bad[i] ^= 1;
    assert.throws(() => f.parseHandshake(bad, f.Role.SENDER, f.Phase.KEY), code("protocol"));
  }
  assert.throws(() => f.parseHandshake(ok, f.Role.RECEIVER, f.Phase.KEY), code("protocol"));
});

test("control messages: exactly the expected JSON", () => {
  const meta = (s) => parseMetadata(text(s));
  assert.equal(meta('{"filename":"a\\u0062","size":65537,"total_chunks":2}').filename, "ab");
  assert.equal(meta(' { "size" : 0 , "total_chunks" : 0 , "filename" : "a" } ').size, 0);
  for (const bad of [
    "", "{}", "[]", "null", '{"filename":"a","size":1}', '{"filename":"a","size":1,"total_chunks":2}',
    '{"filename":"a","size":1,"total_chunks":1,"x":1}', '{"filename":"a","size":1,"size":1,"total_chunks":1}',
    '{"filename":"a","size":1.0,"total_chunks":1}', '{"filename":"a","size":1e0,"total_chunks":1}',
    '{"filename":"a","size":-1,"total_chunks":1}', '{"filename":"a","size":true,"total_chunks":1}',
    '{"filename":"a","size":"1","total_chunks":1}', '{"filename":1,"size":1,"total_chunks":1}',
    '{"filename":"a","size":01,"total_chunks":1}', '{"filename":"a","size":1,"total_chunks":1,}',
    '{"filename":"a","size":1,"total_chunks":1}x', '{"filename":"\\x","size":1,"total_chunks":1}',
    '{"filename":"a","size":9999999999999999,"total_chunks":1}', '{"__proto__":"a","size":1,"total_chunks":1}',
  ]) assert.throws(() => meta(bad), code("protocol"), bad);
  assert.throws(() => parseMetadata(Uint8Array.of(0xff, 0xfe)), code("protocol"));
  assert.throws(() => parseMetadata(concat([0xef, 0xbb, 0xbf], text('{"filename":"a","size":0,"total_chunks":0}'))), code("protocol"));
  const digest = "a".repeat(64);
  assert.equal(parseDone(text(`{"sha256":"${digest}","size":1,"chunks":1}`)).sha256, digest);
  assert.throws(() => parseDone(text(`{"sha256":"${digest.toUpperCase()}","size":1,"chunks":1}`)), code("protocol"));
  assert.throws(() => decodeControl(text('{"toString":"OK"}'), { status: "string" }), code("protocol"));
});

test("file names: same list as the Python test", () => {
  const list = JSON.parse(readFileSync(new URL("names.json", import.meta.url)));
  for (const name of [...list.accepted, "a".repeat(240)]) assert.equal(checkName(name), name);
  for (const name of [...list.refused, "a".repeat(241), "é".repeat(121)]) {
    assert.throws(() => checkName(name), code("bad_name"), JSON.stringify(name));
  }
});

test("messages from the untrusted service are checked", () => {
  const reg = (o) => JSON.stringify({ v: 1, type: "registered", room: "012345", expires_in: 120, ...o });
  assert.equal(parseService(reg(), "registered").room, "012345");
  for (const bad of [reg({ room: "<b>" }), reg({ v: 2 }), reg({ x: 1 }), reg({ type: "constructor" }), "x", "null", new ArrayBuffer(3)]) {
    assert.throws(() => parseService(bad, "registered"), (e) => e.code === "service" && e.detail === "bad_reply");
  }
  assert.throws(() => parseService('{"v":1,"type":"error","code":"expired"}', "paired"), (e) => e.detail === "expired");
  assert.throws(() => parseService('{"v":1,"type":"error","code":"<img>"}', "paired"), (e) => e.detail === "bad_reply");
  for (const ok of ["739412", "739-412", " 739 412 "]) assert.equal(normalizeRoom(ok), "739412");
  for (const bad of ["73941", "7394123", "abcdef", "７３９４１２"]) assert.throws(() => normalizeRoom(bad), code("bad_room"));
});
