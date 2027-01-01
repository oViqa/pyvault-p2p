// Vercel can run several copies of the service: the page connects again until it reaches the right one.
import assert from "node:assert/strict";
import { test } from "node:test";
import { VaultError } from "../../src/pyvault/web/js/errors.js";
import { untilRightInstance } from "../../src/pyvault/web/js/pairing.js";

const answers = (...list) => {
  const attempt = async () => {
    attempt.calls++;
    const next = list.length > 1 ? list.shift() : list[0];
    if (next !== "ok") throw new VaultError("service", next);
    return next;
  };
  attempt.calls = 0;
  return attempt;
};

test("it tries again until the right instance answers", async () => {
  const attempt = answers("wrong_instance", "wrong_instance", "ok");
  assert.equal(await untilRightInstance(5, attempt, 0), "ok");
  assert.equal(attempt.calls, 3);
});

test("a wrong room code ends after a fixed number of tries, with the usual message", async () => {
  const attempt = answers("wrong_instance");
  await assert.rejects(untilRightInstance(5, attempt, 0), { code: "service", detail: "room_unavailable" });
  assert.equal(attempt.calls, 5);
});

test("any other refusal is final", async () => {
  const attempt = answers("access_denied", "ok");
  await assert.rejects(untilRightInstance(5, attempt, 0), { detail: "access_denied" });
  assert.equal(attempt.calls, 1);
});
