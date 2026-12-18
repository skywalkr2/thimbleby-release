import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { org, person, project } from "../lib/records-fixtures";
import { Refuse, fakeApi, renderApp, type Routes } from "../test-utils";
import { People } from "./People";

// A person's details and sides can be added and changed after setup (design 6.32, 7.14): the sides are ticked from the list of
// sides, who they are to you is asked on Personal and their part on a side of work, email and phone are boxes of their own, and
// a name already on file is said while it is typed.

const sided = {
  "GET setup/business": () => ({
    business: true,
    name: "Shop",
    personal: "PRJ-personal",
    sides: [{ project: "PRJ-shop", name: "Shop", kind: "business" }],
    chosen: "both",
  }),
  "GET projects": () => [project("PRJ-personal", "Personal"), project("PRJ-shop", "Shop")],
};

function api(people: S["PersonView"][], extra: Routes = {}) {
  return fakeApi({
    "GET people": () => people,
    "GET organizations": () => [org("ORG-1", "Org one", 1)],
    "GET settings": () => ({ fingerprint: "fp", items: [{ key: "workspace.contact_kinds", value: ["email", "phone"] }] }),
    ...extra,
  });
}

async function openAdd(user: ReturnType<typeof userEvent.setup>) {
  await user.click((await screen.findAllByRole("button", { name: "Add a person" }))[0]);
  return screen.findByRole("dialog", { name: "Add a person" });
}

test("a person is added with their sides ticked from the list, an email and a phone", async () => {
  const user = userEvent.setup();
  const calls = api([], { ...sided, "POST people": () => ({ id: "P-9" }) });
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Fay Person");
  const group = within(dialog).getByRole("group", { name: "Where they belong" });
  // The side the screen is showing is ticked to begin with; here that is Personal.
  expect(within(group).getByRole("checkbox", { name: "Personal" })).toBeChecked();
  expect(within(group).getByRole("checkbox", { name: "Shop" })).not.toBeChecked();
  // On Personal they are asked who they are to you; their part and organization are for a side of work.
  expect(within(dialog).getByLabelText(/^Who they are to you/)).toBeInTheDocument();
  expect(within(dialog).queryByLabelText(/^Role/)).toBeNull();
  await user.click(within(group).getByRole("checkbox", { name: "Shop" }));
  expect(within(dialog).getByLabelText(/^Role/)).toBeInTheDocument();
  await user.click(within(dialog).getByRole("combobox", { name: /^Who they are to you/ }));
  await user.click(await screen.findByRole("option", { name: "Other…" }));
  await user.type(within(dialog).getByRole("textbox", { name: "Who they are to you, in your words" }), "my cousin");
  await user.type(within(dialog).getByLabelText("Email"), "fay@example.com");
  await user.type(within(dialog).getByLabelText("Phone"), "555 0100");
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people")).toBe(true));
  expect(calls.find((c) => c.route === "POST people")!.body).toMatchObject({
    full_name: "Fay Person",
    relation: "my cousin",
    sides: ["PRJ-personal", "PRJ-shop"],
    how_to_reach: { email: ["fay@example.com"], phone: ["555 0100"] },
  });
});

test("a second email or phone is added from the form with Add another, and a second one can be removed before saving", async () => {
  const user = userEvent.setup();
  const calls = api([], { ...sided, "POST people": () => ({ id: "P-9" }) });
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Gil Person");
  await user.type(within(dialog).getByLabelText("Email"), "gil@example.com");
  await user.click(within(dialog).getByRole("button", { name: "Add another email" }));
  await user.type(within(dialog).getByLabelText("Email 2"), "gil.home@example.net");
  await user.click(within(dialog).getByRole("button", { name: "Add another email" }));
  expect(within(dialog).getByLabelText("Email 3")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Remove email 3" }));
  expect(within(dialog).queryByLabelText("Email 3")).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people")).toBe(true));
  expect(calls.find((c) => c.route === "POST people")!.body).toMatchObject({ how_to_reach: { email: ["gil@example.com", "gil.home@example.net"] } });
});

test("with sides to tell apart, a person can't be added on none of them", async () => {
  const user = userEvent.setup();
  api([], sided);
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Gil Person");
  await user.click(within(dialog).getByRole("checkbox", { name: "Personal" }));
  const add = within(dialog).getByRole("button", { name: "Add a person" });
  expect(add).toBeDisabled();
  expect(within(dialog).getByText("Choose where they belong first.")).toBeInTheDocument();
});

test("a person's email, phone and sides are changed from their own form later", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person", { sides: ["PRJ-personal"], side: "personal", relation: "my sister", how_to_reach: { email: ["ana@example.com"] } })], {
    ...sided,
    "POST people/P-1": () => ({ ok: "P-1" }),
  });
  renderApp(<People />);
  const tr = (await screen.findByRole("link", { name: "Ana Person" })).closest("tr")!;
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit person" });
  const email = within(dialog).getByLabelText("Email");
  await waitFor(() => expect(email).toHaveValue("ana@example.com"));
  await user.clear(email);
  await user.type(email, "ana.new@example.com");
  await user.type(within(dialog).getByLabelText("Phone"), "555 0111");
  await user.click(within(dialog).getByRole("checkbox", { name: "Shop" }));
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-1")).toBe(true));
  expect(calls.find((c) => c.route === "POST people/P-1")!.body).toMatchObject({
    sides: ["PRJ-personal", "PRJ-shop"],
    how_to_reach: { email: ["ana.new@example.com"], phone: ["555 0111"] },
  });
});

test("a name that is already on file is said beside the field while it is typed", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person")], sided);
  renderApp(<People />);
  const dialog = await openAdd(user);
  const name = within(dialog).getByLabelText("Full name");
  await user.type(name, "ana person");
  expect(within(dialog).getByText("Ana Person is already on your list.")).toBeInTheDocument();
  expect(name).toBeInvalid();
  expect(within(dialog).getByRole("button", { name: "Add a person" })).toBeDisabled();
  await user.clear(name);
  await user.type(name, "Ana Other");
  expect(within(dialog).queryByText(/is already on your list/)).toBeNull();
  expect(within(dialog).getByRole("button", { name: "Add a person" })).toBeEnabled();
  expect(calls.some((c) => c.route === "POST people")).toBe(false);
});

test("a refusal from the server is said in the form, beside what was typed", async () => {
  const user = userEvent.setup();
  api([], {
    ...sided,
    "POST people": () => new Refuse(409, "That address is already Ana Person's."),
  });
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Hal Person");
  await user.type(within(dialog).getByLabelText("Email"), "ana@example.com");
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("That address is already Ana Person's.");
  // What was typed is still there.
  expect(within(dialog).getByLabelText("Email")).toHaveValue("ana@example.com");
});

test("a person who could not be saved stays in the form as Not saved, with the reason and Try again, and nothing typed is lost", async () => {
  const user = userEvent.setup();
  let fail = true;
  const calls = api([], { ...sided, "POST people": () => (fail ? new Refuse(500, "The app couldn't write to its folder.") : { id: "P-9" }) });
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Hal Person");
  await user.type(within(dialog).getByLabelText("Email"), "hal@example.com");
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  const note = await within(dialog).findByRole("alert");
  expect(note).toHaveTextContent("Not saved");
  expect(note).toHaveTextContent("“Hal Person” wasn't saved.");
  // A 500's own words are never shown (batch 15, S-0294): the wording sheet's plain lines say what happened.
  expect(note).not.toHaveTextContent("The app couldn't write to its folder.");
  expect(within(dialog).getByLabelText("Full name")).toHaveValue("Hal Person");
  expect(within(dialog).getByLabelText("Email")).toHaveValue("hal@example.com");
  fail = false;
  await user.click(within(note).getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST people")).toHaveLength(2));
});

test("a person with nothing besides their own life is asked who they are to you, and no side", async () => {
  const user = userEvent.setup();
  api([], {
    "GET setup/business": () => ({ business: false, name: "", personal: "PRJ-personal", sides: [], chosen: "personal" }),
    "GET projects": () => [project("PRJ-personal", "Personal")],
  });
  renderApp(<People />);
  const dialog = await openAdd(user);
  expect(within(dialog).queryByRole("group", { name: "Where they belong" })).toBeNull();
  expect(within(dialog).getByLabelText(/^Who they are to you/)).toBeInTheDocument();
  expect(within(dialog).getByLabelText("Email")).toBeInTheDocument();
});

test("a person whose record names no side opens ready to save, with their role in the form, and a save leaves their sides alone", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-2", "Pat Printer", { role: "Printer", sides: [], how_to_reach: { email: ["pat@example.com"] } })], { ...sided, "POST people/P-2": () => ({ ok: "P-2" }) });
  renderApp(<People />);
  const tr = (await screen.findByRole("link", { name: "Pat Printer" })).closest("tr")!;
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit person" });
  // What the record holds is in the form, behind "More details" opened for it; Save is not asked for a side the record never had.
  expect(within(dialog).getByLabelText(/^Role/)).toHaveValue("Printer");
  expect(within(dialog).getByText("More details").closest("details")).toHaveAttribute("open");
  const email = within(dialog).getByLabelText("Email");
  await user.clear(email);
  await user.type(email, "pat.new@example.com");
  const save = within(dialog).getByRole("button", { name: "Save" });
  expect(save).toBeEnabled();
  await user.click(save);
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-2")).toBe(true));
  const body = calls.find((c) => c.route === "POST people/P-2")!.body as Record<string, unknown>;
  expect(body).toMatchObject({ role: "Printer", how_to_reach: { email: ["pat.new@example.com"] } });
  expect(body).not.toHaveProperty("sides");
});

test("adding a person asks for the name, where they belong and how to reach them, and keeps the rest behind More details", async () => {
  const user = userEvent.setup();
  api([], sided);
  renderApp(<People />);
  const dialog = await openAdd(user);
  expect(within(dialog).getByText("More details").closest("details")).not.toHaveAttribute("open");
  expect(within(dialog).getByRole("group", { name: "Where they belong" })).toBeInTheDocument();
  expect(within(dialog).queryByText(/^\(/)).toBeNull();
});

// ---- important dates, who they are to you and roles already used (S-1102, S-1103) --------------------------------------

const pickFrom = async (user: ReturnType<typeof userEvent.setup>, scope: HTMLElement, name: string | RegExp, option: string) => {
  await user.click(within(scope).getByRole("combobox", { name }));
  await user.click(await screen.findByRole("option", { name: option }));
};
const onPersonal = (dates: S["SidePerson"]["dates"]) => ({
  side: "PRJ-personal",
  personal: true,
  addable: [],
  people: [{ id: "P-1", name: "Ana Person", roles: [], stance: null, org: null, org_name: null, team: null, team_name: null, why_they_matter: null, track_only: false, since: null, dates }],
});

test("S-1102: a person added on Personal gets a birthday from lists, saved on their personal side after they are created", async () => {
  const user = userEvent.setup();
  const calls = api([], { ...sided, "POST people": () => ({ id: "P-9" }), "POST sides/PRJ-personal/people/P-9": () => ({ changeset: "CS-7" }), "POST people/P-9/remove": () => ({ ok: "P-9" }) });
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Fay Person");
  expect(within(dialog).getByText("Important dates")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Add a date" }));
  await pickFrom(user, dialog, "Month of date 1", "March");
  await pickFrom(user, dialog, "Day of date 1", "14");
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST sides/PRJ-personal/people/P-9")).toBe(true));
  expect(calls.find((c) => c.route === "POST sides/PRJ-personal/people/P-9")!.body).toEqual({ dates: [{ name: "Birthday", month: 3, day: 14, year: null }] });
});

test("S-1102: when the dates fail to save the person is already made, a retry saves only the dates, and one Undo removes the person", async () => {
  const user = userEvent.setup();
  let tries = 0;
  const calls = api([], {
    ...sided,
    "POST people": () => ({ id: "P-9" }),
    "POST sides/PRJ-personal/people/P-9": () => (++tries === 1 ? new Refuse(500, "The dates could not be saved.") : { changeset: "CS-7" }),
    "POST people/P-9/remove": () => ({ ok: "P-9" }),
  });
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Fay Person");
  await user.click(within(dialog).getByRole("button", { name: "Add a date" }));
  await pickFrom(user, dialog, "Month of date 1", "March");
  await pickFrom(user, dialog, "Day of date 1", "14");
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(tries).toBe(1));
  await user.click(await within(dialog).findByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(tries).toBe(2));
  expect(calls.filter((c) => c.route === "POST people")).toHaveLength(1);
  expect(calls.filter((c) => c.route === "POST sides/PRJ-personal/people/P-9").map((c) => c.body)).toEqual([
    { dates: [{ name: "Birthday", month: 3, day: 14, year: null }] },
    { dates: [{ name: "Birthday", month: 3, day: 14, year: null }] },
  ]);
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-9/remove")).toBe(true));
});

test("S-1102: a work side has no dates section, and a date left half done is said and nothing is saved", async () => {
  const user = userEvent.setup();
  const calls = api([], { ...sided, "POST people": () => ({ id: "P-9" }) });
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Fay Person");
  await user.click(within(dialog).getByRole("button", { name: "Add a date" }));
  await pickFrom(user, dialog, "Month of date 1", "April");
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  expect(await within(dialog).findByText("Pick a name, a month and a day for date 1, or remove it.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST people")).toBe(false);
  const group = within(dialog).getByRole("group", { name: "Where they belong" });
  await user.click(within(group).getByRole("checkbox", { name: "Personal" }));
  await user.click(within(group).getByRole("checkbox", { name: "Shop" }));
  expect(within(dialog).queryByText("Important dates")).toBeNull();
});

test("S-1102: an edit shows the dates the person already has, and removing one is saved with Undo", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person", { sides: ["PRJ-personal"], side: "personal" })], {
    ...sided,
    "GET sides/PRJ-personal/people": () => onPersonal([{ name: "Birthday", month: 3, day: 14, year: null, next_on: "2027-03-14" }]),
    "POST sides/PRJ-personal/people/P-1": () => ({ changeset: "CS-8" }),
    "POST changesets/CS-8/undo": () => ({ restored: ["P-1"], skipped: [] }),
  });
  renderApp(<People />);
  const tr = (await screen.findByRole("link", { name: "Ana Person" })).closest("tr")!;
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit person" });
  await user.click(await within(dialog).findByRole("button", { name: "Remove date 1" }));
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST sides/PRJ-personal/people/P-1")?.body).toEqual({ dates: [] }));
  // Only the dates changed, so the person's own record is not written.
  expect(calls.some((c) => c.route === "POST people/P-1")).toBe(false);
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-8/undo")).toBe(true));
});

test("S-1103: who they are to you is a list with Other for their own words, and a relation saved as free text shows as Other with its words", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person", { sides: ["PRJ-personal"], side: "personal", relation: "my sister" })], { ...sided, "POST people/P-1": () => ({ ok: "P-1" }) });
  renderApp(<People />);
  const tr = (await screen.findByRole("link", { name: "Ana Person" })).closest("tr")!;
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit person" });
  expect(within(dialog).getByRole("combobox", { name: /^Who they are to you/ })).toHaveTextContent("Other…");
  expect(within(dialog).getByRole("textbox", { name: "Who they are to you, in your words" })).toHaveValue("my sister");
  await pickFrom(user, dialog, /^Who they are to you/, "Friend");
  expect(within(dialog).queryByRole("textbox", { name: "Who they are to you, in your words" })).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people/P-1")?.body).toMatchObject({ relation: "friend" }));
});

test("S-1103: a role is typed, and the roles already used on that side are offered to pick from", async () => {
  const user = userEvent.setup();
  const calls = api(
    [
      person("P-1", "Ana Person", { sides: ["PRJ-shop"], role: "Printer" }),
      person("P-2", "Ben Person", { sides: ["PRJ-shop"], role: "Editor" }),
      person("P-3", "Cal Person", { sides: ["PRJ-personal"], role: "Neighbor role" }),
    ],
    { ...sided, "POST people": () => ({ id: "P-9" }) },
  );
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Fay Person");
  await user.click(within(dialog).getByRole("checkbox", { name: "Shop" }));
  await user.click(within(dialog).getByRole("checkbox", { name: "Personal" }));
  await pickFrom(user, dialog, "Pick from roles already used", "Editor");
  expect(within(dialog).getByRole("textbox", { name: /^Role/ })).toHaveValue("Editor");
  // A role used only on another side is not offered here.
  await user.click(within(dialog).getByRole("combobox", { name: "Pick from roles already used" }));
  expect(screen.queryByRole("option", { name: "Neighbor role" })).toBeNull();
  await user.keyboard("{Escape}");
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people")?.body).toMatchObject({ role: "Editor" }));
});

// ---- the first name from the full name, and other names one to a box (S-1125) -----------------------------------------

test("S-1125: the first name is picked from the words of the full name, or typed under Another, and other names have a box each", async () => {
  const user = userEvent.setup();
  const calls = api([], { ...sided, "POST people": () => ({ id: "P-9" }) });
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Fay Marie Person");
  await user.click(within(dialog).getByText("More details"));
  // The first name offers each word of the full name; no typing into a box for a name already written.
  expect(within(dialog).queryByRole("textbox", { name: "First name, in your words" })).toBeNull();
  await pickFrom(user, dialog, "First name", "Marie");
  await user.click(within(dialog).getByRole("combobox", { name: "First name" }));
  expect(screen.getByRole("option", { name: "Fay" })).toBeInTheDocument();
  expect(screen.getByRole("option", { name: "Person" })).toBeInTheDocument();
  await user.keyboard("{Escape}");
  // Other names: one box each, no commas.
  await user.type(within(dialog).getByRole("textbox", { name: "Other names" }), "Fifi");
  await user.click(within(dialog).getByRole("button", { name: "Add another name" }));
  await user.type(within(dialog).getByRole("textbox", { name: "Other name 2" }), "F. Person");
  await user.click(within(dialog).getByRole("button", { name: "Add another name" }));
  await user.click(within(dialog).getByRole("button", { name: "Remove other name 3" }));
  expect(within(dialog).queryByRole("textbox", { name: "Other name 3" })).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people")?.body).toMatchObject({ first_name: "Marie", aliases: ["Fifi", "F. Person"] }));
});

test("S-1125: a saved first name that is not a word of the full name shows as Another with its words, and a saved list of names round-trips", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person", { sides: ["PRJ-personal"], side: "personal", first_name: "Nan", aliases: ["Annie", "A. P."] })], {
    ...sided,
    "POST people/P-1": () => ({ ok: "P-1" }),
  });
  renderApp(<People />);
  const tr = (await screen.findByRole("link", { name: "Ana Person" })).closest("tr")!;
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit person" });
  expect(within(dialog).getByRole("combobox", { name: "First name" })).toHaveTextContent("Another…");
  expect(within(dialog).getByRole("textbox", { name: "First name, in your words" })).toHaveValue("Nan");
  expect(within(dialog).getByRole("textbox", { name: "Other names" })).toHaveValue("Annie");
  expect(within(dialog).getByRole("textbox", { name: "Other name 2" })).toHaveValue("A. P.");
  // Nothing changed: nothing to save.
  expect(within(dialog).getByRole("button", { name: "Save" })).toBeEnabled();
  await pickFrom(user, dialog, "First name", "Ana");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people/P-1")?.body).toMatchObject({ first_name: "Ana", aliases: ["Annie", "A. P."] }));
});
