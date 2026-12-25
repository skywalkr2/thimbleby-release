import { onAskRequest } from "../lib/ask-request";
import "@testing-library/jest-dom/vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { RestartProvider } from "../lib/restart";
import { forgetLine } from "../lib/today";
import { fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

/** Made-up addresses are built from this, so no address is written out whole. */
const WEB = "https" + "://";

type Line = S["QueueLineView"];

const line = (kind: Line["kind"], over: Partial<Line> = {}): Line => ({
  key: kind,
  group: kind === "stale" ? "review" : "risk",
  kind,
  count: 1,
  untrusted: false,
  unpriced: 0,
  actions: [],
  questions: [],
  outcome: {},
  ...over,
});

function show(lines: Line[], extra: Routes = {}) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const calls = fakeApi({
    "GET today/queue": () => lines,
    "GET changes": () => [],
    "GET followups": () => [],
    "GET plugin-today": () => [],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/todo": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET watch": () => [],
    "GET projects": () => [],
    "GET people": () => [],
    "GET status": () => statusFixture({}, { assistant: { last_run_at: "2026-10-20T08:00:00Z" } }),
    "GET runtime-config": () => ({ instance: null }),
    "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  });
  const onOpenRecord = vi.fn();
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={onOpenRecord} shortcuts={{ next: "j", previous: "k" }} />
    </RestartProvider>,
  );
  return { calls, onOpenRecord };
}

afterEach(() => {
  vi.unstubAllGlobals();
  forgetLine();
});

const row = (kind: string) => document.querySelector<HTMLElement>(`[data-queue-line="${kind}"]`)!;

const capacity = line("capacity", { count: 1, minutes: 90, needed_minutes: 150, actions: ["ACT-2"], due: "2026-10-27" });
const proposal: S["CapacityView"] = {
  fits: false,
  free_minutes: 90,
  needed_minutes: 150,
  over_minutes: 60,
  still_over: 0,
  next_day: "2026-10-27",
  moves: [{ action: "ACT-2", version: 4, text: "Sort the receipts", minutes: 90, promised: false, due: "2026-10-26", due_state: "today" }],
};

test("more to do than today holds is one line saying how many to move and how much time today holds", async () => {
  show([capacity], { "GET capacity": () => proposal });
  expect(await screen.findByText("Move 1 to-do: today holds about 1 hour 30 minutes")).toBeInTheDocument();
  const found = row("capacity");
  expect(found).toHaveTextContent("The to-dos due today need about 2 hours 30 minutes");
  expect(within(found).getAllByRole("button").filter((b) => b.getAttribute("data-variant") === "primary")).toHaveLength(1);
});

test("the line opens what to move; moving one is the person's own date change, at once, with Undo", async () => {
  const user = userEvent.setup();
  const { calls } = show([capacity], { "GET capacity": () => proposal, "POST records/edit": () => ({ changeset: "CS-1" }) });
  await user.click(await screen.findByRole("button", { name: "See what to move" }));
  const move = await screen.findByText("Sort the receipts");
  expect(move.closest("li")).toHaveTextContent("1 hour 30 minutes");
  await user.click(screen.getByRole("button", { name: /^Move to / }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({
      kind: "action",
      id: "ACT-2",
      read_version: 4,
      fields: { due: "2026-10-27", due_words: null, due_check: false },
    }),
  );
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("a day can be picked instead, with the cursor in the day field", async () => {
  const user = userEvent.setup();
  const { calls } = show([capacity], { "GET capacity": () => proposal, "POST records/edit": () => ({ changeset: "CS-1" }) });
  await user.click(await screen.findByRole("button", { name: "See what to move" }));
  await user.click(await screen.findByRole("button", { name: "Pick a day" }));
  const field = await screen.findByLabelText("Move it to");
  await waitFor(() => expect(field).toHaveFocus());
  await user.type(field, "2026-10-30");
  await user.click(screen.getByRole("button", { name: "Move" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")?.body).toMatchObject({ fields: { due: "2026-10-30" } }));
});

test("a clash line names both meetings with their times and calendars and offers the ways out", async () => {
  const user = userEvent.setup();
  const { onOpenRecord, calls } = show(
    [
      line("clash", {
        key: "clash:a:b:2026-10-27",
        text: "Site visit",
        other: "Supplier call",
        state: "overlap",
        minutes: 30,
        due: "2026-10-27",
        at: "2026-10-27T11:00:00+00:00",
        starts: "2026-10-27T10:30:00+00:00",
        ends: "2026-10-27T11:30:00+00:00",
        other_starts: "2026-10-27T11:00:00+00:00",
        other_ends: "2026-10-27T12:00:00+00:00",
        source_name: "Work calendar",
        other_source_name: null,
        entry: "EVT-3",
        other_entry: "EVT-4",
      }),
    ],
    { "POST suggestions/not-now": () => ({ signal: "SIG-1" }) },
  );
  // The title says how many meetings overlap and when; the meta names the two meetings.
  expect(await screen.findByText(/^Clash: 2 things overlap · /)).toBeInTheDocument();
  expect(row("clash")).toHaveTextContent("Site visit and Supplier call");
  // The line names the calendar the meetings are in, so two accounts' meetings are told apart.
  expect(row("clash")).toHaveTextContent("Work calendar");
  expect(row("clash")).toHaveTextContent("They overlap by 30 minutes");
  // Each calendar is named after a mark in its color, in the line's meta: one line, parts after a dot.
  expect(row("clash").querySelector("[data-mark=calendar]")).not.toBeNull();
  expect(row("clash").className).toMatch(/plain/);
  // The row's one primary action is the fix (a note that the person will be late); the ways out are in its menu.
  expect(within(row("clash")).getByRole("button", { name: "Draft a note that I'll be late" })).toHaveAttribute("data-weight", "filled");
  await user.click(within(row("clash")).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Open Site visit" }));
  expect(onOpenRecord).toHaveBeenCalledWith("event", "EVT-3");
  await user.click(within(row("clash")).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Open Supplier call" }));
  expect(onOpenRecord).toHaveBeenCalledWith("event", "EVT-4");
  await user.click(within(row("clash")).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "It's fine, stop flagging it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST suggestions/not-now")?.body).toEqual({ key: "clash:a:b:2026-10-27" }));
});

test("a travel clash says how little time is between the meetings, how much is needed and between which places", async () => {
  show([
    line("clash", {
      key: "clash:a:b:2026-10-27",
      text: "Site visit",
      other: "Supplier call",
      state: "travel",
      minutes: 30,
      travel_minutes: 30,
      place: "Room 4",
      other_place: "Room 2",
      due: "2026-10-27",
      at: "2026-10-27T11:00:00+00:00",
      starts: "2026-10-27T10:00:00+00:00",
      ends: "2026-10-27T11:00:00+00:00",
      other_starts: "2026-10-27T11:00:00+00:00",
      other_ends: "2026-10-27T12:00:00+00:00",
    }),
  ]);
  expect(await screen.findByText("Getting from Room 4 to Room 2 takes about 30 minutes")).toBeInTheDocument();
});

test("a suggestion has Not now in its menu, which puts it off with Undo; what is due has none", async () => {
  const user = userEvent.setup();
  const { calls } = show([line("stale", { key: "stale:A-1", count: 1, actions: ["A-1"], waiting_days: 40, subject: "Tidy the style sheet" }), capacity], {
    "GET capacity": () => proposal,
    "POST suggestions/not-now": () => ({ signal: "SIG-9" }),
    "POST suggestions/not-now/SIG-9/undo": () => ({ ok: "SIG-9" }),
  });
  await screen.findByText("Decide whether you are still doing: Tidy the style sheet");
  await user.click(within(row("stale")).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Not now" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST suggestions/not-now")?.body).toEqual({ key: "stale:A-1" }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST suggestions/not-now/SIG-9/undo")).toBe(true));
  expect(within(row("capacity")).queryByRole("button", { name: /More|menu/i })).toBeNull();
});

test("a question can be put off with Not now, which says the day it comes back and has Undo (S-2044)", async () => {
  const user = userEvent.setup();
  const waits = line("whose", { key: "whose:side:P-1", state: "side", count: 1, subject: "Wren Aldous", text: "Send the form back" });
  const { calls } = show([waits, capacity], {
    "GET capacity": () => proposal,
    "POST suggestions/not-now": () => ({ signal: "SIG-8", until: "2026-10-29T00:00:00+00:00" }),
    "POST suggestions/not-now/SIG-8/undo": () => ({ ok: "SIG-8" }),
  });
  await screen.findByText("Which side is Wren Aldous on?");
  await user.click(within(row("whose")).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Not now" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST suggestions/not-now")?.body).toEqual({ key: "whose:side:P-1" }));
  expect(await screen.findByText(/Back on Today on/)).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST suggestions/not-now/SIG-8/undo")).toBe(true));
});

test("a line put off from its menu leaves at once and is never said to be settled elsewhere (S-2044)", async () => {
  const user = userEvent.setup();
  const waits = line("whose", { key: "whose:side:P-1", state: "side", count: 1, subject: "Wren Aldous", text: "Send the form back" });
  let lines = [waits, capacity];
  show([], {
    "GET today/queue": () => lines,
    "GET capacity": () => proposal,
    "POST suggestions/not-now": () => {
      lines = lines.filter((l) => l.kind !== "whose");
      return { signal: "SIG-8", until: "2026-10-29T00:00:00+00:00" };
    },
  });
  await screen.findByText("Which side is Wren Aldous on?");
  // The menu opens as the button goes down and covers the page, so the button itself never gets a click.
  const more = within(row("whose")).getByRole("button", { name: /More|menu/i });
  more.focus();
  fireEvent.pointerDown(more, { button: 0, pointerType: "mouse" });
  fireEvent.mouseDown(more, { button: 0 });
  await user.click(await screen.findByRole("menuitem", { name: "Not now" }));
  await screen.findByText(/Back on Today on/);
  await waitFor(() => expect(row("whose")).toBeNull());
  expect(document.querySelector("[data-ghost]")).toBeNull();
});

test("the question that follows an answer stands in its place at once, never behind Show new, while the person is in the list (S-1278)", async () => {
  const user = userEvent.setup();
  const who = line("whose", { key: "whose:who:wren", state: "who", count: 1, subject: "Wren Aldous", text: "Send the form back" });
  let lines = [who, capacity];
  show([], {
    "GET today/queue": () => lines,
    "GET capacity": () => proposal,
    "GET whose": () => ({ sides: [], questions: [{ key: "who:wren", about: "who", name: "Wren Aldous", address: "wren@quarry.example.com", person: null, person_name: null, forged: false, items: [{ kind: "action", id: "A-1", text: "Send the form back" }], candidates: [] }] }),
    "POST whose/answer": () => {
      lines = [line("whose", { key: "whose:side:P-1", state: "side", count: 1, subject: "Wren Aldous", text: "Send the form back", replaces: ["whose:who:wren"] }), capacity];
      return { changeset: "CS-1", count: 0, side: null, person_name: "Wren Aldous" };
    },
  });
  await screen.findByText("Who is Wren Aldous?");
  await user.click(within(row("whose")).getByRole("button", { name: "Answer" }));
  await user.click(await screen.findByRole("button", { name: "Add them" }));
  expect(await screen.findByText("Which side is Wren Aldous on?")).toBeInTheDocument();
  expect(document.querySelector("[data-ghost]")).toBeNull();
});

test("the nudge to pick a backup folder can be put off with Not now", async () => {
  const user = userEvent.setup();
  const { calls } = show([line("backup", { key: "backup", state: "unset", count: 1 }), capacity], {
    "GET capacity": () => proposal,
    "POST suggestions/not-now": () => ({ signal: "SIG-7" }),
  });
  await waitFor(() => expect(row("backup")).not.toBeNull());
  await user.click(within(row("backup")).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Not now" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST suggestions/not-now")?.body).toEqual({ key: "backup" }));
});

test("a failed backup line offers no Not now", async () => {
  show([line("backup", { key: "backup", state: "failed", count: 1 }), capacity], { "GET capacity": () => proposal });
  await waitFor(() => expect(row("backup")).not.toBeNull());
  // Its menu would hold only Not now, so a failed copy has no menu at all: Back up now is its one choice.
  expect(within(row("backup")).queryByRole("button", { name: /More|menu/i })).toBeNull();
});

test("a clash line opens both entries, each with when it is, its calendar, Move and Open", async () => {
  const user = userEvent.setup();
  const own = (record: string): S["ActOptionsView"] => ({
    record,
    kind: "event",
    account: null,
    account_label: null,
    acting: false,
    can_act: false,
    channel_label: null,
    actions: [],
    answers: [],
    propose_refusal: null,
    folder_source: null,
    folders_listed: false,
    from_automated: false,
    event_actions: [],
    event_own: true,
    event_why: null,
  });
  show(
    [
      line("clash", {
        key: "clash:a:b:2026-10-27",
        text: "Site visit",
        other: "Supplier call",
        state: "overlap",
        minutes: 30,
        due: "2026-10-27",
        at: "2026-10-27T11:00:00+00:00",
        starts: "2026-10-27T10:30:00+00:00",
        ends: "2026-10-27T11:30:00+00:00",
        other_starts: "2026-10-27T11:00:00+00:00",
        other_ends: "2026-10-27T12:00:00+00:00",
        source_name: "Work calendar",
        other_source_name: null,
        entry: "EVT-3",
        other_entry: "EVT-4",
      }),
    ],
    {
      "GET acts/options?record=EVT-3": () => own("EVT-3"),
      "GET acts/options?record=EVT-4": () => own("EVT-4"),
      "GET record?kind=event&id=EVT-3": () => ({ kind: "event", id: "EVT-3", version: 1, fields: { id: "EVT-3", title: "Site visit", start: "2026-10-27T10:30:00+00:00", end: "2026-10-27T11:30:00+00:00" }, long_text: [] }),
      "GET record?kind=event&id=EVT-4": () => ({ kind: "event", id: "EVT-4", version: 1, fields: { id: "EVT-4", title: "Supplier call", start: "2026-10-27T11:00:00+00:00", end: "2026-10-27T12:00:00+00:00" }, long_text: [] }),
    },
  );
  await user.click(await screen.findByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Look closer" }));
  const first = await screen.findByRole("group", { name: "Site visit" });
  const second = screen.getByRole("group", { name: "Supplier call" });
  expect(within(first).getByText("Work calendar")).toBeInTheDocument();
  expect(within(second).getByText("The app's own calendar")).toBeInTheDocument();
  // The panel says how they overlap and offers the fix; opening either entry is in its menu.
  expect(document.querySelector("[data-clash-gap]")).toHaveTextContent("They overlap by 30 minutes");
  // The primary action writes the request into Ask; nothing is drafted or sent from here.
  const asked: string[] = [];
  const stop = onAskRequest((question) => asked.push(question));
  await user.click(document.querySelector<HTMLElement>("[data-clash-late]")!);
  stop();
  // The time is the person's own, wherever the tests run.
  const at = new Date("2026-10-27T11:00:00+00:00").toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  expect(asked).toEqual([`Draft a short note that I'll be late to Supplier call on Tuesday at ${at}, because it overlaps Site visit.`]);
  await user.click(screen.getByRole("button", { name: "More actions for The clash" }));
  expect(screen.getByRole("menuitem", { name: "Open Site visit" })).toBeInTheDocument();
  expect(screen.getByRole("menuitem", { name: "Open Supplier call" })).toBeInTheDocument();
  await user.keyboard("{Escape}");
  expect(await within(first).findByRole("button", { name: /Move/ })).toBeInTheDocument();
  expect(await within(second).findByRole("button", { name: /Move/ })).toBeInTheDocument();
});

test("a clash of two connected events the app keeps no entry for still has Open, and says where to change them (X24)", async () => {
  const user = userEvent.setup();
  show([
    line("clash", {
      key: "clash:s1:s2:2026-10-27",
      text: "Site visit",
      other: "Supplier call",
      state: "overlap",
      minutes: 30,
      due: "2026-10-27",
      at: "2026-10-27T11:00:00+00:00",
      starts: "2026-10-27T10:30:00+00:00",
      ends: "2026-10-27T11:30:00+00:00",
      other_starts: "2026-10-27T11:00:00+00:00",
      other_ends: "2026-10-27T12:00:00+00:00",
      source_name: "Work calendar",
      other_source_name: "Home calendar",
      entry: null,
      other_entry: null,
      event_page: "s1@2026-10-27T10:30:00+00:00",
      other_event_page: "s2@2026-10-27T11:00:00+00:00",
      calendar_link: `${WEB}calendar.example.com/e/1`,
      other_calendar_link: `${WEB}calendar.example.com/e/2`,
    }),
  ]);
  await user.click(await screen.findByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Look closer" }));
  const first = await screen.findByRole("group", { name: "Site visit" });
  await user.click(screen.getByRole("button", { name: "More actions for The clash" }));
  await user.click(screen.getByRole("menuitem", { name: "Open Supplier call" }));
  expect(window.location.hash).toContain("calendar-event");
  expect(within(first).getByText(/Change it in your calendar app/)).toBeInTheDocument();
  expect(within(first).getByRole("link", { name: /Open in your calendar/ })).toHaveAttribute("href", `${WEB}calendar.example.com/e/1`);
});

test("a clash's menu opens each connected meeting's page when the app keeps no entry for it (X24)", async () => {
  const user = userEvent.setup();
  const { onOpenRecord } = show([
    line("clash", {
      key: "clash:s1:s2:2026-10-27",
      text: "Site visit",
      other: "Supplier call",
      state: "overlap",
      minutes: 30,
      due: "2026-10-27",
      at: "2026-10-27T11:00:00+00:00",
      entry: null,
      other_entry: null,
      event_page: "s1@2026-10-27T10:30:00+00:00",
      other_event_page: "s2@2026-10-27T11:00:00+00:00",
    }),
  ]);
  await user.click(await screen.findByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Open Site visit" }));
  expect(onOpenRecord).toHaveBeenCalledWith("calendar-event", "s1@2026-10-27T10:30:00+00:00");
});
