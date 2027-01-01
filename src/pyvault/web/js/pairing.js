// Finding the other person: /signal pairs two clients by room code, /relay joins them.
// Nothing about the file, its name or any key goes through /signal.
import { Channel } from "./channel.js";
import { VaultError } from "./errors.js";
import { decodeFrame, encodeFrame, MAX_BODY_SIZE } from "./frames.js";

const REPLY_MS = 10_000;
const PAIRING_MS = 305_000;
const PATH_MS = 15_000;
const RELAY_READY_MS = 65_000;
// A host like Vercel can run several copies of the service, which do not share their rooms. The
// wrong copy says so, and a new connection can reach another one. As in config.py.
const JOIN_TRIES = 12;
const RELAY_TRIES = 24;
const RETRY_MS = 300;

export async function untilRightInstance(tries, attempt, pause = RETRY_MS) {
  for (;;) {
    try {
      return await attempt();
    } catch (e) {
      if (e.detail !== "wrong_instance") throw e;
      if (--tries < 1) throw new VaultError("service", "room_unavailable");
    }
    await new Promise((r) => setTimeout(r, pause));
  }
}

const FIELDS = {
  registered: { room: (v) => /^[0-9]{6}$/.test(v), expires_in: Number.isFinite },
  paired: {
    peer_caps: Array.isArray,
    relay_token: (v) => v === null || typeof v === "string",
    candidates: (v) => v === undefined || Array.isArray(v),
  },
  path: { path: (v) => v === "relay" || v === "direct" },
  leave: {},
  relay_ready: {},
  error: { code: (v) => typeof v === "string" && /^[a-z_]{1,40}$/.test(v) },
};

// The service is not trusted, so its messages are checked like any other input.
export function parseService(raw, expected) {
  const bad = () => new VaultError("service", "bad_reply");
  let msg;
  try {
    msg = JSON.parse(raw);
  } catch {
    throw bad();
  }
  if (typeof raw !== "string" || msg === null || typeof msg !== "object" || msg.v !== 1) throw bad();
  const fields = Object.hasOwn(FIELDS, msg.type) ? FIELDS[msg.type] : null;
  if (!fields || Object.keys(msg).some((k) => k !== "v" && k !== "type" && !Object.hasOwn(fields, k))) {
    throw bad();
  }
  if (!Object.entries(fields).every(([name, ok]) => ok(msg[name]))) throw bad();
  if (msg.type === "error") throw new VaultError("service", msg.code);
  if (msg.type !== expected) throw bad();
  return msg;
}

export function normalizeRoom(text) {
  const digits = text.trim().replace(/[- ]/g, "");
  if (!/^[0-9]{6}$/.test(digits)) throw new VaultError("bad_room");
  return digits;
}

// One side of an established connection through the relay: whole frames in, whole frames out.
export class RelayTransport {
  #channel;

  constructor(channel) {
    this.#channel = channel;
  }

  static open(base, token, track) {
    return untilRightInstance(RELAY_TRIES, async () => {
      const channel = track(await Channel.open(`${base}/relay`, { inboxLimit: 4 * MAX_BODY_SIZE }));
      try {
        await channel.send(JSON.stringify({ v: 1, type: "relay_auth", token }));
        parseService(await channel.receive(RELAY_READY_MS), "relay_ready");
      } catch (e) {
        channel.close();
        throw e;
      }
      return new RelayTransport(channel);
    });
  }

  allow(bytes) {
    this.#channel.inboxLimit = bytes;
  }

  get unsent() {
    return this.#channel.unsent;
  }

  async sendFrame(body) {
    await this.#channel.send(encodeFrame(body));
  }

  async receiveFrame(timeout) {
    const data = await this.#channel.receive(timeout);
    if (typeof data === "string") {
      try {
        parseService(data, "");
      } catch (e) {
        throw new VaultError("lost", e.detail); // for example "idle_timeout"
      }
    }
    return decodeFrame(new Uint8Array(data));
  }

  drain(ms) {
    return this.#channel.drain(ms);
  }

  close() {
    this.#channel.close();
  }
}

// `track` registers each connection, so that "cancel" can close it at any moment.
async function signal(base, track) {
  const channel = track(await Channel.open(`${base}/signal`, { inboxLimit: 16_384 }));
  return {
    send: (type, fields = {}) => channel.send(JSON.stringify({ v: 1, type, ...fields })),
    read: async (type, ms) => parseService(await channel.receive(ms), type),
    close: () => channel.close(),
  };
}

const needToken = (pair) => {
  if (!pair.relay_token) throw new VaultError("service", "relay_unavailable");
  return pair.relay_token;
};

export async function hostRoom({ base, access, track, onRoom, onPaired }) {
  const sig = await signal(base, track);
  try {
    await sig.send("register", { caps: ["relay"], ...(access ? { access } : {}) });
    const { room, expires_in: seconds } = await sig.read("registered", REPLY_MS);
    onRoom(room, seconds);
    const pair = await sig.read("paired", PAIRING_MS);
    onPaired();
    const { path } = await sig.read("path", PATH_MS);
    if (path !== "relay") throw new VaultError("service", "bad_reply");
    const transport = await RelayTransport.open(base, needToken(pair), track);
    await sig.send("leave");
    return transport;
  } finally {
    sig.close();
  }
}

export async function joinRoom({ base, access, track, room, onPaired }) {
  const { sig, pair } = await untilRightInstance(JOIN_TRIES, async () => {
    const sig = await signal(base, track);
    try {
      await sig.send("join", { room, caps: ["relay"], ...(access ? { access } : {}) });
      return { sig, pair: await sig.read("paired", REPLY_MS) };
    } catch (e) {
      sig.close();
      throw e;
    }
  });
  try {
    onPaired();
    const token = needToken(pair);
    await sig.send("path", { path: "relay" });
    const transport = await RelayTransport.open(base, token, track);
    await sig.send("leave");
    return transport;
  } finally {
    sig.close();
  }
}
