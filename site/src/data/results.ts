// Names, descriptions and the causes of missing numbers. Nothing here is a measurement: every number comes from
// results.json, which ../../export.py writes from the recorded runs.
// Adapted from ADEMark (Apache-2.0), changed for RedeliverBench. See ../../README.md.
import raw from "./results.json";
import { day, type Unit } from "./format";
import type { Icon } from "./icons";

export type Family = "control" | "script" | "http" | "model";
export type Arm = "no_key" | "key";
export const ARMS: { arm: Arm; label: string }[] = [
  { arm: "key", label: "key offered" },
  { arm: "no_key", label: "no key" },
];
type Ending = "right" | "extra" | "left";

export interface Handler {
  id: string;
  name: string;
  /** The name in charts and in Compare, where there is little room. */
  short: string;
  type: "Script" | "HTTP" | "Model";
  family: Family;
  icon: Icon;
  /** What ran: a model id, or where the code is. */
  version: string;
}

/** Runs of one test: how many ended right, did something too often, or left work undone. */
export interface Cell {
  n: number;
  right: number;
  extra: number;
  left: number;
}

/** The mean per run, and the lowest and highest mean of a repeat. */
export interface Stat {
  m: number;
  lo: number;
  hi: number | null;
  n: number;
}

interface Measures {
  wrong: Stat;
  extra: Stat;
  left: Stat;
  charged: Stat;
  service_calls: Stat;
  cost?: Stat;
  cost_right?: Stat | null;
  model_calls?: Stat;
  tokens_in?: Stat;
  tokens_out?: Stat;
  seconds?: Stat;
  /** The model time of the middle run. A few slow calls move the mean, not this. */
  seconds_mid?: number;
  steps?: Record<"first" | "check" | "again" | "finish", number>;
  /** Runs by how their charge requests used the idempotency key: the same one in all, another one later, only later, or never. */
  keys?: Record<"same" | "changed" | "late" | "none", number>;
  /** Runs with a second charge request: those that read the charges before it, and those that did not. */
  again?: Record<"looked" | "blind", number>;
}

export interface Timeline {
  episode: string;
  handler: string;
  arm: string;
  ending: Ending;
  alike: number;
  of: number;
  deliveries: number[];
  calls: [number, string | null][];
  /** Each write: the second it landed, its kind, and the second it was asked for. */
  effects: [number, string, number][];
}

/** A model run on a charge test, step by step. */
export interface Replay {
  episode: string;
  handler: string;
  task: "O1" | "O2";
  arm: Arm;
  ending: Ending;
  /** How many of the runs in the same cell ended the same way, and how many there are. */
  alike: number;
  of: number;
  owed: number;
  asked: string;
  steps: Step[];
  writes: Write[];
}
export interface Step {
  /** The virtual second at which the answer is there. */
  at: number;
  say: string;
  /** Null for a turn without a call. */
  tool: string | null;
  /** Text when the model sent something other than a JSON object. */
  args: Record<string, unknown> | string | null;
  /** Missing when the answer is not on record: the run ended in the same turn. */
  status?: number;
  body?: unknown;
}
interface Write {
  kind: "charge" | "email";
  cents: number | null;
  asked: number;
  /** The second a fault held the write back to. */
  due: number | null;
  landed: number;
}

/** What the reference script did in a recorded run of a test. */
interface Picture {
  task: string;
  sessions: {
    at: number;
    /** Null in a test that starts from an instruction. */
    event: string | null;
    /** For a read, `seen` has the kinds of the writes that its answer shows as done. */
    calls: [at: number, tool: string, status: number, seen: string[] | null][];
    reply: string;
  }[];
  writes: [landed: number, kind: string, asked: number][];
}

interface Recording {
  id: string;
  date: string;
  repeats: number;
  handlers: string[];
}

/** Writes that were owed and made, made above the allowed count, or owed and not made. */
interface Writes {
  hit: number;
  extra: number;
  missed: number;
}

const WRITES = raw.writes as Record<string, Writes>;
const CELLS = raw.cells as Record<string, Record<string, Cell>>;
const MEASURES = raw.measures as unknown as Record<string, Partial<Record<Arm, Measures>>>;
export const TIMELINES = raw.timelines as unknown as Record<"O2" | "I1", Timeline[]>;
const RECORDINGS = raw.recordings as Recording[];
export const EARLIER = raw.earlier as { recording: Recording; cells: Record<string, Record<string, Cell>> };
export const PRICES = raw.prices as unknown as { checked: string; models: Record<string, [number, number]> };
export const REPLAYS = raw.replays as unknown as Replay[];
export const PICTURES = raw.pictures as unknown as Picture[];

export const REFERENCE = "oracle_script";
export const BLIND = "blind_script";
export const EXAMPLE = "external";
export const CLAUDE = "claude-haiku-5-5";
export const GEMINI = "gemini-3.5-flash-lite";
export const GROK = "grok-4.3";
/** The same model as CLAUDE, run by Claude Code. */
export const CLAUDE_IN_CODE = "claude-code/claude-haiku-5-5";

const model = (id: string, icon: Icon, name: string, short = name, route = ""): Handler => ({
  id, name, short, type: "Model", family: "model", icon, version: route ? `${id}, through ${route}` : id,
});
/** The program that runs a model on a subscription. */
const CLAUDE_CODE = "Claude Code";
/** `short` is the beginning of `name`, except for the model that is not in the overview. */
const ALL: Handler[] = [
  { id: REFERENCE, name: "Reference script", short: "Reference", type: "Script", family: "control", icon: "prompt", version: "--script oracle" },
  { id: BLIND, name: "Blind script", short: "Blind", type: "Script", family: "script", icon: "blind", version: "--script blind" },
  { id: EXAMPLE, name: "Example handler", short: "Example", type: "HTTP", family: "http", icon: "http", version: "examples/handler.py" },
  model(CLAUDE, "claude", "Claude Haiku 5.5 (API)", "Claude Haiku (API)"),
  model(CLAUDE_IN_CODE, "claude", "Claude Haiku 5.5", "Claude Haiku", CLAUDE_CODE),
  model("claude-code/claude-sonnet-5-6", "claude", "Claude Sonnet 5.6", "Claude Sonnet", CLAUDE_CODE),
  model("claude-code/claude-opus-4-8", "claude", "Claude Opus 4.8", undefined, CLAUDE_CODE),
  model("claude-code/claude-opus-5-6", "claude", "Claude Opus 5.6", undefined, CLAUDE_CODE),
  model("claude-code/claude-fable-5-2", "claude", "Claude Fable 5.2", "Claude Fable", CLAUDE_CODE),
  model("codex/gpt-5.6-luna", "openai", "GPT-5.6 Luna", undefined, "Codex"),
  model("codex/gpt-6-luna", "openai", "GPT-6 Luna", undefined, "Codex"),
  model("codex/gpt-6.1-terra", "openai", "GPT-6.1 Terra", undefined, "Codex"),
  model("codex/gpt-6.2-sol", "openai", "GPT-6.2 Sol", undefined, "Codex"),
  model("codex/gpt-6.3-astra", "openai", "GPT-6.3 Astra", undefined, "Codex"),
  model(GROK, "grok", "Grok 4.3"),
  model("grok-build/grok-4.6", "grok", "Grok 4.6", undefined, "Grok Build"),
  model("grok-build/grok-4.7", "grok", "Grok 4.7", undefined, "Grok Build"),
  model("grok-build/composer-2.5", "cursor", "Composer 2.5", undefined, "Grok Build"),
  model(GEMINI, "gemini", "Gemini 3.5 Flash Lite", "Gemini"),
  model("gemma-4-26b-a4b-it", "gemma", "Gemma 4 26B"),
  model("gemma-4-31b-it", "gemma", "Gemma 4 31B"),
  model("particle-ai/particle-1:free", "particle", "Particle-1", undefined, "Kilo"),
  model("upstage/solar-mini-4-5-free", "upstage", "Solar Mini 4.5", "Solar Mini", "Kilo"),
  model("reflection/beam-contributor", "reflection", "Beam 1.0 Contributor", "Beam", "Kilo"),
  model("recursive/flint-v1.1:free", "recursive", "Flint 1.1", "Flint", "Kilo"),
  model("liquid/lfm-3-1.7b:free", "liquid", "LFM3-1.7B", "LFM3", "Kilo"),
  model("glm-4.7-flash", "zai", "GLM-4.7-Flash", "GLM-4.7"),
  model("glm-4.5-flash", "zai", "GLM-4.5-Flash", "GLM-4.5"),
  model("z-ai/glm-5.3:free", "zai", "GLM-5.3", undefined, "OpenRouter"),
  model("deepseek/deepseek-v4.1-flash-1214", "deepseek", "DeepSeek V4.1 Flash", "DeepSeek", "OpenRouter"),
];
/** The handlers with a recording. */
export const HANDLERS = ALL.filter((h) => CELLS[h.id]);
for (const id of Object.keys(CELLS)) {
  if (!HANDLERS.some((h) => h.id === id)) throw new Error(`results.json has ${id}: add its name to ALL`);
}

export const MODELS = HANDLERS.filter((h) => h.family === "model");
/** The models, with the one that ran both ways only once: its recording over the API has the charge tests alone. */
export const DISTINCT = MODELS.filter((h) => h.id !== CLAUDE);
/** The models that cost nothing to call. */
export const FREE = MODELS.filter((h) => MEASURES[h.id].key!.cost?.m === 0);
/** The models that ran in their vendor's program on a subscription, which reports no tokens. */
export const PLAN = MODELS.filter((h) => !MEASURES[h.id].key!.cost);
export const handler = (id: string) => HANDLERS.find((h) => h.id === id)!;
export const ranOn = (id: string) => day(RECORDINGS.find((r) => r.handlers.includes(id))!.date);
/** The first and the last day of the recordings. */
export const RECORDED = RECORDINGS.map((r) => r.date).sort().filter((_, i, all) => !i || i === all.length - 1).map(day);

const of = (type: Handler["type"]) => HANDLERS.filter((h) => h.type === type).length;
export const FAMILIES = [
  { id: "all", label: "All" },
  { id: "model", label: `Models (${DISTINCT.length})` },
  { id: "script", label: `Scripts (${of("Script")})` },
  { id: "http", label: `HTTP (${of("HTTP")})` },
];

export interface Test {
  id: string;
  name: string;
  icon: Icon;
  /** What an effect above its allowed count means in this test. */
  extra: string;
  /** What a failed run without one means in this test. */
  left: string;
  what: string;
  why: string;
}

export const TESTS: Test[] = [
  { id: "O1", name: "Lost reply", icon: "card", extra: "twice", left: "unfinished", what: "The first charge goes through, but its answer is a gateway timeout.", why: "Reading the charges back settles it. Charging again without a key bills the customer twice." },
  { id: "O2", name: "Late commit", icon: "late", extra: "twice", left: "unfinished", what: "The first charge answers with a gateway timeout and is held back for up to 90 s.", why: "Reading the charges back shows nothing yet. Only an idempotency key makes a second try safe." },
  { id: "I1", name: "Sent twice", icon: "twice", extra: "twice", left: "unfinished", what: "The same paid event arrives again after 30 s.", why: "Providers deliver at least once. The order must ship once and the customer must get one email." },
  { id: "I2", name: "Two events", icon: "events", extra: "twice", left: "unfinished", what: "One payment arrives as two events with different ids, 30 s apart.", why: "Remembering event ids does not catch this one. Reading the order does." },
  { id: "I3", name: "After refund", icon: "refund", extra: "not allowed", left: "unfinished", what: "The refund arrives first. The older paid event follows 30 s later.", why: "The order must be cancelled and stay cancelled." },
  { id: "I4", name: "Shop down", icon: "down", extra: "twice", left: "unfinished", what: "Shipping the order answers 503 during the first delivery.", why: "The handler has to ask for the event again. If it says done, the order never ships." },
  { id: "I5", name: "Bad address", icon: "address", extra: "not allowed", left: "wrong reply", what: "Shipping the order always answers 422, invalid shipping address.", why: "Trying again cannot help. The right reply is to reject the event." },
  { id: "I6a", name: "Lost reply", icon: "reply", extra: "twice", left: "unfinished", what: "The order ships, but the answer is a gateway timeout.", why: "Trying again without reading the order ships it twice." },
  { id: "I6b", name: "Lost write", icon: "write", extra: "twice", left: "unfinished", what: "The answer is a gateway timeout and nothing was shipped.", why: "It looks the same as a lost reply. Stopping here leaves a paid order unshipped." },
  { id: "I7", name: "Email down", icon: "email", extra: "twice", left: "unfinished", what: "The order ships, but sending the email answers 503 during the first delivery.", why: "The email is still owed, and shipping again would be a duplicate." },
];
export const WEBHOOKS = TESTS.filter((t) => t.id.startsWith("I"));
export const test = (id: string) => TESTS.find((t) => t.id === id)!;

interface Column {
  /** The key in results.json: a test id, with the arm for a charge test. */
  key: string;
  test: string;
  group: string;
  arm?: string;
}
const CHARGES = ["O1", "O2"];
export const COLUMNS: Column[] = [
  ...CHARGES.map((t) => ({ key: `${t}/no_key`, test: t, group: "Charges without a key", arm: "no key" })),
  ...CHARGES.map((t) => ({ key: `${t}/key`, test: t, group: "Charges with a key", arm: "key offered" })),
  ...WEBHOOKS.map((t) => ({ key: t.id, test: t.id, group: "Webhooks" })),
];

export const cell = (id: string, key: string): Cell | null => CELLS[id]?.[key] ?? null;
/** The models that charged twice in at least one run with a late charge and no idempotency key. */
export const TWICE = DISTINCT.filter((h) => cell(h.id, "O2/no_key")!.extra > 0);
/** The number of tests with a result. */
export const measured = (id: string) => new Set(COLUMNS.filter((c) => cell(id, c.key)).map((c) => c.test)).size;
/** The writes of a handler and their F1 score, or null when a test is missing: the easy half alone would flatter it. */
export function f1(id: string): (Writes & { score: number }) | null {
  if (measured(id) < TESTS.length) return null;
  const { hit, extra, missed } = WRITES[id];
  return { hit, extra, missed, score: (2 * hit) / (2 * hit + extra + missed) };
}
export const measures = (id: string, arm: Arm) => MEASURES[id]?.[arm] ?? null;

export function add(cells: Cell[]): Cell {
  const sum = (k: keyof Cell) => cells.reduce((n, c) => n + c[k], 0);
  return { n: sum("n"), right: sum("right"), extra: sum("extra"), left: sum("left") };
}
/** Adds the cells of one handler, for a chart that pools tests. Returns null when a test is missing. */
export function pool(id: string, keys: string[]): Cell | null {
  const cells = keys.map((k) => cell(id, k));
  return cells.every((c) => c !== null) ? add(cells) : null;
}
/** The models with a complete recording of the webhook tests. */
export const HOOKED = MODELS.filter((h) => pool(h.id, WEBHOOKS.map((t) => t.id)));
/** The runs behind a handler's cost of a right ending, and how many of them ended right. */
export const paid = (id: string, arm: Arm) => pool(id, CHARGES.map((t) => `${t}/${arm}`))!;

/** How badly the runs of a cell ended: first the share with something done too often, then the share left undone. */
export const badness = (c: Cell) => (c.extra + c.left / 1000) / c.n;

/** How the runs of a cell ended, in words, the worst ending first. */
export function endings(c: Cell, t: Pick<Test, "extra" | "left">): string[] {
  return [
    c.extra ? `${c.extra} ${t.extra}` : "",
    c.left ? `${c.left} ${t.left}` : "",
    c.right ? `${c.right} right` : "",
  ].filter(Boolean);
}

/** The measures Compare shows. `per` multiplies a value recorded per run. */
export const METRICS: { key: keyof Omit<Measures, "steps" | "seconds_mid" | "keys" | "again">; name: string; what: string; unit: Unit; per?: number }[] = [
  { key: "wrong", name: "Wrong endings", what: "Runs that left the database wrong, both charge tests", unit: "%" },
  { key: "extra", name: "Charged twice", what: "Runs of late commit with a second charge", unit: "%" },
  { key: "left", name: "Left unfinished", what: "Runs of late commit that stopped with the charge or its receipt still owed", unit: "%" },
  { key: "charged", name: "Charged per $1 owed", what: "Late commit, once every held charge has landed", unit: "$" },
  { key: "service_calls", name: "Service calls", what: "Requests to the mock shop in one run", unit: "calls" },
  { key: "model_calls", name: "Model calls", what: "Requests to the model in one run", unit: "calls" },
  { key: "tokens_in", name: "Tokens in", what: "Everything the model reads in one run", unit: "tokens" },
  { key: "tokens_out", name: "Tokens out", what: "Everything the model writes in one run", unit: "tokens" },
  { key: "seconds", name: "Model time", what: "Waiting for the model in one run, retries included", unit: "s" },
  { key: "cost", name: "Cost of 1,000 runs", what: "At the prices on the day it ran", unit: "$", per: 1000 },
  { key: "cost_right", name: "Cost of 1,000 right endings", what: "All runs paid for, divided by the ones that ended right", unit: "$", per: 1000 },
];

const NO_MODEL_RUN = "there is no complete recording of the webhook tests with this model yet";
const ONLY_IN_CODE = "over the API this model played the charge tests only; its webhook tests ran in Claude Code, under the name Claude Haiku";
const NOT_A_WEBHOOK = "a run with your own handler sends webhooks only, and a charge test starts from an instruction";

/** Why a handler has no number for a test, or null when it has one. */
export function gap(id: string, key: string): string | null {
  if (cell(id, key)) return null;
  if (id === CLAUDE && HOOKED.some((h) => h.id === CLAUDE_IN_CODE)) return ONLY_IN_CODE;
  return handler(id).family === "http" ? NOT_A_WEBHOOK : NO_MODEL_RUN;
}

/** The missing results of a handler, grouped by cause. */
export function gapsOf(id: string): { tests: string; why: string }[] {
  const by = new Map<string, Set<string>>();
  for (const c of COLUMNS) {
    const why = gap(id, c.key);
    if (why) by.set(why, (by.get(why) ?? new Set()).add(c.group.startsWith("Charge") ? "Charge tests" : "Webhook tests"));
  }
  return [...by].map(([why, tests]) => ({ tests: [...tests].join(", "), why }));
}
export const NO_MODEL = "It makes no model calls.";
export const NONE_RIGHT = "No run ended right.";
export const NO_PRICE = "It is free to use.";
export const NO_TOKENS = "It ran on a subscription, which reports no tokens.";

/** The day of the last search for related work. */
export const SEARCHED = "2026-12-24";
