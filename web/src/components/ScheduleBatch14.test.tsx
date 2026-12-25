import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { allDay, entry, scheduleRoutes, TODAY, type Content } from "../lib/schedule-fixtures";
import { format } from "../lib/wording";
import en from "../wording/en.json";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { Schedule } from "./Schedule";
import { onAtOnce, overlapWhy, overlapWhyWords } from "./ScheduleGrid";
import { copiesWords } from "./ScheduleEntry";

// The Schedule's cards, Month and words, what batch 9 left (design 7.7): entries on at once that are no clash say why, on the card and in
// the pane; identical entries are counted in words; the pane opens the entry in the app; the Timeline's span is the date heading's menu.

const WIDTH = Object.getOwnPropertyDescriptor(Element.prototype, "clientWidth");
const width = (w: number) => Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get: () => w });
beforeEach(() => {
  window.localStorage.clear();
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
});
afterEach(() => {
  if (WIDTH) Object.defineProperty(Element.prototype, "clientWidth", WIDTH);
});

async function open(view: string, content: Content, over = {}, extra: Routes = {}) {
  window.localStorage.setItem("cockpit:schedule-view", view);
  fakeApi(scheduleRoutes(content, over, extra));
  renderApp(<Schedule />);
  await screen.findByRole("heading", { level: 2, name: /–|2026/ });
  await waitFor(() => expect(document.querySelector(`[data-day="${TODAY}"]`)).not.toBeNull());
}

const at = (title: string, from: string, to: string, over: Partial<S["ScheduleEntryView"]> = {}) => entry({ title, begins: `${TODAY}T${from}:00+00:00`, ends: `${TODAY}T${to}:00+00:00`, ...over }, TODAY);
const ref = (e: S["ScheduleEntryView"]) => ({ snapshot: e.snapshot, start: e.start });

test("two entries on at once that are no clash say why on their card, and the pane names the other and the reason", async () => {
  const user = userEvent.setup();
  width(600);
  const call = at("Supplier call", "09:00", "10:00");
  const walk = at("Venue walk", "09:30", "10:30");
  const left: S["ScheduleLeftOutView"][] = [{ day: TODAY, first: ref(call), second: ref(walk), reason: "not_accepted" }];
  await open("week", (date) => (date === TODAY ? { timed: [call, walk] } : {}), { left_out: left });
  const card = await screen.findByRole("group", { name: /Supplier call|overlap/ });
  expect(card).toHaveAttribute("data-tone", "overlap");
  expect(card.querySelector("[data-overlap-why]")).toHaveTextContent("Not a clash: you haven't accepted one of them yet");
  await user.click(within(card).getByRole("button", { name: /Supplier call/ }));
  const note = await waitFor(() => {
    const found = document.querySelector("[data-overlap-pane]");
    expect(found).not.toBeNull();
    return found as HTMLElement;
  });
  expect(note).toHaveTextContent("On at the same time as Venue walk. Not a clash: you haven't accepted one of them yet");
});

test("why entries on at once are no clash: a to-do, a delivery's window, or the reason the server gives for the pair", () => {
  const t = (key: string, values?: Record<string, string | number>) => format(en, key, values);
  const a = at("Planning", "09:00", "10:00");
  const b = at("Review", "09:30", "10:30");
  const c = at("Lunch", "10:00", "11:00");
  expect(onAtOnce(a, b)).toBe(true);
  expect(onAtOnce(a, c), "one that starts as the other ends is not on at once").toBe(false);
  expect(overlapWhy([a, b], { left_out: [{ day: TODAY, first: ref(b), second: ref(a), reason: "declined" }] })).toEqual(["declined"]);
  expect(overlapWhy([a, { ...b, kind: "delivery" }], { left_out: [] })).toEqual(["window"]);
  expect(overlapWhy([a, b], { left_out: [] }), "no reason known, none said").toEqual([]);
  expect(overlapWhyWords(["fine"], t)).toBe("Not a clash: you said this overlap is fine");
  expect(overlapWhyWords([], t)).toBe("");
});

test("identical entries are counted in words: in how many calendars, or how many copies in one", () => {
  const t = (key: string, values?: Record<string, string | number>) => format(en, key, values);
  expect(copiesWords(3, 3, t)).toBe("in 3 calendars");
  expect(copiesWords(3, 1, t)).toBe("3 copies");
});

test("a public holiday held three times in one calendar says 3 copies on the all-day band, never ×3", async () => {
  width(1200);
  const holidays = [1, 2, 3].map((n) => allDay("Public holiday", TODAY, { source: "cal-work", snapshot: `H-${n}` }));
  await open("day", (date) => (date === TODAY ? { all_day: holidays } : {}));
  const strip = document.querySelector("[data-strip]") as HTMLElement;
  expect(within(strip).getAllByRole("button", { name: /Public holiday/ })).toHaveLength(1);
  expect(strip).toHaveTextContent("Public holiday · 3 copies");
  expect(strip).not.toHaveTextContent("×");
});

test("an entry's pane opens it in the app with Open the entry", async () => {
  const user = userEvent.setup();
  width(1200);
  const review = at("Quarterly review", "10:00", "11:00", { source: "cal-work", also_in: ["cal-home"] });
  await open("day", (date) => (date === TODAY ? { timed: [review] } : {}));
  await user.click(screen.getByRole("button", { name: /Quarterly review/ }));
  expect(await screen.findByRole("link", { name: "Open the entry" })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Open the event" })).toBeNull();
});
