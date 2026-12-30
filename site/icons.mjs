// Usage: node icons.mjs. Draws the icons in public/ from the logo in src/components/Logo.astro.
import { readFileSync, writeFileSync } from "node:fs";
import sharp from "sharp"; // comes with Astro
import { DOTS, sizes } from "./src/scripts/globe.ts";

const logo = readFileSync(new URL("src/components/Logo.astro", import.meta.url), "utf8");
const loop = logo.match(/<path d="([^"]+)"/)[1];
const ball = logo.match(/<g transform="([^"]+)"/)[1];
const write = (name, data) => writeFileSync(new URL(`public/${name}`, import.meta.url), data);
// The colours of the page, see src/styles/global.css.
const PINK = "#ff0d50";
const INK = { light: "#0a0a0a", dark: "#ececec" };
const PAPER = "#f7f7f7";

// A browser tab: the mark to the edge, in the ink that fits the tab.
write(
  "favicon.svg",
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="1 1 62 62" width="62" height="62">
  <style>.ink{fill:${INK.light}}@media (prefers-color-scheme: dark){.ink{fill:${INK.dark}}}</style>
  <path class="ink" d="${loop}"/>
  <circle fill="${PINK}" transform="${ball}" r="1"/>
</svg>
`,
);

/** The mark on a dark tile of `size` px, as a PNG. The mark takes the share `wide` of it, a round corner the share `round`. */
function tile(size, wide, round, dotted) {
  const side = 62 / wide; // the mark fits 62 units, around the point 32, 32
  const from = 32 - side / 2;
  const dots = dotted ? sizes(0).map((r, i) => `<circle cx="${DOTS[i].x}" cy="${DOTS[i].y}" r="${r}"/>`).join("") : "";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${from} ${from} ${side} ${side}" width="${size}" height="${size}">
    <rect x="${from}" y="${from}" width="${side}" height="${side}" rx="${side * round}" fill="${INK.light}"/>
    <path fill="${PAPER}" d="${loop}"/>
      <g transform="${ball}" fill="${INK.light}"><circle fill="${PINK}" r="1"/>${dots}</g>
  </svg>`;
  return sharp(Buffer.from(svg)).png({ compressionLevel: 9, palette: dotted }).toBuffer();
}

// Phones cut the corners themselves, and Android may cut a circle of 80 percent.
write("apple-touch-icon.png", await tile(180, 0.65, 0, true));
write("icon-192.png", await tile(192, 0.65, 0, true));
write("icon-512.png", await tile(512, 0.65, 0, true));

// Browsers without SVG icons get the tile, which reads on a light and on a dark tab. At 16 px one pixel is left around the mark.
const icons = await Promise.all([16, 32, 48].map(async (size) => ({ size, png: await tile(size, 14 / 16, 0.22, false) })));
const head = Buffer.alloc(6 + 16 * icons.length);
head.writeUInt16LE(1, 2); // an icon, not a cursor
head.writeUInt16LE(icons.length, 4);
let at = head.length;
icons.forEach(({ size, png }, i) => {
  const entry = 6 + 16 * i;
  head.writeUInt8(size, entry);
  head.writeUInt8(size, entry + 1);
  head.writeUInt16LE(1, entry + 4); // colour planes
  head.writeUInt16LE(32, entry + 6); // bits per pixel
  head.writeUInt32LE(png.length, entry + 8);
  head.writeUInt32LE(at, entry + 12);
  at += png.length;
});
write("favicon.ico", Buffer.concat([head, ...icons.map((icon) => icon.png)]));
