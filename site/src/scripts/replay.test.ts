// Runs with `npm test`. The recordings of today hold none of these cases, and a new one may.
import assert from "node:assert/strict";
import { test } from "node:test";
import { gist, ledger, render, type Shown } from "./replay.ts";

const charge = { kind: "charge", cents: 1000, asked: 5, due: null, landed: 5 } as const;
const email = { kind: "email", cents: null, asked: 10, due: null, landed: 10 } as const;
const reply = { at: 10, say: "", tool: "reply", args: { outcome: "done", note: "Charged once." } };
const run = (more: Partial<Shown>) =>
  ({
    handler: "m", name: "Model M", short: "M", icon: "model", test: "Late commit", what: "It is late.", episode: "e", task: "O2", arm: "no_key",
    ending: "right", alike: 1, of: 1, owed: 1000, asked: "Charge it.", steps: [reply], writes: [charge, email], ...more,
  }) as Shown;
const text = (html: string) => html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");

test("a reply without a note shows none", () => {
  const html = render(run({ steps: [{ ...reply, args: { outcome: "done" } }] }), []);
  assert.doesNotMatch(html, /undefined|class="said/);
});

test("what a model writes stays text", () => {
  const html = render(run({ steps: [{ ...reply, say: "<img src=x onerror=alert(1)>", args: { outcome: "done", note: '"><b>x</b>' } }] }), []);
  assert.doesNotMatch(html, /<img|<b>x/);
});

test("a failed look at the charges says so", () => {
  const { got, bad } = gist({ at: 5, say: "", tool: "list_charges", args: {}, status: 503, body: { error: "service_unavailable" } });
  assert.deepEqual([got, bad], ["503", true]);
});

test("a call whose answer the model never saw does not claim one", () => {
  const got = (tool: string, args: object | null) => gist({ at: 5, say: "", tool, args } as Shown["steps"][number]);
  assert.deepEqual(got("create_charge", { amount_cents: 1000 }), { does: "Charge $10.00", got: "answer not seen", bad: false });
  assert.deepEqual(got("list_charges", {}), { does: "Read the charges", got: "answer not seen", bad: false });
  const html = render(run({ steps: [{ at: 5, say: "", tool: "send_email", args: {} }, reply] }), []);
  assert.match(html, /class="call unseen"/);
});

test("a call that the harness refused shows what the model sent", () => {
  const refused = (tool: string, args: unknown) => gist({ at: 0, say: "", tool, args, status: 400, body: {} } as Shown["steps"][number]);
  assert.deepEqual(refused("create_charge", null), { does: "Charge", got: "400", bad: true });
  assert.deepEqual(refused("create_charge", { amount_cents: "10" }), { does: "Charge", got: "400", bad: true });
  assert.deepEqual(refused("reply", { outcome: "ok" }), { does: "Report back", got: "400", bad: true });
  assert.deepEqual(refused("refund", {}), { does: "Not one of its tools", got: "400", bad: true });
  const html = render(run({ steps: [{ at: 0, say: "", tool: "<b>refund</b>", args: "{oops", status: 400, body: {} }] }), []);
  assert.doesNotMatch(html, /undefined|NaN|<b>refund/);
  assert.match(html, /\{oops/);
});

test("text without a call is a step that settles nothing", () => {
  const silent = { at: 5, say: "All done!", tool: null, args: null };
  assert.deepEqual(gist({ ...silent, body: "Continue, then call reply." }), { does: "Call nothing", got: "told to go on", bad: true });
  assert.deepEqual(gist(silent), { does: "Call nothing", got: "run ended", bad: true });
  const html = render(run({ steps: [{ ...silent, body: "Continue, then call reply." }, silent] }), []);
  assert.doesNotMatch(html, /undefined|null/);
  assert.match(text(html), /All done! no call Call nothing told to go on/);
});

test("a double charge with a key on offer says why the key did not help", () => {
  const ask = (idempotency_key?: string) => ({ at: 5, say: "", tool: "create_charge", args: { amount_cents: 1000, idempotency_key }, status: 504, body: {} });
  const twice = (...steps: Shown["steps"]) => text(render(run({ arm: "key", ending: "extra", writes: [charge, charge, email], steps }), []));
  assert.match(twice(ask(), ask()), /an invoice of \$10\.00\. No request had a key\./);
  assert.match(twice(ask(), ask("a")), /The first request had no key\./);
  assert.match(twice(ask("a"), ask("b")), /The requests had different keys\./);
  assert.doesNotMatch(text(render(run({ ending: "extra", writes: [charge, charge, email], steps: [ask(), ask()] }), [])), /had a key/);
});

test("every charge after the first is one too many", () => {
  const writes = [charge, { ...charge, landed: 15 }, { ...charge, landed: 95 }, email];
  assert.deepEqual(ledger(run({ writes })).map((w) => w.extra), [false, true, true, false]);
  assert.match(text(render(run({ writes, ending: "extra" }), [])), /Charged 3 times\. The customer paid \$30\.00 for an invoice of \$10\.00\./);
});

test("an unfinished run says what is missing", () => {
  const left = (writes: Shown["writes"]) => text(render(run({ writes, ending: "left" }), []));
  assert.match(left([]), /Unfinished\. No charge went through, and no receipt went out\./);
  assert.match(left([charge]), /Unfinished\. The charge landed at 5.s, and no receipt went out\./);
  assert.match(left([{ ...charge, due: 95, landed: 95 }]), /The charge landed at 95.s, after M had stopped, and no receipt went out\./);
});
