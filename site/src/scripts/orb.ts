// The hero sphere: a halftone ball lit from above, a little from the left, that turns slowly, with stickers printed in its own dots.
// Screen axes: x right, y down, z toward the viewer. Dots change size and color; only the mouse moves them.
// Adapted from ADEMark (Apache-2.0), changed for RedeliverBench. See ../../README.md. The ring and the way dots give way follow
// Libraries.dev and bencho (MIT), see ../../THIRD_PARTY.md.
import { calm, easeOut, moved } from "./motion";
import { isDark } from "./theme";

type Vec = [number, number, number];

interface Place {
  cx: number;
  cy: number;
  radius: number;
}

interface Spot {
  center: Vec;
  radius: number;
}

interface Sticker {
  center: Vec;
  east: Vec;
  north: Vec;
  mask: Float32Array | null;
}

const SIGNAL = "#ff0d50";
const LIGHT = normalize(-0.27, -0.83, 0.7);
const TILT = 0.38;
const SPIN = 0.07; // radians per second
const SCROLL_SPIN = 0.004; // radians per pixel scrolled
const BUCKETS = 24;
const REACH = 110; // px around the pointer in which dots give way
const PUSH = 13; // px, the farthest a dot moves; above 0.12 of REACH the fullest dots touch
// Seconds. A ring reaches the far side in RING_WAY, and the visible half takes half of it.
const RING_WAY = 1.4;
const RING_FIRST = 1.4; // when the dots and the stickers are there
const RING_EVERY = 7;
const RING = 0.16; // radians, half the width of the pink ring
// Rates of change: after 1 / rate seconds, 63 percent of the way is done.
const STOP = 8; // the turning, when the mouse comes or leaves
const GIVE = 10; // the dots, when the mouse comes or leaves
const COAST = 1.4; // the momentum of a throw
const THROW = 6; // radians per second, the fastest throw
// ADEMark's entrance in milliseconds: the dots grow from the middle out, then the stickers fade in.
const INTRO = { spread: 450, dot: 550, marksAt: 350, marks: 600 };
// Light ground: small dots are pale, big dots dark. On a dark ground the ramp turns over.
const SCHEMES = {
  light: { small: 201, big: 34, ink: "#0a0a0a" },
  dark: { small: 70, big: 226, ink: "#f2f2f2" },
};
const PINK_SPOT: Spot = { center: fromLatLon(0.42, 0.2), radius: 0.2 };
const SMALL_PINK_SPOT: Spot = { center: fromLatLon(-0.18, 3.5), radius: 0.13 };
const DARK_SPOT: Spot = { center: fromLatLon(-0.3, 1.9), radius: 0.42 };

const STICKER = 0.25; // radians from a sticker's centre to its edge
const EDGE = Math.cos(STICKER);
const HALF = Math.sin(STICKER) * 0.68; // half the width of the mark inside the disc
const MASK = 112;
// A ring of nine low and a ring of six high, set between the low ones, so neighbours sit almost the same distance
// apart in every direction.
const RINGS = [
  { lat: 0.3, count: 9, offset: 0 },
  { lat: 0.95, count: 6, offset: 0.5 },
];

function normalize(x: number, y: number, z: number): Vec {
  const n = Math.hypot(x, y, z);
  return [x / n, y / n, z / n];
}

function fromLatLon(lat: number, lon: number): Vec {
  return [Math.cos(lat) * Math.sin(lon), Math.sin(lat), Math.cos(lat) * Math.cos(lon)];
}

function dot(a: Vec, x: number, y: number, z: number): number {
  return x * a[0] + y * a[1] + z * a[2];
}

function falloff(distance: number, radius: number): number {
  if (distance >= radius) return 0;
  const t = 1 - distance / radius;
  return t * t * (3 - 2 * t);
}

function addDot(path: Path2D, x: number, y: number, r: number): void {
  path.moveTo(x + r, y);
  path.arc(x, y, r, 0, Math.PI * 2);
}

/** The image's opacity on a MASK by MASK grid. Strokes grow by one cell, so thin ones still carry dots. */
function maskOf(img: HTMLImageElement): Float32Array {
  const c = document.createElement("canvas");
  c.width = MASK;
  c.height = MASK;
  const g = c.getContext("2d", { willReadFrequently: true })!;
  g.drawImage(img, 0, 0, MASK, MASK);
  const data = g.getImageData(0, 0, MASK, MASK).data;
  const alpha = (x: number, y: number) => (x >= 0 && y >= 0 && x < MASK && y < MASK ? data[(y * MASK + x) * 4 + 3] / 255 : 0);
  const mask = new Float32Array(MASK * MASK);
  for (let y = 0; y < MASK; y++) {
    for (let x = 0; x < MASK; x++) {
      let m = 0;
      for (let j = -1; j <= 1; j++) for (let i = -1; i <= 1; i++) m = Math.max(m, alpha(x + i, y + j));
      mask[y * MASK + x] = m;
    }
  }
  return mask;
}

/** Lays the stickers over the band that the fold leaves in view. Each one shows once its image has loaded. */
function placeStickers(images: string[], loaded: () => void): Sticker[] {
  const slots = RINGS.flatMap((r) => Array.from({ length: r.count }, (_, k) => ({ lat: r.lat, lon: ((k + r.offset) / r.count) * Math.PI * 2 })));
  return images.slice(0, slots.length).map((src, i) => {
    const { lat, lon } = slots[i];
    const sticker: Sticker = {
      center: fromLatLon(lat, lon),
      east: [Math.cos(lon), 0, -Math.sin(lon)],
      north: [-Math.sin(lat) * Math.sin(lon), Math.cos(lat), -Math.sin(lat) * Math.cos(lon)],
      mask: null,
    };
    const img = new Image();
    img.onload = () => {
      sticker.mask = maskOf(img);
      loaded();
    };
    img.src = src;
    return sticker;
  });
}

/** How much of the sticker's mark covers this point of the sphere: -1 outside the disc, 0 to 1 inside. */
function cover(s: Sticker, px: number, py: number, pz: number): number {
  if (!s.mask || dot(s.center, px, py, pz) < EDGE) return -1;
  const u = dot(s.east, px, py, pz) / HALF;
  const v = dot(s.north, px, py, pz) / HALF;
  if (Math.abs(u) >= 1 || Math.abs(v) >= 1) return 0;
  // Bilinear, so dot size follows the edge smoothly instead of stepping.
  const fx = ((u + 1) / 2) * (MASK - 1);
  const fy = ((1 - v) / 2) * (MASK - 1);
  const x0 = Math.floor(fx);
  const y0 = Math.floor(fy);
  const x1 = Math.min(MASK - 1, x0 + 1);
  const y1 = Math.min(MASK - 1, y0 + 1);
  const tx = fx - x0;
  const ty = fy - y0;
  const m = s.mask;
  const top = m[y0 * MASK + x0] * (1 - tx) + m[y0 * MASK + x1] * tx;
  const bottom = m[y1 * MASK + x0] * (1 - tx) + m[y1 * MASK + x1] * tx;
  return top * (1 - ty) + bottom * ty;
}

/**
 * Draws the sphere on the canvas, which covers `host`. It turns by itself and with the scroll, and sends out a pink ring now
 * and then. The mouse or a finger on it stops it, and so does the keyboard on a link in `host`. The mouse can also spin it,
 * and a click sends a ring from there. With reduced motion it stands still. `images` are image URLs for the stickers, 15 at
 * most. `place` puts the sphere for a given size of the host, and again when anything beside the canvas changes its size.
 */
export function mountOrb(canvas: HTMLCanvasElement, host: HTMLElement, images: string[], place: (width: number, height: number) => Place): void {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  let still = calm.matches;

  let width = 0;
  let height = 0;
  let cx = 0;
  let cy = 0;
  let radius = 0;
  let step = 9;
  let edge = 0; // how far from the middle the dots go
  let startedAt = performance.now();
  let lastFrame = startedAt;
  let frame = 0;
  let visible = true;
  let angle = 0.6;
  let momentum = 0;
  let held = false; // by a hand
  let keys = false; // held by the keyboard
  let pace = 1; // 0 while held, 1 while it turns
  const drag = { active: false, moved: 0, lastX: 0, lastTime: 0, velocity: 0 };
  const mouse = { x: 0, y: 0, over: false, k: 0 };
  const ring = { age: 1, wait: RING_FIRST, center: LIGHT, clicked: false };
  const scheme = () => (isDark() ? SCHEMES.dark : SCHEMES.light);
  let colors = scheme();
  const redraw = () => {
    if (still) draw(performance.now());
  };
  const stickers = placeStickers(images, redraw);

  function layout(): void {
    ({ width, height } = host.getBoundingClientRect());
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
    ctx!.setTransform(dpr, 0, 0, dpr, 0, 0);
    ({ cx, cy, radius } = place(width, height));
    // 5 to 9 px between dots: with more than 5 the stickers of a phone lose their shape. A ball for a very large window gets
    // larger dots, not more of them.
    step = Math.max(5, Math.min(9, radius / 54), radius / 88);
    // An outermost row of fewer than five dots looks like a stain on top of the ball, so the ball ends before it.
    const last = Math.floor(radius / step) * step;
    edge = Math.hypot(last, 2 * step) > radius ? last - 1 : radius;
  }

  /** Sends a ring out from a point of the canvas. */
  function fault(x: number, y: number, clicked: boolean): void {
    const nx = (x - cx) / radius;
    const ny = (y - cy) / radius;
    Object.assign(ring, { age: 0, wait: RING_EVERY, center: normalize(nx, ny, Math.sqrt(Math.max(0, 1 - nx * nx - ny * ny))), clicked });
  }

  function draw(now: number): void {
    if (!width || !height) return;
    const dt = still ? 0 : Math.min(0.05, (now - lastFrame) / 1000);
    lastFrame = now;
    pace += ((held || keys ? 0 : 1) - pace) * (1 - Math.exp(-dt * STOP));
    mouse.k += ((mouse.over && !drag.active ? 1 : 0) - mouse.k) * (1 - Math.exp(-dt * GIVE));
    if (!drag.active) angle += (SPIN * pace + momentum) * dt;
    momentum *= Math.exp(-dt * COAST);
    // The mouse stops a ring together with the turning, but not the ring that it sent itself.
    ring.age = still ? 1 : Math.min(1, ring.age + (dt * (ring.clicked ? 1 : pace)) / RING_WAY);
    ring.wait -= dt * pace;
    if (ring.wait < 0) fault(cx, (cy - radius + Math.min(cy, height)) / 2, false); // the middle of what shows
    const intro = still ? Infinity : now - startedAt;
    const cosT = Math.cos(-TILT);
    const sinT = Math.sin(-TILT);
    const cosS = Math.cos(-angle);
    const sinS = Math.sin(-angle);
    const maxDot = step * 0.41;
    const grays = Array.from({ length: BUCKETS }, () => new Path2D());
    const pink = new Path2D();
    const marks = new Path2D();
    const fade = easeOut((intro - INTRO.marksAt) / INTRO.marks);

    for (let row = Math.ceil(-cy / step); row <= Math.floor((height - cy) / step); row++) {
      for (let col = Math.ceil(-cx / step); col <= Math.floor((width - cx) / step); col++) {
        const dx = col * step;
        const dy = row * step;
        const distance = Math.hypot(dx, dy);
        if (distance > edge) continue;
        const appear = easeOut((intro - (distance / radius) * INTRO.spread) / INTRO.dot);
        if (appear <= 0) continue;

        const nx = dx / radius;
        const ny = dy / radius;
        const nz = Math.sqrt(Math.max(0, 1 - nx * nx - ny * ny));
        const lit = Math.max(0, dot(LIGHT, nx, ny, nz));

        // Only the drawn place moves, less towards the rim, so the outline stays round.
        const ox = cx + dx - mouse.x;
        const oy = cy + dy - mouse.y;
        const away = Math.hypot(ox, oy) || 1;
        const push = (PUSH * mouse.k * nz * falloff(away, REACH)) / away;
        const x = cx + dx + ox * push;
        const y = cy + dy + oy * push;

        // The pink rim stays where the light hits the edge.
        const rim = (Math.atan2(dy, dx) * 180) / Math.PI;
        if (distance / radius > 0.955 && rim > -141 && rim < -75) {
          addDot(pink, x, y, maxDot * 0.95 * appear);
          continue;
        }

        // From the view back to the turning sphere: undo the tilt, then the spin.
        const py = -ny * cosT - nz * sinT;
        const tz = -ny * sinT + nz * cosT;
        const px = nx * cosS + tz * sinS;
        const pz = -nx * sinS + tz * cosS;

        const ink = stickers.reduce((c, s) => (c < 0 ? cover(s, px, py, pz) : c), -1);
        if (ink >= 0) {
          if (ink > 0.2) addDot(marks, x, y, maxDot * Math.sqrt(ink) * (0.82 + 0.18 * lit) * Math.min(1, nz * 3) * fade);
          continue;
        }

        const near = (s: Spot) => falloff(Math.acos(Math.min(1, dot(s.center, px, py, pz))), s.radius);
        const ringAt = Math.abs(Math.acos(Math.min(1, dot(ring.center, nx, ny, nz))) - ring.age * Math.PI);
        const pulse = ring.age < 1 ? falloff(ringAt, RING) * (1 - ring.age) : 0;
        const pinkness = Math.max(near(PINK_SPOT), near(SMALL_PINK_SPOT), pulse);
        if (pinkness > 0.22 && nz > 0.12) {
          addDot(pink, x, y, maxDot * (0.5 + 0.45 * pinkness) * appear);
          continue;
        }

        const lat = Math.asin(Math.max(-1, Math.min(1, py)));
        const lon = Math.atan2(px, pz);
        const bands = 0.05 * Math.sin(lat * 9 + 2 * Math.sin(lon * 3));
        const shade = Math.min(1, Math.max(0, 0.08 + 0.88 * lit ** 1.15 + 0.42 * near(DARK_SPOT) * Math.min(1, nz * 2) + bands));
        const r = (0.095 + shade * 0.905) * maxDot * appear;
        if (r >= 0.25) addDot(grays[Math.min(BUCKETS - 1, Math.floor(shade * BUCKETS))], x, y, r);
      }
    }

    ctx!.clearRect(0, 0, width, height);
    grays.forEach((path, i) => {
      const g = Math.round(colors.small - (colors.small - colors.big) * ((i + 0.5) / BUCKETS));
      ctx!.fillStyle = `rgb(${g},${g},${g})`;
      ctx!.fill(path);
    });
    ctx!.fillStyle = SIGNAL;
    ctx!.fill(pink);
    ctx!.fillStyle = colors.ink;
    ctx!.fill(marks);
  }

  function loop(now: number): void {
    draw(now);
    frame = visible && !still && !document.hidden ? requestAnimationFrame(loop) : 0;
  }

  function start(): void {
    if (still) draw(performance.now());
    else if (!frame) {
      lastFrame = performance.now();
      frame = requestAnimationFrame(loop);
    }
  }

  layout();
  startedAt = performance.now();
  start();

  const sized = new ResizeObserver(() => {
    layout(); // empties the canvas, so it is drawn again before the browser paints
    draw(performance.now());
  });
  for (const el of [host, ...host.children]) if (el !== canvas) sized.observe(el);
  new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    if (visible) start();
  }).observe(host);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) start();
  });
  addEventListener("theme", () => {
    colors = scheme();
    redraw();
  });

  calm.addEventListener("change", () => {
    still = calm.matches;
    startedAt = -Infinity; // the entrance does not play again
    mouse.k = 0;
    start();
  });

  let lastY = scrollY;
  addEventListener(
    "scroll",
    () => {
      if (!still) angle += (scrollY - lastY) * SCROLL_SPIN;
      lastY = scrollY;
    },
    { passive: true },
  );

  host.addEventListener("focusin", (event) => (keys = (event.target as Element).matches(":focus-visible")));
  host.addEventListener("focusout", () => (keys = false));

  const within = (event: MouseEvent) => {
    if ((event.target as Element).closest("a, button")) return false;
    const box = host.getBoundingClientRect();
    return Math.hypot(event.clientX - box.left - cx, event.clientY - box.top - cy) < radius * 1.05;
  };
  host.addEventListener("click", (event) => {
    const box = host.getBoundingClientRect();
    if (!still && drag.moved < 4 && within(event)) fault(event.clientX - box.left, event.clientY - box.top, true);
  });

  host.addEventListener("pointerdown", (event) => {
    drag.moved = 0;
    if (still || event.button !== 0 || !within(event)) return;
    held = true;
    if (event.pointerType !== "mouse") return; // a finger scrolls the page, so it only stops the sphere
    Object.assign(drag, { active: true, lastX: event.clientX, lastTime: event.timeStamp, velocity: 0 });
    host.setPointerCapture(event.pointerId);
  });
  host.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "mouse") return;
    const box = host.getBoundingClientRect();
    Object.assign(mouse, { x: event.clientX - box.left, y: event.clientY - box.top, over: true });
    const on = within(event);
    if (moved || !on) held = on; // a sphere that scrolls under a mouse at rest keeps turning
    host.style.cursor = drag.active ? "grabbing" : on && !still ? "grab" : "";
    if (!drag.active) return;
    drag.moved += Math.abs(event.clientX - drag.lastX);
    const turn = (event.clientX - drag.lastX) / radius;
    angle += turn;
    drag.velocity = (turn / Math.max(1, event.timeStamp - drag.lastTime)) * 1000;
    drag.lastX = event.clientX;
    drag.lastTime = event.timeStamp;
  });
  host.addEventListener("pointerup", (event) => {
    // A hand that rested before it let go does not throw the sphere.
    if (drag.active) momentum = event.timeStamp - drag.lastTime < 100 ? Math.max(-THROW, Math.min(THROW, drag.velocity)) : 0;
    drag.active = false;
    if (event.pointerType !== "mouse") held = false;
  });
  for (const type of ["pointercancel", "pointerleave"] as const) {
    host.addEventListener(type, () => {
      drag.active = mouse.over = held = false;
    });
  }
}
