import { vi } from "vitest";
// The obvious next step as one click: "Add a new person" on a "Who is this?" question (prefilled, the cursor in its first
// field, Undo), and the three choices on a project the assistant found.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { person, project } from "../lib/records-fixtures";
import { besidePane, fakeApi, optionsOf, Refuse, renderApp, snapshotOf } from "../test-utils";
import { AskChooser } from "./AskChooser";
import { ChangeRow, WhatChanged } from "./WhatChanged";
import { HeldDetail } from "./HeldDetail";

// The window is wide, so a change's or a person's detail stands beside the list (design 7.13).
beforeEach(() => besidePane());
afterEach(() => vi.unstubAllGlobals());

const prefill: S["NewPersonPrefillView"] = {
  full_name: "Jordan Pike",
  first_name: "Jordan",
  org: "Fernhill Press",
  role: "Sign printer",
  contact_kind: "email",
  contact_value: "jordan@example.org",
  contact_kinds: ["email", "phone", "address"],
};

const done: S["NewPersonDone"] = {
  person: "PER-9",
  name: "Jordan Pike",
  undo: ["CS-3", "CS-2"],
  changeset: "CS-1",
  released: [0, 1],
  filled: [],
  filed: 0,
};

const whoIs = { id: "Q-1", about: "held-op", name: "Jordan", options: [] };

const personRoutes = {
  "GET people": () => [],
  "GET organizations": () => [{ id: "ORG-1", name: "Sample Org", aliases: [], notes: null, people: 2 }],
  "GET questions/Q-1/new-person": () => prefill,
  "POST questions/Q-1/new-person": () => done,
  "POST questions/Q-1/answer/undo": () => ({ ok: "Q-1" }),
  "POST changesets/CS-2/undo": () => ({ restored: [0], skipped: [] }),
  "POST changesets/CS-3/undo": () => ({ restored: [0], skipped: [] }),
};

/** The person picker's last choice opens the form in place: a drawer over the screen, which is never left. */
async function addAPerson(user: ReturnType<typeof userEvent.setup>) {
  await user.selectOptions(await screen.findByRole("combobox"), "Add a person…");
}

test("Add a person… in the list opens a form with the cursor in the full name, filled in from the input", async () => {
  const user = userEvent.setup();
  fakeApi(personRoutes);
  renderApp(<AskChooser ask={whoIs} />);
  await addAPerson(user);
  const name = await screen.findByRole("textbox", { name: "Full name" });
  expect(name).toHaveFocus();
  expect(name).toHaveValue("Jordan Pike");
  expect(screen.getByRole("textbox", { name: /First name/ })).toHaveValue("Jordan");
  expect(screen.getByRole("combobox", { name: /Organization/ })).toHaveValue("Fernhill Press");
  expect(screen.getByRole("textbox", { name: "Role" })).toHaveValue("Sign printer");
  expect(screen.getByRole("combobox", { name: /Contact type/ })).toHaveValue("email");
  expect(screen.getByRole("textbox", { name: /Email address or phone number/ })).toHaveValue("jordan@example.org");
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("textbox", { name: "Full name" })).toBeNull();
});

test("adding the person sends the form, says what went ahead and Undo takes the answer back first", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(personRoutes);
  renderApp(<AskChooser ask={whoIs} />);
  await addAPerson(user);
  const role = await screen.findByRole("textbox", { name: "Role" });
  await user.clear(role);
  await user.type(role, "Printer");
  await user.click(screen.getByRole("button", { name: "Add and use" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/new-person")?.body).toEqual({
    full_name: "Jordan Pike",
    first_name: "Jordan",
    org: "Fernhill Press",
    role: "Printer",
    contact_kind: "email",
    contact_value: "jordan@example.org",
  }));
  expect(await screen.findByText("Added Jordan Pike. Related work has resumed.")).toBeInTheDocument();
  expect(screen.queryByRole("textbox", { name: "Full name" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route.endsWith("/undo")).map((c) => c.route)).toEqual([
    "POST questions/Q-1/answer/undo",
    "POST changesets/CS-3/undo",
    "POST changesets/CS-2/undo",
  ]));
});

const sided = {
  ...personRoutes,
  "GET setup/business": () => ({ business: true, name: "Example Lanterns", chosen: "work", personal: "PRJ-2", sides: [{ project: "PRJ-1", name: "Example Lanterns", kind: "business" }] }),
  "GET projects": () => [project("PRJ-1", "Example Lanterns"), project("PRJ-2", "Personal")],
};
const named = { ...whoIs, name: "Jordan Pike" };

test("Add <name> adds them at once with what the input gave, on the side picked beside it, and Undo takes the side back first", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    ...sided,
    "POST questions/Q-1/new-person": () => ({ ...done, placed: "CS-4", filed: 1 }),
    "POST changesets/CS-4/undo": () => ({ restored: [0], skipped: [] }),
  });
  renderApp(<AskChooser ask={named} />);
  const side = await screen.findByRole("combobox", { name: /Which side are they on/ });
  expect((await optionsOf(side)).map((o) => o.textContent)).toEqual(["Choose a side", "Personal", "Example Lanterns"]);
  await user.selectOptions(side, "Example Lanterns");
  await user.click(screen.getByRole("button", { name: "Add Jordan Pike" }));
  expect(await screen.findByText("Added Jordan Pike to Example Lanterns. Related work has resumed.")).toBeInTheDocument();
  expect(screen.queryByRole("textbox", { name: "Full name" })).toBeNull(); // no form on the way
  expect(calls.filter((c) => c.route === "POST questions/Q-1/new-person").map((c) => c.body)).toEqual([
    { full_name: "Jordan Pike", first_name: "Jordan", org: "Fernhill Press", role: "Sign printer", contact_kind: "email", contact_value: "jordan@example.org", sides: ["PRJ-1"] },
  ]);
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route.endsWith("/undo")).map((c) => c.route)).toEqual([
    "POST changesets/CS-4/undo",
    "POST questions/Q-1/answer/undo",
    "POST changesets/CS-3/undo",
    "POST changesets/CS-2/undo",
  ]));
});

test("the side can be left for later, and someone with one side is not asked", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(sided);
  const { unmount } = renderApp(<AskChooser ask={named} />);
  await screen.findByRole("combobox", { name: /Which side are they on/ });
  await user.click(screen.getByRole("button", { name: "Add Jordan Pike" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/new-person")?.body).not.toHaveProperty("sides"));
  expect(await screen.findByText("Added Jordan Pike. Related work has resumed.")).toBeInTheDocument();
  unmount();
  fakeApi(personRoutes);
  renderApp(<AskChooser ask={named} />);
  expect(await screen.findByRole("button", { name: "Add Jordan Pike" })).toBeInTheDocument();
  expect(screen.queryByRole("combobox", { name: /Which side/ })).toBeNull();
});

test("Add details opens the form with the side picked, a role already in use and one-line labels", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ ...sided, "GET people": () => [{ ...person("PER-3", "Wren Harrow"), role: "Binder", sides: ["PRJ-1"] }] });
  renderApp(<AskChooser ask={named} />);
  await user.selectOptions(await screen.findByRole("combobox", { name: /Which side are they on/ }), "Example Lanterns");
  await user.click(screen.getByRole("button", { name: "Add details" }));
  const form = within(await screen.findByRole("form", { name: "New person" }));
  expect(form.getByRole("checkbox", { name: "Example Lanterns" })).toBeChecked();
  // What helps with a field stands under it, so each label is its own words alone.
  expect(Array.from(document.querySelectorAll("form.new-person label[for]")).map((l) => l.textContent)).toEqual(["Full name", "First name", "Organization", "Role", "Contact type", "Email address or phone number"]);
  const role = form.getByRole("combobox", { name: "Role" });
  await user.clear(role);
  await user.click(role);
  await user.click(screen.getByRole("option", { name: "Binder" }));
  const org = form.getByRole("combobox", { name: "Organization" });
  await user.clear(org);
  await user.type(org, "Brand New Press");
  await user.click(form.getByRole("button", { name: "Add and use" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/new-person")?.body).toMatchObject({ role: "Binder", org: "Brand New Press", sides: ["PRJ-1"] }));
});

test("Add <name> adds nobody when someone on file has the name: the form opens and asks which it is", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ ...sided, "GET people": () => [person("PER-3", "Jordan Pike")] });
  renderApp(<AskChooser ask={named} />);
  await user.click(await screen.findByRole("button", { name: "Add Jordan Pike" }));
  const form = within(await screen.findByRole("form", { name: "New person" }));
  expect(await form.findByRole("button", { name: /^That/ })).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST questions/Q-1/new-person")).toBe(false);
});

test("Add <name> that is refused says why and stays, and can be pressed again", async () => {
  const user = userEvent.setup();
  fakeApi({ ...sided, "POST questions/Q-1/new-person": () => new Refuse(409, "That question was answered already.") });
  renderApp(<AskChooser ask={named} />);
  await user.click(await screen.findByRole("button", { name: "Add Jordan Pike" }));
  expect(await screen.findByText(/That question was answered already/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Add Jordan Pike" })).toBeEnabled();
});

test("a person whose answer can't be taken back stays, and the person is told why", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    ...personRoutes,
    "POST questions/Q-1/answer/undo": () => new Refuse(409, "It was changed since, so it stays as it is now."),
  });
  renderApp(<AskChooser ask={whoIs} />);
  await addAPerson(user);
  await user.click(await screen.findByRole("button", { name: "Add and use" }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  expect(await screen.findByText(/It was changed since, so it stays as it is now/)).toBeInTheDocument();
  expect(calls.filter((c) => /changesets.*undo/.test(c.route))).toEqual([]);
});

test.each([
  ["a person", async (user: ReturnType<typeof userEvent.setup>) => user.click(await screen.findByRole("button", { name: "This is me" })), { person: "PER-1" }],
  ["a business", async (user: ReturnType<typeof userEvent.setup>) => user.click(screen.getByRole("button", { name: "It’s a business, not a person" })), { business: true }],
])("an answer that it is %s has one Undo for everything it did", async (_what, answer, body) => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET people": () => [{ id: "PER-1", name: "Robin Vale", is_pm: true }],
    "POST questions/Q-1/answer": () => ({ ok: "Q-1" }),
    "POST questions/Q-1/answer/undo": () => ({ ok: "Q-1" }),
  });
  renderApp(<AskChooser ask={whoIs} />);
  await answer(user);
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/answer")?.body).toEqual(body));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST questions/Q-1/answer/undo")).toBe(true));
});

test("before they answer, the person reads which other messages the answer settles", () => {
  fakeApi({ "GET people": () => [] });
  const many = Array.from({ length: 8 }, (_, i) => `Order ${i + 1}`);
  renderApp(<AskChooser ask={{ ...whoIs, status: "open", about: "held-op", also_person: ["Order 1"], also_business: many }} />);
  const listed = (heading: string) => within(screen.getByText(heading)).getAllByRole("listitem").map((li) => li.textContent);
  expect(listed("Your answer also settles 1 other message with this name:")).toEqual(["Order 1"]);
  expect(listed("If it’s a business, that also settles 8 other messages with this name:")).toEqual([...many.slice(0, 5), "and 3 more"]);
});

test("a to-do nobody was named for offers first who the message said does it, with the words, and picks nobody", async () => {
  fakeApi({ "GET people": () => [{ id: "PER-1", name: "Robin Vale" }, { id: "PER-2", name: "Wren Harrow" }] });
  const suggestion = { person: "PER-2", person_name: "Wren Harrow", why: "Wren Harrow does the lanterns" };
  renderApp(<AskChooser ask={{ id: "Q-2", about: "owner", options: [], suggestion }} />);
  expect(await screen.findByText("Wren Harrow is suggested because of these words: “Wren Harrow does the lanterns”")).toBeInTheDocument();
  const picker = screen.getByRole("combobox", { name: "Who owns this?" });
  expect(within(within(await snapshotOf(picker)).getByRole("group", { name: "Likely" })).getAllByRole("option").map((o) => o.textContent)).toEqual(["Wren Harrow"]);
  expect(picker).toHaveValue("");
});

test("a blank contact value sends no kind, and the add button waits for a name", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    ...personRoutes,
    "GET questions/Q-1/new-person": () => ({ ...prefill, org: "", role: "", contact_kind: "", contact_value: "" }),
  });
  renderApp(<AskChooser ask={{ ...whoIs, name: "" }} />);
  await addAPerson(user);
  const name = await screen.findByRole("textbox", { name: "Full name" });
  await user.clear(name);
  expect(screen.getByRole("button", { name: "Add and use" })).toBeDisabled();
  await user.type(name, "Casey Moor");
  await user.click(screen.getByRole("button", { name: "Add and use" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/new-person")?.body).toMatchObject({
    full_name: "Casey Moor",
    org: null,
    role: null,
    contact_kind: null,
    contact_value: null,
  }));
});

test("Add a person… is in the owner list too: the form opens in place and the person it adds is the one picked", async () => {
  const user = userEvent.setup();
  let people: S["PersonView"][] = [];
  const calls = fakeApi({
    ...personRoutes,
    "GET people": () => people,
    "POST people": () => {
      people = [{ id: "PER-9", version: 1, name: "Casey Moor", role: null, org: null, org_name: null, aliases: [], status: "active", is_pm: false, track_only: false, open_items: 0, waiting_on_them: 0, how_to_reach: {} } as S["PersonView"]];
      return { id: "PER-9" };
    },
    "POST questions/Q-2/answer": () => ({ request: null }),
  });
  renderApp(<AskChooser ask={{ id: "Q-2", about: "owner", name: null, options: [] }} />);
  const picker = await screen.findByRole("combobox", { name: "Who owns this?" });
  expect(within(await snapshotOf(picker)).getByRole("option", { name: "Add a person…" })).toBeTruthy();
  await user.selectOptions(picker, "Add a person…");
  const dialog = await screen.findByRole("dialog", { name: "Add a person" });
  await waitFor(() => expect(within(dialog).getByRole("textbox", { name: "Full name" })).toHaveFocus());
  await user.type(within(dialog).getByRole("textbox", { name: "Full name" }), "Casey Moor");
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people")?.body).toMatchObject({ full_name: "Casey Moor" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add a person" })).toBeNull());
  await waitFor(() => expect(screen.getByRole("combobox", { name: "Who owns this?" })).toHaveValue("PER-9"));
  // The person is picked, not applied: answering is still their next click.
  expect(calls.some((c) => c.route === "POST questions/Q-2/answer")).toBe(false);
});

function projectChange(): S["ChangeItem"] {
  return {
    id: "REQ-5",
    version: 2,
    dismissed: false,
    stage_task: false,
    first_go: false,
    refused: false,
    state: "review",
    waiting: null,
    created_at: "2026-10-09T14:00:00Z",
    note: null,
    source: null,
    source_title: "Email about the fair",
    changeset: {
      id: "CS-5",
      summary: "A plan is needed.",
      status: "held",
      reviewed: false,
      trust: "untrusted",
      ops: [
        {
          index: 0,
          op: "note",
          status: "applied",
          reason: null,
          group: "op0",
          title: "The plan is due soon.",
          meta: { owners: [] },
          evidence: null,
          record: { kind: "note", id: "NOTE-1" },
          ask: null,
        },
        {
          index: 1,
          op: "project.add",
          status: "held",
          reason: "A project the workspace doesn't have yet: add it, or say where this belongs?",
          group: "op1",
          title: "Start the project Harvest Fair",
          meta: { owners: [], name: "Harvest Fair" },
          evidence: { quote: "The Harvest Fair needs a plan" },
          record: null,
          ask: null,
        },
      ],
    },
  };
}

const projectRoutes = {
  "GET changes": () => [projectChange()],
  "GET changes/REQ-5": () => projectChange(),
  "GET projects": () => [
    { id: "PRJ-1", name: "Sample Series", parent: null },
    { id: "PRJ-2", name: "Sample Book", parent: "PRJ-1" },
  ],
  "POST changesets/CS-5/ops/1/release": () => ({ ok: "CS-5" }),
  "POST changesets/CS-5/undo": () => ({ restored: [1], skipped: [] }),
  "POST changesets/CS-5/ops/1/part-of": () => ({ changeset: "CS-6" }),
  "POST changesets/CS-5/ops/1/not-a-project": () => ({ changeset: "CS-7" }),
  "POST changesets/CS-6/undo": () => ({ restored: [0], skipped: [] }),
  "POST changesets/CS-7/undo": () => ({ restored: [0], skipped: [] }),
};

/** The change as Today's review line opens it: the row with its buttons, where the project is answered. */
function renderRow(item: S["ChangeItem"] = projectChange()) {
  renderApp(
    <ol>
      <ChangeRow item={item} reveal={0} open />
    </ol>,
  );
}

test("a project the assistant found asks Add, with the other two choices in its menu", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(projectRoutes);
  renderRow();
  expect(await screen.findByText("Add a project “Harvest Fair”?")).toBeInTheDocument();
  expect(screen.getByText("The Harvest Fair needs a plan")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Do it anyway" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Add" }));
  await waitFor(() => expect(calls.map((c) => c.route)).toContain("POST changesets/CS-5/ops/1/release"));
  expect(await screen.findByText("Added the project Harvest Fair.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/CS-5/undo")?.body).toEqual({ ops: [1] }));
});

test("It's part of picks a project from the list with the cursor in it, files the work there and offers Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(projectRoutes);
  renderRow();
  await user.click(await screen.findByRole("button", { name: "More actions for Harvest Fair" }));
  await user.click(await screen.findByRole("menuitem", { name: "It's part of…" }));
  const list = await screen.findByRole("combobox", { name: "“Harvest Fair” is part of" });
  expect(list).toHaveFocus();
  const go = screen.getByRole("button", { name: "File it there" });
  expect(go).toBeDisabled();
  expect(within(await snapshotOf(list)).getByRole("option", { name: "Sample Series › Sample Book" })).toBeTruthy();
  await user.selectOptions(list, "PRJ-2");
  await user.click(go);
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/CS-5/ops/1/part-of")?.body).toEqual({ project: "PRJ-2" }));
  expect(await screen.findByText("Filed under Sample Series › Sample Book. “Harvest Fair” is kept as a name for it.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.map((c) => c.route)).toContain("POST changesets/CS-6/undo"));
});

test("a project added from a link nothing can open says it was not read, in its row", async () => {
  const change = projectChange();
  change.changeset!.ops[1].meta = { owners: [], name: "Harvest Fair", note: "Not read: nothing set up can open this link" };
  fakeApi(projectRoutes);
  renderRow(change);
  expect(await screen.findByText("Not read: nothing set up can open this link")).toBeInTheDocument();
});

test("a project that could be on two sides asks which, and one press adds it on that side with none of the message's words", async () => {
  const user = userEvent.setup();
  const change = projectChange();
  change.changeset!.ops[1].evidence = null;
  change.changeset!.ops[1].held = { ask: "project_side", item: "Harvest Fair", choices: [{ id: "PRJ-1", name: "Personal", detail: "" }, { id: "PRJ-8", name: "Quarry Books", detail: "" }] } as S["HeldAsk"];
  const calls = fakeApi(projectRoutes);
  renderRow(change);
  expect(await screen.findByText("Which side does the project 'Harvest Fair' go on?")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Add" })).toBeNull();
  expect(screen.getByRole("button", { name: "Add it to Personal" })).toBeInTheDocument();
  await user.dblClick(screen.getByRole("button", { name: "Add it to Quarry Books" }));
  await waitFor(() => expect(document.querySelector("[data-toast]")).toHaveTextContent("Added 'Harvest Fair' to Quarry Books"));
  const released = calls.filter((c) => c.route === "POST changesets/CS-5/ops/1/release");
  expect(released.map((c) => c.body)).toEqual([{ person: null, side: "PRJ-8" }]);
});

test("a project whose name shares a word with the held one is offered by name in the menu, filed there in one click", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    ...projectRoutes,
    "GET projects": () => [
      { id: "PRJ-1", name: "Sample Series", parent: null },
      { id: "PRJ-3", name: "Harvest Planning", parent: "PRJ-1" },
    ],
    "POST changesets/CS-5/ops/1/part-of": () => ({ changeset: "CS-6" }),
  });
  renderRow();
  await user.click(await screen.findByRole("button", { name: "More actions for Harvest Fair" }));
  expect(screen.queryByRole("menuitem", { name: "It's part of Sample Series" })).toBeNull();
  await user.click(await screen.findByRole("menuitem", { name: "It's part of Sample Series › Harvest Planning" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/CS-5/ops/1/part-of")?.body).toEqual({ project: "PRJ-3" }));
  expect(await screen.findByText("Filed under Sample Series › Harvest Planning. “Harvest Fair” is kept as a name for it.")).toBeInTheDocument();
});

test("Not a project sets it aside at once, says the words are kept, and offers Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(projectRoutes);
  renderRow();
  await user.click(await screen.findByRole("button", { name: "More actions for Harvest Fair" }));
  await user.click(await screen.findByRole("menuitem", { name: "Not a project" }));
  await waitFor(() => expect(calls.map((c) => c.route)).toContain("POST changesets/CS-5/ops/1/not-a-project"));
  expect(await screen.findByText("“Harvest Fair” is kept as not a project.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.map((c) => c.route)).toContain("POST changesets/CS-7/undo"));
});

test("Today's line for a project the assistant found has its three choices, so What changed can leave them out", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(projectRoutes);
  const line = { key: "held:CS-5:1", group: "decide", kind: "held", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, request: "REQ-5", changeset: "CS-5", op: 1 } as S["QueueLineView"];
  renderApp(<HeldDetail line={line} />);
  expect(await screen.findByText("Add a project “Harvest Fair”?")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "More actions for Harvest Fair" }));
  expect((await screen.findAllByRole("menuitem")).map((m) => m.textContent)).toEqual(["It's part of…", "Not a project"]);
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: "Add" }));
  await waitFor(() => expect(calls.map((c) => c.route)).toContain("POST changesets/CS-5/ops/1/release"));
  expect(screen.queryByRole("button", { name: "Do it anyway" })).toBeNull();
});

test("What changed decides a project the assistant found in its detail, with Add and no link to Today (S-0742)", async () => {
  besidePane({ room: true });
  const line = { key: "held:CS-5:1", group: "decide", kind: "held", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, request: "REQ-5", changeset: "CS-5", op: 1 } as S["QueueLineView"];
  fakeApi({ ...projectRoutes, "GET today/queue": () => [line] });
  renderApp(<WhatChanged />);
  const pane = await screen.findByRole("complementary");
  expect(await within(pane).findByText("Add a project “Harvest Fair”?")).toBeInTheDocument();
  // The change says it needs the person, and so does the item in it that waits.
  expect(within(pane).getAllByText("Needs you")).toHaveLength(2);
  expect(within(pane).getByText("The Harvest Fair needs a plan")).toBeInTheDocument();
  expect(within(pane).getByRole("button", { name: "Add" })).toBeInTheDocument();
  expect(within(pane).queryByRole("link", { name: "Answer on Today" })).toBeNull();
});

test("a name in somebody else's message offers adding them first, and This is me is one click among the others", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET people": () => [{ id: "PER-1", name: "Robin Sample", is_pm: true, aliases: [], status: "active", track_only: false, open_items: 0, how_to_reach: {} }],
    "POST questions/Q-1/answer": () => ({ ok: "Q-1", request: null }),
  });
  renderApp(<AskChooser ask={whoIs} />);
  const me = await screen.findByRole("button", { name: "This is me" });
  const add = screen.getByRole("button", { name: `Add ${whoIs.name}` });
  expect(add.compareDocumentPosition(me) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(add).toHaveAttribute("data-key", "primary");
  expect(me).not.toHaveAttribute("data-key", "primary");
  await user.click(me);
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/answer")?.body).toEqual({ person: "PER-1" }));
});

test("a name that is a shop is answered It's a business, not a person, and the item goes ahead without asking for anyone", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ ...personRoutes, "POST questions/Q-1/answer": () => ({ ok: "Q-1" }) });
  renderApp(<AskChooser ask={{ ...whoIs, name: "Example Books" }} />);
  await user.click(await screen.findByRole("button", { name: "It’s a business, not a person" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/answer")?.body).toEqual({ business: true }));
  expect(await screen.findByText("Kept Example Books as a business, not a person.")).toBeInTheDocument();
});

test("a question that asks who owns an item offers no business answer: an owner is always a person", async () => {
  fakeApi(personRoutes);
  renderApp(<AskChooser ask={{ id: "Q-2", about: "owner", name: null, options: [] }} />);
  await screen.findByRole("combobox");
  expect(screen.queryByRole("button", { name: "It’s a business, not a person" })).toBeNull();
});
