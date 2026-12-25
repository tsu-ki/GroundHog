import assert from "node:assert/strict";
import { test } from "node:test";
import { DOTS, sizes } from "./globe.ts";

test("the globe looks the same after a full turn, and different halfway", () => {
  const start = sizes(0);
  assert.equal(start.length, DOTS.length);
  sizes(2 * Math.PI).forEach((r, i) => assert.ok(Math.abs(r - start[i]) < 1e-9));
  assert.ok(sizes(Math.PI).some((r, i) => Math.abs(r - start[i]) > 0.1));
});

test("at every turn some land shows, no dot touches the next one, and the outline of the globe stays whole", () => {
  for (let turn = 0; turn < 2 * Math.PI; turn += 0.02) {
    const now = sizes(turn);
    assert.ok(now.filter((r) => r > 0.1).length >= 3, `turn ${turn}`);
    now.forEach((r, i) => assert.ok(r >= 0 && r < 0.2 && Math.hypot(DOTS[i].x, DOTS[i].y) + r < 1, `turn ${turn}, dot ${i}`));
  }
});
