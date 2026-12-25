// Motion shared by the page's scripts. Durations and curves are tokens in ../styles/global.css, where reduced motion
// sets every length of travel to 0.

export const calm = matchMedia("(prefers-reduced-motion: reduce)");

/** A cubic ease-out from 0 to 1. */
export const easeOut = (t: number) => 1 - (1 - Math.min(1, Math.max(0, t))) ** 3;

export const token = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** The duration token `name` in milliseconds. */
export function ms(name: string): number {
  const value = token(name);
  return parseFloat(value) * (value.endsWith("ms") ? 1 : 1000);
}

/** Lets `el` glide to its place from `was`, the box it had on screen. With `stretch` its width follows too, from the left
    edge, which needs `transform-origin: 0 50%`. */
export function glide(el: HTMLElement, was: DOMRect, stretch = false) {
  const is = el.getBoundingClientRect();
  const [x, y] = [was.x - is.x, was.y - is.y];
  const wide = stretch && is.width ? was.width / is.width : 1;
  if (!was.height || !is.height || (Math.abs(x) < 0.5 && Math.abs(y) < 0.5 && wide === 1)) return; // less than half a pixel
  // Added to a glide under way, so a second click goes on from where the element is.
  el.animate(
    { translate: [`${x}px ${y}px`, "0 0"], ...(stretch && { scale: [`${wide} 1`, "1 1"] }) },
    { duration: ms("--t-rows"), easing: token("--spring-rows"), composite: "add" },
  );
}

/** Runs `update` and lets each of `els` glide from its old place to its new one. */
export function flip(els: HTMLElement[], update: () => void) {
  const was = els.map((el) => el.getBoundingClientRect());
  update();
  els.forEach((el, i) => glide(el, was[i]));
}

/** Fades `els` in or out and resolves when that is done. */
export function fade(els: HTMLElement[], to: 0 | 1) {
  const run = (el: HTMLElement) => el.animate({ opacity: [1 - to, to] }, { duration: ms("--t-quick"), easing: "ease" }).finished;
  return Promise.all(els.map(run));
}

/** Counts from one number to another in the time a row travels, and hands each step to `write`. */
export function count(from: number, to: number, write: (value: number) => void) {
  const length = ms("--t-rows");
  const start = performance.now();
  const step = (now: number) => {
    const t = length ? easeOut((now - start) / length) : 1; // a frame can be older than the call
    write(t === 1 ? to : from + (to - from) * t);
    if (t < 1) requestAnimationFrame(step);
  };
  step(start);
}

/** Whether the last press was a key. The attribute data-keys on <html> says the same to the styles, because in Safari an
    arrow key that moves on to the next radio button ends :focus-visible. */
export let byKey = false;
for (const type of ["keydown", "pointerdown"]) {
  addEventListener(
    type,
    () => {
      byKey = type === "keydown";
      document.documentElement.toggleAttribute("data-keys", byKey);
    },
    true,
  );
}

let hand: { x: number; y: number } | undefined; // where the pointer last was on the screen
/** Whether a hand moved the mouse. What scrolls under a mouse at rest sends events too, from the same point of the screen. */
export let moved = false;
addEventListener(
  "pointermove",
  ({ screenX: x, screenY: y }) => {
    moved = !!hand && (hand.x !== x || hand.y !== y);
    hand = { x, y };
  },
  true,
);

const SLIP = 24; // px that a hand moves without a purpose after a press

/**
 * Runs a loop: calls `tick` with the milliseconds since the last frame while `el` is in view and nobody holds it. A hand holds
 * it, with the mouse or a finger on it, until the mouse or the next tap is elsewhere. So does the keyboard, until the focus
 * is elsewhere. While held it has the attribute data-held. With reduced motion it never runs. Returns a function that lets
 * go, for a press that starts a run.
 */
export function live(el: HTMLElement, tick: (dt: number) => void): () => void {
  const held = new Set<"hand" | "keys">();
  let inView = false;
  let [frame, last, wait] = [0, 0, 0];
  let started: typeof hand; // where the hand was when it last started a run
  let before = false; // whether a hand held it when the finger came
  const run = (now: number) => {
    frame = requestAnimationFrame(run);
    tick(last && Math.min(100, now - last)); // the first frame can be older than the press that started it
    last = now;
  };
  const update = () => {
    cancelAnimationFrame(frame);
    last = 0;
    if (inView && !held.size && !calm.matches) frame = requestAnimationFrame(run);
  };
  const hold = (who: "hand" | "keys", on: boolean) => {
    const was = held.size;
    if (on) held.add(who);
    else held.delete(who);
    if (!was === !held.size) return;
    el.toggleAttribute("data-held", !was);
    update();
  };

  // In view means a third of it, or a third of the window. A page that only scrolls past starts nothing.
  new IntersectionObserver(
    (entries) => {
      const { intersectionRect, boundingClientRect } = entries.at(-1)!;
      const on = intersectionRect.height * 3 >= Math.min(boundingClientRect.height, innerHeight);
      clearTimeout(wait);
      if (on === inView) return;
      wait = setTimeout(() => {
        inView = on;
        update();
      }, on ? 500 : 0);
    },
    { threshold: Array.from({ length: 101 }, (_, i) => i / 100) },
  ).observe(el);
  calm.addEventListener("change", update);

  el.addEventListener("pointermove", (e) => {
    if (e.pointerType !== "mouse" || !moved) return;
    if (started && Math.hypot(e.screenX - started.x, e.screenY - started.y) < SLIP) return;
    started = undefined;
    hold("hand", true);
  });
  el.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && !e.buttons && hold("hand", false));
  el.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse" || !e.isPrimary) return; // the second finger of a pinch changes nothing
    before = held.has("hand");
    hold("hand", true);
  });
  el.addEventListener("pointercancel", () => hold("hand", before)); // the finger scrolls
  el.addEventListener("dragend", () => hold("hand", false)); // a dragged link gets no pointerup
  el.addEventListener("input", () => !byKey && hold("hand", true)); // a screen reader moves the slider without a pointer or a key
  addEventListener("pointerup", (e) => {
    // A tap, or the end of a drag. The slider gets the end of its own drag, also when the mouse is elsewhere by then.
    hold("hand", el.contains(e.pointerType === "mouse" ? document.elementFromPoint(e.clientX, e.clientY) : (e.target as Node)));
    hold("keys", false); // whoever presses with a hand has left the keyboard, also when the focus stays
  });
  el.addEventListener("focusin", (e) => (e.target as Element).matches(":focus-visible") && hold("keys", true));
  // The keys that scroll the page do not hold a run that was started from the keyboard.
  el.addEventListener("keydown", (e) => (e.target as Element).matches("button, input, summary") && hold("keys", true));
  el.addEventListener("focusout", (e) => !el.contains(e.relatedTarget as Node) && hold("keys", false));
  return () => {
    hold("hand", false);
    hold("keys", false);
    started = hand;
  };
}

/** Lays the dark marker over a .segments row. Returns a function that moves it to an item, with or without a slide. */
export function marker(list: HTMLElement): (item: HTMLElement, slide: boolean) => void {
  const over = document.createElement("div");
  over.className = "segments-over";
  over.setAttribute("aria-hidden", "true");
  for (const item of list.querySelectorAll<HTMLElement>(".segment")) {
    const copy = document.createElement("span");
    copy.className = "segment";
    for (const part of item.querySelectorAll(":scope > .label, :scope > .caption")) copy.append(part.cloneNode(true));
    over.append(copy);
  }
  list.append(over);
  list.classList.add("live");

  let at: HTMLElement | undefined;
  const place = (item: HTMLElement, slide: boolean) => {
    at = item;
    const [b, t] = [over.getBoundingClientRect(), item.getBoundingClientRect()];
    if (!slide) over.style.transition = "none";
    over.style.clipPath = `inset(${t.top - b.top}px ${b.right - t.right}px ${b.bottom - t.bottom}px ${t.left - b.left}px round 8px)`;
    if (slide) return;
    void over.offsetWidth; // applies the jump before the transition is back
    over.style.transition = "";
  };
  new ResizeObserver(() => at && place(at, false)).observe(list);
  return place;
}

/** Tells a screen reader what just changed. */
export function say(text: string) {
  document.querySelector("[data-said]")!.textContent = text;
}
