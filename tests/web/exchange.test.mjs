// Whole exchanges over a pipe in memory, including people who refuse and peers who cheat.
import assert from "node:assert/strict";
import { test } from "node:test";
import { concat, utf8 } from "../../src/pyvault/web/js/bytes.js";
import { Channel } from "../../src/pyvault/web/js/channel.js";
import { VaultError } from "../../src/pyvault/web/js/errors.js";
import { Role, Type } from "../../src/pyvault/web/js/frames.js";
import { runHandshake } from "../../src/pyvault/web/js/session.js";
import { INBOX_FOR_FILE, MAX_FILE, receiveFile, sendFile } from "../../src/pyvault/web/js/transfer.js";

class Pipe {
  inbox = [];
  wake = () => {};
  closed = false;
  unsent = 0;
  sent = [];
  change = (body) => body;
  async sendFrame(body) {
    if (this.closed) throw new VaultError("lost");
    this.sent.push(body[0]);
    this.peer.inbox.push(this.change(body.slice()));
    this.peer.wake();
  }
  async receiveFrame() {
    while (!this.inbox.length) {
      if (this.closed) throw new VaultError("lost");
      await new Promise((r) => (this.wake = r));
    }
    return this.inbox.shift();
  }
  async drain() {}
  close() {
    for (const end of [this, this.peer]) {
      end.closed = true;
      end.wake();
    }
  }
}
function pipes() {
  const [a, b] = [new Pipe(), new Pipe()];
  [a.peer, b.peer] = [b, a];
  return [a, b];
}
const code = (want) => (e) => e.code === want;
const yes = async () => true;
const settle = (...jobs) => Promise.allSettled(jobs);
const quiet = { onMetadata() {}, progress() {} };

async function sessions() {
  const [a, b] = pipes();
  const [s, r] = await Promise.all([runHandshake(a, Role.SENDER), runHandshake(b, Role.RECEIVER)]);
  return { a, b, s, r };
}
async function confirmed() {
  const all = await sessions();
  await Promise.all([all.s.confirm(yes), all.r.confirm(yes)]);
  return all;
}

test("files of every boundary size arrive identical", async () => {
  for (const size of [0, 1, 65_535, 65_536, 65_537, 300_000]) {
    const { s, r } = await confirmed();
    const bytes = new Uint8Array(size).map((_, i) => i * 7);
    const [sent, got] = await Promise.all([sendFile(s, { name: "a.bin", bytes }, () => {}), receiveFile(r, quiet)]);
    assert.deepEqual(got.bytes, bytes);
    assert.equal(sent.digest, got.digest);
    assert.equal(got.acknowledged, true);
  }
});

test("both people see the same code, and nothing is sent before both approve", async () => {
  const { a, b, s, r } = await sessions();
  const seen = [];
  let approve;
  const slow = (c) => (seen.push(c), new Promise((done) => (approve = () => done(true))));
  const early = s.send(Type.METADATA, utf8("{}"));
  await assert.rejects(early, code("protocol"));
  const first = s.confirm(async (c) => (seen.push(c), true));
  const second = r.confirm(slow);
  await new Promise((done) => setTimeout(done, 30));
  assert.deepEqual(a.sent.filter((t) => t !== 1 && t !== 8), [Type.SAS_CONFIRM]);
  await assert.rejects(s.send(Type.METADATA, utf8("{}")), code("protocol"));
  approve();
  await Promise.all([first, second]);
  assert.equal(seen[0], seen[1]);
  assert.match(seen[0], /^\d{3} \d{3}$/);
  assert.ok(!b.sent.includes(Type.METADATA));
});

test("a refusal on either side stops both, and no file data is sent", async () => {
  for (const [sAsk, rAsk, sCode, rCode] of [
    [async () => false, () => new Promise(() => {}), "declined", "peer_declined"],
    [() => new Promise(() => {}), async () => false, "peer_declined", "declined"],
    [yes, async () => false, "peer_declined", "declined"],
  ]) {
    const { a, s, r } = await sessions();
    const [x, y] = await settle(s.confirm(sAsk), r.confirm(rAsk));
    assert.deepEqual([x.reason.code, y.reason.code], [sCode, rCode]);
    assert.ok(!a.sent.includes(Type.METADATA));
    await assert.rejects(s.send(Type.METADATA, utf8("{}")), code("protocol"));
  }
});

test("no answer in time is a refusal", async () => {
  const { s, r } = await sessions();
  const never = () => new Promise(() => {});
  const [x, y] = await settle(s.confirm(never, 40), r.confirm(never, 5_000));
  assert.deepEqual([x.reason.code, y.reason.code], ["sas_timeout", "peer_declined"]);
});

test("an altered handshake is caught: changed key, commitment or nonce", async () => {
  for (const [side, nth] of [[1, 1], [1, 2]]) { // receiver's commitment, receiver's nonce
    const ends = pipes();
    let n = 0;
    ends[side].change = (body) => {
      if (n++ === nth) body[body.length - 1] ^= 1;
      return body;
    };
    const [x] = await settle(runHandshake(ends[0], Role.SENDER), runHandshake(ends[1], Role.RECEIVER));
    assert.equal(x.reason.code, "authentication");
  }
  const ends = pipes(); // changed public key of the sender: the two codes differ or it fails
  let n = 0;
  ends[0].change = (body) => {
    if (n++ === 0) body[10] ^= 1;
    return body;
  };
  const [x] = await settle(runHandshake(ends[0], Role.SENDER), runHandshake(ends[1], Role.RECEIVER));
  assert.equal(x.reason.code, "authentication");
});

test("our own reflected key is refused", async () => {
  const [a] = pipes();
  a.sendFrame = async (body) => {
    body = body.slice();
    body[3] = Role.RECEIVER;
    a.inbox.push(body);
  };
  await assert.rejects(runHandshake(a, Role.SENDER), code("authentication"));
});

const json = (o) => utf8(JSON.stringify(o));
const META = { filename: "a.bin", size: 3, total_chunks: 1 };

test("a cheating sender never gets a file through", async () => {
  const good = new Uint8Array([1, 2, 3]);
  const digest = "0".repeat(64);
  const done = { sha256: digest, size: 3, chunks: 1 };
  const cases = [
    ["damaged", [[Type.METADATA, json(META)], [Type.DATA_CHUNK, good], [Type.TRANSFER_DONE, json(done)]]],
    ["damaged", [[Type.METADATA, json(META)], [Type.DATA_CHUNK, good], [Type.TRANSFER_DONE, json({ ...done, size: 4 })]]],
    ["protocol", [[Type.METADATA, json(META)], [Type.DATA_CHUNK, concat(good, [4])]]],
    ["protocol", [[Type.METADATA, json(META)], [Type.TRANSFER_DONE, json(done)]]],
    ["protocol", [[Type.DATA_CHUNK, good]]],
    ["protocol", [[Type.METADATA, json({ ...META, total_chunks: 2 })]]],
    ["bad_name", [[Type.METADATA, json({ ...META, filename: "../a" })]]],
    ["bad_name", [[Type.METADATA, json({ ...META, filename: "a\u202etxt.exe" })]]],
    ["too_large", [[Type.METADATA, json({ filename: "a", size: MAX_FILE + 1, total_chunks: 801 })]]],
    ["peer_aborted", [[Type.METADATA, json(META)], [Type.ABORT, json({ code: "cancelled" })]]],
  ];
  for (const [want, records] of cases) {
    const { s, r } = await confirmed();
    let shown = false;
    const job = receiveFile(r, { onMetadata: () => (shown = true), progress() {} });
    for (const [type, data] of records) s.send(type, data).catch(() => {});
    await assert.rejects(job, code(want));
    if (want === "bad_name" || want === "too_large") assert.equal(shown, false);
  }
});

test("the sender reports success only after an authenticated OK", async () => {
  const file = { name: "a.bin", bytes: new Uint8Array(200_000) };
  for (const [reply, want] of [
    [{ status: "HASH_MISMATCH" }, "damaged"], [{ status: "IO_ERROR" }, "peer_disk"],
    [{ status: "REJECTED" }, "rejected"], [{ status: "toString" }, "protocol"], [{ status: "OK" }, null],
  ]) {
    const { s, r } = await confirmed();
    const job = sendFile(s, file, () => {});
    for (let type; type !== Type.TRANSFER_DONE;) {
      ({ type } = await r.receive([Type.METADATA, Type.DATA_CHUNK, Type.TRANSFER_DONE]));
    }
    await r.send(Type.TRANSFER_RESULT, json(reply));
    if (want) await assert.rejects(job, code(want));
    else assert.equal((await job).size, 200_000);
  }
  const lost = await confirmed(); // the receiver disappears just before its answer
  const job = sendFile(lost.s, file, () => {});
  for (let type; type !== Type.TRANSFER_DONE;) {
    ({ type } = await lost.r.receive([Type.METADATA, Type.DATA_CHUNK, Type.TRANSFER_DONE]));
  }
  lost.r.close();
  await assert.rejects(job, code("unconfirmed"));
});

test("unread data is bounded", async () => {
  let socket;
  globalThis.WebSocket = class {
    readyState = 1;
    bufferedAmount = 0;
    constructor() {
      socket = this;
      queueMicrotask(() => this.onopen());
    }
    send() {}
    close() {
      this.readyState = 3;
    }
  };
  const channel = await Channel.open("ws://x", { inboxLimit: 300 });
  socket.onmessage({ data: new ArrayBuffer(60) });
  socket.onmessage({ data: new ArrayBuffer(60) });
  assert.equal((await channel.receive(50)).byteLength, 60);
  await assert.rejects(channel.receive(50), code("protocol"));
  assert.equal(socket.readyState, 3);
  // Empty messages take memory too.
  const flooded = await Channel.open("ws://x", { inboxLimit: 300 });
  for (let i = 0; i < 1000; i++) socket.onmessage({ data: new ArrayBuffer(0) });
  let unread = 0;
  await assert.rejects(async () => {
    for (;; unread++) await flooded.receive(50);
  }, code("protocol"));
  assert.equal(unread, 2);
  // A whole file fits while nobody reads.
  const roomy = await Channel.open("ws://x", { inboxLimit: INBOX_FOR_FILE });
  const record = new ArrayBuffer(65_561);
  for (let i = 0; i < 800; i++) socket.onmessage({ data: record });
  for (let i = 0; i < 800; i++) assert.equal(await roomy.receive(50), record);
});
