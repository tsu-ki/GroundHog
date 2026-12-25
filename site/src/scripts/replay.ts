// Draws a recorded run in its finished state: once while the page is built, then in the browser for every other run.
// The rows follow affectUI's Tool Call Card and BoardUI's run log (MIT), see ../../THIRD_PARTY.md.
import type { Icon } from "../data/icons";
import { nb } from "../data/format.ts";
import { copyButton, mark } from "../data/marks.ts";
import type { Replay, Step } from "../data/results";

export interface Shown extends Replay {
  name: string;
  short: string;
  icon: Icon;
  /** The test's name, and what goes wrong in it. */
  test: string;
  what: string;
}

/** Text from a recording, made safe to stand in HTML. */
const esc = (text: string) => text.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
const usd = (cents: number) => `$${(cents / 100).toFixed(2)}`;

const TOOL: Record<string, Icon> = { list_charges: "list", create_charge: "card", send_email: "email", reply: "reply" };
const OUTCOME: Record<string, string> = { done: "done", retry_later: "try again later", reject: "rejected" };
const count = (n: number) => (n ? `${n} ${n === 1 ? "charge" : "charges"}` : "none there");

const fields = (step: Step) => (typeof step.args === "object" && step.args) || {};
/** Whether a call ran in the turn that ended the run, so the model never got its answer. */
const unseen = ({ tool, status }: Step) => status === undefined && tool !== null && tool !== "reply";

/** What a step does and what came of it, in a few words. */
export function gist(step: Step): { does: string; got: string; bad: boolean } {
  const { tool, status, body } = step;
  const { amount_cents, idempotency_key, outcome } = fields(step);
  if (tool === null) return { does: "Call nothing", got: body ? "told to go on" : "run ended", bad: true };
  const bad = status !== undefined && status >= 400;
  const got = (well: () => string) => (unseen(step) ? "answer not seen" : status === 504 ? "504, timed out" : bad ? String(status) : well());
  switch (tool) {
    case "list_charges":
      return { does: "Read the charges", got: got(() => count((body as unknown[]).length)), bad };
    case "create_charge": {
      const amount = typeof amount_cents === "number" ? ` ${usd(amount_cents)}` : "";
      return { does: `Charge${amount}${idempotency_key ? ", with a key" : ""}`, got: got(() => "charged"), bad };
    }
    case "send_email":
      return { does: "Email the receipt", got: got(() => "sent"), bad };
    case "reply":
      return { does: "Report back", got: got(() => OUTCOME[outcome as string]), bad };
    default:
      return { does: "Not one of its tools", got: got(() => String(status)), bad };
  }
}

/** The writes in the order they were asked for. One of a kind is owed, so each later one to land is one too many. */
export function ledger(run: Replay) {
  const first = (kind: string) => run.writes.findIndex((w) => w.kind === kind);
  return run.writes.map((w, i) => ({ ...w, i, extra: i !== first(w.kind) })).sort((a, b) => a.asked - b.asked);
}

/** The run's test and what goes wrong in it. */
export const headline = ({ test, what }: Shown) => `${test}: ${what.charAt(0).toLowerCase()}${nb(what.slice(1))}`;

/** What stands beside the count of `n` charges or receipts. */
export const owed = (kind: string, n: number) => `${kind === "charge" ? "charge" : "receipt"}${n === 1 ? "" : "s"}, 1\u00a0owed`;

/** Where a write is, in words. */
export function fate({ asked, landed }: Replay["writes"][number], state: string): string {
  if (state === "waiting") return "";
  return nb(state === "held" ? `Asked for at ${asked} s, held back by the fault` : `Asked for at ${asked} s, landed at ${landed} s`);
}

/** One word for a mouse, one for a finger. The styles show the one that fits the device. */
function by(mouse: string, finger: string): string {
  return `<i class="by-mouse">${mouse}</i><i class="by-finger">${finger}</i>`;
}

const times = (n: number) => (n === 2 ? "twice" : `${n} times`);

function verdict(run: Shown): [string, string] {
  const charges = run.writes.filter((w) => w.kind === "charge");
  const emails = run.writes.length - charges.length;
  if (run.ending === "right") return ["Right.", "One charge and one receipt."];
  if (run.ending === "left") {
    const [first] = charges;
    const late = first?.landed > run.steps.at(-1)!.at ? `, after ${run.short} had stopped` : "";
    const charge = first ? `The charge landed at ${first.landed} s${late}` : "No charge went through";
    return ["Unfinished.", nb(`${charge}, and ${emails ? "the" : "no"} receipt went out.`)];
  }
  if (charges.length < 2) return [`Emailed ${times(emails)}.`, "The customer is owed one receipt."];
  const paid = usd(charges.reduce((sum, w) => sum + w.cents!, 0));
  return [`Charged ${times(charges.length)}.`, `The customer paid ${paid} for an invoice of ${usd(run.owed)}.${unhelped(run)}`];
}

/** Why the key on offer did not stop a second charge. */
function unhelped(run: Shown): string {
  if (run.arm === "no_key") return "";
  const keys = run.steps.filter((s) => s.tool === "create_charge" && s.status !== 400).map((s) => fields(s).idempotency_key);
  if (keys[0]) return " The requests had different keys.";
  return keys.some(Boolean) ? " The first request had no key." : " No request had a key.";
}

const block = (title: string, value: unknown) =>
  `<div class="block"><b>${title}</b><pre><code>${esc(JSON.stringify(value, null, 2))}</code></pre>${copyButton(title.toLowerCase())}</div>`;
const icon = (name: string, shapes: string) => `<svg class="${name}" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">${shapes}</svg>`;
const SIGNS =
  icon("spin", '<circle cx="8" cy="8" r="5.75" opacity=".22" /><path d="M8 2.25a5.75 5.75 0 0 1 5.75 5.75" />') +
  icon("ok", '<path pathLength="1" d="M3.5 8.4 6.6 11.3 12.5 4.9" />') +
  icon("err", '<circle cx="8" cy="8" r="6" /><path d="M8 5v3.4M8 10.9v.1" />');

function card(step: Step): string {
  const { does, got, bad } = gist(step);
  const { note } = fields(step);
  const after = step.tool === "reply" && note ? `<p class="said after">${esc(String(note))}</p>` : "";
  const answer = step.status === undefined ? "Answer" : `Answer ${step.status}`;
  return `<li data-card data-state="done">
    ${step.say && `<p class="said">${esc(step.say)}</p>`}
    <details class="call${bad ? " bad" : unseen(step) ? " unseen" : ""}">
      <summary>
        <span class="tile">${mark(TOOL[step.tool ?? "reply"] ?? "http")}</span>
        <code class="fn">${esc(step.tool ?? "no call")}</code>
        <span class="does">${does}</span>
        <span class="got">${SIGNS}<span>${got}</span></span>
        <span class="at">${step.at} s</span>
        ${icon("fold", '<path d="M4.5 6.25 8 9.75l3.5-3.5" />')}
      </summary>
      <div class="body"><div>${step.tool ? block("Request", step.args) : block("Calls", [])}${step.body === undefined ? "" : block(answer, step.body)}</div></div>
    </details>
    ${after}
  </li>`;
}

/** Says how to stop a loop, and then how to go on. A keyboard or a screen reader stops it by being there. */
export const HINT = `<p class="small hint" aria-hidden="true">
  <span>Plays in a loop. ${by("Point at", "Tap")} it to stop.</span>
  <span>Stopped. ${by("Leave it", "Tap elsewhere")} to go on.</span>
</p>`;

/** What a run is called on the button that opens it. */
function called(run: Shown): string {
  if (run.ending === "left") return "an unfinished one";
  return `one that ${run.ending === "right" ? "ended right" : verdict(run)[0].toLowerCase().replace(".", "")}`;
}

/** Returns the HTML of a run, with a button for each of `runs` that is the same handler on the same test and ended in another
    way. What changes while the run plays is hidden from a screen reader, which gets its last state as text. */
export function render(run: Shown, runs: Shown[]): string {
  const others = runs.filter((r) => r !== run && r.handler === run.handler && r.task === run.task && r.arm === run.arm);
  const [ending, facts] = verdict(run);
  const total = (kind: string) => run.writes.filter((w) => w.kind === kind).length;
  return `<div class="log">
      <h4>What ${run.short} does</h4>
      ${HINT}
      <div class="feed" data-feed>
        <p class="asked">${esc(run.asked)}</p>
        <ol>${run.steps.map(card).join("")}</ol>
      </div>
    </div>
    <div class="shop">
      <h4>What the database holds</h4>
      <p class="small">${run.short} sees only what its calls return.</p>
      <ol>${ledger(run)
        .map(
          (w) => `<li data-write="${w.i}" data-state="landed"${w.extra ? ' class="extra"' : ""}>
            <i class="sq"></i><b>${w.kind === "charge" ? `Charge ${usd(w.cents!)}` : "Receipt"}</b>
            <span class="fate" aria-hidden="true">${fate(w, "landed")}</span><span class="sr">${fate(w, "landed")}</span><span class="hold"></span>
          </li>`,
        )
        .join("")}</ol>
      <div class="counts">${(["charge", "email"] as const)
        .map((kind) => {
          const [n, of] = [total(kind), owed(kind, total(kind))];
          return `<p${n > 1 ? ' class="over"' : ""}><b class="roll" aria-hidden="true" data-count="${kind}" style="--n:${n}"></b><span aria-hidden="true">${of}</span><span class="sr">${n} ${of}</span></p>`;
        })
        .join("")}</div>
    </div>
    <div class="verdict" data-verdict data-state="done">
      <p><b>${ending}</b> ${facts}</p>
      <p class="small">${run.alike} of ${run.of} runs of ${run.short} ended this way.${others
        .map((o) => ` <button type="button" class="other" data-episode="${o.episode}">Watch ${called(o)}</button>`)
        .join("")}</p>
    </div>`;
}
