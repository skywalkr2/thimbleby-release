import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { person, project, unfiledItem, unfiledView } from "../lib/records-fixtures";
import { Refuse, fakeApi, renderApp, type Routes, snapshotOf } from "../test-utils";
import { groupProjects, Projects } from "./Projects";

const first = project("PRJ-1", "First project");

const note = (id: string, text: string, p: S["ProjectView"] | null): S["NoteView"] => ({
  id,
  text,
  project: p?.id ?? null,
  project_name: p?.name ?? null,
  created_at: "2026-10-09T14:00:00Z",
  trust: "trusted",
});

function api(projects: S["ProjectView"][], extra: Routes = {}) {
  return fakeApi({
    "GET people": () => [],
    "GET projects": () => projects,
    "GET notes": () => [],
    "GET unfiled": () => unfiledView(),
    "GET settings": () => ({ fingerprint: "fp-1", items: [languageItem()] }),
    "GET lists": () => [],
    ...extra,
  });
}

const languageItem = (): S["SettingItem"] => ({
  key: "workspace.language",
  file: "workspace",
  group: "workspace",
  description: "The language and variety work is written in.",
  type: "choice",
  options: ["en-US", "en-GB", "en-AU", "fr-CA"],
  choices: "languages",
  value: "en-US",
  default: "en-US",
  source: "default",
  locked: false,
  basic: true,
  editable: true,
});

const row = async (name: string) => (await screen.findByRole("link", { name })).closest("tr")!;

/** Opens a project's form in its drawer, from the row's menu. */
async function edit(user: ReturnType<typeof userEvent.setup>, name: string) {
  const tr = await row(name);
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  return screen.findByRole("dialog", { name: "Edit project" });
}

test("projects are a table: the name is a link to its page, the counts are numbers, and an empty cell is empty", async () => {
  api([project("PRJ-1", "Harbor", { status: "At risk", owner_name: "Ana Person", open_actions: 3, open_questions: 0 })]);
  renderApp(<Projects />);
  const tr = await row("Harbor");
  expect(within(tr).getByRole("link", { name: "Harbor" }).getAttribute("href")).toMatch(/#records\/project\/PRJ-1$/);
  expect(within(tr).getByText("At risk")).toBeInTheDocument();
  expect(within(tr).getByText("Ana Person")).toBeInTheDocument();
  expect(within(tr).getByText("3")).toBeInTheDocument();
  // Zero is never shown as a number.
  expect(within(tr).queryByText("0")).toBeNull();
  expect(screen.getByRole("columnheader", { name: "To-dos" })).toBeInTheDocument();
});

test("a project's status is colored by its status list's tone, and the words stay", async () => {
  api([project("PRJ-1", "Harbor", { status: "Parked", status_tone: "warn", status_meaning: "blocked" }), project("PRJ-2", "Dock", { status: "Plain words" })]);
  renderApp(<Projects />);
  expect(await screen.findByText("Parked")).toHaveAttribute("data-tone", "warn");
  expect(screen.getByText("Plain words")).toHaveAttribute("data-tone", "neutral");
});

test("a status the data disagrees with shows its reasons on their own line under the status, with Update status once (U6-1)", async () => {
  api([project("PRJ-1", "Harbor", { status: "On track", status_disagrees: true, overdue_actions: 6, quiet_weeks: 6 })]);
  renderApp(<Projects />);
  const tr = await row("Harbor");
  const mark = tr.querySelector("[data-status-disagrees]") as HTMLElement;
  expect(mark).toHaveTextContent("6 overdue · no change in 6 weeks");
  // The status and the reasons are two lines of one cell, never beside each other in a cut-off column.
  expect(mark.parentElement?.firstElementChild).toHaveTextContent("On track");
  expect(within(tr).getAllByRole("button", { name: /Update status/ })).toHaveLength(1);
});

test("projects are grouped by their group, those with none after, and finished ones last under Completed with their group kept", () => {
  const rows = [
    project("PRJ-1", "Zebra", { group: "Books" }),
    project("PRJ-2", "Alpha", { group: "Books" }),
    project("PRJ-3", "Loose"),
    project("PRJ-4", "Wrapped", { group: "Films", status: "Done", completed: true }),
    project("PRJ-5", "Other", { group: "Films" }),
  ];
  const groups = groupProjects(rows, { none: "No group", open: "Open projects", completed: "Completed" });
  expect(groups.map((g) => g.title)).toEqual(["Books", "Films", "No group", "Completed"]);
  expect(groups[0].rows.map((p) => p.name)).toEqual(["Alpha", "Zebra"]);
  expect(groups[1].rows.map((p) => p.name)).toEqual(["Other"]);
  expect(groups[3].rows.map((p) => p.name)).toEqual(["Wrapped"]);
  // With no groups at all the open projects need no group name of their own.
  expect(groupProjects([project("P", "Only")], { none: "No group", open: "Open projects", completed: "Completed" }).map((g) => g.title)).toEqual(["Open projects"]);
});

test("a project inside another is listed under its parent, in the parent's group, with the parent's name beside it", () => {
  const rows = [
    project("PRJ-1", "The series", { group: "Books" }),
    project("PRJ-2", "Book two", { group: "Films", parent: "PRJ-1" }),
    project("PRJ-3", "Book one", { parent: "PRJ-1" }),
    project("PRJ-4", "Elsewhere", { group: "Books" }),
    project("PRJ-5", "Chapter", { group: "Films", parent: "PRJ-3" }),
  ];
  const groups = groupProjects(rows, { none: "No group", open: "Open projects", completed: "Completed" });
  expect(groups.map((g) => g.title)).toEqual(["Books"]);
  // The parent first, then what is inside it (and what is inside that), then the next project of the group.
  expect(groups[0].rows.map((p) => p.name)).toEqual(["Elsewhere", "The series", "Book one", "Chapter", "Book two"]);
});

test("a project whose parent is finished or not there is listed on its own", () => {
  const rows = [
    project("PRJ-1", "Wrapped", { completed: true, status: "Done" }),
    project("PRJ-2", "Orphan", { parent: "PRJ-1" }),
    project("PRJ-3", "Lost", { parent: "PRJ-99" }),
  ];
  const groups = groupProjects(rows, { none: "No group", open: "Open projects", completed: "Completed" });
  expect(groups.map((g) => [g.title, g.rows.map((p) => p.name)])).toEqual([
    ["Open projects", ["Lost", "Orphan"]],
    ["Completed", ["Wrapped"]],
  ]);
});

test("the table shows the stage, the target day and when it was last updated in words, and no health column without a pack", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-10-20T12:00:00Z"));
  try {
    api([
      project("PRJ-1", "The series", { phase: "Drafting", target: "2026-12-01", last_change: "2026-10-15T09:00:00Z" }),
      project("PRJ-2", "Book one", { parent: "PRJ-1", phase: "Editing", last_change: "2026-10-20T08:00:00Z" }),
      project("PRJ-3", "Old news", { last_change: "2026-08-01T09:00:00Z" }),
    ]);
    renderApp(<Projects />);
    const tr = await row("The series");
    expect(screen.getByRole("columnheader", { name: "Stage" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Target" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Last updated" })).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: /health/i })).toBeNull();
    expect(within(tr).getByText("Drafting")).toBeInTheDocument();
    expect(within(tr).getByText("5 days ago")).toBeInTheDocument();
    expect(within(await row("Book one")).getByText("today")).toBeInTheDocument();
    expect(within(await row("Old news")).getByText("2 months ago")).toBeInTheDocument();
    // The one inside another says so, and sits right after it.
    expect(await row("Book one")).toHaveTextContent("inside The series");
    const names = screen.getAllByRole("link").map((l) => l.textContent);
    expect(names.indexOf("Book one")).toBe(names.indexOf("The series") + 1);
  } finally {
    vi.useRealTimers();
  }
});

test("a finished project is under Completed at the bottom, still listed with its group, and never removed", async () => {
  api([project("PRJ-1", "Wrapped", { group: "Films", status: "Done", completed: true }), project("PRJ-2", "Going", { group: "Books" })]);
  renderApp(<Projects />);
  await row("Wrapped");
  const bodies = screen.getAllByRole("rowgroup").filter((g) => g.tagName === "TBODY");
  expect(bodies.map((b) => b.getAttribute("aria-label"))).toEqual(["Books", "Completed"]);
  const done = within(bodies[1]).getByRole("link", { name: "Wrapped" }).closest("tr")!;
  expect(done).toHaveTextContent("Was in Films");
});

test("a row opens its detail with the facts, its notes and a link to its page; Edit opens the form", async () => {
  const user = userEvent.setup();
  api(
    [
      project("PRJ-2", "Book one", {
        parent: "PRJ-1",
        summary: "Where it stands.",
        language: "en-GB",
        language_own: true,
        budget_usd: 250,
        spent_usd: 40,
        owner_name: "Ana Person",
        role: "watch",
        open_actions: 2,
      }),
      project("PRJ-1", "The series"),
    ],
    { "GET notes": () => [note("N-1", "older note", project("PRJ-2", "Book one")), note("N-2", "other project", project("PRJ-9", "Elsewhere"))] },
  );
  renderApp(<Projects />);
  const tr = await row("Book one");
  await user.click(within(tr).getByText("Ana Person"));
  const detail = await screen.findByRole("dialog", { name: "Book one" });
  expect(within(detail).getByText("Where it stands.")).toBeInTheDocument();
  expect(within(detail).getByText("The series")).toBeInTheDocument();
  expect(within(detail).getByText("Only watch it")).toBeInTheDocument();
  expect(within(detail).getByText("$40.00 of $250.00 spent on the assistant")).toBeInTheDocument();
  expect(within(detail).getByText("2 open to-dos")).toBeInTheDocument();
  expect(within(detail).getByText("older note")).toBeInTheDocument();
  expect(within(detail).queryByText("other project")).toBeNull();
  expect(within(detail).queryByText(/open questions/)).toBeNull();
  expect(within(detail).getByRole("link", { name: "Open Book one's page" }).getAttribute("href")).toMatch(/#records\/project\/PRJ-2$/);
  await user.click(within(detail).getByRole("button", { name: "Edit" }));
  expect(await screen.findByRole("dialog", { name: "Edit project" })).toBeInTheDocument();
});

test("the project form is a drawer with the cursor in the name; Escape closes it without saving", async () => {
  const user = userEvent.setup();
  const calls = api([first]);
  renderApp(<Projects />);
  await user.click(await screen.findByRole("button", { name: "Add a project" }));
  const dialog = await screen.findByRole("dialog", { name: "Add a project" });
  await waitFor(() => expect(within(dialog).getByRole("textbox", { name: "Name" })).toHaveFocus());
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add a project" })).toBeNull());
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
});

test("the add button says what is missing instead of being silently off", async () => {
  const user = userEvent.setup();
  api([]);
  renderApp(<Projects />);
  await user.click(await screen.findByRole("button", { name: "Add a project" }));
  const dialog = await screen.findByRole("dialog", { name: "Add a project" });
  const save = within(dialog).getByRole("button", { name: "Add a project" });
  expect(save).toBeDisabled();
  expect(within(dialog).getByText("Add a name first.")).toBeInTheDocument();
});

test("a project's own language that isn't on the list is still shown, never replaced by another", async () => {
  const user = userEvent.setup();
  api([project("PRJ-1", "The series", { language: "tlh", language_own: true })]);
  renderApp(<Projects />);
  const dialog = await edit(user, "The series");
  expect(within(dialog).getByRole("combobox", { name: /Writing preferences/ })).toHaveValue("tlh");
});

test("the form's Your role list changes the part the person has, with Undo", async () => {
  const user = userEvent.setup();
  const calls = api([project("PRJ-1", "Watched one", { role: "watch" })], {
    "POST projects/PRJ-1": () => ({ ok: "PRJ-1" }),
    "POST projects/PRJ-1/role": () => ({ changeset: "CS-1" }),
    "POST changesets/CS-1/undo": () => ({ restored: ["PRJ-1"], skipped: [] }),
  });
  renderApp(<Projects />);
  const dialog = await edit(user, "Watched one");
  const role = within(dialog).getByRole("combobox", { name: /Your role/ });
  expect(within(await snapshotOf(role)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Start", "Design for it", "Only watch it"]);
  expect(role).toHaveValue("watch");
  await user.selectOptions(role, "run");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST projects/PRJ-1/role")).toBe(true));
  expect(calls.find((c) => c.route === "POST projects/PRJ-1/role")?.body).toEqual({ role: "run" });
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("a project that is being added has no role to pick", async () => {
  const user = userEvent.setup();
  api([]);
  renderApp(<Projects />);
  await user.click(await screen.findByRole("button", { name: "Add a project" }));
  await screen.findByRole("dialog", { name: "Add a project" });
  expect(screen.queryByRole("combobox", { name: /Your role/ })).toBeNull();
});

const projectLists = (): S["ValueListView"][] => [
  { id: "L-1", name: "project-status", label: "Project status", values: ["On track", "At risk"], retired: [], used_by: ["project.status"] },
  { id: "L-2", name: "project-phase", label: "Project phase", values: ["Planning", "Underway"], retired: [], used_by: ["project.phase"] },
  { id: "L-3", name: "project-group", label: "Project group", values: ["Books"], retired: ["Old shelf"], used_by: ["project.group"] },
  { id: "L-4", name: "project-priority", label: "Project priority", values: ["High", "Low"], retired: [], used_by: ["project.priority"] },
];

test("a project's status, phase and group are chosen from their lists, and the chosen values are saved", async () => {
  const user = userEvent.setup();
  const calls = api([project("PRJ-1", "Book one", { status: "On track", group: "Old shelf" })], {
    "GET lists": projectLists,
    "POST projects/PRJ-1": () => ({ ok: "PRJ-1" }),
  });
  renderApp(<Projects />);
  const dialog = await edit(user, "Book one");
  const status = within(dialog).getByRole("combobox", { name: "Status" });
  const phase = within(dialog).getByRole("combobox", { name: "Stage" });
  const group = within(dialog).getByRole("combobox", { name: /Group/ });
  await waitFor(async () => expect(within(await snapshotOf(group)).getAllByRole("option").map((o) => o.textContent)).toContain("Old shelf (no longer offered)"));
  expect(within(await snapshotOf(status)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Not set", "On track", "At risk", "Add to the list…"]);
  expect(status).toHaveValue("On track");
  expect(group).toHaveValue("Old shelf");
  await user.selectOptions(status, "At risk");
  await user.selectOptions(phase, "Underway");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST projects/PRJ-1")).toBe(true));
  // Only what was changed is sent, so the group it still held, and anything changed on it since, stays as it is.
  expect(calls.find((c) => c.route === "POST projects/PRJ-1")?.body).toEqual({ status: "At risk", phase: "Underway", read_version: 1 });
});

test("a new project with nothing chosen sends no status, phase or group", async () => {
  const user = userEvent.setup();
  const calls = api([], { "GET lists": projectLists, "POST projects": () => ({ id: "PRJ-9" }) });
  renderApp(<Projects />);
  await user.click(await screen.findByRole("button", { name: "Add a project" }));
  const dialog = await screen.findByRole("dialog", { name: "Add a project" });
  await user.type(within(dialog).getByRole("textbox", { name: "Name" }), "Fresh");
  await user.click(within(dialog).getByRole("button", { name: "Add a project" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST projects")).toBe(true));
  expect(calls.find((c) => c.route === "POST projects")?.body).toMatchObject({ name: "Fresh", status: null, phase: null, group: null });
});

test("the project form offers Priority from its list, sends it, and Undo puts the old one back", async () => {
  const user = userEvent.setup();
  const calls = api([project("PRJ-1", "Book one", { priority: "High" })], { "GET lists": projectLists, "POST projects/PRJ-1": () => ({ ok: "PRJ-1", changeset: "CS-1" }), "POST changesets/CS-1/undo": () => ({ restored: ["PRJ-1"], skipped: [] }) });
  renderApp(<Projects />);
  const dialog = await edit(user, "Book one");
  const priority = within(dialog).getByRole("combobox", { name: "Priority" });
  await waitFor(async () => expect(within(await snapshotOf(priority)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Not set", "High", "Low", "Add to the list…"]));
  expect(priority).toHaveValue("High");
  await user.selectOptions(priority, "Low");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST projects/PRJ-1")).toBe(true));
  expect(calls.find((c) => c.route === "POST projects/PRJ-1")!.body).toEqual({ priority: "Low", read_version: 1 });
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  // Undo takes that change back, and never sends the values the form was opened with.
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
  expect(calls.filter((c) => c.route === "POST projects/PRJ-1")).toHaveLength(1);
});

test("removing a project acts at once and Undo restores it", async () => {
  const user = userEvent.setup();
  const calls = api([first], { "POST projects/PRJ-1/remove": () => ({ ok: "PRJ-1" }), "POST projects/PRJ-1/restore": () => ({ ok: "PRJ-1" }) });
  renderApp(<Projects />);
  const tr = await row("First project");
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST projects/PRJ-1/remove")).toBe(true));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST projects/PRJ-1/restore")).toBe(true));
});

test("an empty workspace says so and offers to add a project", async () => {
  api([]);
  renderApp(<Projects />);
  expect(await screen.findByText(/Nothing here yet\. Add a project/)).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Add a project" })).toHaveLength(2);
});

test("unfiled work is one line below the projects, never a block above them, and the line isn't there when nothing is unfiled", async () => {
  api([first]);
  renderApp(<Projects />);
  await row("First project");
  expect(screen.queryByText(/need a place|needs a place/)).toBeNull();
  expect(screen.queryByText("0 items")).toBeNull();
});

test("with items that need a place the line sits after the project list and shows no row until Sort them is pressed", async () => {
  const user = userEvent.setup();
  api([first], { "GET unfiled": () => unfiledView(unfiledItem("note", "N-1", "A loose note"), unfiledItem("action", "A-1", "Send the proof"), unfiledItem("action", "A-2", "Book the room")) });
  renderApp(<Projects />);
  const table = await screen.findByRole("table");
  const line = await screen.findByText("3 items need a place");
  // After the table in the page, so no Unfiled row is ever above the project list.
  expect(table.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.queryByText("A loose note")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Sort them" }));
  expect(await screen.findByText("A loose note")).toBeInTheDocument();
});

test("the owner list in the project form has Add a person…: a second drawer opens over the first and the new person is the owner picked", async () => {
  const user = userEvent.setup();
  let made = false;
  const calls = api([], {
    "GET people": () => (made ? [person("PER-9", "Casey Moor")] : []),
    "POST people": () => {
      made = true;
      return { id: "PER-9" };
    },
  });
  renderApp(<Projects />);
  await user.click(await screen.findByRole("button", { name: "Add a project" }));
  const project = await screen.findByRole("dialog", { name: "Add a project" });
  await user.type(within(project).getByRole("textbox", { name: "Name" }), "Fresh");
  await user.selectOptions(within(project).getByRole("combobox", { name: "Owner" }), "Add a person…");
  const adding = await screen.findByRole("dialog", { name: "Add a person" });
  await user.type(within(adding).getByRole("textbox", { name: "Full name" }), "Casey Moor");
  await user.click(within(adding).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people")).toBe(true));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add a person" })).toBeNull());
  // The project's own form is still open with what was typed, and the new person is its owner.
  const still = screen.getByRole("dialog", { name: "Add a project" });
  expect(within(still).getByRole("textbox", { name: "Name" })).toHaveValue("Fresh");
  await waitFor(() => expect(within(still).getByRole("combobox", { name: "Owner" })).toHaveValue("PER-9"));
});

test("a project's other names are a list in its form, saved as the aliases and put back by Undo", async () => {
  const user = userEvent.setup();
  const calls = api([project("PRJ-1", "Book one", { aliases: ["B1"] })], { "POST projects/PRJ-1": () => ({ ok: "PRJ-1", changeset: "CS-1" }), "POST changesets/CS-1/undo": () => ({ restored: ["PRJ-1"], skipped: [] }) });
  renderApp(<Projects />);
  const dialog = await edit(user, "Book one");
  const aliases = within(dialog).getByRole("textbox", { name: /Other names/ });
  expect(aliases).toHaveValue("B1");
  await user.clear(aliases);
  await user.type(aliases, "B1, BOOK-1 , ");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST projects/PRJ-1")).toBe(true));
  expect(calls.find((c) => c.route === "POST projects/PRJ-1")?.body).toEqual({ aliases: ["B1", "BOOK-1"], read_version: 1 });
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("a project's day changed while its form is open is not sent back with another name, and the version the form was opened on is", async () => {
  const user = userEvent.setup();
  let now = project("PRJ-1", "Book one", { version: 3, target: "2027-01-10" });
  const calls = api([], { "GET projects": () => [now], "POST projects/PRJ-1": () => ({ ok: "PRJ-1", changeset: "CS-1" }) });
  const { client } = renderApp(<Projects />);
  const dialog = await edit(user, "Book one");
  await user.type(within(dialog).getByRole("textbox", { name: /Other names/ }), "BK");
  now = { ...now, version: 5, target: "2027-03-01", status: "On hold" };
  await act(() => client.invalidateQueries());
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST projects/PRJ-1")).toBe(true));
  expect(calls.find((c) => c.route === "POST projects/PRJ-1")?.body).toEqual({ aliases: ["BK"], read_version: 3 });
});

test("a save refused because the same detail changed keeps the form open with what was typed, and shows the rest as it is now", async () => {
  const user = userEvent.setup();
  let now = project("PRJ-1", "Book one", { version: 3, target: "2027-01-10" });
  const calls = api([], {
    "GET projects": () => [now],
    "POST projects/PRJ-1": (body) => {
      if ((body as { read_version: number }).read_version !== 5) {
        now = { ...now, version: 5, target: "2027-03-01", summary: "Two volumes." };
        return new Refuse(409, "That changed since you last looked.", { "X-Cockpit-Needs": "look-again" });
      }
      return { ok: "PRJ-1", changeset: "CS-1" };
    },
  });
  renderApp(<Projects />);
  const dialog = await edit(user, "Book one");
  const target = within(dialog).getByLabelText("Target date");
  await user.clear(target);
  await user.type(target, "2027-02-02");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("This changed somewhere else while you were editing");
  expect(target).toHaveValue("Feb 2, 2027");
  await waitFor(() => expect(within(dialog).getByRole("textbox", { name: /[Ss]ummary|Description/ })).toHaveValue("Two volumes."));
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST projects/PRJ-1")).toHaveLength(2));
  expect(calls.filter((c) => c.route === "POST projects/PRJ-1")[1].body).toEqual({ target: "2027-02-02", read_version: 5 });
});

test("a new project can be given other names, and none is sent as an empty list", async () => {
  const user = userEvent.setup();
  const calls = api([], { "POST projects": () => ({ id: "PRJ-9" }) });
  renderApp(<Projects />);
  await user.click(await screen.findByRole("button", { name: "Add a project" }));
  const dialog = await screen.findByRole("dialog", { name: "Add a project" });
  await user.type(within(dialog).getByRole("textbox", { name: "Name" }), "Fresh");
  await user.click(within(dialog).getByRole("button", { name: "Add a project" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST projects")).toBe(true));
  expect(calls.find((c) => c.route === "POST projects")?.body).toMatchObject({ name: "Fresh", aliases: [] });
});

test("the personal project and an area offer no target date in their form, and a project with an end does", async () => {
  api([project("PRJ-1", "Personal", { no_end: true }), project("PRJ-2", "Harbor")]);
  const user = userEvent.setup();
  renderApp(<Projects />);
  const personal = await edit(user, "Personal");
  expect(within(personal).queryByLabelText("Target date")).toBeNull();
  await user.click(within(personal).getByRole("button", { name: "Cancel" }));
  const harbor = await edit(user, "Harbor");
  expect(within(harbor).getByLabelText("Target date")).toBeInTheDocument();
});

const PERSONAL = project("PRJ-personal", "Personal", { side: true, no_end: true });
const FIRM = project("PRJ-firm", "Orchard Press", { side: true });
const BOOK = project("PRJ-book", "The spring catalog", { parent: "PRJ-firm", owner_name: "Ana Person" });
const CHAPTER = project("PRJ-chapter", "Cover art", { parent: "PRJ-book" });
const HOME = project("PRJ-home", "Home", { parent: "PRJ-personal", no_end: true });

test("a side is a heading with its projects under it, never a row, and the count is projects only", async () => {
  api([PERSONAL, HOME, FIRM, BOOK, CHAPTER]);
  renderApp(<Projects />);
  await row("The spring catalog");
  const bodies = screen.getAllByRole("rowgroup").filter((g) => g.tagName === "TBODY");
  expect(bodies.map((b) => b.getAttribute("aria-label"))).toEqual(["Personal", "Orchard Press"]);
  // The side's heading names it and links to its page; it is not a row of the table.
  const firm = bodies[1];
  expect(within(firm).getByRole("columnheader", { name: /Orchard Press/ })).toBeInTheDocument();
  expect(within(firm).getByRole("link", { name: "Orchard Press" }).getAttribute("href")).toMatch(/#records\/project\/PRJ-firm$/);
  // A heading too long for its cell ends in an ellipsis, so the whole name is its title.
  expect(within(firm).getByRole("link", { name: "Orchard Press" })).toHaveAttribute("title", "Orchard Press");
  expect(within(firm).getAllByRole("row").filter((r) => r.hasAttribute("data-row"))).toHaveLength(2);
  expect(within(firm).getByRole("link", { name: "The spring catalog" })).toBeInTheDocument();
  expect(within(firm).getByRole("link", { name: "Cover art" })).toBeInTheDocument();
  // Nothing says the project is inside the side it is already listed under, but a project inside a project does.
  expect(await row("The spring catalog")).not.toHaveTextContent("inside Orchard Press");
  expect(await row("Cover art")).toHaveTextContent("inside The spring catalog");
  // Three projects (Home, the catalog, the cover art): the two sides are not counted.
  expect(screen.getByText("3 projects")).toBeInTheDocument();
});

test("the Projects page lists Personal and each side first, in the person's order and each with its own dot, so a side's page is reached from here", async () => {
  const SECOND = project("PRJ-second", "Quarry Lane Studio", { side: true });
  const business = { business: true, name: FIRM.name, personal: PERSONAL.id, sides: [FIRM, SECOND].map((p) => ({ project: p.id, kind: "business", name: p.name })), chosen: "work" };
  // The server lists them in another order: the page follows the person's.
  api([SECOND, BOOK, FIRM, PERSONAL, HOME], { "GET setup/business": () => business, "GET views": () => [] });
  renderApp(<Projects />);
  await row("The spring catalog");
  const bodies = screen.getAllByRole("rowgroup").filter((g) => g.tagName === "TBODY");
  expect(bodies.map((b) => b.getAttribute("aria-label"))).toEqual(["Personal", FIRM.name, SECOND.name]);
  await waitFor(() => expect(bodies.every((b) => b.querySelector("[data-mark='side']"))).toBe(true));
  const colors = bodies.map((b) => b.querySelector("[data-mark='side']")?.getAttribute("data-color"));
  expect(new Set(colors).size).toBe(3);
  for (const side of [PERSONAL, FIRM, SECOND]) expect(within(bodies[[PERSONAL, FIRM, SECOND].indexOf(side)]).getByRole("link", { name: side.name })).toHaveAttribute("href", expect.stringMatching(new RegExp(`#records/project/${side.id}$`)));
});

test("a side's heading has no Edit or Remove; only a project's row has a menu", async () => {
  api([FIRM, BOOK]);
  renderApp(<Projects />);
  const tr = await row("The spring catalog");
  expect(within(tr).getByRole("button", { name: /More actions for The spring catalog/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /More actions for Orchard Press/ })).toBeNull();
  expect(screen.getAllByRole("button", { name: /More actions for/ })).toHaveLength(1);
});

test("a side with no project yet is still a heading, and a project on no side follows the sides", async () => {
  api([FIRM, project("PRJ-loose", "Left over")]);
  renderApp(<Projects />);
  await row("Left over");
  const bodies = screen.getAllByRole("rowgroup").filter((g) => g.tagName === "TBODY");
  expect(bodies.map((b) => b.getAttribute("aria-label"))).toEqual(["Orchard Press", "Other projects"]);
  expect(screen.getByText("1 project")).toBeInTheDocument();
});

test("every side's heading has its own Add a project, which opens the form inside that side", async () => {
  const user = userEvent.setup();
  api([PERSONAL, FIRM, BOOK]);
  renderApp(<Projects />);
  await row("The spring catalog");
  // Both sides, the one with a project and the one with none, offer it by name.
  expect(screen.getByRole("button", { name: "Add a project to Personal" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Add a project to Orchard Press" }));
  const drawer = await screen.findByRole("dialog", { name: "Add a project" });
  expect(drawer).toBeInTheDocument();
});

test("a finished project stays under Completed after the sides", async () => {
  api([FIRM, BOOK, project("PRJ-old", "Wrapped", { parent: "PRJ-firm", completed: true, status: "Done" })]);
  renderApp(<Projects />);
  await row("Wrapped");
  const bodies = screen.getAllByRole("rowgroup").filter((g) => g.tagName === "TBODY");
  expect(bodies.map((b) => b.getAttribute("aria-label"))).toEqual(["Orchard Press", "Completed"]);
});

// S-0735: a typed status that disagrees with what the app sees says so, in words, and its row's primary is Update status.
test("a status that says all is well beside overdue to-dos is marked with the reasons and the row offers Update status, and one that agrees has neither", async () => {
  const user = userEvent.setup();
  api([
    project("PRJ-1", "Harbor", { status: "On track", status_tone: "ok", status_meaning: "open", status_disagrees: true, overdue_actions: 6, quiet_weeks: 6, open_actions: 11 }),
    project("PRJ-2", "Dock", { status: "On track", status_tone: "ok", status_meaning: "open" }),
  ]);
  renderApp(<Projects />);
  const harbor = await row("Harbor");
  expect(within(harbor).getByText("On track")).toBeInTheDocument();
  expect(within(harbor).getByText("6 overdue · no change in 6 weeks")).toBeInTheDocument();
  expect(within(harbor).getByRole("img", { name: "The status may be out of date" })).toBeInTheDocument();
  const update = within(harbor).getByRole("button", { name: /^Update status/ });
  expect(update).toHaveAttribute("data-weight", "outline");
  const dock = await row("Dock");
  expect(within(dock).queryByRole("button", { name: /^Update status/ })).toBeNull();
  expect(within(dock).queryByText(/overdue/)).toBeNull();
  await user.click(update);
  expect(await screen.findByRole("dialog", { name: "Edit project" })).toBeInTheDocument();
});
