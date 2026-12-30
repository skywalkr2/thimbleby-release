import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { behind, forgetPlaces, moved, openedFrom, restoredRow, settle, trackPlace } from "./origin-place";
import { revealOrKeep } from "./reveal";

// A place is kept when an activation leads out of a screen and is given back when the person returns to it: the row, the scroll
// and the control used; a row that is gone falls back to the heading.

let stop: () => void = () => undefined;
let screen = "records/people";
let scrolled = 0;
const scrollTo = vi.fn((_x: number, y: number) => {
  scrolled = y;
});

function list(keys: string[]) {
  document.body.innerHTML = `<main><h1>People</h1><table><tbody>${keys
    .map((k) => `<tr data-row data-row-key="${k}" tabindex="-1"><td><a href="#records/person/${k}">Name ${k}</a></td><td><button type="button">Preview ${k}</button></td></tr>`)
    .join("")}</tbody></table></main>`;
}

beforeEach(() => {
  forgetPlaces();
  screen = "records/people";
  scrolled = 0;
  Object.defineProperty(window, "scrollY", { configurable: true, get: () => scrolled });
  window.scrollTo = scrollTo as unknown as typeof window.scrollTo;
  window.requestAnimationFrame = ((cb: FrameRequestCallback) => window.setTimeout(() => cb(0), 0)) as typeof window.requestAnimationFrame;
  stop = trackPlace(() => screen);
  list(["P-1", "P-2", "P-3"]);
});
afterEach(() => {
  stop();
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

const later = (ms = 30) => new Promise((resolve) => window.setTimeout(resolve, ms));

test("a saved place restores view, row, scroll and opener, and a missing row falls back to the heading", async () => {
  // The person scrolls down the list and presses the name in the third row, which opens that person's page.
  scrolled = 640;
  const link = document.querySelector<HTMLAnchorElement>('[data-row-key="P-3"] a')!;
  link.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  moved("records/people", "record/person/P-3");
  screen = "record/person/P-3";
  expect(restoredRow()).toBeNull();
  // Back: the list is drawn again at the top, with its row among the rows.
  scrolled = 0;
  moved("record/person/P-3", "records/people");
  screen = "records/people";
  expect(restoredRow()).toBe("P-3");
  list(["P-1", "P-2", "P-3"]);
  const heading = vi.fn();
  const gone = vi.fn();
  settle(heading, gone);
  await later();
  expect(scrolled).toBe(640);
  expect(document.activeElement).toBe(document.querySelector('[data-row-key="P-3"] a'));
  expect(heading).not.toHaveBeenCalled();
  expect(gone).not.toHaveBeenCalled();
  // The place stands for one return only.
  moved("records/people", "record/person/P-1");
  moved("record/person/P-1", "records/people");
  expect(restoredRow()).toBeNull();

  // The same again, but the row has been removed from the list in the meantime: top of the list, the heading, and a word about it.
  scrolled = 500;
  document.querySelector<HTMLAnchorElement>('[data-row-key="P-2"] a')!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  moved("records/people", "record/person/P-2");
  moved("record/person/P-2", "records/people");
  list(["P-1", "P-3"]);
  vi.useFakeTimers();
  const gone2 = vi.fn();
  const heading2 = vi.fn();
  settle(heading2, gone2);
  await vi.advanceTimersByTimeAsync(6000);
  vi.useRealTimers();
  expect(gone2).toHaveBeenCalledTimes(1);
  expect(heading2).toHaveBeenCalledTimes(1);
  expect(scrolled).toBe(0);
});

test("a screen opened to show one of its rows doesn't put back the place left there earlier", () => {
  document.querySelector<HTMLAnchorElement>('[data-row-key="P-3"] a')!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  moved("records/people", "briefing");
  screen = "briefing";
  revealOrKeep("person", "P-1");
  moved("briefing", "records/people");
  expect(restoredRow()).toBeNull();
  expect(settle(vi.fn(), vi.fn())).toBeNull();
});

test("a screen reached from the navigation menu starts afresh, with nothing restored", () => {
  document.body.insertAdjacentHTML("afterbegin", '<nav><a href="#today">Today</a></nav>');
  scrolled = 300;
  document.querySelector<HTMLAnchorElement>('[data-row-key="P-1"] a')!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  moved("records/people", "record/person/P-1");
  document.querySelector<HTMLAnchorElement>("nav a")!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  moved("record/person/P-1", "records/people");
  expect(restoredRow()).toBeNull();
});

test("a page opened from another knows which, a return goes back along the way, and the menu leaves nothing behind (S-2830)", () => {
  document.body.innerHTML = `<nav><a href="#today">Today</a></nav><div data-nav-menu><a href="#records/files">Files</a></div>
    <main><h1>Garden club</h1><a id="on" href="#records/projects">See every project</a><a id="way" data-back-link href="#back">Back</a></main>`;
  const go = (press: string | null, to: string) => {
    if (press) document.querySelector(press)!.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    moved(screen, to);
    screen = to;
  };
  expect(openedFrom()).toBeNull();
  go("#on", "records/projects");
  expect(openedFrom()).toEqual({ view: "records/people", title: "Garden club" });
  go("#on", "record/project/PRJ-1");
  expect(openedFrom()?.view).toBe("records/projects");
  expect(behind((v) => v === "records/people")?.view).toBe("records/people");
  // The page's way back, and the browser's own (nothing was pressed), both return along the way.
  go("#way", "records/projects");
  expect(openedFrom()?.view).toBe("records/people");
  go(null, "records/people");
  expect(openedFrom()).toBeNull();
  // A tab of the same screen is not another page.
  go("#on", "work/changed");
  go("#on", "work/handled");
  expect(openedFrom()?.view).toBe("records/people");
  go("nav a", "today");
  expect(openedFrom()).toBeNull();
  go("#on", "records/projects");
  go("[data-nav-menu] a", "records/files");
  expect(openedFrom()).toBeNull();
});
