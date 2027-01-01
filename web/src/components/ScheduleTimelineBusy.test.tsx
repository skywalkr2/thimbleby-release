import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { addDays } from "../lib/dates";
import { entry, item, lane, scheduleRoutes, timelineRoutes, TODAY } from "../lib/schedule-fixtures";
import { fakeApi, renderApp } from "../test-utils";
import { Schedule } from "./Schedule";
import type { Item, Lane } from "./ScheduleTimeline";

// A busy lane on the Timeline and what its items say (design 7.7, S-3102, S-3208): a count for each week in the lane's own place, the
// order of an opened week, the panel beside the lanes, a shape for each kind, a short title for a saved day, and one payment that names
// every place it was read from.

const WIDTH = Object.getOwnPropertyDescriptor(Element.prototype, "clientWidth");
const room = (px: number) => Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get: () => px });
beforeEach(() => {
  window.localStorage.clear();
  window.localStorage.setItem("cockpit:schedule-view", "timeline");
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  room(1400);
});
afterEach(() => {
  if (WIDTH) Object.defineProperty(Element.prototype, "clientWidth", WIDTH);
});

const todo = (title: string, day = TODAY, over: Partial<Item> = {}) => item({ title, kind: "todo", ...over }, day);
const event = (title: string, id: string, day = TODAY, over = {}) => item({ title, kind: "entry", id, entry: entry({ title, snapshot: id, entry: id, ...over }) }, day);
const parcel = (title: string, id: string, day = TODAY) => event(title, id, day, { kind: "delivery", delivery: { status: "arrived", dated: true, carrier: null, track_url: null } as never });
const many = (n: number) => Array.from({ length: n }, (_, k) => todo(`Step ${String(k + 1).padStart(2, "0")}`, addDays(TODAY, k % 5)));

async function open(lanes: Lane[], extra = {}, over = {}) {
  fakeApi(timelineRoutes(lanes, over, extra));
  renderApp(<Schedule />);
  await waitFor(() => expect(document.querySelector("[data-axis]")).not.toBeNull());
}
const busy = () => document.querySelector<HTMLElement>("[data-week-counts]")!;
const opened = () => document.querySelector<HTMLElement>("[data-week-open]");

test("a week's count opens that week's items under it in the lane, and a second press or Escape closes them with the cursor back on it", async () => {
  const user = userEvent.setup();
  await open([lane("PRJ-1", "Everything", [...many(36), todo("Later thing", addDays(TODAY, 15))]), lane("PRJ-2", "Small", [todo("One thing")])]);
  // A week with nothing on it has no button, and each button names its week, how many and the first of them.
  const counts = within(busy()).getAllByRole("button");
  expect(counts.map((b) => b.getAttribute("aria-label"))).toEqual(["36 things in the week of October 26, first Step 01, Step 06, Step 11", "1 thing in the week of November 9: Later thing"]);
  await user.click(counts[0]);
  expect(counts[0]).toHaveAttribute("aria-expanded", "true");
  const week = within(busy()).getByRole("region", { name: "Week of October 26" });
  expect(within(week).getAllByRole("button")).toHaveLength(36);
  // The next stop after the button is the first of its items.
  await user.tab();
  expect(within(week).getAllByRole("button")[0]).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(opened()).toBeNull();
  expect(counts[0]).toHaveFocus();
  // By the keyboard alone, and one week at a time.
  await user.keyboard("{Enter}");
  expect(opened()).toHaveAttribute("data-week-open", "2026-10-26");
  counts[1].focus();
  await user.keyboard(" ");
  expect(document.querySelectorAll("[data-week-open]")).toHaveLength(1);
  expect(opened()).toHaveAttribute("data-week-open", "2026-11-09");
  await user.click(counts[1]);
  expect(opened()).toBeNull();
  expect(counts[1]).toHaveFocus();
});

test("an opened week and the count's own words put payments and deadlines ahead first, and arrived parcels and done work last", async () => {
  const user = userEvent.setup();
  await open([
    lane("PRJ-1", "Everything", [
      parcel("Seeds", "EVT-1"),
      todo("Finished form", TODAY, { state: "done" }),
      ...many(30),
      event("Tidemark $12.00", "EVT-2", addDays(TODAY, 4), {}),
      todo("Pay the deposit", addDays(TODAY, 2), { must: true }),
    ].map((i) => (i.title.startsWith("Tidemark") ? { ...i, must: true } : i))),
  ]);
  const [count] = within(busy()).getAllByRole("button");
  expect(count).toHaveAccessibleName(/first Pay the deposit, Tidemark \$12\.00, Step 01$/);
  await user.click(count);
  const titles = within(opened()!).getAllByRole("button").map((b) => b.getAttribute("aria-label")!.replace(/^[^:]+: /, "").split(". ")[0]);
  expect(titles.slice(0, 3)).toEqual(["Pay the deposit", "Tidemark $12.00", "Step 01"]);
  expect(titles.slice(-2).sort()).toEqual(["Finished form", "Seeds"]);
});

test("the item pointed at in an opened week shows in the one panel beside the lanes, which keeps it as the pointer leaves", async () => {
  const user = userEvent.setup();
  await open([lane("PRJ-1", "Everything", many(36))]);
  await user.click(within(busy()).getByRole("button"));
  const row = within(opened()!).getByRole("button", { name: /^To-do: Step 02\./ });
  await user.hover(row);
  const panel = screen.getByRole("complementary", { name: "Details" });
  expect(within(panel).getByRole("heading", { name: "Step 02" })).toBeInTheDocument();
  expect(busy().contains(panel)).toBe(false);
  await user.unhover(row);
  expect(within(panel).getByRole("heading", { name: "Step 02" })).toBeInTheDocument();
});

test("without room for the panel an item's details are a card of their own, which Escape puts away", async () => {
  const user = userEvent.setup();
  room(700);
  await open([lane("PRJ-1", "Harbor", [todo("Send the quote")])], {}, { range: "two_weeks" });
  expect(screen.queryByRole("complementary")).toBeNull();
  screen.getByRole("button", { name: /^To-do: Send the quote\./ }).focus();
  await waitFor(() => expect(document.querySelector("[data-timeline-card]")).not.toBeNull());
  expect(within(document.querySelector<HTMLElement>("[data-timeline-card]")!).getByRole("heading", { name: "Send the quote" })).toBeInTheDocument();
  await user.keyboard("{Escape}");
  expect(document.querySelector("[data-timeline-card]")).toBeNull();
});

test("each kind, what is late and what is finished has a shape of its own, and the key names each shape drawn and no other", async () => {
  const all: [Item, string, string][] = [
    [event("Standup", "EVT-1"), "entry", "Calendar entry"],
    [todo("Send the quote"), "todo", "To-do with a day"],
    [item({ title: "Share the draft", kind: "promise" }), "promise", "Promise with a day"],
    [item({ title: "Launch day", kind: "target" }), "target", "Target day"],
    [item({ title: "The licence renews", kind: "fact", detail: "renewal" }), "saved", "Saved day"],
    [todo("Pay the deposit", TODAY, { state: "overdue", detail: addDays(TODAY, -3) }), "late", "Overdue"],
    [todo("Book the hall", TODAY, { state: "done" }), "done", "Done"],
  ];
  expect(new Set(all.map(([, shape]) => shape)).size).toBe(all.length);
  await open([lane("PRJ-1", "Harbor", all.map(([i]) => i))]);
  const key = screen.getByRole("list", { name: "Key" });
  for (const [i, shape, words] of all) {
    const mark = screen.getByRole("button", { name: new RegExp(`: ${i.title}\\.`) });
    expect(mark.querySelector("[data-shape]"), i.title).toHaveAttribute("data-shape", shape);
    expect(within(key).getByText(words).closest("li")!.querySelector("[data-shape]")).toHaveAttribute("data-shape", shape);
  }
  // Nothing in the key that no mark is drawn as.
  const drawn = new Set([...document.querySelectorAll("[data-item-key] [data-shape]")].map((m) => m.getAttribute("data-shape")));
  expect(new Set([...key.querySelectorAll("[data-shape]")].map((m) => m.getAttribute("data-shape")))).toEqual(drawn);
});

test("a closed week draws no mark, so the key names its kinds only while it is open", async () => {
  const user = userEvent.setup();
  await open([lane("PRJ-1", "Everything", many(36)), lane("PRJ-2", "Small", [item({ title: "Launch day", kind: "target" })])]);
  const key = () => within(screen.getByRole("list", { name: "Key" })).getAllByRole("listitem").map((li) => li.textContent);
  expect(key()).toEqual(["Target day"]);
  await user.click(within(busy()).getByRole("button"));
  expect(key()).toEqual(["To-do with a day", "Target day"]);
});

test("what is done and what has arrived are one mark, named once in the key", async () => {
  await open([lane("PRJ-1", "Harbor", [todo("Book the hall", TODAY, { state: "done" }), parcel("Seeds", "EVT-1")])]);
  const key = screen.getByRole("list", { name: "Key" });
  expect(within(key).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Done or arrived"]);
});

test("a saved day shows its short title on the lane, and its whole sentence in its name and its details", async () => {
  const title = "The refund for Glass Orchard ends on October 28.";
  await open([lane("PRJ-1", "Harbor", [item({ title, short: "Glass Orchard refund ends", kind: "fact", detail: "deadline" })])]);
  const mark = screen.getByRole("button", { name: new RegExp(title) });
  expect(mark).toHaveTextContent("Glass Orchard refund ends");
  expect(mark).not.toHaveTextContent("The refund for");
  mark.focus();
  expect(await within(screen.getByRole("complementary")).findByRole("heading", { name: title })).toBeInTheDocument();
});

describe("one payment from two places", () => {
  const PAYMENT = {
    title: "Glass Orchard $42.50",
    source: "cal-home",
    also: [
      { kind: "event" as const, source: "cal-work", id: "EVT-2", title: "Pay Glass Orchard $42.50", quote: null },
      { kind: "fact" as const, source: "SRC-1", id: "FACT-1", title: "The Glass Orchard bill of $42.50 is due", quote: null },
    ],
  };
  const watched = (id: string, label: string) => ({ id, label, connector: "k", connector_label: "K", enabled: true, every_minutes: 15, items: 1, failures: 0, problem: null, reads: ["calendar"], shown_color: "teal" });
  const WATCH = { "GET watch": () => [watched("cal-home", "Home calendar"), watched("cal-work", "Work calendar")] };

  test("names each of them in the Timeline's panel, and in the details a press opens", async () => {
    const user = userEvent.setup();
    await open([lane("PRJ-1", "Harbor", [event(PAYMENT.title, "EVT-1", TODAY, PAYMENT)])], WATCH);
    const mark = screen.getByRole("button", { name: /^Calendar entry: Glass Orchard \$42\.50\./ });
    const words = ["Home calendar: “Glass Orchard $42.50”", "Work calendar: “Pay Glass Orchard $42.50”", "A saved day: “The Glass Orchard bill of $42.50 is due”"];
    const listed = (panel: HTMLElement) => within(panel).getAllByRole("listitem").map((li) => li.textContent);
    mark.focus();
    await waitFor(() => expect(listed(screen.getByRole("complementary", { name: "Details" }))).toEqual(words));
    await user.click(mark);
    expect(listed(await screen.findByRole("complementary", { name: PAYMENT.title }))).toEqual(words);
  });

  test("shows while any of its calendars does, in the Week as on the Timeline", async () => {
    window.localStorage.setItem("cockpit:schedule-view", "week");
    window.localStorage.setItem("cockpit:schedule:hidden-calendars", JSON.stringify(["cal-home"]));
    const held = entry({ snapshot: "EVT-1", entry: "EVT-1", ...PAYMENT });
    fakeApi(scheduleRoutes((date) => (date === TODAY ? { timed: [held] } : {}), {}, WATCH));
    renderApp(<Schedule />);
    expect(await screen.findByRole("button", { name: /Glass Orchard \$42\.50/ })).toBeInTheDocument();
  });

  test("is hidden when every place it is in is hidden", async () => {
    window.localStorage.setItem("cockpit:schedule:hidden-calendars", JSON.stringify(["cal-home", "cal-work", "kind:saved"]));
    await open([lane("PRJ-1", "Harbor", [event(PAYMENT.title, "EVT-1", TODAY, PAYMENT), todo("Send the quote")])], WATCH);
    expect(screen.queryByRole("button", { name: /Glass Orchard/ })).toBeNull();
  });
});
