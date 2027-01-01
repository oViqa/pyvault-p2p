// A WebSocket with "await" and with limits: a bounded inbox, and a deadline on every wait.
import { VaultError } from "./errors.js";

// A hidden tab may run timers only once per second, so it gets a larger queue to stay fast.
const sendBuffer = () => (globalThis.document?.hidden ? 8 : 1) * 1024 * 1024;
const SEND_TIMEOUT_MS = 60_000;

// A message takes memory even when it is empty, so a flood of empty ones must count too.
const cost = (data) => (typeof data === "string" ? data.length : data.byteLength) + 128;

export function withTimeout(promise, ms, makeError) {
  let timer;
  const late = new Promise((_, reject) => {
    timer = setTimeout(() => reject(makeError()), ms);
  });
  return Promise.race([promise, late]).finally(() => clearTimeout(timer));
}

export class Channel {
  #ws;
  #inbox = [];
  #inboxBytes = 0;
  #waiter = null;
  #failure = null;
  inboxLimit;

  // Opens the socket. `onLost(reason)` decides which error a broken connection becomes.
  static async open(url, { inboxLimit, timeout = 10_000 }) {
    const channel = new Channel(url, inboxLimit);
    try {
      await withTimeout(channel.opened, timeout, () => new VaultError("unreachable"));
    } catch (e) {
      channel.close();
      throw e;
    }
    return channel;
  }

  constructor(url, inboxLimit) {
    this.inboxLimit = inboxLimit;
    const ws = (this.#ws = new WebSocket(url));
    ws.binaryType = "arraybuffer";
    this.opened = new Promise((resolve, reject) => {
      ws.onopen = () => resolve();
      ws.onclose = () => {
        reject(new VaultError("unreachable"));
        this.#fail(new VaultError("lost"));
      };
    });
    ws.onmessage = ({ data }) => this.#accept(data);
  }

  #accept(data) {
    if (this.#failure) return;
    const size = cost(data);
    // Browsers cannot slow down a WebSocket sender, so a flood must end the connection.
    if (this.#inboxBytes + size > this.inboxLimit) {
      this.#fail(new VaultError("protocol", "too much unread data"));
      this.close();
      return;
    }
    this.#inbox.push(data);
    this.#inboxBytes += size;
    this.#waiter?.();
  }

  #fail(error) {
    this.#failure ??= error;
    this.#waiter?.();
  }

  // Messages that arrived before the connection ended are still delivered first.
  async receive(timeout, makeError = () => new VaultError("lost", "timed out")) {
    if (this.#waiter) throw new Error("two readers on one channel");
    if (!this.#inbox.length && !this.#failure) {
      const arrival = new Promise((resolve) => (this.#waiter = resolve));
      await withTimeout(arrival, timeout, makeError).finally(() => (this.#waiter = null));
    }
    if (!this.#inbox.length) throw this.#failure;
    const data = this.#inbox.shift();
    this.#inboxBytes -= cost(data);
    return data;
  }

  // Throws away everything that is waiting or still to come, until the other side closes.
  async drain(ms) {
    const end = performance.now() + ms;
    try {
      for (;;) await this.receive(Math.max(0, end - performance.now()));
    } catch { /* closed, or time is up */ }
  }

  get unsent() {
    return this.#ws.bufferedAmount;
  }

  // ws.send() never waits, it only adds to a queue. So we watch the queue ourselves.
  async send(data) {
    const end = performance.now() + SEND_TIMEOUT_MS;
    while (this.#ws.bufferedAmount > sendBuffer() && this.#ws.readyState === WebSocket.OPEN) {
      if (performance.now() > end) throw new VaultError("lost", "the other side stopped reading");
      await new Promise((r) => setTimeout(r, 4));
    }
    if (this.#ws.readyState !== WebSocket.OPEN) throw new VaultError("lost");
    this.#ws.send(data);
  }

  close() {
    this.#ws.close(); // what is already queued is still sent
    this.#fail(new VaultError("lost", "closed"));
  }
}
