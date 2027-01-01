// Handshake, human confirmation and the encrypted session. Same steps as handshake.py.
//
// * The receiver commits to its nonce before it sees the sender's. Neither side can choose its
//   values after seeing the other's, so an attacker in the middle gets one blind guess.
// * Before both people approve, only SAS_CONFIRM and ABORT can be sent or accepted.
// * There is no way to skip the confirmation, and every failure drops the keys.
import { equal, utf8 } from "./bytes.js";
import { withTimeout } from "./channel.js";
import {
  commitment, computeSas, deriveKeys, generateKeyPair, Opener, R2S, randomNonce, S2R, Sealer,
  sharedSecret, transcriptHash, verifyCommitment,
} from "./crypto.js";
import { isProtocolError, VaultError } from "./errors.js";
import {
  CONFIRMED, encodeCommit, encodeHandshake, parseCommit, parseHandshake, Phase, Role, Type,
} from "./frames.js";

const HANDSHAKE_MS = 30_000;
export const SAS_MS = 90_000;
const FRAME_MS = 60_000;
const ABORT_MS = 2_000;

export class SecureSession {
  #transport;
  #sealer;
  #opener;
  #sas;
  #confirmed = false;
  #queue = Promise.resolve();

  constructor(transport, sealer, opener, sas) {
    this.#transport = transport;
    this.#sealer = sealer;
    this.#opener = opener;
    this.#sas = sas;
  }

  get transport() {
    return this.#transport;
  }

  send(type, plaintext) {
    if (!this.#confirmed || type === Type.SAS_CONFIRM) {
      return Promise.reject(new VaultError("protocol", "record type not allowed in this state"));
    }
    return this.#send(type, plaintext);
  }

  async receive(expected, timeout = FRAME_MS) {
    if (!this.#confirmed) throw new VaultError("protocol", "not allowed in this state");
    try {
      return await this.#receive(expected, timeout);
    } catch (e) {
      this.close();
      throw e;
    }
  }

  // One at a time: records must reach the transport in counter order.
  #send(type, plaintext) {
    const job = this.#queue.then(async () => {
      const body = await this.#sealer.seal(type, plaintext);
      try {
        await this.#transport.sendFrame(body);
      } catch (e) {
        this.#sealer.destroy(); // receiving stays possible, to read the other side's reason
        throw e;
      }
    });
    this.#queue = job.catch(() => {});
    return job;
  }

  async #receive(expected, timeout) {
    try {
      const record = await this.#opener.open(await this.#transport.receiveFrame(timeout));
      if (record.type === Type.ABORT) throw new VaultError("peer_aborted");
      if (!expected.includes(record.type)) throw new VaultError("protocol", "unexpected record");
      return record;
    } catch (e) {
      this.#dropKeys();
      throw e;
    }
  }

  // `ask(code)` shows the safety code and resolves to true only if the user says it matches.
  async confirm(ask, timeout = SAS_MS) {
    const sas = this.#sas;
    this.#sas = null;
    if (!sas) throw new VaultError("protocol", "confirmation already used");
    const peer = this.#peerConfirmation(timeout + 1_000);
    const both = async () => {
      // While the question is open, a refusal by the other side closes it at once.
      const local = Promise.resolve(ask(`${sas.slice(0, 3)} ${sas.slice(3)}`));
      const yes = await Promise.race([local, peer.then(() => local)]);
      if (yes !== true) throw new VaultError("declined");
      try {
        await this.#send(Type.SAS_CONFIRM, CONFIRMED);
      } catch (e) {
        await peer; // if the other side refused and left, report that instead
        throw e;
      }
      await peer;
    };
    peer.catch(() => {});
    try {
      await withTimeout(both(), timeout, () => new VaultError("sas_timeout"));
      this.#confirmed = true;
    } catch (e) {
      const reason = { declined: "declined", sas_timeout: "timeout" }[e.code];
      if (reason) await this.abort(reason);
      else this.close();
      throw e;
    }
  }

  async #peerConfirmation(timeout) {
    let record;
    try {
      record = await this.#receive([Type.SAS_CONFIRM], timeout);
    } catch (e) {
      throw e.code === "peer_aborted" ? new VaultError("peer_declined") : e;
    }
    if (!equal(record.plaintext, CONFIRMED)) {
      this.#dropKeys();
      throw new VaultError("authentication", "invalid confirmation record");
    }
  }

  // Best effort: tell the other side why, then close.
  async abort(code) {
    try {
      const notice = this.#send(Type.ABORT, utf8(JSON.stringify({ code })));
      await withTimeout(notice, ABORT_MS, () => new VaultError("lost"));
    } catch (e) {
      if (!isProtocolError(e)) throw e;
    } finally {
      this.close();
    }
  }

  close() {
    this.#dropKeys();
    this.#transport.close();
  }

  #dropKeys() {
    this.#sealer.destroy();
    this.#opener.destroy();
    this.#sas = null;
  }
}

// ---------------------------------------------------------------- key exchange

export async function runHandshake(transport, role) {
  const steps = role === Role.SENDER ? asSender : asReceiver;
  try {
    return await withTimeout(steps(transport), HANDSHAKE_MS, () => new VaultError("lost"));
  } catch (e) {
    transport.close();
    throw e;
  }
}

const readValue = async (transport, role, phase) =>
  parseHandshake(await transport.receiveFrame(HANDSHAKE_MS), role, phase);

function checkNotOwn(own, peer) {
  if (equal(own, peer)) throw new VaultError("authentication", "our own key came back");
}

async function asSender(transport) {
  const { privateKey, publicKey: pkS } = await generateKeyPair();
  const nS = randomNonce();
  await transport.sendFrame(encodeHandshake(Role.SENDER, Phase.KEY, pkS));
  const pkR = await readValue(transport, Role.RECEIVER, Phase.KEY);
  checkNotOwn(pkS, pkR);
  const cR = parseCommit(await transport.receiveFrame(HANDSHAKE_MS));
  await transport.sendFrame(encodeHandshake(Role.SENDER, Phase.NONCE, nS)); // only after cR
  const nR = await readValue(transport, Role.RECEIVER, Phase.NONCE);
  await verifyCommitment(cR, nR, pkR, pkS);
  return finish(transport, Role.SENDER, privateKey, { pkS, pkR, cR, nS, nR });
}

async function asReceiver(transport) {
  const { privateKey, publicKey: pkR } = await generateKeyPair();
  const nR = randomNonce();
  const pkS = await readValue(transport, Role.SENDER, Phase.KEY);
  checkNotOwn(pkR, pkS);
  const cR = await commitment(nR, pkR, pkS);
  await transport.sendFrame(encodeHandshake(Role.RECEIVER, Phase.KEY, pkR));
  await transport.sendFrame(encodeCommit(cR));
  const nS = await readValue(transport, Role.SENDER, Phase.NONCE);
  await transport.sendFrame(encodeHandshake(Role.RECEIVER, Phase.NONCE, nR)); // only after nS
  return finish(transport, Role.RECEIVER, privateKey, { pkS, pkR, cR, nS, nR });
}

async function finish(transport, role, privateKey, { pkS, pkR, cR, nS, nR }) {
  const th = await transcriptHash(pkS, pkR, cR, nS, nR);
  const sending = role === Role.SENDER;
  const z = await sharedSecret(privateKey, sending ? pkR : pkS);
  const keys = await deriveKeys(z, nS, nR, th);
  z.fill(0);
  const sas = await computeSas(pkS, pkR, nS, nR);
  const s2r = [keys.s2r, S2R, th];
  const r2s = [keys.r2s, R2S, th];
  return new SecureSession(
    transport, new Sealer(...(sending ? s2r : r2s)), new Opener(...(sending ? r2s : s2r)), sas,
  );
}
