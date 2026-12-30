// The page's marks on a 20 by 20 grid: RedeliverBench's own pictograms, then the logos. A mark for the hero sphere has strokes of
// 2 units or more, because the sphere prints it in about 22 by 22 dots. The prompt comes from ADEMark (Apache-2.0), see
// ../../README.md.
import { LOGOS } from "./logos";

const line = (d: string, width = 2) =>
  `<path d="${d}" fill="none" stroke="currentColor" stroke-width="${width}" stroke-linecap="square" />`;
const ring = (cx: number, cy: number, r: number) =>
  `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="currentColor" stroke-width="2" />`;

export const ICONS = {
  // The ten tests
  twice: line("M8 8h9v9H8zM12 5V3H3v9h2"),
  events: line("M3 6h9M9 3l3 3-3 3M3 14h9M9 11l3 3-3 3M17 3v14"),
  refund: line("M4 8h8.5a4 4 0 0 1 0 8H8M7 4.5L3.5 8 7 11.5"),
  down: line("M3 3h14v5H3zM8 13H3V8M12 12l5 5M17 12l-5 5"),
  address: line("M10 17.5C6 13 4.5 10.5 4.5 8a5.5 5.5 0 0 1 11 0c0 2.5-1.5 5-5.5 9.5zM8 6l4 4M12 6l-4 4"),
  reply: line("M3 4h14v9H9l-4 4v-4H3zM8 8.5h4"),
  write: line("M4 3h8l4 4v10H4zM7.5 10l5 5M12.5 10l-5 5"),
  email: line("M2.5 4.5h15v11h-15zM3.5 6L10 11l6.5-5"),
  card: `${line("M2.5 4.5h15v11h-15z")}<path d="M2 7h16v3H2z" fill="currentColor" />`,
  late: `${ring(10, 10, 7)}${line("M10 6v4.5l3 2")}`,
  // Handlers
  prompt: line("M4 6l4 4-4 4M10 14h6", 1.8),
  blind: `${line("M2.5 10C5 6.5 7.5 5 10 5s5 1.5 7.5 5c-2.5 3.5-5 5-7.5 5s-5-1.5-7.5-5zM4 16L16 4")}`,
  http: line("M7 5l-4.5 5L7 15M13 5l4.5 5-4.5 5"),
  model: `${line("M5.5 5.5h9v9h-9zM8 3v2M12 3v2M8 15v2M12 15v2M3 8h2M3 12h2M15 8h2M15 12h2")}`,
  // The hero sphere and the tables of Services
  box: line("M3 7h14v10H3zM3 7l2.5-4h9L17 7M10 3v7"),
  database: line("M4 5c0-1.3 2.7-2.3 6-2.3s6 1 6 2.3-2.7 2.3-6 2.3S4 6.3 4 5zM4 5v10c0 1.3 2.7 2.3 6 2.3s6-1 6-2.3V5M4 10c0 1.3 2.7 2.3 6 2.3s6-1 6-2.3"),
  key: `${ring(6.5, 10, 3.5)}${line("M10.5 10H18M17 10v3.5M13.5 10v2.5")}`,
  check: line("M4 10.5l4 4L16 5.5", 3),
  receipt: line("M5 2.5h10V17l-2.5-1.8L10 17l-2.5-1.8L5 17zM8 6.5h4M8 10.5h4"),
  bank: line("M3 7.5L10 3l7 4.5zM5 11v3M10 11v3M15 11v3M3 17h14"),
  list: line("M3 5h1M8 5h9M3 10h1M8 10h9M3 15h1M8 15h9"),
  ...LOGOS,
} as const;

export type Icon = keyof typeof ICONS;

/** The mark as an SVG image URL, for a canvas. */
export function iconUrl(icon: Icon): string {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="112" height="112" viewBox="0 0 20 20" color="#000">${ICONS[icon]}</svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
}
