// What every part of the page shares: details, copy buttons, the text over a select, and the way a chart or a title comes into
// view.
import { calm, say } from "./motion";
import "./tip";

// A chart or a title waits outside the window and grows each time that a fifth of it comes into view. A tab that is
// opened again shows its chart at once.
const sight = new IntersectionObserver(
  (entries) => {
    for (const { target, intersectionRatio, isIntersecting, boundingClientRect } of entries) {
      if (intersectionRatio >= 0.2) target.classList.remove("wait");
      else if (!isIntersecting && boundingClientRect.height && !calm.matches) target.classList.add("wait");
    }
  },
  { threshold: [0, 0.2] },
);
for (const el of document.querySelectorAll<HTMLElement>("[data-grow]")) {
  const box = el.getBoundingClientRect();
  if (!calm.matches && (!box.height || box.top >= innerHeight)) el.classList.add("wait");
  sight.observe(el);
}
addEventListener("beforeprint", () => document.querySelectorAll(".wait").forEach((el) => el.classList.remove("wait")));

// The text over a select follows its choice, also one that the browser restores when the reader comes back.
for (const select of document.querySelectorAll<HTMLSelectElement>(".select select")) {
  const text = select.parentElement!.querySelector("[data-value]")!;
  const chosen = () => select.selectedOptions[0].text;
  select.addEventListener("change", () => (text.textContent = chosen()));
  addEventListener("pageshow", () => text.textContent === chosen() || select.dispatchEvent(new Event("change")));
}

let copied: number | undefined;

document.addEventListener("click", async (e) => {
  const button = (e.target as Element).closest<HTMLButtonElement>("[data-copy]");
  if (!button) return;
  const code = button.parentElement!.querySelector("code")!;
  try {
    await navigator.clipboard.writeText(code.textContent!);
  } catch {
    getSelection()!.selectAllChildren(code);
    say("The browser did not copy. The text is selected instead.");
    return;
  }
  document.querySelectorAll<HTMLElement>("[data-copied]").forEach((b) => delete b.dataset.copied);
  button.dataset.copied = "";
  say("Copied");
  clearTimeout(copied);
  copied = setTimeout(() => delete button.dataset.copied, 1600); // long enough to read the check
});
