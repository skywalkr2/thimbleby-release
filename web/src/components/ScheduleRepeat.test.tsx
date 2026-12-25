import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { entry } from "../lib/schedule-fixtures";
import { fakeApi, renderApp, typeMoment, dayValue } from "../test-utils";
import { EntryDetails } from "./ScheduleEntryPane";

// An entry of the person's own that repeats says so in its details, and Move and Cancel act on the date that was opened or on every
// date (design 7.7; sweep X45), each at once with Undo.

afterEach(() => vi.unstubAllGlobals());

const ENTRY = "EVT-1";
const WAS = "2026-10-23T10:00:00+00:00";
const calendars = { name: () => undefined, color: () => undefined } as unknown as Parameters<typeof EntryDetails>[0]["calendars"];

const options = (): S["ActOptionsView"] =>
  ({ record: ENTRY, kind: "event", account: null, account_label: null, acting: false, can_act: false, channel_label: null, actions: [], answers: [], propose_refusal: null, folder_source: null, folders_listed: false, from_automated: false, event_actions: [], event_own: true, event_why: null }) as S["ActOptionsView"];

function open(extra: Record<string, () => unknown> = {}) {
  const calls = fakeApi({
    [`GET record?kind=event&id=${ENTRY}`]: () => ({ kind: "event", id: ENTRY, version: 5, fields: { id: ENTRY, title: "Print sync", start: "2026-10-16T10:00:00+00:00", end: "2026-10-16T11:00:00+00:00" }, long_text: [] }),
    [`GET acts/options?record=${ENTRY}`]: () => options(),
    [`POST events/${ENTRY}/cancel`]: () => ({ changeset: "CS-1", refused: null }),
    [`POST events/${ENTRY}/move`]: () => ({ changeset: "CS-2", refused: null }),
    "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }),
    [`POST events/${ENTRY}/edit`]: () => ({ changeset: "CS-3", refused: null }),
    "POST changesets/CS-3/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  });
  const repeating = entry({ title: "Print sync", snapshot: ENTRY, own: true, kind: "own", where: "Room 2", repeats: "week", occurrence: WAS, start: WAS, end: "2026-10-23T11:00:00+00:00" }, "2026-10-23");
  renderApp(<EntryDetails entry={repeating} date="2026-10-23" calendars={calendars} />);
  return calls;
}

const menu = async (user: ReturnType<typeof userEvent.setup>) => user.click(await screen.findByRole("button", { name: /More actions for/ }));

test("the details say the place and how often it repeats", async () => {
  open();
  expect(await screen.findByText("Room 2")).toBeInTheDocument();
  expect(screen.getByText("Every week")).toBeInTheDocument();
});

test("the menu offers this date and every date, and Cancel this date sends the date alone with Undo", async () => {
  const user = userEvent.setup();
  const calls = open();
  await menu(user);
  expect((await screen.findAllByRole("menuitem")).map((x) => x.textContent)).toEqual(["Move this date…", "Cancel this date", "Move every date…", "Change place or repeat", "Cancel every date"]);
  await user.click(screen.getByRole("menuitem", { name: "Cancel this date" }));
  await waitFor(() => expect(calls.filter((c) => c.route === `POST events/${ENTRY}/cancel`)).toHaveLength(1));
  expect(calls.find((c) => c.route === `POST events/${ENTRY}/cancel`)!.body).toEqual({ read_version: 5, occurrence: WAS });
  expect(await screen.findByText(/^Cancelled the one on .*Oct 23/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("Cancel every date sends no date, and Move this date starts from that date's own time", async () => {
  const user = userEvent.setup();
  const calls = open();
  await menu(user);
  await user.click(await screen.findByRole("menuitem", { name: "Cancel every date" }));
  await waitFor(() => expect(calls.filter((c) => c.route === `POST events/${ENTRY}/cancel`)).toHaveLength(1));
  expect(calls.find((c) => c.route === `POST events/${ENTRY}/cancel`)!.body).toEqual({ read_version: 5 });
  await menu(user);
  await user.click(await screen.findByRole("menuitem", { name: "Move this date…" }));
  const start = await screen.findByLabelText("Starts");
  expect(dayValue(start)).toBe("2026-10-23");
  await typeMoment(userEvent.setup(), start, "2026-10-24T09:00");
  await typeMoment(userEvent.setup(), screen.getByLabelText("Ends"), "2026-10-24T10:00");
  await user.click(screen.getByRole("button", { name: "Move it" }));
  await waitFor(() => expect(calls.filter((c) => c.route === `POST events/${ENTRY}/move`)).toHaveLength(1));
  expect(calls.find((c) => c.route === `POST events/${ENTRY}/move`)!.body).toMatchObject({ read_version: 5, occurrence: WAS });
});

test("Move every date starts from the date the person opened, not the first one held, and says which one it is", async () => {
  const user = userEvent.setup();
  const calls = open();
  await menu(user);
  await user.click(await screen.findByRole("menuitem", { name: "Move every date…" }));
  const start = await screen.findByLabelText("Starts");
  expect(dayValue(start)).toBe("2026-10-23");
  expect(dayValue(screen.getByLabelText("Ends"))).toBe("2026-10-23");
  await typeMoment(userEvent.setup(), start, "2026-10-22T09:00");
  await user.click(screen.getByRole("button", { name: "Move it" }));
  await waitFor(() => expect(calls.filter((c) => c.route === `POST events/${ENTRY}/move`)).toHaveLength(1));
  const body = calls.find((c) => c.route === `POST events/${ENTRY}/move`)!.body as Record<string, string>;
  expect(body).toMatchObject({ read_version: 5, opened: WAS });
  expect(body).not.toHaveProperty("occurrence");
  expect(new Date(body.start).getDate()).toBe(22);
});

test("the place and the repeat of an entry that repeats are changed from one of its dates, in one change with Undo (S-0101)", async () => {
  const user = userEvent.setup();
  const calls = open();
  await menu(user);
  await user.click(await screen.findByRole("menuitem", { name: "Change place or repeat" }));
  const place = await screen.findByRole("textbox", { name: "Place" });
  expect(place).toHaveFocus();
  await user.type(place, "Room 9");
  await user.selectOptions(screen.getByRole("combobox", { name: "Repeats" }), "two_weeks");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.filter((c) => c.route === `POST events/${ENTRY}/edit`)).toHaveLength(1));
  expect(calls.find((c) => c.route === `POST events/${ENTRY}/edit`)!.body).toMatchObject({ read_version: 5, where: "Room 9", repeat: "two_weeks" });
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-3/undo")).toBe(true));
});

test("a connected calendar's entry is not offered the change here", async () => {
  const calls = fakeApi({
    [`GET acts/options?record=${ENTRY}`]: () => ({ ...options(), event_own: false, event_why: "Change it in its calendar." }),
    [`GET record?kind=event&id=${ENTRY}`]: () => ({ kind: "event", id: ENTRY, version: 5, fields: { id: ENTRY, title: "Print sync" }, long_text: [] }),
  });
  renderApp(<EntryDetails entry={entry({ title: "Print sync", entry: ENTRY, own: false, kind: "event" }, "2026-10-23")} date="2026-10-23" calendars={calendars} />);
  await waitFor(() => expect(calls.some((c) => c.route === `GET acts/options?record=${ENTRY}`)).toBe(true));
  await waitFor(() => expect(calls.some((c) => c.route === `GET record?kind=event&id=${ENTRY}`)).toBe(true));
  expect(screen.queryByRole("button", { name: /More actions for/ })).toBeNull();
  expect(calls.some((c) => c.route === `POST events/${ENTRY}/edit`)).toBe(false);
});

test("Open the entry leads to the page of the date that was opened, not of the next one", async () => {
  open();
  const link = await screen.findByRole("link", { name: /Open the entry|Open/ });
  expect(decodeURIComponent(link.getAttribute("href") ?? "")).toContain(`${ENTRY}@${WAS}`);
});
