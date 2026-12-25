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
  // Beside sides People has one Add menu; with none it is the plain "Add a person" button.
  const button = (await screen.findAllByRole("button", { name: /^Add( a person)?$/ }))[0];
  await user.click(button);
  if (button.textContent === "Add") await user.click(await screen.findByRole("menuitem", { name: "Person" }));
  return screen.findByRole("dialog", { name: "Add a person" });
}

async function openEdit(user: ReturnType<typeof userEvent.setup>, name: string) {
  const tr = (await screen.findByRole("link", { name })).closest("tr")!;
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  return screen.findByRole("dialog", { name: "Edit person" });
}
const personalOf = (id: string, name: string) => ({ ...onPersonal([]), people: [{ ...onPersonal([]).people[0], id, name }] });

test("a person is added from their name and the sides ticked from the list, and nothing else is asked", async () => {
  const user = userEvent.setup();
  const calls = api([], { ...sided, "POST people": () => ({ id: "P-9" }) });
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Fay Person");
  const group = within(dialog).getByRole("group", { name: "Which sides do you know them from?" });
  // The side the screen is showing is ticked to begin with; here that is Personal.
  expect(within(group).getByRole("checkbox", { name: "Personal" })).toBeChecked();
  expect(within(group).getByRole("checkbox", { name: "Shop" })).not.toBeChecked();
  // The rest (who they are to you, their part, how to reach them, dates) is added on their page afterwards.
  for (const label of [/^Who they are to you/, /^Role/, "Email", "Phone", /^First name/]) expect(within(dialog).queryByLabelText(label)).toBeNull();
  expect(within(dialog).queryByText("More details")).toBeNull();
  expect(within(dialog).queryByText("Important dates")).toBeNull();
  await user.click(within(group).getByRole("checkbox", { name: "Shop" }));
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people")).toBe(true));
  expect(calls.find((c) => c.route === "POST people")!.body).toMatchObject({ full_name: "Fay Person", sides: ["PRJ-personal", "PRJ-shop"], how_to_reach: {}, first_name: null });
});

test("a second email or phone is added from a person's form with Add another, and a second one can be removed before saving", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Gil Person", { sides: ["PRJ-personal"], side: "personal", how_to_reach: { email: ["gil@example.com"] } })], { ...sided, "POST people/P-1": () => ({ ok: "P-1" }) });
  renderApp(<People />);
  const dialog = await openEdit(user, "Gil Person");
  await waitFor(() => expect(within(dialog).getByLabelText("Email")).toHaveValue("gil@example.com"));
  await user.click(within(dialog).getByRole("button", { name: "Add another email" }));
  await user.type(within(dialog).getByLabelText("Email 2"), "gil.home@example.net");
  await user.click(within(dialog).getByRole("button", { name: "Add another email" }));
  expect(within(dialog).getByLabelText("Email 3")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Remove email 3" }));
  expect(within(dialog).queryByLabelText("Email 3")).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-1")).toBe(true));
  expect(calls.find((c) => c.route === "POST people/P-1")!.body).toMatchObject({ how_to_reach: { email: ["gil@example.com", "gil.home@example.net"] } });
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

test("a save that changes only the name sends no contact details, so ones added on the page since the form opened stay", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person", { sides: ["PRJ-personal"], side: "personal", how_to_reach: { email: ["ana@example.com"] } })], {
    ...sided,
    "POST people/P-1": () => ({ ok: "P-1" }),
  });
  renderApp(<People />);
  const tr = (await screen.findByRole("link", { name: "Ana Person" })).closest("tr")!;
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit person" });
  await waitFor(() => expect(within(dialog).getByLabelText("Email")).toHaveValue("ana@example.com"));
  const name = within(dialog).getByLabelText("Full name");
  await user.clear(name);
  await user.type(name, "Ana Personne");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-1")).toBe(true));
  const body = calls.find((c) => c.route === "POST people/P-1")!.body as Record<string, unknown>;
  expect(body).toMatchObject({ full_name: "Ana Personne" });
  expect(body).not.toHaveProperty("how_to_reach");
  expect(body).not.toHaveProperty("aliases");
});

test("a name that is already on file is said while it is typed, and That's them puts what was typed on their entry", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person")], { ...sided, "POST people/P-1/add-details": () => ({ changeset: "CS-1" }) });
  renderApp(<People />);
  const dialog = await openAdd(user);
  const name = within(dialog).getByLabelText("Full name");
  await user.type(name, "ana person");
  expect(within(dialog).getByText(/^Ana Person.* is saved already\. Is that them\?$/)).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Add a person" })).toBeDisabled();
  await user.clear(name);
  await user.type(name, "Ana Other");
  expect(within(dialog).queryByText(/is saved already/)).toBeNull();
  expect(within(dialog).getByRole("button", { name: "Add a person" })).toBeEnabled();
  await user.clear(name);
  await user.type(name, "Ana Person");
  await user.click(within(dialog).getByRole("button", { name: "That's them" }));
  expect(await screen.findByText("Added to what you have about Ana Person")).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: "Add a person" })).toBeNull();
  expect(calls.some((c) => c.route === "POST people")).toBe(false);
});

test("someone else with the same name is added as such, and only after the person says so", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person")], { ...sided, "POST people": () => ({ id: "P-9" }) });
  renderApp(<People />);
  const dialog = await openAdd(user);
  await user.type(within(dialog).getByLabelText("Full name"), "Ana Person");
  await user.click(within(dialog).getByRole("button", { name: "Someone else with the same name" }));
  expect(within(dialog).getByText("This will be someone else named Ana Person.")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people")?.body).toMatchObject({ full_name: "Ana Person", distinct: true }));
});

test("one of two people with the same name can be edited without being asked about the other", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person"), person("P-2", "Bo Person"), person("P-3", "Bo Person", { role: "Driver" })], { ...sided, "POST people/P-1": () => ({ ok: "P-1" }) });
  renderApp(<People />);
  const dialog = await openEdit(user, "Ana Person");
  const name = within(dialog).getByLabelText("Full name");
  expect(within(dialog).queryByText(/is saved already/)).toBeNull();
  // A changed name that someone has is asked about, with no "That's them": two saved entries are joined from their page.
  await user.clear(name);
  await user.type(name, "Bo Person");
  expect(within(dialog).queryByRole("button", { name: "That's them" })).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Someone else with the same name" }));
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people/P-1")?.body).toMatchObject({ full_name: "Bo Person", distinct: true }));
});

test("a refusal from the server is said in the form, beside what was typed", async () => {
  const user = userEvent.setup();
  api([person("P-1", "Hal Person", { sides: ["PRJ-personal"], side: "personal" })], {
    ...sided,
    "POST people/P-1": () => new Refuse(409, "That address is already Ana Person's."),
  });
  renderApp(<People />);
  const dialog = await openEdit(user, "Hal Person");
  await user.type(within(dialog).getByLabelText("Email"), "ana@example.com");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("That address is already Ana Person's.");
  // What was typed is still there.
  expect(within(dialog).getByLabelText("Email")).toHaveValue("ana@example.com");
});

test("a person who could not be saved stays in the form as Not saved, with the reason and Try again, and nothing typed is lost", async () => {
  const user = userEvent.setup();
  let fail = true;
  const calls = api([person("P-1", "Hal Person", { sides: ["PRJ-personal"], side: "personal" })], { ...sided, "POST people/P-1": () => (fail ? new Refuse(500, "The app couldn't write to its folder.") : { ok: "P-1" }) });
  renderApp(<People />);
  const dialog = await openEdit(user, "Hal Person");
  await user.type(within(dialog).getByLabelText("Email"), "hal@example.com");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  const note = await within(dialog).findByRole("alert");
  expect(note).toHaveTextContent("Not saved");
  expect(note).toHaveTextContent("“Hal Person” wasn't saved.");
  // A 500's own words are never shown (batch 15, S-0294): the wording sheet's plain lines say what happened.
  expect(note).not.toHaveTextContent("The app couldn't write to its folder.");
  expect(within(dialog).getByLabelText("Full name")).toHaveValue("Hal Person");
  expect(within(dialog).getByLabelText("Email")).toHaveValue("hal@example.com");
  fail = false;
  await user.click(within(note).getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST people/P-1")).toHaveLength(2));
});

test("a person with nothing besides their own life is asked for the name only, and no side", async () => {
  const user = userEvent.setup();
  api([], {
    "GET setup/business": () => ({ business: false, name: "", personal: "PRJ-personal", sides: [], chosen: "personal" }),
    "GET projects": () => [project("PRJ-personal", "Personal")],
  });
  renderApp(<People />);
  await user.click((await screen.findAllByRole("button", { name: "Add a person" }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "Add a person" });
  await waitFor(() => expect(within(dialog).queryByRole("group", { name: "Which sides do you know them from?" })).toBeNull());
  expect(within(dialog).queryByLabelText(/^Who they are to you/)).toBeNull();
  expect(within(dialog).queryByLabelText("Email")).toBeNull();
  expect(within(dialog).getByLabelText("Full name")).toBeInTheDocument();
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
  expect(body).toMatchObject({ how_to_reach: { email: ["pat.new@example.com"] } });
  // The role was shown and left as it was, so the save leaves it out and the record keeps it; the sides likewise.
  expect(body).not.toHaveProperty("role");
  expect(body).not.toHaveProperty("sides");
});

test("adding a person asks for the name and where they belong, and has no More details", async () => {
  const user = userEvent.setup();
  api([], sided);
  renderApp(<People />);
  const dialog = await openAdd(user);
  expect(within(dialog).queryByText("More details")).toBeNull();
  expect(within(dialog).getByRole("group", { name: "Which sides do you know them from?" })).toBeInTheDocument();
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

test("S-1102: a person on Personal gets a birthday from lists, saved on their personal side", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Fay Person", { sides: ["PRJ-personal"], side: "personal" })], {
    ...sided,
    "GET sides/PRJ-personal/people": () => personalOf("P-1", "Fay Person"),
    "POST people/P-1": () => ({ ok: "P-1", changeset: "CS-7" }),
  });
  renderApp(<People />);
  const dialog = await openEdit(user, "Fay Person");
  expect(await within(dialog).findByText("Important dates")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Add a date" }));
  await pickFrom(user, dialog, "Month of date 1", "March");
  await pickFrom(user, dialog, "Day of date 1", "14");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-1")).toBe(true));
  expect(calls.find((c) => c.route === "POST people/P-1")!.body).toEqual({ dates: [{ name: "Birthday", month: 3, day: 14, year: null }], read_version: 1 });
});

test("S-1102: when the dates fail to save the form says so, and a retry saves only the dates", async () => {
  const user = userEvent.setup();
  let tries = 0;
  const calls = api([person("P-1", "Fay Person", { sides: ["PRJ-personal"], side: "personal" })], {
    ...sided,
    "GET sides/PRJ-personal/people": () => personalOf("P-1", "Fay Person"),
    "POST people/P-1": () => (++tries === 1 ? new Refuse(500, "The dates could not be saved.") : { ok: "P-1", changeset: "CS-7" }),
  });
  renderApp(<People />);
  const dialog = await openEdit(user, "Fay Person");
  await user.click(await within(dialog).findByRole("button", { name: "Add a date" }));
  await pickFrom(user, dialog, "Month of date 1", "March");
  await pickFrom(user, dialog, "Day of date 1", "14");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(tries).toBe(1));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Not saved");
  await user.click(within(dialog).getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(tries).toBe(2));
  expect(calls.filter((c) => c.route === "POST people/P-1").map((c) => Object.keys(c.body as object))).toEqual([["dates", "read_version"], ["dates", "read_version"]]);
});

test("S-1102: a work side has no dates section, and a date left half done is said and nothing is saved", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Fay Person", { sides: ["PRJ-personal"], side: "personal" })], {
    ...sided,
    "GET sides/PRJ-personal/people": () => personalOf("P-1", "Fay Person"),
    "POST people/P-1": () => ({ ok: "P-1" }),
  });
  renderApp(<People />);
  const dialog = await openEdit(user, "Fay Person");
  await user.click(await within(dialog).findByRole("button", { name: "Add a date" }));
  await pickFrom(user, dialog, "Month of date 1", "April");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  expect(await within(dialog).findByText("Pick a name, a month and a day for date 1, or remove it.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST people/P-1")).toBe(false);
  const group = within(dialog).getByRole("group", { name: "Which sides do you know them from?" });
  await user.click(within(group).getByRole("checkbox", { name: "Personal" }));
  await user.click(within(group).getByRole("checkbox", { name: "Shop" }));
  expect(within(dialog).queryByText("Important dates")).toBeNull();
});

test("S-1102: an edit shows the dates the person already has, and removing one is saved with Undo", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person", { sides: ["PRJ-personal"], side: "personal" })], {
    ...sided,
    "GET sides/PRJ-personal/people": () => onPersonal([{ name: "Birthday", month: 3, day: 14, year: null, next_on: "2027-03-14" }]),
    "POST people/P-1": () => ({ ok: "P-1", changeset: "CS-8" }),
    "POST changesets/CS-8/undo": () => ({ restored: ["P-1"], skipped: [] }),
  });
  renderApp(<People />);
  const tr = (await screen.findByRole("link", { name: "Ana Person" })).closest("tr")!;
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const dialog = await screen.findByRole("dialog", { name: "Edit person" });
  await user.click(await within(dialog).findByRole("button", { name: "Remove this date" }));
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people/P-1")?.body).toEqual({ dates: [], read_version: 1 }));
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
      person("P-4", "Fay Person", { sides: ["PRJ-shop"] }),
    ],
    { ...sided, "POST people/P-4": () => ({ ok: "P-4" }) },
  );
  renderApp(<People />);
  const dialog = await openEdit(user, "Fay Person");
  await user.click(within(dialog).getByText("More details"));
  await pickFrom(user, dialog, "Pick from roles already used", "Editor");
  expect(within(dialog).getByRole("textbox", { name: /^Role/ })).toHaveValue("Editor");
  // A role used only on another side is not offered here.
  await user.click(within(dialog).getByRole("combobox", { name: "Pick from roles already used" }));
  expect(screen.queryByRole("option", { name: "Neighbor role" })).toBeNull();
  await user.keyboard("{Escape}");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people/P-4")?.body).toMatchObject({ role: "Editor" }));
});

// A role typed while the sides are ticked goes to the side of work, and the form asks which when there are two (S-2151).
const twoJobs = {
  "GET setup/business": () => ({
    business: true,
    name: "Shop",
    personal: "PRJ-personal",
    sides: [
      { project: "PRJ-shop", name: "Shop", kind: "business" },
      { project: "PRJ-press", name: "Press", kind: "job" },
    ],
    chosen: "both",
  }),
  "GET projects": () => [project("PRJ-personal", "Personal"), project("PRJ-shop", "Shop"), project("PRJ-press", "Press")],
};

test("S-2151: with one side of work ticked a role is saved without asking which side it is for", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Fay Person", { sides: ["PRJ-personal"] })], { ...twoJobs, "POST people/P-1": () => ({ ok: "P-1" }) });
  renderApp(<People />);
  const dialog = await openEdit(user, "Fay Person");
  await user.click(within(dialog).getByRole("checkbox", { name: "Shop" }));
  await user.click(within(dialog).getByText("More details"));
  await user.type(within(dialog).getByRole("textbox", { name: /^Role/ }), "Editor");
  expect(within(dialog).queryByRole("combobox", { name: "Which side are the role and organization for?" })).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-1")).toBe(true));
  const body = calls.find((c) => c.route === "POST people/P-1")!.body as Record<string, unknown>;
  expect(body).toMatchObject({ role: "Editor", sides: ["PRJ-personal", "PRJ-shop"] });
  expect(body).not.toHaveProperty("part_side");
});

test("S-2151: with two sides of work ticked the form asks which one a typed role is for before it saves", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Fay Person", { sides: ["PRJ-shop"] })], { ...twoJobs, "POST people/P-1": () => ({ ok: "P-1" }) });
  renderApp(<People />);
  const dialog = await openEdit(user, "Fay Person");
  await user.click(within(dialog).getByRole("checkbox", { name: "Press" }));
  const which = "Which side are the role and organization for?";
  // Nothing was typed that needs a side, so nothing is asked.
  expect(within(dialog).queryByRole("combobox", { name: which })).toBeNull();
  await user.click(within(dialog).getByText("More details"));
  await user.type(within(dialog).getByRole("textbox", { name: /^Role/ }), "Editor");
  expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();
  expect(within(dialog).getByText("Choose which side the role and organization are for first.")).toBeInTheDocument();
  await pickFrom(user, dialog, which, "Press");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people/P-1")?.body).toMatchObject({ role: "Editor", sides: ["PRJ-shop", "PRJ-press"], part_side: "PRJ-press" }));
});

test("S-2151: someone moved from one side of work to another takes the role the form shows with them", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Fay Person", { sides: ["PRJ-shop"], role: "Editor" })], { ...twoJobs, "POST people/P-1": () => ({ ok: "P-1" }) });
  renderApp(<People />);
  const dialog = await openEdit(user, "Fay Person");
  await user.click(within(dialog).getByRole("checkbox", { name: "Press" }));
  await user.click(within(dialog).getByRole("checkbox", { name: "Shop" }));
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people/P-1")?.body).toMatchObject({ role: "Editor", sides: ["PRJ-press"] }));
});

test("S-1125: the first name starts as the first word of the full name and can be changed, and other names have a box each", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Fay Marie Person", { sides: ["PRJ-personal"], side: "personal" })], { ...sided, "POST people/P-1": () => ({ ok: "P-1" }) });
  renderApp(<People />);
  const dialog = await openEdit(user, "Fay Marie Person");
  await user.click(within(dialog).getByText("More details"));
  // The first name is a box that already says the first word, never a list to pick from.
  const first = within(dialog).getByRole("textbox", { name: "First name" });
  expect(first).toHaveValue("Fay");
  await user.clear(first);
  await user.type(first, "Marie");
  // Other names: one box each, no commas.
  await user.type(within(dialog).getByRole("textbox", { name: "Other names" }), "Fifi");
  await user.click(within(dialog).getByRole("button", { name: "Add another name" }));
  await user.type(within(dialog).getByRole("textbox", { name: "Other name 2" }), "F. Person");
  await user.click(within(dialog).getByRole("button", { name: "Add another name" }));
  await user.click(within(dialog).getByRole("button", { name: "Remove other name 3" }));
  expect(within(dialog).queryByRole("textbox", { name: "Other name 3" })).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people/P-1")?.body).toMatchObject({ first_name: "Marie", aliases: ["Fifi", "F. Person"] }));
});

test("S-1125: a first name left as the first word is not saved as one, so it follows the name", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Fay Person", { sides: ["PRJ-personal"], side: "personal" })], { ...sided, "POST people/P-1": () => ({ ok: "P-1" }) });
  renderApp(<People />);
  const dialog = await openEdit(user, "Fay Person");
  const name = within(dialog).getByLabelText("Full name");
  await user.clear(name);
  await user.type(name, "Kit Person");
  await user.click(within(dialog).getByText("More details"));
  expect(within(dialog).getByRole("textbox", { name: "First name" })).toHaveValue("Kit");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people/P-1")?.body).toMatchObject({ full_name: "Kit Person" }));
  // The record holds no first name and none was typed, so none is sent and the greeting follows the new name.
  expect(calls.find((c) => c.route === "POST people/P-1")!.body).not.toHaveProperty("first_name");
});

test("S-1125: a saved first name that is not a word of the full name shows in the box, and a saved list of names round-trips", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person", { sides: ["PRJ-personal"], side: "personal", first_name: "Nan", aliases: ["Annie", "A. P."] })], {
    ...sided,
    "POST people/P-1": () => ({ ok: "P-1" }),
  });
  renderApp(<People />);
  const dialog = await openEdit(user, "Ana Person");
  expect(within(dialog).getByRole("textbox", { name: "First name" })).toHaveValue("Nan");
  expect(within(dialog).getByRole("textbox", { name: "Other names" })).toHaveValue("Annie");
  expect(within(dialog).getByRole("textbox", { name: "Other name 2" })).toHaveValue("A. P.");
  // Nothing changed: nothing to save.
  expect(within(dialog).getByRole("button", { name: "Save" })).toBeEnabled();
  await user.clear(within(dialog).getByRole("textbox", { name: "First name" }));
  await user.type(within(dialog).getByRole("textbox", { name: "First name" }), "Annabel");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people/P-1")?.body).toMatchObject({ first_name: "Annabel" }));
  // The names were shown and left as they were, so the save leaves them out and the record keeps them.
  expect(calls.find((c) => c.route === "POST people/P-1")!.body).not.toHaveProperty("aliases");
});
