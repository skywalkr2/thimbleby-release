import "@testing-library/jest-dom/vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { fakeApi, renderApp, type Routes, dayValue, typeMoment } from "../test-utils";
import { RecordPage } from "./RecordPage";

// The person's own calendar entry is moved or cancelled from its page at once, with Undo in a toast, and a connected event that
// can't be changed through its account says why in plain words instead of showing nothing.

afterEach(() => vi.unstubAllGlobals());

const ENTRY = "EVT-1";
const CHANGESET = "CS-9";
const START = "2026-11-02T09:00:00+00:00";
const END = "2026-11-02T10:00:00+00:00";

const options = (over: Partial<S["ActOptionsView"]> = {}): S["ActOptionsView"] => ({
  record: ENTRY,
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
  ...over,
});

function open(shown: S["ActOptionsView"], extra: Routes = {}) {
  const calls = fakeApi({
    [`GET record?kind=event&id=${ENTRY}`]: () => ({ kind: "event", id: ENTRY, version: 3, fields: { id: ENTRY, title: "Planning session", start: START, end: END }, long_text: [] }),
    "GET kinds/event": () => ({ kind: "event", fields: [{ name: "title", description: "", type: "text", required: true, editable: false }] }),
    "GET people": () => [],
    "GET projects": () => [],
    [`GET acts/options?record=${ENTRY}`]: () => shown,
    ...extra,
  });
  renderApp(<RecordPage kind="event" id={ENTRY} onBack={() => {}} />);
  return calls;
}

const menu = async (user: ReturnType<typeof userEvent.setup>) => user.click(await screen.findByRole("button", { name: /More actions for Change this event/ }));
const posted = (calls: ReturnType<typeof fakeApi>, route: string) => calls.filter((c) => c.route === route);

describe("an entry the app keeps itself", () => {
  test("is cancelled at once with the version read, and Undo in the toast puts it back", async () => {
    const user = userEvent.setup();
    const calls = open(options(), {
      [`POST events/${ENTRY}/cancel`]: () => ({ changeset: CHANGESET, refused: null }),
      [`POST changesets/${CHANGESET}/undo`]: () => ({ restored: [0], skipped: [] }),
    });
    await menu(user);
    await user.click(await screen.findByRole("menuitem", { name: "Remove this entry" }));
    await waitFor(() => expect(posted(calls, `POST events/${ENTRY}/cancel`)).toHaveLength(1));
    expect(posted(calls, `POST events/${ENTRY}/cancel`)[0].body).toEqual({ read_version: 3 });
    await user.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() => expect(posted(calls, `POST changesets/${CHANGESET}/undo`)).toHaveLength(1));
    expect(calls.some((c) => c.route === "POST acts")).toBe(false);
  });

  test("has its place and repeat changed afterwards and calls off at once, each with the version read", async () => {
    const user = userEvent.setup();
    const calls = open(options(), {
      [`POST events/${ENTRY}/edit`]: () => ({ changeset: CHANGESET, refused: null }),
      [`POST events/${ENTRY}/call-off`]: () => ({ changeset: CHANGESET, refused: null }),
    });
    await menu(user);
    await user.click(await screen.findByRole("menuitem", { name: "Change place or repeat" }));
    await user.type(await screen.findByRole("textbox", { name: "Place" }), "Room 4");
    await user.selectOptions(screen.getByRole("combobox", { name: "Repeats" }), "week");
    await user.selectOptions(screen.getByRole("combobox", { name: "Your part" }), "run");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(posted(calls, `POST events/${ENTRY}/edit`)).toHaveLength(1));
    expect(posted(calls, `POST events/${ENTRY}/edit`)[0].body).toEqual({ read_version: 3, where: "Room 4", repeat: "week", repeat_until: null, role: "run" });
    await menu(user);
    await user.click(await screen.findByRole("menuitem", { name: "Call it off" }));
    await waitFor(() => expect(posted(calls, `POST events/${ENTRY}/call-off`)).toHaveLength(1));
    expect(await screen.findByText("Called off Planning session; it is paused")).toBeInTheDocument();
  });

  test("called off, it says so from the server's answer, before its record is read again, and Undo offers it again", async () => {
    // The record keeps answering "not called off": only the call-off's own answer can change what the page offers.
    const user = userEvent.setup();
    open(options(), {
      [`POST events/${ENTRY}/call-off`]: () => ({ changeset: CHANGESET, refused: null }),
      [`POST changesets/${CHANGESET}/undo`]: () => ({ restored: [0], skipped: [] }),
    });
    await menu(user);
    await user.click(await screen.findByRole("menuitem", { name: "Call it off" }));
    expect(await screen.findByText("Called off Planning session; it is paused")).toBeInTheDocument();
    await menu(user);
    expect(screen.queryByRole("menuitem", { name: "Call it off" })).toBeNull();
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Undo" }));
    await menu(user);
    expect(await screen.findByRole("menuitem", { name: "Call it off" })).toBeInTheDocument();
  });

  test("is moved at once to the time typed, with Undo", async () => {
    const user = userEvent.setup();
    const calls = open(options(), {
      [`POST events/${ENTRY}/move`]: () => ({ changeset: CHANGESET, refused: null }),
      [`POST changesets/${CHANGESET}/undo`]: () => ({ restored: [0], skipped: [] }),
    });
    await menu(user);
    await user.click(await screen.findByRole("menuitem", { name: "Move to another time…" }));
    const start = await screen.findByLabelText("Starts");
    await user.clear(start);
    await typeMoment(user, start, "2026-11-03T14:00");
    const end = screen.getByLabelText("Ends");
    await user.clear(end);
    await typeMoment(user, end, "2026-11-03T15:00");
    await user.click(screen.getByRole("button", { name: "Move it" }));
    await waitFor(() => expect(posted(calls, `POST events/${ENTRY}/move`)).toHaveLength(1));
    expect(posted(calls, `POST events/${ENTRY}/move`)[0].body).toEqual({
      start: new Date("2026-11-03T14:00").toISOString(),
      end: new Date("2026-11-03T15:00").toISOString(),
      read_version: 3,
    });
    expect(await screen.findByRole("button", { name: "Undo" })).toBeInTheDocument();
  });

  test("one that repeats is moved from the date the page is about, not from its first one, and the page says which", async () => {
    const user = userEvent.setup();
    const next = "2026-11-16T09:00:00+00:00";
    const calls = open(options(), {
      [`GET record?kind=event&id=${ENTRY}`]: () => ({ kind: "event", id: ENTRY, version: 3, fields: { id: ENTRY, title: "Planning session", start: START, end: END, repeat: { every: "week" } }, long_text: [] }),
      [`GET meetings/${ENTRY}/prep`]: () => ({ event: ENTRY, title: "Planning session", start: next, end: "2026-11-16T10:00:00+00:00", occurrence: next, coming: [], people: [], note: { state: "none" } }),
      [`POST events/${ENTRY}/move`]: () => ({ changeset: CHANGESET, refused: null }),
    });
    await menu(user);
    // Calling the whole entry off stays where its page is.
    expect(screen.getByRole("menuitem", { name: "Call it off" })).toBeInTheDocument();
    await user.click(await screen.findByRole("menuitem", { name: "Move every date…" }));
    const start = await screen.findByLabelText("Starts");
    expect(dayValue(start)).toBe("2026-11-16");
    await typeMoment(user, start, "2026-11-17T09:00");
    await user.click(screen.getByRole("button", { name: "Move it" }));
    await waitFor(() => expect(posted(calls, `POST events/${ENTRY}/move`)).toHaveLength(1));
    expect(posted(calls, `POST events/${ENTRY}/move`)[0].body).toMatchObject({ opened: next, start: new Date("2026-11-17T09:00").toISOString() });
  });

  test("changing how it repeats says that the dates moved or called off on their own are cleared, and a new last day doesn't", async () => {
    const user = userEvent.setup();
    const exceptions = [{ was: START, cancelled: true }];
    open(options(), {
      [`GET record?kind=event&id=${ENTRY}`]: () => ({ kind: "event", id: ENTRY, version: 3, fields: { id: ENTRY, title: "Planning session", start: START, end: END, repeat: { every: "week" }, exceptions }, long_text: [] }),
    });
    await menu(user);
    await user.click(await screen.findByRole("menuitem", { name: "Change place or repeat" }));
    const repeat = await screen.findByLabelText("Repeats");
    const clears = /clears the dates you moved or called off/;
    expect(screen.queryByText(clears)).toBeNull();
    await user.selectOptions(repeat, "two_weeks");
    expect(screen.getByRole("status")).toHaveTextContent(clears);
    await user.selectOptions(repeat, "week");
    fireEvent.change(screen.getByLabelText("Repeat until"), { target: { value: "2027-03-01" } });
    expect(screen.queryByText(clears)).toBeNull();
  });

  test("a cancel something else needs is said in plain words, with no Undo", async () => {
    const user = userEvent.setup();
    open(options(), { [`POST events/${ENTRY}/cancel`]: () => ({ changeset: null, refused: "referred_to" }) });
    await menu(user);
    await user.click(await screen.findByRole("menuitem", { name: "Remove this entry" }));
    expect(await screen.findByText(/tied to this entry, so it can't be cancelled yet/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });
});

describe("a connected event that can't be changed through its account", () => {
  const connected = (over: Partial<S["ActOptionsView"]>) =>
    options({ event_own: false, account: "demo-service:pat@example.com", account_label: "Demo service (pat@example.com)", ...over });

  test("says acting is off for the account and links to the setting", async () => {
    open(connected({ event_why: "acting_off" }));
    expect(await screen.findByText(/turned off for Demo service \(pat@example.com\)/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Turn it on in Settings." })).toHaveAttribute("href", expect.stringContaining("settings"));
    expect(screen.queryByRole("button", { name: /More actions for Change this event/ })).toBeNull();
  });

  test("says to change it in the calendar app when the service does neither", async () => {
    open(connected({ acting: true, event_why: "app_only" }));
    expect(await screen.findByText("Change it in your calendar app.", { exact: false })).toBeInTheDocument();
  });
});
