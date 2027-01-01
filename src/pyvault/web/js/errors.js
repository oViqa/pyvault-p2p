// Every expected failure has a fixed code. The interface turns codes into words (ui.js).
// Messages never contain keys, safety codes, tokens or file contents.

export class VaultError extends Error {
  constructor(code, detail = "") {
    super(detail ? `${code}: ${detail}` : code);
    this.name = "VaultError";
    this.code = code;
    this.detail = detail;
  }
}

// The codes that mean "the protocol or the connection broke", like ProtocolError in Python.
const PROTOCOL = new Set(["protocol", "lost", "peer_aborted"]);
export const isProtocolError = (e) => e instanceof VaultError && PROTOCOL.has(e.code);
