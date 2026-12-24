// Details for everything with a data-tip: under the mouse, on a tap, or where the keyboard is. One box for the page.
// The delays are beUI's: 120 ms before the first, none within 300 ms of the last. The box also stays for 120 ms, so that the
// mouse can reach it.
const WAIT = 120;
const WARM = 300;

const box = document.createElement("div");
box.className = "tip";
box.popover = "manual";
// The text of each row has the same facts, and the Report says what a test does, so a screen reader does not get them twice.
box.setAttribute("aria-hidden", "true");
document.body.append(box);

let on: HTMLElement | null = null;
let x: number | undefined; // where the mouse is on it, none for the keyboard or a finger
let y = 0;
let below = false; // whether the box had no room above
let timer = 0;
let closedAt = -Infinity;
let finger = false; // or a pen, until a mouse or a key is used

const isOpen = () => box.matches(":popover-open");
const find = (target: EventTarget | null) => (target as Element | null)?.closest?.<HTMLElement>("[data-tip]") ?? null;

function fill(text: string) {
  const [title, ...lines] = text.split("\n");
  const head = document.createElement("b");
  head.textContent = title;
  box.replaceChildren(
    head,
    ...lines.map((line) => {
      const row = document.createElement("p");
      for (const part of line.split("\t")) row.append(Object.assign(document.createElement("span"), { textContent: part }));
      return row;
    }),
  );
}

/** Shows the box above `on`, or below it when there is no room, and inside the window. For a mouse it stands beside it and
    over the edge of its row: the way along the row and to the next one stays free, and the mouse can go into the box. */
function place() {
  const at = on!.getBoundingClientRect();
  if (at.bottom < 0 || at.top > innerHeight || !at.width) {
    // An arrow key can go to a detail outside the window. Its box comes once the page has moved there.
    if (finger) hide();
    else box.hidePopover();
    return;
  }
  if (!isOpen()) box.showPopover();
  const [width, height] = [box.offsetWidth, box.offsetHeight];
  const inside = (value: number, size: number, room: number) => Math.max(8, Math.min(value, room - size - 8));
  const mouse = x !== undefined;
  // Without a mouse the box goes to the number of a row, or to the middle.
  const value = on!.querySelector(".val b")?.getBoundingClientRect() ?? at;
  const from = x ?? value.left + value.width / 2;
  const edge = document.documentElement.clientWidth;
  const right = from + 12 + width <= edge - 8;
  const left = inside(mouse ? (right ? from + 12 : from - 12 - width) : from - width / 2, width, edge);
  const gap = mouse ? -6 : 8;
  const above = at.top - height - gap;
  below = above < 8;
  box.style.left = `${left}px`;
  box.style.top = `${inside(below ? at.bottom + gap : above, height, innerHeight)}px`;
  box.style.transformOrigin = `${from - left}px ${below ? "0" : "100%"}`;
}

function open(el: HTMLElement, at?: number) {
  clearTimeout(timer);
  box.classList.toggle("warm", isOpen() || performance.now() - closedAt < WARM);
  on = el;
  x = at;
  fill(el.dataset.tip!);
  place();
}

/** Hides the box. One that is about to open for another element still opens. */
function hide() {
  on = null;
  if (!isOpen()) return;
  closedAt = performance.now();
  box.classList.remove("warm");
  box.hidePopover();
}

function close() {
  clearTimeout(timer);
  hide();
}

document.addEventListener("pointerover", (e) => {
  finger = e.pointerType !== "mouse";
  if (finger) return;
  clearTimeout(timer);
  const el = find(e.target);
  if (el === on || box.contains(e.target as Node)) return;
  const wait = el && (isOpen() || performance.now() - closedAt < WARM) ? 0 : WAIT;
  timer = window.setTimeout(() => (el ? open(el, e.clientX) : hide()), wait);
});
document.documentElement.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && close());
document.addEventListener("pointermove", (e) => {
  const down = e.clientY - y;
  y = e.clientY;
  // The box goes along with the mouse, but waits for one that comes towards it.
  if (e.pointerType !== "mouse" || !on?.contains(e.target as Node) || (below ? down > 0 : down < 0)) return;
  x = e.clientX;
  place();
});
document.addEventListener("pointerdown", (e) => {
  finger = e.pointerType !== "mouse";
  if (!finger || !on?.contains(e.target as Node)) close();
});
// A tap opens and closes. It is not read from the click, which Safari on a phone does not send for a plain cell.
document.addEventListener("pointerup", (e) => {
  const el = finger ? find(e.target) : null;
  if (!el || el.matches("a")) return; // a link does what it says instead
  if (el === on) close();
  else open(el);
});

/** The parts of `rows` with details, apart from the buttons, which have a stop of the Tab key anyway. */
const cells = (rows: HTMLElement) => [...rows.querySelectorAll<HTMLElement>("[data-tip]:not(button, [hidden], tr[hidden] *)")];

/** Leaves the rows or cells of `rows` one stop of the Tab key: `at`, or the first. Links keep their own. */
export function stop(rows: HTMLElement, at?: HTMLElement) {
  const all = cells(rows);
  for (const el of all) if (!el.matches("a")) el.tabIndex = el === (at ?? all[0]) ? 0 : -1;
}
// From that stop the arrow keys go on, in a table sideways too.
for (const rows of document.querySelectorAll<HTMLElement>("[data-rows]")) {
  stop(rows);
  rows.addEventListener("keydown", (e) => {
    const all = cells(rows);
    const at = all.indexOf(e.target as HTMLElement);
    const row = all[at]?.closest("tr");
    const wide = row ? cells(row).length : 1;
    const by = { ArrowDown: wide, ArrowUp: -wide, ArrowRight: row && 1, ArrowLeft: row && -1 }[e.key];
    if (!by || at < 0 || e.altKey || e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    const next = all[at + by];
    if (!next) return;
    stop(rows, next);
    next.focus();
  });
}

document.addEventListener("focusin", (e) => {
  const el = find(e.target);
  if (el && (e.target as Element).matches(":focus-visible")) open(el);
});
document.addEventListener("focusout", () => finger || close()); // a tap moves the focus after it has opened the box
document.addEventListener("keydown", (e) => {
  finger = false;
  if (e.key === "Escape") close();
});
addEventListener("scroll", () => on && place(), { passive: true, capture: true });
