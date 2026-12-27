// Where a message sits beside the row it is about: at the foot of the window as every message does, or just above that row when it
// would lie over it. The row is the one the person last pressed something in, or the one the message names.

/** What counts as a row: a line of Today, of a list or of a table. */
const ROW = "[data-queue-line], [data-row-key], [data-line-key], [data-row], main li, main tr";
/** How long after a press a message is still about it. */
const PRESS_MS = 15_000;
const GAP = 8;

let pressed: { on: Element; at: number } | null = null;
const note = (event: Event) => {
  if (event.target instanceof Element) pressed = { on: event.target, at: Date.now() };
};
if (typeof window !== "undefined") {
  window.addEventListener("pointerdown", note, true);
  window.addEventListener("keydown", note, true);
}

/** The row the person last pressed something in, found now, so it is known also once the button pressed has gone. */
export function lastRowUsed(): () => Element | null {
  const row = pressed && Date.now() - pressed.at < PRESS_MS ? pressed.on.closest(ROW) : null;
  return () => row;
}

/** The row an element belongs to, for a message about something on the screen. */
export function rowOf(selector: string): Element | null {
  return document.querySelector(selector)?.closest(ROW) ?? null;
}

/** Puts the message above its row when the two overlap; the returned function puts it back at the foot. */
export function clearOfRow(region: HTMLElement, row: () => Element | null): () => void {
  region.style.removeProperty("bottom");
  const on = row();
  if (on?.isConnected) {
    const [message, about] = [region.getBoundingClientRect(), on.getBoundingClientRect()];
    const over = message.top < about.bottom && message.bottom > about.top && message.left < about.right && message.right > about.left;
    // Above it there must be room for the message, clear of the header; a row as tall as the window has none.
    const room = about.top - GAP - message.height;
    const header = document.querySelector("header")?.getBoundingClientRect().bottom ?? 0;
    if (over && room >= header) region.style.bottom = `${Math.round(window.innerHeight - about.top + GAP)}px`;
  }
  return () => region.style.removeProperty("bottom");
}
