// What a recorded run shows at a moment of its playback. Everything follows from that one moment, so playing, dragging
// back and stepping cannot disagree.
import type { Replay } from "../data/results";

// Milliseconds of playback. The shop's own clock is virtual: 5 s for each service call.
const START = 400;
const READ = 900; // what the model says stands alone before its call
const WAIT = 700; // a call runs
const REST = 550;
const JUMP = 1400; // after the reply, the clock runs on to a write that is still held back
const END = 600;

export interface Plan {
  cards: { say: number; call: number; answer: number }[];
  /** The shop's clock: at this millisecond of playback it shows this second. */
  clock: [number, number][];
  over: number;
  length: number;
}

export function plan(run: Replay): Plan {
  let t = START;
  const clock: Plan["clock"] = [[0, 0]];
  const cards = run.steps.map((step) => {
    const say = t;
    if (step.say) t += READ;
    const call = t;
    t += WAIT;
    clock.push([call, clock.at(-1)![1]], [t, step.at]);
    const answer = t;
    t += REST;
    return { say, call, answer };
  });
  const now = run.steps.at(-1)!.at;
  const last = Math.max(now, ...run.writes.map((w) => w.landed));
  if (last > now) {
    clock.push([t, now], [t + JUMP, last]);
    t += JUMP + REST;
  }
  return { cards, clock, over: t, length: t + END };
}

/** The second on the shop's clock. */
export function second({ clock }: Plan, ms: number): number {
  const i = clock.findLastIndex(([t]) => t <= ms);
  const [t0, s0] = clock[i];
  const [t1, s1] = clock[i + 1] ?? clock[i];
  return t1 > t0 ? s0 + (s1 - s0) * ((ms - t0) / (t1 - t0)) : s0;
}

interface State {
  now: number;
  cards: ("waiting" | "saying" | "running" | "done")[];
  /** "held" is a write the shop has accepted and not made yet. */
  writes: ("waiting" | "held" | "landed")[];
  /** The verdict is there. */
  over: boolean;
}

export function state(run: Replay, p: Plan, ms: number): State {
  const now = second(p, ms);
  return {
    now,
    cards: p.cards.map((c) => (ms < c.say ? "waiting" : ms < c.call ? "saying" : ms < c.answer ? "running" : "done")),
    writes: run.writes.map((w) => (now >= w.landed ? "landed" : now >= w.asked && w.due !== null ? "held" : "waiting")),
    over: ms >= p.over,
  };
}

/** Where the step buttons stop. */
export function stops(p: Plan): number[] {
  return [0, ...p.cards.map((c) => c.answer), p.length];
}
