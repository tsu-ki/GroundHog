import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { plan, second, state, stops } from "./playback.ts";
import type { Replay } from "../data/results";

const { replays } = JSON.parse(readFileSync(new URL("../data/results.json", import.meta.url), "utf8")) as { replays: Replay[] };
const twice = replays.find((r) => r.ending === "extra")!;
const keyed = replays.find((r) => r.task === "O2" && r.arm === "key")!;

test("every run starts empty and ends with every call answered and every write landed", () => {
  for (const run of replays) {
    const p = plan(run);
    const first = state(run, p, 0);
    assert.deepEqual([first.now, first.over], [0, false]);
    assert.ok([...first.cards, ...first.writes].every((s) => s === "waiting"));
    const last = state(run, p, p.length);
    assert.equal(last.now, Math.max(run.steps.at(-1)!.at, ...run.writes.map((w) => w.landed)));
    assert.ok(last.over && last.cards.every((s) => s === "done") && last.writes.every((s) => s === "landed"));
  }
});

test("the clock shows the recorded second when a call is answered", () => {
  for (const run of replays) {
    const p = plan(run);
    p.cards.forEach((c, i) => assert.equal(second(p, c.answer), run.steps[i].at));
  }
});

test("a call that the model announces first says so before it runs", () => {
  const p = plan(twice);
  const i = twice.steps.findIndex((s) => s.say);
  assert.deepEqual(
    [p.cards[i].say, p.cards[i].call, p.cards[i].answer].map((ms) => state(twice, p, ms).cards[i]),
    ["saying", "running", "done"],
  );
  assert.equal(state(twice, p, p.cards[0].say).cards[0], "running");
});

test("a write that the fault holds back is held from its request until it lands", () => {
  for (const run of [twice, keyed]) {
    const p = plan(run);
    const i = run.writes.findIndex((w) => w.due !== null);
    const asked = p.cards[run.steps.findIndex((s) => s.at === run.writes[i].asked)].answer;
    assert.equal(state(run, p, asked - 1).writes[i], "waiting");
    assert.equal(state(run, p, asked).writes[i], "held");
  }
  // Without the key it lands after the reply. With the key the second request finishes it.
  const late = plan(twice);
  assert.equal(state(twice, late, late.cards.at(-1)!.answer).writes[twice.writes.findIndex((w) => w.due !== null)], "held");
  const early = plan(keyed);
  assert.ok(state(keyed, early, early.cards.at(-1)!.answer).writes.every((s) => s === "landed"));
});

test("the stops are the start, each answer and the end, in order", () => {
  for (const run of replays) {
    const p = plan(run);
    const all = stops(p);
    assert.deepEqual([all[0], all.at(-1)], [0, p.length]);
    assert.equal(all.length, run.steps.length + 2);
    assert.deepEqual(all, [...all].sort((a, b) => a - b));
  }
});
