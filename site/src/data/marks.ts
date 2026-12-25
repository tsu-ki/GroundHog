// The marks as HTML, for the server render and the browser alike. The shapes are in ./icons.ts, which only the server loads.
import type { Icon } from "./icons";

/** The colour an owner uses for its logo. One that is not here uses black, which is the page's ink. */
const OWN: Partial<Record<string, string>> = {
  claude: "#d97757",
  gemini: "#3186ff",
  docker: "#6172ff",
  postgresql: "#4169e1",
  python: "#3776ab",
  uv: "#de5fe9",
  gemma: "#446eff",
  upstage: "#805dfa",
  deepseek: "#4d6bfe",
};

/** The mark as HTML. It points to the page's one copy of the shape, in ../components/Sprite.astro. */
export function mark(icon: Icon): string {
  const own = OWN[icon] ? ` style="--own:${OWN[icon]}"` : "";
  return `<svg class="mark"${own} width="20" height="20" viewBox="0 0 20 20" aria-hidden="true"><use href="#i-${icon}" /></svg>`;
}

/** A button that copies the text of the `code` beside it. `what` completes its name, "Copy …". */
export function copyButton(what: string): string {
  const icon = (name: string, d: string) =>
    `<svg class="${name}" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
  const sheets = '<rect x="5.25" y="5.25" width="8" height="8" rx="2" /><path d="M10.75 5.25v-1a1.5 1.5 0 0 0-1.5-1.5h-4.5a2 2 0 0 0-2 2v4.5a1.5 1.5 0 0 0 1.5 1.5h1" />';
  return `<button class="copy" type="button" data-copy aria-label="Copy ${what}">${icon("sheets", sheets)}${icon("done", '<path pathLength="1" d="M3.5 8.4 6.6 11.3 12.5 4.9" />')}</button>`;
}
