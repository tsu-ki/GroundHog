// Number formats shared by the server render and the browser scripts.
// Adapted from ADEMark (Apache-2.0), changed for RedeliverBench. See ../../README.md.

export type Unit = "%" | "$" | "s" | "tokens" | "calls";

/** The value with its unit. A share is 0 to 1; tokens and calls carry no unit. */
export function fmt(v: number, unit: Unit): string {
  switch (unit) {
    case "%":
      return `${Math.round(v * 100)}%`;
    case "$":
      return `$${v.toFixed(2)}`;
    case "s":
      return `${v.toFixed(1)} s`;
    case "tokens":
      return v < 1000 ? String(Math.round(v)) : `${(v / 1000).toFixed(1)}K`;
    case "calls":
      return v.toFixed(2);
  }
}

/** A score from 0 to 1 with three decimals, cut and not rounded, so that only a perfect one reads 1.000. */
export const score = (v: number) => (Math.floor(v * 1000) / 1000).toFixed(3);

/** How a value compares with a reference above 0: "same", "+11%", "3.9x" or "−46%". */
export function delta(v: number, ref: number): string {
  const r = v / ref;
  if (Math.abs(r - 1) < 0.005) return "same";
  if (r >= 1.995) return `${r.toFixed(1)}x`;
  return r > 1 ? `+${Math.round((r - 1) * 100)}%` : `−${Math.round((1 - r) * 100)}%`;
}

/** The text behind a data-tip attribute: a title, then lines of one or two parts. ../scripts/tip.ts draws it. */
export function tip(title: string, lines: string[][]): string {
  return [title, ...lines.map((line) => line.join("\t"))].join("\n");
}

/** Text in Doto whose digits roll into place when it is first seen. A screen reader gets the plain text. */
export function rolling(text: string): string {
  const digits = text.replace(/\d/g, (d) => `<span class="roll" style="--n:${d}"></span>`);
  return `<span class="sr">${text}</span><span aria-hidden="true">${digits}</span>`;
}

/** A date such as 2026-11-29 as "29 November 2026". */
export function day(iso: string): string {
  return new Date(`${iso}T00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
}

/** Keeps a number on the same line as its unit, and "5 of 10" on one line. */
export function nb(text: string): string {
  return text.replace(/(\d) (?=(s|of|runs|tokens)\b)|(?<=\bof) (?=\d)/g, "$1\u00a0");
}
