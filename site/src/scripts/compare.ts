// Draws the Compare rows for two handlers: once while the page is built, then in the browser on every change of a picker.
// A data-k names the same mark in two drawings, so that it can glide from one to the next.
// Adapted from ADEMark (Apache-2.0), changed for RedeliverBench. See ../../README.md.
import { fmt, tip, type Unit } from "../data/format";

/** The mean, the lowest repeat, the highest repeat (null when a repeat has no value) and the number of runs. For the cost of
    a right ending also how many of them ended right, for the other measures null. */
type Value = [mean: number, lowest: number, highest: number | null, runs: number, right: number | null];

interface Option {
  id: string;
  name: string;
  /** The logo or pictogram as HTML. */
  mark: string;
  values: Record<string, Value | null>;
  /** Why a measure has no value. */
  none: string;
}
export interface Data {
  options: Option[];
  metrics: { key: string; name: string; what: string; unit: Unit; line: number | null }[];
}

function verdict(pair: Option[], a: Value | null, b: Value | null) {
  if (!a && !b) return { text: "No value for either", quiet: true };
  if (!a || !b) return { text: "Only one has a value", quiet: true };
  if (a[0] === b[0]) return { text: "Same mean", quiet: true };
  if (a[1] <= (b[2] ?? Infinity) && b[1] <= (a[2] ?? Infinity)) return { text: "Repeats overlap", quiet: true };
  return { text: `Lower: ${pair[a[0] < b[0] ? 0 : 1].name}`, quiet: false };
}

/** The end of an axis: the next half step of the leading digit, a little above the `highest` mark. */
function roundUp(highest: number): number {
  const half = 10 ** Math.floor(Math.log10(highest)) / 2;
  return Math.ceil((highest * 1.02) / half) * half;
}

/** Returns the HTML of all metrics for the options `ids`. Every name in it comes from this repository. */
export function render(data: Data, ids: string[]): string {
  const pair = ids.map((id) => data.options.find((o) => o.id === id)!);
  return data.metrics
    .map((m) => {
      const values = pair.map((o) => o.values[m.key]);
      const highest = Math.max(m.line ?? 0, ...values.flatMap((v) => (v ? [v[2] ?? v[0]] : [])));
      const top = m.unit === "%" || !highest ? 1 : roundUp(highest); // a share is always drawn against all runs
      const x = (v: number) => v / top;
      const line = m.line === null ? "" : `--bare:${x(m.line)}`;
      const rows = values.map((v, i) => {
        const [handler, arm] = pair[i].name.split(", ");
        const who = `<div class="who"><i class="sq ${i ? "signal" : "ink"}"></i><span>${handler}, <span class="arm">${arm}</span></span></div>`;
        if (!v) return `<div class="strip" role="listitem">${who}<div class="lane missing">${pair[i].none}</div><div class="value"></div></div>`;
        const [mean, lo, hi, n, right] = v;
        const [low, high] = [fmt(lo, m.unit), hi === null ? "no value" : fmt(hi, m.unit)];
        const from = right === null ? `Mean of ${n} runs` : `${n} runs, ${right} ended right`;
        const details = tip(`${m.name}, ${pair[i].name}`, [[from, fmt(mean, m.unit)], ["Lowest repeat", low], ["Highest repeat", high]]);
        const key = `${m.key}${i}`;
        return `<div class="strip" role="listitem" data-tip="${details}">${who}
          <div class="lane" style="--color:var(${i ? "--color-signal" : "--color-text"});${line}">
            <span class="rail"></span>${line && `<span class="bare" data-k="${m.key}-line"></span>`}
            ${hi === null ? "" : `<span class="range" data-k="${key}-range" style="--lo:${x(lo)};--hi:${x(hi)}"></span>`}
            <span class="dot" data-k="${key}-dot" style="--x:${x(mean)}"></span>
          </div>
          <div class="value"><b data-k="${key}-value" data-v="${mean}" data-unit="${m.unit}">${fmt(mean, m.unit)}</b><span>${right === null ? `mean of ${n}` : `${right} of ${n} right`}</span><span class="sr">, repeats from ${low} to ${high}</span></div>
        </div>`;
      });
      const v = verdict(pair, values[0], values[1]);
      const at = m.line === null ? 0 : x(m.line);
      const flip = at > 0.6;
      const axis = `<div class="axis" aria-hidden="true"><span></span><div class="axis-plot small" style="${line}">
          ${m.line === 0 ? "" : `<span class="a0">0</span>`}
          ${m.line === null ? "" : `<span class="abare${flip ? " flip" : ""}" data-k="${m.key}-label">Reference ${fmt(m.line, m.unit)}</span>`}
          ${at >= 1 / 3 ? "" : `<span class="amax">${fmt(top, m.unit)}</span>`}
        </div><span></span></div>`;
      return `<div class="metric">
        <div class="metric-head">
          <div><h3>${m.name}</h3><span>${m.what}</span></div>
          <span class="verdict${v.quiet ? " quiet" : ""}">${v.text}</span>
        </div>
        <div role="list" aria-label="${m.name}">${rows.join("")}</div>
        ${values.some(Boolean) ? axis : ""}
      </div>`;
    })
    .join("");
}
