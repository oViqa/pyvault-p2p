// How the background chooses its resolution.
import assert from "node:assert/strict";
import { test } from "node:test";
import { Sharpness } from "../../src/pyvault/web/js/scene.js";

const run = (s, gap, frames) => { for (let i = 0; i < frames; i++) s.frame(gap); return s.value; };

test("one hitch does not blur the picture", () => {
  const s = new Sharpness();
  run(s, 900, 10);
  assert.equal(run(s, 16.7, 600), 1);
});

test("a slow moment lowers it and it comes back", () => {
  const s = new Sharpness();
  assert.ok(run(s, 40, 60) < 1);
  assert.equal(run(s, 16.7, 600), 1);
});

test("a slow computer keeps the best size that it can draw, without going back and forth", () => {
  const s = new Sharpness();
  let changes = 0;
  for (let i = 0; i < 6000; i++) changes += s.frame(s.value > .8 ? 40 : 16.7);
  assert.equal(s.value, .75);
  assert.equal(changes, 3); // down, one new try, down for good
});

test("it never goes below the floor", () => {
  assert.equal(run(new Sharpness(), 60, 3000), .5);
});
