import "@testing-library/jest-dom/vitest";
import userEvent from "@testing-library/user-event";
import { configure, waitFor } from "@testing-library/react";
import { answeredWrites } from "./lib/api";
import { holdPresentYear } from "./lib/dates";
import { closeEveryEditor } from "./lib/one-editor";
import { setFilterBarMin } from "./lib/filterbar";
import { allDrafts, clearDraft } from "./lib/correction-draft";
import { forgetEditedMessages } from "./lib/edited-message";
import { forgetHeld } from "./lib/address";
import { forgetPlaces as forgetOrigins } from "./lib/origin-place";
import { forgetPlaces } from "./lib/review-place";
import { forgetBackup } from "./lib/backup-now";
import { forgetView } from "./lib/changes-place";
import { listClosed, openList } from "./test-lists";

// A loaded machine can take longer than the default second to render a screen's first data; waiting longer costs
// nothing when it renders sooner.
configure({ asyncUtilTimeout: 4000 });
window.scrollTo = () => undefined;
// The browser's local addresses for fetched bytes (a logo, a preview) are not in jsdom.
let madeUrls = 0;
URL.createObjectURL = () => `blob:test/${(madeUrls += 1)}`;
URL.revokeObjectURL = () => undefined;

// What a screen keeps as a draft in the tab never carries from one test to the next.
// The page itself has no width in these tests, whatever a test says its lists have: a question about it goes to the test's `matchMedia`.
Object.defineProperty(document.documentElement, "clientWidth", { configurable: true, get: () => 0 });
beforeEach(() => window.sessionStorage.clear());

// The Schedule's "Show all hours" is remembered for the person; a test that picked it does not leave it picked for the next.
beforeEach(() => window.localStorage.removeItem("cockpit:schedule-all-hours"));
// The menu remembers whether Stages was listed; each test starts from a browser that hasn't seen it.
beforeEach(() => window.localStorage.removeItem("cockpit:nav:stages"));

// The made-up records are of 2026, so a day of theirs reads with no year whenever the tests are run; a test about the year lets the
// clock say it (`holdPresentYear(null)`).
// Held at once too: a table of cases names its days as the file is read, before any test starts.
holdPresentYear(2026);
beforeEach(() => holdPresentYear(2026));

// A test of a screen's filters uses a short list; the bar is drawn over it unless the test asks for the real minimum
// (`setFilterBarMin(FILTER_BAR_MIN)`, in the tests of the rule itself).
beforeEach(() => setFilterBarMin(0));

// A correction note one test was writing and the place it was at in a review are not there in the next.
beforeEach(() => {
  for (const [key] of allDrafts()) clearDraft(key);
  forgetEditedMessages();
  forgetPlaces();
  forgetBackup();
  forgetView();
});

// The page of a list, the tab and the filters one test left in the address are not there in the next.
beforeEach(() => {
  forgetHeld();
  forgetOrigins();
});

// What one test saved was not saved by the person in the next.
beforeEach(() => void answeredWrites.entries.splice(0));

// A drawer still open as a test ends steps the browser back a moment later. jsdom drops that step when the next test adds an entry of its
// own, and what waited for it could then put an old address over a page opened up to half a second later. So the step is let through first.
// The timer is the real one, whatever clock a test left behind.
const realTimer = window.setTimeout.bind(window);
const stepsBack = () => (window.history.state as { backCloses?: number } | null)?.backCloses !== undefined;
beforeEach(async () => {
  if (!stepsBack()) return;
  await new Promise<void>((done) => {
    window.addEventListener("popstate", () => realTimer(done, 0), { once: true });
    realTimer(done, 600);
  });
  // What the step was waited for with runs one turn after it.
  await new Promise<void>((done) => realTimer(done, 0));
});

// And an editor one test left open is not open in the next.
beforeEach(() => closeEveryEditor());

// The app's list to pick from (ui/Select) is a button that opens a listbox, not the browser's select, so the browser-select
// helper of user-event can't drive it. Where it is given one of ours, `selectOptions` opens the list and clicks each choice
// asked for, by its value or its words; any other element is left to user-event as before.
type User = ReturnType<typeof userEvent.setup>;
async function chooseIn(user: User, select: Element, wanted: unknown): Promise<void> {
  const list = await openList(user, select);
  for (const want of Array.isArray(wanted) ? wanted : [wanted]) {
    const text = want instanceof HTMLElement ? (want.getAttribute("data-value") ?? want.textContent?.trim()) : String(want);
    // The choices of a list that loads are there a moment after the list is: wait for the one asked for, as a person would.
    let option: HTMLElement | undefined;
    const seen = () => Array.from(list.querySelectorAll<HTMLElement>('[role="option"]'));
    await waitFor(
      () => {
        option = seen().find((o) => o.dataset.value === text) ?? seen().find((o) => o.textContent?.trim() === text);
        if (!option) throw new Error(`No choice "${text}" in the list: ${seen().map((o) => o.textContent?.trim()).join(" | ")}`);
      },
      { timeout: 2500 },
    );
    await user.click(option!);
  }
  // A choice closes the list, and its panel goes a moment later; while it is there the rest of the page is hidden from
  // the accessible tree, so a following `getByRole` would find nothing. The panel is gone before the test acts again.
  await listClosed(select, list.id);
}
const isOurs = (el: unknown): el is Element => el instanceof Element && el.getAttribute("data-ui") === "select";
const makeSetup = userEvent.setup.bind(userEvent);
const patch = userEvent as unknown as Record<string, unknown>;
patch.setup = (...args: Parameters<typeof userEvent.setup>) => {
  const user = makeSetup(...args);
  const original = user.selectOptions.bind(user);
  (user as unknown as Record<string, unknown>).selectOptions = (el: Element, values: unknown) => (isOurs(el) ? chooseIn(user, el, values) : original(el, values as string));
  return user;
};
const direct = userEvent.selectOptions.bind(userEvent);
patch.selectOptions = (el: Element, values: unknown) => (isOurs(el) ? chooseIn(userEvent.setup(), el, values) : direct(el, values as string));
