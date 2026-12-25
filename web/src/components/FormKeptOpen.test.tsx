// A small form whose save is refused, or that the person types on in while it is saved, stays open with what they typed (S-2054, S-2056):
// it rests on the version it was opened on, says whose change came first, and never puts back a field the person left alone.
import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import type { S } from "../lib/api";
import { person } from "../lib/records-fixtures";
import { entry } from "../lib/schedule-fixtures";
import { dayValue, fakeApi, Refuse, renderApp, typeMoment } from "../test-utils";
import { Files } from "./Files";
import { People } from "./People";
import { RecordPage } from "./RecordPage";
import { EntryDetails } from "./ScheduleEntryPane";
import { SidePeople } from "./SidePeople";

afterEach(() => vi.unstubAllGlobals());

const ELSEWHERE = "This changed somewhere else while you were editing, so nothing was saved. What you typed is still here. Save again to keep it.";
const OWN = "Your earlier change to this was saved, so this one wasn't. What you typed is still here. Save again to keep it.";
const lookAgain = () => new Refuse(409, "That changed since you last looked. It is up to date now, so look again and choose again.", { "X-Cockpit-Needs": "look-again" });
type Calls = ReturnType<typeof fakeApi>;
const bodies = (calls: Calls, route: string) => calls.filter((c) => c.route === route).map((c) => c.body as Record<string, unknown>);
/** Whether a save rests on what is there now; `Refuse` and a refusal inside an answer are the two ways the server says no. */
const stale = (body: unknown, version: number) => (body as { read_version?: number }).read_version !== version;

// ---- a file -------------------------------------------------------------------------------------------------------------

/** One file that `change` alters as someone else would, on a server that refuses a save resting on an earlier version. */
function oneFile() {
  let now = { id: "FILE-1", name: "notes.txt", description: "Harbor visit", project: null as string | null, version: 1 };
  const calls = fakeApi({
    "GET projects": () => [{ id: "PRJ-1", name: "Harbor", status: "active" }, { id: "PRJ-2", name: "Lighthouse", status: "active" }],
    "GET plugin-actions": () => [],
    "GET plugin-actions?kind=file&id=FILE-1": () => [],
    "GET files": () => [{ kind: "document", size: 10, media_type: "text/plain", added_at: "2026-10-01T09:00:00Z", uses: [], ...now }],
    "POST files/FILE-1/edit": (body: unknown) => {
      if (stale(body, now.version)) return { changeset: null, refused: "changed" };
      const { read_version: _, ...fields } = body as Record<string, unknown>;
      now = { ...now, ...fields, version: now.version + 1 };
      return { changeset: "CS-1", refused: null };
    },
  });
  return { calls, change: (over: Partial<typeof now>) => (now = { ...now, ...over, version: now.version + 1 }) };
}
async function openFile(user: ReturnType<typeof userEvent.setup>, choice: string) {
  await user.click(await screen.findByRole("button", { name: /^More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: choice }));
}

test.each([
  { choice: "Rename…", box: "New name", save: "Rename", field: "name", typed: "minutes.txt" },
  { choice: "Edit description…", box: "Description", save: "Save", field: "description", typed: "Minutes" },
])("$choice of a file changed meanwhile keeps what was typed, says why, and a second save keeps it (S-2054)", async ({ choice, box, save, field, typed }) => {
  const user = userEvent.setup();
  const server = oneFile();
  const { client } = renderApp(<Files />);
  await openFile(user, choice);
  const input = await screen.findByRole("textbox", { name: box });
  await user.clear(input);
  await user.type(input, typed);
  server.change({ project: "PRJ-1" });
  // The screen reads the change before the person saves: the form still rests on what it was opened on.
  await client.invalidateQueries();
  await user.click(screen.getByRole("button", { name: save }));
  expect(await screen.findByRole("alert")).toHaveTextContent(ELSEWHERE);
  expect(screen.getByRole("textbox", { name: box })).toHaveValue(typed);
  await waitFor(() => expect(screen.getByRole("button", { name: save })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: save }));
  await waitFor(() => expect(screen.queryByRole("textbox", { name: box })).toBeNull());
  expect(bodies(server.calls, "POST files/FILE-1/edit")).toEqual([{ [field]: typed, read_version: 1 }, { [field]: typed, read_version: 2 }]);
});

test("where a file belongs stays picked when its save is refused after the person's own rename, and it says that came first (S-2054)", async () => {
  const user = userEvent.setup();
  const server = oneFile();
  const shown = server.calls;
  renderApp(<Files />);
  await openFile(user, "Say where it belongs…");
  const list = await screen.findByRole("combobox");
  await user.selectOptions(list, "PRJ-2");
  // The person's own rename, made in another place of the app while this form was open.
  const { api } = await import("../lib/api");
  await api.editFile("FILE-1", { read_version: 1, name: "log.txt" });
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(OWN);
  expect(screen.getByRole("combobox")).toHaveTextContent("Lighthouse");
  expect(bodies(shown, "POST files/FILE-1/edit").at(-1)).toEqual({ project: "PRJ-2", read_version: 1 });
});

// ---- a calendar entry the app keeps ----------------------------------------------------------------------------------------

const ENTRY = "EVT-1";
const calendars = { name: () => undefined, color: () => undefined } as unknown as Parameters<typeof EntryDetails>[0]["calendars"];
function oneEntry() {
  let now = { version: 5, fields: { id: ENTRY, title: "Print sync", where: "Room 2", start: "2026-10-23T10:00:00+00:00", end: "2026-10-23T11:00:00+00:00" } as Record<string, unknown> };
  let wait: Promise<void> | null = null;
  let reads: Promise<void> | null = null;
  const save = async (body: unknown) => {
    if (wait) await wait;
    if (stale(body, now.version)) return { changeset: null, refused: "changed" };
    const { read_version: _, repeat, repeat_until: _until, ...fields } = body as Record<string, unknown>;
    now = { version: now.version + 1, fields: { ...now.fields, ...fields, ...(repeat === undefined ? {} : { repeat: repeat ? { every: repeat } : null }) } };
    return { changeset: "CS-1", refused: null };
  };
  const calls = fakeApi({
    [`GET record?kind=event&id=${ENTRY}`]: async () => {
      if (reads) await reads;
      return { kind: "event", id: ENTRY, long_text: [], ...now };
    },
    [`GET acts/options?record=${ENTRY}`]: () => ({ record: ENTRY, kind: "event", account: null, account_label: null, acting: false, can_act: false, channel_label: null, actions: [], answers: [], propose_refusal: null, folder_source: null, folders_listed: false, from_automated: false, event_actions: [], event_own: true, event_why: null }),
    [`POST events/${ENTRY}/move`]: save,
    [`POST events/${ENTRY}/edit`]: save,
  });
  const shown = entry({ title: "Print sync", snapshot: ENTRY, own: true, kind: "own", where: "Room 2", start: now.fields.start as string, end: now.fields.end as string }, "2026-10-23");
  const { client } = renderApp(<EntryDetails entry={shown} date="2026-10-23" calendars={calendars} />);
  return {
    calls,
    client,
    change: (fields: Record<string, unknown>) => (now = { version: now.version + 1, fields: { ...now.fields, ...fields } }),
    hold: () => {
      let release = () => {};
      wait = new Promise((resolve) => (release = resolve));
      return () => ((wait = null), release());
    },
    holdReads: () => {
      let release = () => {};
      reads = new Promise((resolve) => (release = resolve));
      return () => ((reads = null), release());
    },
  };
}
async function openEntry(user: ReturnType<typeof userEvent.setup>, choice: string) {
  await user.click(await screen.findByRole("button", { name: /^More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: choice }));
}

test("an entry changed meanwhile isn't moved: the form stays with the new time, says why, and a second save moves it (S-2054)", async () => {
  const user = userEvent.setup();
  const server = oneEntry();
  await openEntry(user, "Move to another time…");
  await typeMoment(user, await screen.findByLabelText("Starts"), "2026-10-26T09:00");
  server.change({ where: "Room 7" });
  await server.client.invalidateQueries();
  await user.click(screen.getByRole("button", { name: "Move it" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(ELSEWHERE);
  expect(dayValue(screen.getByLabelText("Starts"))).toBe("2026-10-26");
  await user.click(screen.getByRole("button", { name: "Move it" }));
  await waitFor(() => expect(screen.queryByLabelText("Starts")).toBeNull());
  expect(bodies(server.calls, `POST events/${ENTRY}/move`).map((b) => b.read_version)).toEqual([5, 6]);
});

test("after a refusal the move form takes the next press only once the entry was read again, so that press rests on what is saved now (S-2054)", async () => {
  const user = userEvent.setup();
  const server = oneEntry();
  await openEntry(user, "Move to another time…");
  await typeMoment(user, await screen.findByLabelText("Starts"), "2026-10-26T09:00");
  server.change({ where: "Room 7" });
  const read = server.holdReads();
  await user.click(screen.getByRole("button", { name: "Move it" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(ELSEWHERE);
  // The entry is still being read: a press now would send the version that was just refused.
  expect(screen.getByRole("button", { name: "Move it" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Move it" }));
  read();
  await waitFor(() => expect(screen.getByRole("button", { name: "Move it" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Move it" }));
  await waitFor(() => expect(screen.queryByLabelText("Starts")).toBeNull());
  expect(bodies(server.calls, `POST events/${ENTRY}/move`).map((b) => b.read_version)).toEqual([5, 6]);
});

test("the place typed is kept when the entry changed meanwhile, and the repeat changed there is not put back by the second save (S-2054)", async () => {
  const user = userEvent.setup();
  const server = oneEntry();
  await openEntry(user, "Change place or repeat");
  const place = await screen.findByRole("textbox", { name: "Place" });
  await user.clear(place);
  await user.type(place, "Room 9");
  server.change({ repeat: { every: "week" } });
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(ELSEWHERE);
  expect(place).toHaveValue("Room 9");
  await waitFor(() => expect(screen.getByRole("combobox", { name: "Repeats" })).toHaveTextContent("Every week"));
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("textbox", { name: "Place" })).toBeNull());
  expect(bodies(server.calls, `POST events/${ENTRY}/edit`).at(-1)).toMatchObject({ where: "Room 9", repeat: "week", read_version: 6 });
});

test("what is typed while a save is out stays in the form, which rests on what was saved (S-2054)", async () => {
  const user = userEvent.setup();
  const server = oneEntry();
  await openEntry(user, "Change place or repeat");
  const place = await screen.findByRole("textbox", { name: "Place" });
  await user.clear(place);
  await user.type(place, "Room 9");
  const release = server.hold();
  await user.click(screen.getByRole("button", { name: "Save" }));
  await user.type(place, ", upstairs");
  release();
  await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeEnabled());
  expect(place).toHaveValue("Room 9, upstairs");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("textbox", { name: "Place" })).toBeNull());
  expect(bodies(server.calls, `POST events/${ENTRY}/edit`)).toMatchObject([{ where: "Room 9", read_version: 5 }, { where: "Room 9, upstairs", read_version: 6 }]);
});

// ---- a question's words, and what a person is on a side -----------------------------------------------------------------------

test("a question whose title changed meanwhile keeps the text and the title typed, and a title left alone is not sent back (S-2056)", async () => {
  const user = userEvent.setup();
  let now = { version: 2, title: "Which cover?", text: "Two options." };
  let refuse = true;
  const calls = fakeApi({
    "GET record?kind=question&id=Q-5": () => ({ kind: "question", id: "Q-5", version: now.version, fields: { id: "Q-5", title: now.title, text: now.text, status: "open", to: "PER-2" }, long_text: [] }),
    "GET people": () => [person("PER-2", "Robin Sample")],
    "GET projects": () => [],
    "POST questions/Q-5/reword": () => (refuse ? ((refuse = false), lookAgain()) : { changeset: "CS-5" }),
  });
  renderApp(<RecordPage kind="question" id="Q-5" onBack={() => undefined} />);
  await user.click(await screen.findByRole("button", { name: "More actions for Which cover?" }));
  await user.click(screen.getByRole("menuitem", { name: "Reword" }));
  const boxes = await screen.findAllByRole("textbox");
  const text = boxes.find((b) => (b as HTMLTextAreaElement).value === "Two options.")!;
  await user.clear(text);
  await user.type(text, "Three options.");
  now = { version: 4, title: "Which finish?", text: "Two options!" };
  await user.click(screen.getByRole("button", { name: "Reword" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(ELSEWHERE);
  expect(text).toHaveValue("Three options.");
  await waitFor(() => expect(screen.getByRole("textbox", { name: "Question" })).toHaveValue("Which finish?"));
  await user.click(screen.getByRole("button", { name: "Reword" }));
  await waitFor(() => expect(screen.queryByRole("textbox", { name: "Question" })).toBeNull());
  expect(bodies(calls, "POST questions/Q-5/reword")).toEqual([{ text: "Three options.", read_version: 2 }, { text: "Three options.", read_version: 4 }]);
});

test("someone's roles on a side changed meanwhile keep the ones typed, and what was left alone shows what is saved now (S-2056)", async () => {
  const user = userEvent.setup();
  const SIDE = "PRJ-side";
  let now: S["SidePerson"] = { id: "P-1", version: 3, name: "Ana Person", roles: [{ name: "editor", note: null }], stance: null, org: null, org_name: null, team: null, team_name: null, why_they_matter: null, track_only: false, since: null, dates: [] };
  let refuse = true;
  const calls = fakeApi({
    "GET setup/business": () => ({ business: true, name: "Side one", personal: "PRJ-personal", sides: [{ project: SIDE, kind: "job", name: "Side one" }] }),
    [`GET sides/${SIDE}/people`]: () => ({ side: SIDE, people: [now], addable: [] }),
    "GET organizations": () => [],
    "GET teams": () => [],
    [`POST sides/${SIDE}/people/P-1`]: () => (refuse ? ((refuse = false), lookAgain()) : { changeset: "CS-1" }),
  });
  renderApp(<SidePeople side={SIDE} />);
  await user.click(await screen.findByRole("button", { name: /^More actions for Ana Person/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const form = await screen.findByRole("form", { name: "What Ana Person is here" });
  const role = within(form).getByRole("textbox", { name: "Role 1" });
  await user.clear(role);
  await user.type(role, "proofreader");
  now = { ...now, version: 5, roles: [{ name: "lead editor", note: null }], why_they_matter: "Knows the printer" };
  await user.click(within(form).getByRole("button", { name: "Save" }));
  expect(await within(form).findByRole("alert")).toHaveTextContent(ELSEWHERE);
  expect(within(form).getByRole("textbox", { name: "Role 1" })).toHaveValue("proofreader");
  await waitFor(() => expect(within(form).getByRole("textbox", { name: "Why they matter here" })).toHaveValue("Knows the printer"));
  await user.click(within(form).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("form", { name: "What Ana Person is here" })).toBeNull());
  const roles = [{ name: "proofreader", note: null }];
  expect(bodies(calls, `POST sides/${SIDE}/people/P-1`)).toEqual([{ roles, read_version: 3 }, { roles, read_version: 5 }]);
});

// ---- a person's details and important dates ---------------------------------------------------------------------------------

/** Ana's form, opened from People, on a server that refuses the first save because something in it changed meanwhile. */
async function openPerson(user: ReturnType<typeof userEvent.setup>) {
  let now = person("P-1", "Ana Person", { version: 3, sides: ["PRJ-personal"], side: "personal", relation: "my cousin", how_to_reach: { email: ["ana@example.com"], phone: ["555 0100"] } });
  let dates: Array<{ name: string; month: number; day: number }> = [];
  let refuse = true;
  const calls = fakeApi({
    "GET people": () => [now],
    "GET organizations": () => [],
    "GET settings": () => ({ fingerprint: "fp", items: [{ key: "workspace.contact_kinds", value: ["email", "phone"] }] }),
    "GET setup/business": () => ({ business: true, name: "Shop", personal: "PRJ-personal", sides: [{ project: "PRJ-shop", name: "Shop", kind: "business" }], chosen: "both" }),
    "GET projects": () => [],
    "GET sides/PRJ-personal/people": () => ({ side: "PRJ-personal", addable: [], people: [{ id: "P-1", version: now.version, name: now.name, roles: [], stance: null, dates: dates.map((d) => ({ ...d, year: null })) }] }),
    "POST people/P-1": () => (refuse ? ((refuse = false), lookAgain()) : { ok: "P-1", changeset: "CS-1" }),
    "POST changesets/CS-1/undo": () => ({ restored: ["P-1"], skipped: [] }),
  });
  const { client } = renderApp(<People />);
  const row = (await screen.findByRole("link", { name: "Ana Person" })).closest("tr")!;
  await user.click(within(row).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit person" });
  await within(dialog).findByText("Important dates");
  return {
    calls,
    client,
    dialog,
    change: (over: Partial<typeof now>, on = dates) => {
      now = { ...now, ...over, version: now.version + 1 };
      dates = on;
    },
  };
}

test("someone's details changed meanwhile keep what was typed and say why, and the details left alone show what is saved now (S-2060)", async () => {
  const user = userEvent.setup();
  const { calls, client, dialog, change } = await openPerson(user);
  const email = within(dialog).getByLabelText("Email");
  await user.clear(email);
  await user.type(email, "ana.new@example.com");
  change({ relation: "my aunt", how_to_reach: { email: ["ana.work@example.com"], phone: ["555 0199"] } });
  // The list behind the form reads the change before the person saves: the form still rests on what it was opened on.
  await client.invalidateQueries();
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(ELSEWHERE);
  expect(email).toHaveValue("ana.new@example.com");
  await waitFor(() => expect(within(dialog).getByLabelText("Phone")).toHaveValue("555 0199"));
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Edit person" })).toBeNull());
  expect(bodies(calls, "POST people/P-1")).toEqual([
    { how_to_reach: { email: ["ana.new@example.com"], phone: ["555 0100"] }, read_version: 3 },
    { how_to_reach: { email: ["ana.new@example.com"], phone: ["555 0199"] }, read_version: 4 },
  ]);
  // Undo takes back this save, not whatever the details were when the form was opened.
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
  expect(bodies(calls, "POST people/P-1")).toHaveLength(2);
});

test("an important date changed meanwhile keeps the one being filled in, and nothing of that save is kept by halves (S-2060)", async () => {
  const user = userEvent.setup();
  const { calls, dialog, change } = await openPerson(user);
  const name = within(dialog).getByLabelText("Full name");
  await user.clear(name);
  await user.paste("Ana Personne");
  await user.click(within(dialog).getByRole("button", { name: "Add a date" }));
  for (const [list, option] of [["Month of date 1", "March"], ["Day of date 1", "14"]]) {
    await user.click(within(dialog).getByRole("combobox", { name: list }));
    await user.click(await screen.findByRole("option", { name: option }));
  }
  change({}, [{ name: "Birthday", month: 3, day: 15 }]);
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(ELSEWHERE);
  expect(within(dialog).getByRole("combobox", { name: "Day of date 1" })).toHaveTextContent("14");
  await waitFor(() => expect(within(dialog).getByRole("button", { name: "Save" })).toBeEnabled());
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Edit person" })).toBeNull());
  const sent = { full_name: "Ana Personne", dates: [{ name: "Birthday", month: 3, day: 14, year: null }] };
  expect(bodies(calls, "POST people/P-1")).toEqual([{ ...sent, read_version: 3 }, { ...sent, read_version: 4 }]);
});
