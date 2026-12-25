// The globe in the logo: a ball with lands in dots, like the hero sphere in small. The dots stay where they are and change size
// as the ball turns. The server draws the first frame, and ../components/Logo.astro turns it.
// Lengths are in radii of the ball, angles in radians.

/** Latitude, longitude and size of each land. */
const LANDS = [
  [-0.15, 0.42, 0.68],
  [0.7, 1.12, 0.4],
  [0.55, 2.1, 0.62],
  [-0.35, 2.75, 0.55],
  [0.3, 3.9, 0.75],
  [-0.45, 4.9, 0.5],
  [0.5, 5.6, 0.6],
];
const COAST = 0.3; // the way over which a land fades into the sea
const TILT = 0.3; // toward the reader
const STEP = 0.4; // between two dots, so five stand side by side. More of them would blur at the header's size.
const LARGEST = 0.37 * STEP; // neighbours stay apart
const RIM = 0.03; // the least that stays between a dot and the edge

const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));

/** Where the dots stand, each with its place on the ball before it turns. */
export const DOTS = [-2, -1, 0, 1, 2]
  .flatMap((row) => [-2, -1, 0, 1, 2].map((col) => ({ x: col * STEP, y: row * STEP })))
  .filter(({ x, y }) => Math.hypot(x, y) < 1 - RIM)
  .map(({ x, y }) => {
    const z = Math.sqrt(1 - x * x - y * y);
    const lat = Math.asin(z * Math.sin(TILT) - y * Math.cos(TILT));
    return { x, y, lat, lon: Math.atan2(x, z * Math.cos(TILT) + y * Math.sin(TILT)) };
  });

/** The radius of each dot after the ball has turned by `turn`: the more land under it, the larger. */
export function sizes(turn: number): number[] {
  return DOTS.map(({ x, y, lat, lon }) => {
    const land = LANDS.map(([la, lo, size]) => {
      const away = Math.acos(clamp(Math.sin(lat) * Math.sin(la) + Math.cos(lat) * Math.cos(la) * Math.cos(lon - turn - lo), -1, 1));
      return clamp((size - away) / COAST, 0, 1);
    });
    return Math.min(LARGEST * Math.max(...land), 1 - RIM - Math.hypot(x, y));
  });
}
