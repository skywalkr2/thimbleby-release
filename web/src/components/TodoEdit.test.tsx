import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { person, project } from "../lib/records-fixtures";
import { fakeApi, findThingRows, Refuse, renderApp, type Routes } from "../test-utils";
import { OpenItems } from "./OpenItems";

// A to-do on the list: its title opens its page and reads the same everywhere, and its menu has one Edit with every field.

const action = (over: Partial<S["OpenActionView"]> = {}): S["OpenActionView"] => ({
  id: "A-1",
  version: 3,
  text: "Send the headcount by 2026-11-04.",
  state: "open",
  owners: [{ person: "P-1", name: "Quinn Sample" }],
  due: "2026-11-04",
  project: "PRJ-1",
  project_name: "Harbor",
  parent_name: null,
  notes: null,
  since: "2026-10-01",
  on_hold: null,
  blocker: null,
  duplicate: null,
  origin: null,
  untouched_days: null,
  owner_question: null,
  to_send: false,
  ...over,
});

function serve(over: Partial<S["OpenActionView"]> = {}, extra: Routes = {}) {
  return fakeApi({
    "GET open-items": () => ({ actions: [action(over)], questions: [], stale_days: 21 }),
    "GET people": () => [person("P-1", "Quinn Sample"), person("P-3", "Sam Twin")],
    "GET projects": () => [project("PRJ-1", "Harbor"), project("PRJ-2", "Lighthouse")],
    "POST records/edit": () => ({ changeset: "CS-1" }),
    "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  });
}

const rowOf = async () => (await findThingRows(await screen.findByRole("list", { name: "Open to-dos" })))[0];

async function menuOf(user: ReturnType<typeof userEvent.setup>) {
  const row = await rowOf();
  await user.click(within(row).getByRole("button", { name: /More actions for/ }));
}

test("a to-do's title opens its page", async () => {
  serve();
  renderApp(<OpenItems />);
  const row = await rowOf();
  const link = within(row).getByRole("link", { name: /Send the headcount/ });
  expect(link.getAttribute("href")).toContain("records/action/A-1");
});

test("the title reads the same in the list and in the editor, with no date added to it", async () => {
  const user = userEvent.setup();
  const calls = serve();
  renderApp(<OpenItems />);
  const row = await rowOf();
  expect(within(row).getByRole("link", { name: "Send the headcount." })).toBeInTheDocument();
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const title = await screen.findByRole("textbox", { name: "Title" });
  expect(title).toHaveValue("Send the headcount.");
  // Saving with the title as shown changes nothing about it.
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(calls.some((c) => c.route === "POST records/edit")).toBe(false);
});

test("the menu has one Edit, no Edit… and no Change this or Reassign, and Drop is its own red section at the end", async () => {
  const user = userEvent.setup();
  serve();
  renderApp(<OpenItems />);
  await menuOf(user);
  const items = screen.getAllByRole("menuitem").map((m) => m.querySelector('[slot="label"]')?.textContent ?? m.textContent);
  expect(items).toContain("Edit");
  for (const gone of ["Edit…", "Change this", "Reassign…"]) expect(items).not.toContain(gone);
  expect(items[items.length - 1]).toBe("Drop");
  expect(screen.getByRole("menuitem", { name: /^Drop/ })).toHaveAttribute("data-danger");
  expect(screen.getAllByRole("separator").length).toBeGreaterThanOrEqual(1);
});

test("Edit has the title, project, owner and due date, and sends only what changed", async () => {
  const user = userEvent.setup();
  const calls = serve();
  renderApp(<OpenItems />);
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const title = await screen.findByRole("textbox", { name: "Title" });
  await waitFor(() => expect(title).toHaveFocus());
  expect(screen.getByRole("combobox", { name: "Side or project" })).toHaveValue("PRJ-1");
  expect(screen.getByRole("combobox", { name: "Owner" })).toHaveValue("P-1");
  expect(screen.getByLabelText("Due")).toBeInTheDocument();
  await user.selectOptions(screen.getByRole("combobox", { name: "Side or project" }), "PRJ-2");
  await user.selectOptions(screen.getByRole("combobox", { name: "Owner" }), "P-3");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({
      kind: "action",
      id: "A-1",
      read_version: 3,
      fields: { project: "PRJ-2", owners: [{ person: "P-3" }] },
    }),
  );
});

test("only one editor is open on a to-do at a time: opening another closes the first", async () => {
  const user = userEvent.setup();
  serve();
  renderApp(<OpenItems />);
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  await screen.findByRole("textbox", { name: "Title" });
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Pause" }));
  await screen.findByRole("textbox", { name: "What is it waiting for?" });
  expect(screen.queryByRole("textbox", { name: "Title" })).toBeNull();
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: /^Drop/ }));
  await screen.findByRole("textbox", { name: "Why isn't it needed?" });
  expect(screen.queryByRole("textbox", { name: "What is it waiting for?" })).toBeNull();
  expect(screen.getAllByRole("textbox", { name: /./ }).filter((x) => x.closest("form"))).toHaveLength(1);
});

test("Escape closes the open editor, from any field, and the row gets the cursor back", async () => {
  const user = userEvent.setup();
  serve();
  renderApp(<OpenItems />);
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const owner = await screen.findByRole("combobox", { name: "Owner" });
  owner.focus();
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("textbox", { name: "Title" })).toBeNull();
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Pause" }));
  const waiting = await screen.findByRole("textbox", { name: "What is it waiting for?" });
  // The cursor is on the list (closed): Escape is the editor's. With the list open the first Escape closes the list alone.
  screen.getByRole("combobox", { name: "Or pick what it waits on" }).focus();
  await user.keyboard("{Escape}");
  expect(waiting).not.toBeInTheDocument();
});

test("Pause on a to-do that does not repeat asks what it is waiting for", async () => {
  const user = userEvent.setup();
  serve();
  renderApp(<OpenItems />);
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Pause" }));
  expect(await screen.findByRole("textbox", { name: "What is it waiting for?" })).toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "Or pick what it waits on" })).toBeInTheDocument();
});

test("a repeating chore's Pause does not ask what it is waiting for", async () => {
  const user = userEvent.setup();
  const calls = serve(
    { repeat: { phrase: "every Monday", rule: "FREQ=WEEKLY;BYDAY=MO", start: "2026-11-02", shape: { kind: "weekly", interval: 1, weekday: "monday", weekdays: [], days: [], ordinals: [] } } as S["OpenActionView"]["repeat"] },
    { "POST actions/A-1/hold": () => ({ ok: "A-1", previous: null }) },
  );
  renderApp(<OpenItems />);
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Pause" }));
  const field = await screen.findByRole("textbox", { name: "Paused until when?" });
  expect(screen.queryByText("What is it waiting for?")).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Or pick what it waits on" })).toBeNull();
  await user.type(field, "away until January");
  await user.click(screen.getByRole("button", { name: "Pause" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/A-1/hold")?.body).toEqual({ waiting_for: "away until January" }));
});

test("a typed to-do has no Where it came from, and one that came from a note or mail does", async () => {
  serve({ origin: null });
  const first = renderApp(<OpenItems />);
  const typed = await rowOf();
  expect(within(typed).queryByText("Where it came from")).toBeNull();
  first.unmount();
  serve({ origin: { kind: "source", source: "S-1" } });
  renderApp(<OpenItems />);
  expect(within(await rowOf()).getByRole("button", { name: "Where it came from" })).toBeInTheDocument();
});

/** The list as the server has it, which a change made somewhere else moves on; saves are merged and refused as the server does. */
function movable(start: Partial<S["OpenActionView"]> = {}) {
  let now = action(start);
  const at: Record<string, number> = {};
  const elsewhere = (over: Partial<S["OpenActionView"]>, names: string[]) => {
    now = { ...now, ...over, version: now.version + 1 };
    for (const name of names) at[name] = now.version;
  };
  const calls = serve(
    {},
    {
      "GET open-items": () => ({ actions: [now], questions: [], stale_days: 21 }),
      "POST records/edit": (body) => {
        const sent = body as S["RecordEdit"];
        const names = [...Object.keys(sent.fields), ...(sent.repeat ? ["repeat"] : [])];
        if (names.some((name) => (at[name] ?? 0) > sent.read_version))
          return new Refuse(409, "That changed since you last looked. It is up to date now, so look again and choose again.", { "X-Cockpit-Needs": "look-again" });
        return { changeset: "CS-1" };
      },
    },
  );
  return { calls, elsewhere };
}
const edits = (calls: ReturnType<typeof serve>) => calls.filter((c) => c.route === "POST records/edit").map((c) => c.body as S["RecordEdit"]);

test("saving after the to-do changed while the editor was open shows the note and writes nothing (S-1442)", async () => {
  const user = userEvent.setup();
  const { calls, elsewhere } = movable();
  const { client } = renderApp(<OpenItems />);
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  await user.selectOptions(await screen.findByRole("combobox", { name: "Owner" }), "P-3");
  // The owner is changed somewhere else, and the list reads it before the person saves.
  elsewhere({ owners: [{ person: "P-4", name: "Lee Third" }] }, ["owners"]);
  await client.invalidateQueries();
  await screen.findByText("Lee Third");
  await user.click(screen.getByRole("button", { name: "Save" }));
  const box = (await screen.findByText("Changed somewhere else")).closest("[data-changed-elsewhere]") as HTMLElement;
  expect(edits(calls)).toEqual([{ kind: "action", id: "A-1", read_version: 3, fields: { owners: [{ person: "P-3" }] } }]);
  expect(box).toHaveTextContent("Quinn Sample");
  expect(box.querySelector("[data-now]")).toHaveTextContent("Lee Third");
  expect(box).toHaveTextContent("Yours: Sam Twin");
  // Saving again without choosing is refused again; choosing makes the next save rest on what is saved now.
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(edits(calls)).toHaveLength(2));
  expect(edits(calls)[1].read_version).toBe(3);
  await user.click(screen.getByRole("button", { name: "Keep mine" }));
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(edits(calls)).toHaveLength(3));
  expect(edits(calls)[2]).toEqual({ kind: "action", id: "A-1", read_version: 4, fields: { owners: [{ person: "P-3" }] } });
});

test("a field changed elsewhere that the person left alone is never sent back as their change (S-1442)", async () => {
  const user = userEvent.setup();
  const { calls, elsewhere } = movable();
  const { client } = renderApp(<OpenItems />);
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  await user.selectOptions(await screen.findByRole("combobox", { name: "Owner" }), "P-3");
  elsewhere({ project: "PRJ-2", project_name: "Lighthouse" }, ["project"]);
  await client.invalidateQueries();
  await waitFor(() => expect(calls.filter((c) => c.route === "GET open-items").length).toBeGreaterThan(1));
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(edits(calls)).toHaveLength(1));
  expect(edits(calls)[0].fields).toEqual({ owners: [{ person: "P-3" }] });
});

test("a save that changes a field and the repeat is one change with one Undo (S-1442)", async () => {
  const user = userEvent.setup();
  const calls = serve(
    {},
    { "POST repeats/check": () => ({ status: "ok", rule: "FREQ=DAILY", start: "2026-11-04", shape: { kind: "daily", interval: 1, weekday: null, weekdays: [], days: [], ordinals: [] } }) },
  );
  renderApp(<OpenItems />);
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  await user.selectOptions(await screen.findByRole("combobox", { name: "Owner" }), "P-3");
  await user.selectOptions(screen.getByRole("combobox", { name: "Repeats" }), "Every day");
  await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Save" }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route.endsWith("/undo")).map((c) => c.route)).toEqual(["POST changesets/CS-1/undo"]));
  expect(edits(calls)).toEqual([{ kind: "action", id: "A-1", read_version: 3, fields: { owners: [{ person: "P-3" }] }, repeat: { phrase: "every day", start: "2026-11-04" } }]);
  expect(calls.some((c) => c.route.includes("/repeat"))).toBe(false);
});

const TWO = { owners: [{ person: "P-1", name: "Quinn Sample" }, { person: "P-2", name: "Robin Second" }] };

test("a new owner picked on a to-do two people own is asked whose part they take before Save, and is never left out of the save (S-2051)", async () => {
  const user = userEvent.setup();
  const calls = serve(TWO);
  renderApp(<OpenItems />);
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const title = await screen.findByRole("textbox", { name: "Title" });
  await user.clear(title);
  await user.type(title, "Send the new headcount");
  expect(screen.queryByText(/^Whose part does/)).toBeNull();
  await user.selectOptions(await screen.findByRole("combobox", { name: "Reassign to" }), "P-3");
  const part = screen.getByRole("combobox", { name: "Whose part" });
  expect(part).toHaveAccessibleDescription("Whose part does Sam Twin take? Everyone else stays.");
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  await user.type(title, "{Enter}");
  expect(edits(calls)).toEqual([]);
  await user.selectOptions(part, "P-2");
  expect(screen.queryByText(/^Whose part does/)).toBeNull();
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(edits(calls)).toHaveLength(1));
  expect(edits(calls)[0].fields).toEqual({ text: "Send the new headcount", owners: [{ person: "P-1" }, { person: "P-3" }] });
});

test("taking the pick back lets the other changes be saved without it (S-2051)", async () => {
  const user = userEvent.setup();
  const calls = serve(TWO);
  renderApp(<OpenItems />);
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  await user.type(await screen.findByRole("textbox", { name: "Title" }), " Soon.");
  const who = await screen.findByRole("combobox", { name: "Reassign to" });
  await user.selectOptions(who, "P-3");
  await user.selectOptions(who, "");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(edits(calls)).toHaveLength(1));
  expect(Object.keys(edits(calls)[0].fields)).toEqual(["text"]);
});

test("what is typed in the editor while its save is still out stays there, and is saved with the next Save (S-2057)", async () => {
  const user = userEvent.setup();
  let release = () => {};
  const first = new Promise<void>((resolve) => (release = resolve));
  let now = action();
  const calls = serve(
    {},
    {
      "GET open-items": () => ({ actions: [now], questions: [], stale_days: 21 }),
      "POST records/edit": async (body) => {
        const { fields, read_version } = body as S["RecordEdit"];
        if (now.version === 3) await first;
        if (read_version < now.version) return new Refuse(409, "That changed since you last looked.", { "X-Cockpit-Needs": "look-again" });
        now = { ...now, ...(fields as Partial<S["OpenActionView"]>), version: now.version + 1 };
        return { changeset: "CS-1" };
      },
    },
  );
  renderApp(<OpenItems />);
  await menuOf(user);
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const title = () => screen.getByRole("textbox", { name: "Title" });
  await user.type(title(), " now");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await user.type(title(), ", please");
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  release();
  await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeEnabled());
  expect((title() as HTMLInputElement).value).toMatch(/now, please$/);
  await waitFor(async () => expect((await rowOf()).textContent).toMatch(/now/));
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("textbox", { name: "Title" })).toBeNull());
  expect(edits(calls).map((e) => [e.read_version, String(e.fields.text).replace(/^.*headcount\. /, "")])).toEqual([[3, "now"], [4, "now, please"]]);
});
