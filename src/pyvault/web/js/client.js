// One exchange from start to end, without any knowledge of the page. `view` receives events.
import { VaultError } from "./errors.js";
import { Role } from "./frames.js";
import { checkName } from "./names.js";
import { hostRoom, joinRoom, normalizeRoom } from "./pairing.js";
import { runHandshake } from "./session.js";
import { INBOX_FOR_FILE, MAX_FILE, receiveFile, sendFile } from "./transfer.js";

export async function browserProblem() {
  if (!globalThis.isSecureContext || !globalThis.crypto?.subtle) return "insecure";
  try {
    await crypto.subtle.generateKey({ name: "X25519" }, false, ["deriveBits"]);
    return null;
  } catch {
    return "old_browser";
  }
}

export function checkFile(file) {
  checkName(file.name);
  if (file.size > MAX_FILE) throw new VaultError("too_large");
}

export class Exchange {
  #open = new Set();
  #session = null;
  #cancelled = false;

  constructor({ base, access, view }) {
    this.base = base;
    this.access = access;
    this.view = view;
  }

  #pairing() {
    return {
      base: this.base,
      access: this.access,
      onRoom: this.view.room,
      onPaired: this.view.paired,
      track: (channel) => {
        if (this.#cancelled) {
          channel.close();
          throw new VaultError("cancelled");
        }
        this.#open.add(channel);
        return channel;
      },
    };
  }

  async #run(work) {
    try {
      return await work();
    } catch (e) {
      // After the last piece, they may already have the file: "cancelled" would be false.
      throw this.#cancelled && e.code !== "unconfirmed" ? new VaultError("cancelled") : e;
    } finally {
      this.#session?.close(); // on every path: keys dropped, sockets closed
      for (const channel of this.#open) channel.close();
    }
  }

  async #secure(transport, role) {
    this.#session = await runHandshake(transport, role);
    await this.#session.confirm(this.view.askSafetyCode);
    return this.#session;
  }

  send(file) {
    return this.#run(async () => {
      checkFile(file);
      let bytes;
      try {
        bytes = new Uint8Array(await file.arrayBuffer());
      } catch {
        throw new VaultError("unreadable");
      }
      const transport = await hostRoom(this.#pairing());
      const session = await this.#secure(transport, Role.SENDER);
      this.view.started({ name: file.name, size: bytes.length });
      return sendFile(session, { name: file.name, bytes }, this.view.progress);
    });
  }

  receive(code) {
    return this.#run(async () => {
      const transport = await joinRoom({ ...this.#pairing(), room: normalizeRoom(code) });
      const session = await runHandshake(transport, Role.RECEIVER);
      this.#session = session;
      // The sender may start as soon as both have approved, so make room just before.
      await session.confirm(async (code) => {
        const yes = await this.view.askSafetyCode(code);
        if (yes === true) transport.allow(INBOX_FOR_FILE);
        return yes;
      });
      this.view.started(null);
      try {
        return await receiveFile(session, {
          onMetadata: (m) => this.view.started({ name: m.filename, size: m.size }),
          progress: this.view.progress,
        });
      } catch (e) {
        if (e.code === "protocol" && !this.#cancelled) await session.abort("protocol_error");
        throw e;
      }
    });
  }

  async cancel() {
    if (this.#cancelled) return;
    this.#cancelled = true;
    await this.#session?.abort("cancelled");
    for (const channel of this.#open) channel.close();
  }
}
