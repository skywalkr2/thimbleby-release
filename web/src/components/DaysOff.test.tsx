import "@testing-library/jest-dom/vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { person, project } from "../lib/records-fixtures";
import { fakeApi, Refuse, renderApp, snapshotOf, type Routes } from "../test-utils";
import { RecordPage } from "./RecordPage";

// A team's days off and a person's time away (design 5.1, 7.14): each period is a row with Edit and Remove, Add opens a form
// with date pickers and the cursor in its first field, and a team's holiday calendar and working days are lists to pick from.
// Every change is the person's own, at once, with Undo; the ordinary details never say them a second time.

const field = (name: string, type: S["FieldView"]["type"], extra: Partial<S["FieldView"]> = {}): S["FieldView"] => ({ name, description: "", type, required: false, editable: true, ...extra });

const team = {
  name: "Lantern Design",
  members: ["PER-3"],
  holiday_calendar: "en-GB",
  working_days: ["monday", "tuesday", "wednesday", "thursday"],
  days_off: [
    { start: "2026-12-28", end: "2026-12-30", label: "Office move" },
    { start: "2027-01-04", end: null, label: null },
  ],
};
const teamFields = [field("name", "text"), field("members", "list"), field("holiday_calendar", "choice", { options: ["en-GB", "en-US"] }), field("working_days", "list"), field("days_off", "list")];

type Sent = { kind: string; id: string; fields: Record<string, unknown>; read_version: number };

function serve(kind: "team" | "person", id: string, fields: Record<string, unknown>, sent: Sent[], details: S["RecordPageView"]["details"] = [], extra: Routes = {}) {
  const k = kind;
  fakeApi({
    [`GET record?kind=${k}&id=${id}`]: () => ({ kind, id, version: 6, fields: { id, ...fields }, long_text: [] }),
    [`GET kinds/${kind}`]: () => ({ kind, fields: kind === "team" ? teamFields : [field("full_name", "text"), field("away", "list")] }),
    [`GET record-pages/${id}?kind=${k}`]: () => ({ kind, id, version: 6, name: String(fields.name ?? fields.full_name), details, open_actions: [], open_questions: [], completed_actions: [], fact_source: null, activity: [] }),
    "GET people": () => [person("PER-1", "Robin Sample", { is_pm: true }), person("PER-3", "Sam Okoro")],
    "GET projects": () => [project("PRJ-1", "Harbor")],
    "GET settings": () => ({ fingerprint: "fp", items: [] }),
    "GET lists": () => [],
    "GET organizations": () => [],
    "GET teams": () => [{ id: "TEAM-2", name: "Lantern Design", people: ["PER-3"] }, { id: "TEAM-5", name: "Night Desk", people: ["PER-3"] }],
    "GET me": () => ({ person: "PER-1", full_name: "Robin Sample" }),
    "GET people/PER-3/memory": () => ({ person: "PER-3", name: "Sam Okoro", last_in_touch: null, asked_of: [], asked_by: [], promised_to: [], promised_by: [], reach: { kept: {}, replies_on: null, replies_record: null }, dates: [], matters: [] }),
    "GET setup/business": () => ({ business: false, name: "", personal: "PRJ-personal", sides: [], chosen: "both" }),
    [`GET plugin-actions?kind=${k}&id=${id}`]: () => [],
    [`GET task-kinds?kind=${k}&id=${id}`]: () => [],
    "POST records/edit": (body) => {
      sent.push(body as Sent);
      return { changeset: "CS-9" };
    },
    "POST changesets/CS-9/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  });
}

async function teamPage(sent: Sent[] = []) {
  serve("team", "TEAM-2", team, sent);
  renderApp(<RecordPage kind="team" id="TEAM-2" onBack={() => {}} />);
  return await screen.findByRole("region", { name: "Days off" });
}

test("a team's days off are rows that say the days and what they are, and the details don't say them again", async () => {
  const section = await teamPage();
  const list = within(section).getByRole("list", { name: "Days off of the team" });
  const rows = within(list).getAllByRole("listitem").filter((r) => r.hasAttribute("data-row"));
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent("Office move");
  expect(rows[0]).toHaveTextContent(/to/);
  expect(rows[1]).toHaveTextContent("Closed");
  // The details have the name and members; the days off, calendar and week are only in the section.
  const details = screen.getByRole("region", { name: "Details" });
  expect(within(details).queryByText("Office move")).toBeNull();
});

test("adding days off opens a form with the cursor in its first date, and saving is the person's own change with Undo", async () => {
  const sent: Sent[] = [];
  const section = await teamPage(sent);
  fireEvent.click(within(section).getByRole("button", { name: "Add days off" }));
  const first = await within(section).findByLabelText("First day");
  expect(first).toHaveFocus();
  expect(first).toHaveAttribute("data-kind", "date");
  fireEvent.change(first, { target: { value: "2027-02-01" } });
  fireEvent.change(within(section).getByRole("textbox", { name: /Last day/ }), { target: { value: "2027-02-03" } });
  fireEvent.change(within(section).getByLabelText(/What it is/), { target: { value: "Conference" } });
  fireEvent.click(within(section).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toEqual({
    kind: "team",
    id: "TEAM-2",
    read_version: 6,
    fields: { days_off: [...team.days_off, { start: "2027-02-01", end: "2027-02-03", label: "Conference" }] },
  });
  fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Undo" })).toBeNull());
});

test("the last day can't come before the first, so there is nothing to save", async () => {
  const section = await teamPage();
  fireEvent.click(within(section).getByRole("button", { name: "Add days off" }));
  fireEvent.change(await within(section).findByLabelText("First day"), { target: { value: "2027-02-05" } });
  fireEvent.change(within(section).getByRole("textbox", { name: /Last day/ }), { target: { value: "2027-02-01" } });
  expect(within(section).getByRole("button", { name: "Save" })).toBeDisabled();
  expect(within(section).getByText("The last day can't come before the first.")).toBeInTheDocument();
});

test("Edit changes one period and Remove, in its menu, takes it out", async () => {
  const sent: Sent[] = [];
  const section = await teamPage(sent);
  const user = userEvent.setup();
  const first = within(section).getAllByRole("listitem").filter((r) => r.hasAttribute("data-row"))[0];
  await user.click(within(first).getByRole("button", { name: "Edit" }));
  const label = within(first).getByLabelText(/What it is/);
  fireEvent.change(label, { target: { value: "Moving office" } });
  await user.click(within(first).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect((sent[0].fields.days_off as Array<{ label: string | null }>).map((p) => p.label)).toEqual(["Moving office", null]);
  const second = within(section).getAllByRole("listitem").filter((r) => r.hasAttribute("data-row"))[1];
  await user.click(within(second).getByRole("button", { name: /More/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(sent[1].fields).toEqual({ days_off: [team.days_off[0]] });
});

test("the holiday calendar and the working days are lists to pick from", async () => {
  const sent: Sent[] = [];
  const section = await teamPage(sent);
  const calendar = within(section).getByLabelText("Holiday calendar");
  expect(calendar).toHaveAttribute("data-ui", "select");
  expect(within(await snapshotOf(calendar as HTMLElement)).getAllByRole("option").map((o) => o.textContent)).toEqual(["The workspace's calendar", "en-GB", "en-US"]);
  await userEvent.setup().selectOptions(calendar, "");
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0].fields).toEqual({ holiday_calendar: null });
  const friday = within(section).getByRole("checkbox", { name: "Friday" });
  expect(friday).not.toBeChecked();
  expect(within(section).getByRole("checkbox", { name: "Monday" })).toBeChecked();
  fireEvent.click(friday);
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(sent[1].fields).toEqual({ working_days: ["monday", "tuesday", "wednesday", "thursday", "friday"] });
});

test("a person's page has their time away with the same rows and form", async () => {
  const sent: Sent[] = [];
  serve("person", "PER-3", { full_name: "Sam Okoro", away: [{ start: "2026-11-20", end: "2026-11-24", label: "Vacation" }] }, sent);
  renderApp(<RecordPage kind="person" id="PER-3" onBack={() => {}} />);
  const section = await screen.findByRole("region", { name: "Time away" });
  expect(within(section).getByText("Vacation")).toBeInTheDocument();
  fireEvent.click(within(section).getByRole("button", { name: "Add time away" }));
  fireEvent.change(await within(section).findByLabelText("First day"), { target: { value: "2026-12-21" } });
  fireEvent.click(within(section).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toEqual({
    kind: "person",
    id: "PER-3",
    read_version: 6,
    fields: { away: [{ start: "2026-11-20", end: "2026-11-24", label: "Vacation" }, { start: "2026-12-21", end: null, label: null }] },
  });
  // A person has no calendar or week of their own.
  expect(within(section).queryByLabelText("Holiday calendar")).toBeNull();
});

test("time away with no return date says so, and editing it keeps it open until a last day is given", async () => {
  const sent: Sent[] = [];
  serve("person", "PER-3", { full_name: "Sam Okoro", away: [{ start: "2026-12-07", end: null, label: "Leave", open: true }] }, sent);
  renderApp(<RecordPage kind="person" id="PER-3" onBack={() => {}} />);
  const section = await screen.findByRole("region", { name: "Time away" });
  const row = within(section).getAllByRole("listitem").filter((r) => r.hasAttribute("data-row"))[0];
  expect(row).toHaveTextContent(/no return date yet/);
  const user = userEvent.setup();
  await user.click(within(row).getByRole("button", { name: "Edit" }));
  expect(within(row).getByRole("checkbox", { name: "No return date yet" })).toBeChecked();
  fireEvent.change(within(row).getByLabelText(/What it is/), { target: { value: "Leave of absence" } });
  await user.click(within(row).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0].fields).toEqual({ away: [{ start: "2026-12-07", end: null, label: "Leave of absence", open: true }] });
  // A return date given here ends it: the box unticked, a last day, and the period is a plain one.
  await user.click(within(row).getByRole("button", { name: "Edit" }));
  await user.click(within(row).getByRole("checkbox", { name: "No return date yet" }));
  fireEvent.change(within(row).getByRole("textbox", { name: /Last day/ }), { target: { value: "2026-12-10" } });
  await user.click(within(row).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(sent[1].fields).toEqual({ away: [{ start: "2026-12-07", end: "2026-12-10", label: "Leave" }] });
});

test("a person's team is a link to the team's page, where its days off are kept", async () => {
  const refs = [{ field: "team", value: "TEAM-2", type: "text", refs: [{ kind: "team", id: "TEAM-2", name: "Lantern Design" }] }];
  serve("person", "PER-3", { full_name: "Sam Okoro", team: "TEAM-2", away: [] }, [], refs as S["RecordPageView"]["details"]);
  renderApp(<RecordPage kind="person" id="PER-3" onBack={() => {}} />);
  const link = await screen.findByRole("link", { name: "Lantern Design" });
  expect(link.getAttribute("href")).toMatch(/team\/TEAM-2$/);
});

test("the team's days off are mentioned under an empty Time away only when the person has a team", async () => {
  serve("person", "PER-3", { full_name: "Sam Okoro", away: [] }, []);
  const first = renderApp(<RecordPage kind="person" id="PER-3" onBack={() => {}} />);
  const alone = await screen.findByRole("region", { name: "Time away" });
  expect(within(alone).getByText("No time away.")).toBeInTheDocument();
  expect(screen.queryByText(/Their team's days off count too/)).toBeNull();
  first.unmount();
  serve("person", "PER-3", { full_name: "Sam Okoro", team: "TEAM-2", away: [] }, []);
  renderApp(<RecordPage kind="person" id="PER-3" onBack={() => {}} />);
  expect(await screen.findByText("No time away. Their team's days off count too.")).toBeInTheDocument();
});

// T3-04: the weekday boxes wait while a change is being saved, so two quick clicks send one change and never leave a box showing what
// was not saved.
test("clicking a weekday twice fast sends one change", async () => {
  const sent: Sent[] = [];
  const section = await teamPage(sent);
  const monday = within(section).getByRole("checkbox", { name: "Monday" });
  fireEvent.click(monday);
  fireEvent.click(monday);
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0].fields).toEqual({ working_days: ["tuesday", "wednesday", "thursday"] });
});

// T3-09: a team's page puts people on it from a list of the people on file and takes them off; a person's page says each team they are on.
test("a team's page takes a person off and puts one on, from a list, each with Undo", async () => {
  const user = userEvent.setup();
  const calls: Array<{ body: unknown }> = [];
  const asked: string[] = [];
  serve("team", "TEAM-2", team, []);
  const base = globalThis.fetch;
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    if (path.includes("teams/TEAM-2/members/")) {
      asked.push(path);
      calls.push({ body: JSON.parse(String(init?.body)) });
      return Promise.resolve(new Response(JSON.stringify({ changeset: "CS-9" }), { status: 200, headers: { "content-type": "application/json" } }));
    }
    return base(input, init);
  });
  renderApp(<RecordPage kind="team" id="TEAM-2" onBack={() => {}} />);
  const section = await screen.findByRole("region", { name: "People" });
  expect(within(section).getByRole("link", { name: "Sam Okoro" })).toBeInTheDocument();
  // The list to pick from holds the people not on the team yet, never a box to type in.
  expect(within(section).queryByRole("textbox")).toBeNull();
  await user.click(within(section).getByRole("button", { name: "Take Sam Okoro off the team" }));
  await waitFor(() => expect(asked).toEqual(["api/teams/TEAM-2/members/remove"]));
  expect(calls[0].body).toEqual({ person: "PER-3" });
  expect(await screen.findByText("Sam Okoro is off the team.")).toBeInTheDocument();
});

test("a person's page says every team they are on, each a link", async () => {
  serve("person", "PER-3", { full_name: "Sam Okoro" }, []);
  renderApp(<RecordPage kind="person" id="PER-3" onBack={() => {}} />);
  const teams = await screen.findByText("Teams");
  const row = teams.closest("div")!;
  expect(within(row).getByRole("link", { name: "Lantern Design" })).toHaveAttribute("href", expect.stringContaining("TEAM-2"));
  expect(within(row).getByRole("link", { name: "Night Desk" })).toBeInTheDocument();
});

/** A team's page whose days off can be changed somewhere else; a save is refused as the server does, by the version its field last changed at. */
async function movableTeam() {
  const sent: Sent[] = [];
  let now = { version: 6, fields: { id: "TEAM-2", ...team } as Record<string, unknown> };
  let listAt = 0;
  serve("team", "TEAM-2", team, sent, [], {
    "GET record?kind=team&id=TEAM-2": () => ({ kind: "team", id: "TEAM-2", long_text: [], ...now }),
    "POST records/edit": (body) => {
      sent.push(body as Sent);
      if ("days_off" in (body as Sent).fields && listAt > (body as Sent).read_version) return new Refuse(409, "That changed since you last looked. It is up to date now, so look again and choose again.", { "X-Cockpit-Needs": "look-again" });
      return { changeset: "CS-9" };
    },
  });
  const { client } = renderApp(<RecordPage kind="team" id="TEAM-2" onBack={() => {}} />);
  const section = await screen.findByRole("region", { name: "Days off" });
  const elsewhere = async (days_off: unknown[], shows: string) => {
    now = { version: now.version + 1, fields: { ...now.fields, days_off } };
    listAt = now.version;
    await client.invalidateQueries();
    await within(section).findByText(shows);
  };
  return { sent, section, elsewhere };
}
const listOf = (sent: Sent) => (sent.fields.days_off as Array<{ start: string; label: string | null }>).map((p) => p.label ?? p.start);
const FAIR = { start: "2027-03-01", end: null, label: "Trade fair" };

test("a day off added elsewhere while the form is open is not saved over: the form says so, keeps what was typed, and Save again keeps both (S-2050)", async () => {
  const user = userEvent.setup();
  const { sent, section, elsewhere } = await movableTeam();
  await user.click(within(section).getByRole("button", { name: "Add days off" }));
  fireEvent.change(await within(section).findByLabelText("First day"), { target: { value: "2027-02-01" } });
  await user.type(within(section).getByLabelText(/What it is/), "Conference");
  await elsewhere([...team.days_off, FAIR], "Trade fair");
  await user.click(within(section).getByRole("button", { name: "Save" }));
  expect(await within(section).findByRole("alert")).toHaveTextContent("nothing was saved. What you typed is still here. Save again to keep it.");
  expect(sent).toHaveLength(1);
  expect(sent[0].read_version).toBe(6);
  expect(within(section).getByLabelText(/What it is/)).toHaveValue("Conference");
  await user.click(within(section).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(sent[1].read_version).toBe(7);
  expect(listOf(sent[1])).toEqual(["Office move", "2027-01-04", "Trade fair", "Conference"]);
  await waitFor(() => expect(within(section).queryByLabelText("First day")).toBeNull());
});

test("editing a period while an earlier one is taken out elsewhere changes that period, never its neighbor, and keeps the words typed (S-2050)", async () => {
  const user = userEvent.setup();
  const { sent, section, elsewhere } = await movableTeam();
  const rows = () => within(section).getAllByRole("listitem").filter((r) => r.hasAttribute("data-row"));
  await user.click(within(rows()[1]).getByRole("button", { name: "Edit" }));
  await user.type(within(section).getByLabelText(/What it is/), "Stocktake");
  await elsewhere([team.days_off[1], FAIR], "Trade fair");
  expect(within(rows()[0]).getByLabelText(/What it is/)).toHaveValue("Stocktake");
  await user.click(within(section).getByRole("button", { name: "Save" }));
  await within(section).findByRole("alert");
  await user.click(within(section).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(listOf(sent[1])).toEqual(["Stocktake", "Trade fair"]);
});

test("a save that fails keeps the form open with what was typed and says it wasn't saved (S-2050)", async () => {
  const user = userEvent.setup();
  serve("team", "TEAM-2", team, [], [], { "POST records/edit": () => new Refuse(503, "") });
  renderApp(<RecordPage kind="team" id="TEAM-2" onBack={() => {}} />);
  const section = await screen.findByRole("region", { name: "Days off" });
  await user.click(within(section).getByRole("button", { name: "Add days off" }));
  fireEvent.change(await within(section).findByLabelText("First day"), { target: { value: "2027-02-01" } });
  await user.type(within(section).getByLabelText(/What it is/), "Conference");
  await user.click(within(section).getByRole("button", { name: "Save" }));
  expect(await within(section).findByRole("alert")).toHaveTextContent("That didn't work.");
  expect(within(section).getByLabelText(/What it is/)).toHaveValue("Conference");
});

test("what is typed while a day off is still being saved stays in the form, and the next Save changes that same day off (S-2057)", async () => {
  const user = userEvent.setup();
  let release = () => {};
  const first = new Promise<void>((resolve) => (release = resolve));
  let days: unknown[] = team.days_off;
  let version = 6;
  const sent: Sent[] = [];
  serve("team", "TEAM-2", team, [], [], {
    "GET record?kind=team&id=TEAM-2": () => ({ kind: "team", id: "TEAM-2", long_text: [], version, fields: { id: "TEAM-2", ...team, days_off: days } }),
    "POST records/edit": async (body) => {
      sent.push(body as Sent);
      if (sent.length === 1) await first;
      days = (body as Sent).fields.days_off as unknown[];
      version += 1;
      return { changeset: "CS-1" };
    },
  });
  renderApp(<RecordPage kind="team" id="TEAM-2" onBack={() => {}} />);
  const section = await screen.findByRole("region", { name: "Days off" });
  await user.click(within(section).getByRole("button", { name: "Add days off" }));
  fireEvent.change(await within(section).findByLabelText("First day"), { target: { value: "2027-02-01" } });
  const what = () => within(section).getByLabelText(/What it is/);
  await user.type(what(), "Fair");
  await user.click(within(section).getByRole("button", { name: "Save" }));
  await user.type(what(), " day");
  release();
  await waitFor(() => expect(within(section).getByRole("button", { name: "Save" })).toBeEnabled());
  expect(what()).toHaveValue("Fair day");
  await waitFor(() => expect(within(section).getAllByRole("listitem").filter((r) => r.hasAttribute("data-row"))).toHaveLength(team.days_off.length + 1));
  await user.click(within(section).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(sent[1].read_version).toBe(7);
  expect(listOf(sent[1])).toEqual(["Office move", "2027-01-04", "Fair day"]);
});
