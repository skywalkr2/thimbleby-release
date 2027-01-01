import "@testing-library/jest-dom/vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { org, person, project } from "../lib/records-fixtures";
import { Refuse, chooseAdd, fakeApi, renderApp, type Routes, snapshotOf } from "../test-utils";
import { FILTER_BAR_MIN, setFilterBarMin } from "../lib/filterbar";
import { People } from "./People";

const firstOrg = org("ORG-1", "Org one", 2);
const secondOrg = org("ORG-2", "Org two", 0);

function api(people: S["PersonView"][], extra: Routes = {}) {
  return fakeApi({
    "GET people": () => people,
    "GET organizations": () => [firstOrg, secondOrg],
    ...extra,
  });
}

const row = async (name: string) => (await screen.findByRole("link", { name })).closest("tr")!;
const undoToast = async (user: ReturnType<typeof userEvent.setup>) => user.click(await screen.findByRole("button", { name: "Undo" }));

/** Opens a person's form in its drawer, from the row's menu. */
async function edit(user: ReturnType<typeof userEvent.setup>, name: string) {
  const tr = await row(name);
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  return screen.findByRole("dialog", { name: "Edit person" });
}

test("people are a table of Name, Role, Open items, Waiting on them and Last contact, with the menu at the end and the name linking to the page (S-0745)", async () => {
  api([
    person("P-1", "Ana Person", { role: "Editor", org: firstOrg.id, org_name: firstOrg.name, open_items: 4, waiting_on_them: 2, waiting_days: 44, last_contact: "2026-10-08", how_to_reach: { email: ["ana@example.com"] } }),
    person("P-2", "Ben Person"),
  ]);
  renderApp(<People />);
  const tr = await row("Ana Person");
  const heads = Array.from(document.querySelectorAll("thead th")).map((th) => th.textContent?.trim());
  expect(heads).toEqual(expect.arrayContaining(["Name", "Role", "Open items", "Waiting on them", "Last contact"]));
  expect(within(tr).getByRole("link", { name: "Ana Person" }).getAttribute("href")).toMatch(/#records\/person\/P-1$/);
  expect(tr).toHaveTextContent("Editor");
  expect(tr).toHaveTextContent("4");
  // The waiting age is the row's warning pill, in words, never a bare number.
  const pill = within(tr).getByText("Waiting 44 days");
  expect(pill.closest("[data-tone]")).toHaveAttribute("data-tone", "warn");
  expect(tr).not.toHaveTextContent("Org one");
  expect(tr).not.toHaveTextContent(firstOrg.id);
  expect(tr).not.toHaveTextContent("ana@example.com");
  // The menu is the row's last cell, beside the content.
  expect(tr.querySelector("td:last-child")?.querySelector("button")).not.toBeNull();
  const bare = await row("Ben Person");
  expect(within(bare).queryByText(/Waiting/)).toBeNull();
  // An empty count says 0, never a blank cell; no other number (an id, an age) is in the row.
  expect(bare).toHaveTextContent("0");
  expect(bare).not.toHaveTextContent(/[1-9]/);
});

test("a person waited on with no known age says how many things wait, and with nothing waiting the column is not drawn", async () => {
  api([person("P-1", "Ana Person", { waiting_on_them: 3, waiting_days: null })]);
  renderApp(<People />);
  expect(within(await row("Ana Person")).getByText("3 things waiting on them")).toBeInTheDocument();
  document.body.innerHTML = "";
  api([person("P-1", "Ana Person")]);
  renderApp(<People />);
  await row("Ana Person");
  expect(Array.from(document.querySelectorAll("thead th")).map((th) => th.textContent?.trim())).not.toContain("Waiting on them");
});

test("the person themselves is first and tagged, and someone who left or is only watched is tagged, with no Active tag on anyone", async () => {
  api([
    person("P-2", "Ben Person", { status: "left" }),
    person("P-1", "Zed Me", { is_pm: true }),
    person("P-3", "Cal Person", { track_only: true }),
    person("P-4", "Dee Person"),
  ]);
  renderApp(<People />);
  await row("Zed Me");
  const names = screen.getAllByRole("link").filter((a) => a.getAttribute("href")?.includes("records/person")).map((a) => a.textContent);
  expect(names).toEqual(["Zed Me", "Ben Person", "Cal Person", "Dee Person"]);
  expect(within(await row("Zed Me")).getByText("You")).toBeInTheDocument();
  expect(within(await row("Ben Person")).getByText("Left")).toBeInTheDocument();
  expect(within(await row("Cal Person")).getByText("Only watching")).toBeInTheDocument();
  expect(screen.queryByText("Active")).toBeNull();
});

test("the organization filter narrows the list to people who work for it, or for none", async () => {
  const user = userEvent.setup();
  api([person("P-1", "Ana Person", { org: firstOrg.id, org_name: firstOrg.name }), person("P-2", "Ben Person")]);
  renderApp(<People />);
  await row("Ana Person");
  const filter = screen.getByRole("combobox", { name: "Organization" });
  await user.selectOptions(filter, firstOrg.id);
  expect(screen.queryByRole("link", { name: "Ben Person" })).toBeNull();
  expect(screen.getByRole("link", { name: "Ana Person" })).toBeInTheDocument();
  await user.selectOptions(filter, secondOrg.id);
  expect(await screen.findByText("No one works for that organization on file.")).toBeInTheDocument();
  await user.selectOptions(filter, "No organization");
  expect(screen.getByRole("link", { name: "Ben Person" })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Ana Person" })).toBeNull();
});

test("the organization filter is offered only when there are two organizations or more: with one it has nothing to choose", async () => {
  api([person("P-1", "Ana Person", { org: firstOrg.id, org_name: firstOrg.name }), person("P-2", "Ben Person")], { "GET organizations": () => [firstOrg] });
  renderApp(<People />);
  await row("Ana Person");
  expect(screen.queryByRole("combobox", { name: "Organization" })).toBeNull();
});

test("a row opens its detail with what is known, never zero, and a link to the page", async () => {
  const user = userEvent.setup();
  api([person("P-1", "Ana Person", { role: "Editor", org: firstOrg.id, org_name: firstOrg.name, aliases: ["Anita"], open_items: 1, how_to_reach: { phone: ["555-0100"] } })]);
  renderApp(<People />);
  const tr = await row("Ana Person");
  await user.click(within(tr).getByText(/Editor/));
  const detail = await screen.findByRole("dialog", { name: "Ana Person" });
  expect(within(detail).getByText("Editor")).toBeInTheDocument();
  expect(within(detail).getByText("Anita")).toBeInTheDocument();
  expect(within(detail).getByText("phone: 555-0100")).toBeInTheDocument();
  expect(within(detail).getByText("1 open item")).toBeInTheDocument();
  expect(within(detail).queryByText(/Last contact/)).not.toBeInTheDocument();
  expect(within(detail).queryByText(/Waiting on them/)).not.toBeInTheDocument();
  expect(within(detail).getByRole("link", { name: "Open Ana Person's page" }).getAttribute("href")).toMatch(/#records\/person\/P-1$/);
});

test("adding a person opens a drawer with the cursor in the name, and the form is not inside any row", async () => {
  const user = userEvent.setup();
  const calls = api([], { "POST people": () => ({ id: "P-9" }), "POST people/P-9/remove": () => ({ ok: "P-9" }) });
  renderApp(<People />);
  await user.click((await screen.findAllByRole("button", { name: "Add a person" }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "Add a person" });
  await waitFor(() => expect(within(dialog).getByRole("textbox", { name: "Full name" })).toHaveFocus());
  expect(within(dialog).getByRole("button", { name: "Add a person" })).toBeDisabled();
  await user.type(within(dialog).getByRole("textbox", { name: "Full name" }), "New Person");
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people")?.body).toMatchObject({ full_name: "New Person", first_name: null, role: null, org: null, aliases: [] }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add a person" })).toBeNull());
  await undoToast(user);
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-9/remove")).toBe(true));
});

test("the person form chooses the organization by name and sends its id; undo puts the old id back", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person", { org: firstOrg.id, org_name: firstOrg.name })], { "POST people/P-1": () => ({ ok: "P-1", changeset: "CS-1" }), "POST changesets/CS-1/undo": () => ({ restored: ["P-1"], skipped: [] }) });
  renderApp(<People />);
  const dialog = await edit(user, "Ana Person");
  const select = within(dialog).getByRole("combobox", { name: /Organization/ });
  await waitFor(() => expect(select).toHaveValue(firstOrg.id));
  expect(within(await snapshotOf(select)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Not set", "Org one", "Org two", "Add an organization…"]);
  await user.selectOptions(select, secondOrg.id);
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-1")).toBe(true));
  expect(calls.find((c) => c.route === "POST people/P-1")!.body).toMatchObject({ org: secondOrg.id });
  await undoToast(user);
  // Undo takes that change back whole, so what changed on them since is left alone.
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("adding an organization from a person's form posts it, selects it, and sends its id with the person", async () => {
  const user = userEvent.setup();
  let made = false;
  const calls = api([person("P-1", "Ana Person")], {
    "GET organizations": () => (made ? [firstOrg, secondOrg, org("ORG-3", "Org three")] : [firstOrg, secondOrg]),
    "POST organizations": () => {
      made = true;
      return { id: "ORG-3" };
    },
    "POST people/P-1": () => ({ ok: "P-1" }),
  });
  renderApp(<People />);
  const dialog = await edit(user, "Ana Person");
  await user.selectOptions(within(dialog).getByRole("combobox", { name: /Organization/ }), "Add an organization…");
  await user.type(within(dialog).getByRole("textbox", { name: "Name of the new organization" }), "Org three{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST organizations")?.body).toMatchObject({ name: "Org three" }));
  await waitFor(() => expect(within(dialog).getByRole("combobox", { name: /Organization/ })).toHaveValue("ORG-3"));
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-1")).toBe(true));
  expect(calls.find((c) => c.route === "POST people/P-1")!.body).toMatchObject({ org: "ORG-3" });
});

test("Escape cancels the new organization field without closing the form", async () => {
  const user = userEvent.setup();
  const calls = api([person("P-1", "Ana Person")]);
  renderApp(<People />);
  const dialog = await edit(user, "Ana Person");
  await user.selectOptions(within(dialog).getByRole("combobox", { name: /Organization/ }), "Add an organization…");
  await user.type(within(dialog).getByRole("textbox", { name: "Name of the new organization" }), "Nope{Escape}");
  expect(within(dialog).queryByRole("textbox", { name: "Name of the new organization" })).toBeNull();
  expect(screen.getByRole("dialog", { name: "Edit person" })).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST organizations")).toBe(false);
});

test("marking someone as left and removing them act at once, each with Undo", async () => {
  const user = userEvent.setup();
  // Someone from a side of work can have left; a friend or a relative can't (the next test).
  const calls = api([person("P-1", "Ana Person", { org: firstOrg.id, org_name: firstOrg.name })], {
    "POST people/P-1": () => ({ ok: "P-1" }),
    "POST people/P-1/remove": () => ({ ok: "P-1" }),
    "POST people/P-1/restore": () => ({ ok: "P-1" }),
  });
  renderApp(<People />);
  const tr = await row("Ana Person");
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Mark as left" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST people/P-1")?.body).toEqual({ status: "left" }));
  await undoToast(user);
  await waitFor(() => expect(calls.filter((c) => c.route === "POST people/P-1")[1].body).toEqual({ status: "active" }));
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-1/remove")).toBe(true));
  await undoToast(user);
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/P-1/restore")).toBe(true));
});

test("someone from the person's own life is never offered Mark as left, but can be removed", async () => {
  const user = userEvent.setup();
  api([person("P-1", "Fay Person", { relation: "my sister", side: "personal" })]);
  renderApp(<People />);
  const tr = await row("Fay Person");
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  expect(await screen.findByRole("menuitem", { name: "Remove" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Mark as left" })).toBeNull();
});

test("the person themselves can be edited but not marked as left or removed", async () => {
  const user = userEvent.setup();
  api([person("P-1", "Zed Me", { is_pm: true })]);
  renderApp(<People />);
  const tr = await row("Zed Me");
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  expect(await screen.findByRole("menuitem", { name: "Edit" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Remove" })).toBeNull();
  expect(screen.queryByRole("menuitem", { name: "Mark as left" })).toBeNull();
});

// ---- organizations -------------------------------------------------------------------------------------------------

test("the organizations section has one row each with how many people work there", async () => {
  api([]);
  renderApp(<People />);
  const section = await screen.findByRole("region", { name: "Organizations" });
  await within(section).findByRole("table");
  const rows = [...section.querySelectorAll<HTMLElement>("tr[data-row]")];
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent("Org one");
  expect(rows[0]).toHaveTextContent("2");
  expect(rows[1]).toHaveTextContent("Org two");
  expect(rows[1]).toHaveTextContent("0");
  expect(rows[1]).not.toHaveTextContent(/[1-9]/);
  expect(section).not.toHaveTextContent("ORG-1");
});

test("an organization that is the person's own business says so and cannot be removed while it is one of their sides", async () => {
  const user = userEvent.setup();
  api([], { "GET organizations": () => [{ ...firstOrg, people: 0, side: "PRJ-7", side_kind: "business" }, secondOrg] });
  renderApp(<People />);
  const section = await screen.findByRole("region", { name: "Organizations" });
  await within(section).findByRole("table");
  const rows = [...section.querySelectorAll<HTMLElement>("tr[data-row]")];
  expect(rows[0]).toHaveTextContent("Your business");
  expect(rows[1]).not.toHaveTextContent("Your");
  await user.click(within(rows[0]).getByRole("button", { name: /More actions for/ }));
  expect(await screen.findByRole("menuitem", { name: "Remove" })).toHaveAttribute("aria-disabled", "true");
});

test("an organization is added in a drawer and undo removes it", async () => {
  const user = userEvent.setup();
  const calls = api([], { "POST organizations": () => ({ id: "ORG-3" }), "POST organizations/ORG-3/remove": () => ({ ok: "ORG-3" }) });
  renderApp(<People />);
  await chooseAdd(user, "Organization");
  const dialog = await screen.findByRole("dialog", { name: "Add an organization" });
  await waitFor(() => expect(within(dialog).getByLabelText("Organization name")).toHaveFocus());
  await user.type(within(dialog).getByLabelText("Organization name"), "Org three");
  await user.click(within(dialog).getByRole("button", { name: "Add an organization" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST organizations")?.body).toMatchObject({ name: "Org three" }));
  await undoToast(user);
  await waitFor(() => expect(calls.some((c) => c.route === "POST organizations/ORG-3/remove")).toBe(true));
});

test("an organization is renamed in a drawer, and undo renames it back", async () => {
  const user = userEvent.setup();
  const calls = api([], { "POST organizations/ORG-2": () => ({ ok: "ORG-2", changeset: "CS-1" }), "POST changesets/CS-1/undo": () => ({ restored: ["ORG-2"], skipped: [] }) });
  renderApp(<People />);
  const item = (await screen.findByText("Org two")).closest("tr")!;
  await user.click(within(item).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Rename" }));
  const dialog = await screen.findByRole("dialog", { name: "Rename organization" });
  const field = within(dialog).getByRole("textbox", { name: "Organization name" });
  expect(field).toHaveValue("Org two");
  await user.clear(field);
  await user.type(field, "Org second");
  await user.click(within(dialog).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST organizations/ORG-2")).toBe(true));
  expect(calls.find((c) => c.route === "POST organizations/ORG-2")!.body).toEqual({ name: "Org second", distinct: false, read_version: 1 });
  await undoToast(user);
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
  expect(calls.filter((c) => c.route === "POST organizations/ORG-2")).toHaveLength(1);
});

test("an organization people still work for can't be removed, and the menu says why", async () => {
  const user = userEvent.setup();
  const calls = api([]);
  renderApp(<People />);
  const item = (await screen.findByText("Org one")).closest("tr")!;
  await user.click(within(item).getByRole("button", { name: /More actions for/ }));
  const remove = await screen.findByRole("menuitem", { name: "Remove" });
  expect(remove).toHaveAttribute("aria-disabled", "true");
  expect(remove).toHaveTextContent("Change the organization for its remaining contacts before removing it.");
  await user.click(remove);
  expect(calls.some((c) => c.route.endsWith("/remove"))).toBe(false);
});

test("removing an organization acts at once, undo restores it, and a refusal's own words are shown", async () => {
  const user = userEvent.setup();
  let refuse = false;
  const calls = api([], {
    "POST organizations/ORG-2/remove": () => (refuse ? new Refuse(409, "Two people still work for it.") : { ok: "ORG-2" }),
    "POST organizations/ORG-2/restore": () => ({ ok: "ORG-2" }),
  });
  renderApp(<People />);
  const item = (await screen.findByText("Org two")).closest("tr")!;
  await user.click(within(item).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST organizations/ORG-2/remove")).toBe(true));
  await undoToast(user);
  await waitFor(() => expect(calls.some((c) => c.route === "POST organizations/ORG-2/restore")).toBe(true));
  refuse = true;
  await user.click(within(item).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  expect(await screen.findByText(/Two people still work for it\./)).toBeInTheDocument();
});

// ---- a person with no side besides Personal (design 6.32, 7.8) --------------------------------------------------------

const justMe = {
  "GET setup/business": () => ({ business: false, name: null, personal: "PRJ-personal", sides: [], chosen: "me" }),
  "GET projects": () => [project("PRJ-personal", "Personal")],
};

test("with no side besides Personal people have Name and Who they are, with no Role and no Organization", async () => {
  api(
    [person("P-1", "Ana Person", { relation: "my sister", role: "Editor", org: firstOrg.id, org_name: firstOrg.name, how_to_reach: { email: ["ana@example.com"] } }), person("P-2", "Ben Person")],
    { ...justMe, "GET organizations": () => [] },
  );
  renderApp(<People />);
  const tr = await row("Ana Person");
  await waitFor(() => expect(screen.queryByRole("combobox", { name: "Organization" })).toBeNull());
  expect(tr).toHaveTextContent("your sister");
  expect(Array.from(document.querySelectorAll("thead th")).map((th) => th.textContent?.trim())).toContain("Who they are");
  expect(tr).not.toHaveTextContent("Editor");
  expect(tr).not.toHaveTextContent(firstOrg.name);
  expect(screen.queryByRole("combobox", { name: "Organization" })).toBeNull();
});

const fernhouse = { ...org("ORG-5", "Fernhouse Seeds", 0), addresses: ["orders@fernhouse.example"], open_items: 1, last_contact: "2026-10-08" };

test("with no side besides Personal the companies you deal with are listed under your people, and with none there is no list", async () => {
  let listed: S["OrganizationView"][] = [];
  api([person("P-1", "Ana Person")], { ...justMe, "GET organizations": () => listed });
  const { unmount } = renderApp(<People />);
  await row("Ana Person");
  await waitFor(() => expect(screen.queryByRole("region", { name: /Organizations|Companies/ })).toBeNull());
  unmount();
  listed = [fernhouse];
  renderApp(<People />);
  const link = await screen.findByRole("link", { name: "Fernhouse Seeds" });
  const line = link.closest("tr")!;
  expect(line).toHaveTextContent("orders@fernhouse.example");
  expect(within(line.closest("table")!).queryByRole("columnheader", { name: "Yours" })).toBeNull();
});

test("a company you deal with says its address, what is open with it and when you last wrote, and can go though people stand under it", async () => {
  const user = userEvent.setup();
  const calls = api([], { "GET organizations": () => [{ ...fernhouse, people: 2, can_go: true }], "POST organizations/ORG-5/remove": () => ({ ok: "ORG-5" }) });
  renderApp(<People />);
  const line = (await screen.findByRole("link", { name: "Fernhouse Seeds" })).closest("tr")!;
  expect(line).toHaveTextContent("orders@fernhouse.example");
  const headers = [...line.closest("table")!.querySelectorAll("thead th")].map((th) => th.textContent?.trim());
  expect(headers).toEqual(expect.arrayContaining(["Open items", "Last contact", "People"]));
  await user.click(within(line).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST organizations/ORG-5/remove")).toBe(true));
});

test("with no side besides Personal an empty list asks for the people in your life, and the form asks for the name only", async () => {
  const user = userEvent.setup();
  const calls = api([], { ...justMe, "POST people": () => ({ id: "P-9" }) });
  renderApp(<People />);
  expect(await screen.findByText("No people yet. Add the people in your life.")).toBeInTheDocument();
  await user.click(screen.getAllByRole("button", { name: "Add a person" })[0]);
  const dialog = await screen.findByRole("dialog", { name: "Add a person" });
  expect(within(dialog).queryByLabelText(/^Role/)).toBeNull();
  expect(within(dialog).queryByLabelText(/^Organization/)).toBeNull();
  await user.type(within(dialog).getByLabelText(/^Full name/), "Cal Person");
  expect(within(dialog).queryByLabelText(/^Who they are to you/)).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Add a person" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people")).toBe(true));
  expect(calls.find((c) => c.route === "POST people")?.body).toMatchObject({ full_name: "Cal Person" });
  expect(calls.find((c) => c.route === "POST people")?.body).not.toHaveProperty("role");
});

// ---- with sides of work, the personal side is said by who they are to you ------------------------------------------

const withSide = {
  "GET setup/business": () => ({
    business: true,
    name: "Shop",
    personal: "PRJ-personal",
    sides: [{ project: "PRJ-shop", name: "Shop", kind: "business" }],
    chosen: "both",
  }),
  "GET projects": () => [project("PRJ-personal", "Personal"), project("PRJ-shop", "Shop")],
};

test("with a side of work one column says who they are: how they relate to you first, then their part on each side", async () => {
  const user = userEvent.setup();
  api(
    [
      person("P-1", "Ana Person", { side: "personal", sides: ["PRJ-personal"], relation: "my sister", role: "Editor", org: firstOrg.id, org_name: firstOrg.name }),
      person("P-2", "Ben Person", { side: "business", sides: ["PRJ-shop"], role: "supplier", org: firstOrg.id, org_name: firstOrg.name, relation: "my cousin" }),
      person("P-3", "Cal Person", { side: "both", sides: ["PRJ-personal", "PRJ-shop"], relation: "sister", role: "supplier" }),
    ],
    withSide,
  );
  renderApp(<People />);
  const personal = await row("Ana Person");
  const work = await row("Ben Person");
  const both = await row("Cal Person");
  // Someone on the personal side: how they relate to you, and no role or organization in the row.
  expect(personal).toHaveTextContent("your sister");
  expect(personal).not.toHaveTextContent("Editor");
  expect(personal).not.toHaveTextContent(firstOrg.name);
  // Someone at work: their part at the business; the relation to you is not said for a person who isn't on the personal side.
  expect(work).toHaveTextContent("supplier at Shop");
  expect(work).not.toHaveTextContent("your cousin");
  expect(work).not.toHaveTextContent(firstOrg.name);
  // Someone on both sides: every relation, Personal first, comma separated.
  expect(within(both).getByText("sister, supplier at Shop")).toBeInTheDocument();
  // Organization and role stay in the details.
  await user.click(within(work).getByText("supplier at Shop"));
  const pane = await screen.findByRole("dialog", { name: "Ben Person" });
  expect(within(pane).getByText("Organization").closest("div")).toHaveTextContent(firstOrg.name);
  expect(within(pane).getByText("Role").closest("div")).toHaveTextContent("supplier");
  // The table beside the open pane may have no room for its Side column, so the pane says it.
  expect(within(pane).getByText("Side").closest("div")).toHaveTextContent("Shop");
});

test("a person with a side but no part is said by the side's name, and one with no side known by their relation or their part", async () => {
  api(
    [
      person("P-2", "Ben Person", { side: "business", sides: ["PRJ-shop"] }),
      person("P-3", "Cal Person", { relation: "my neighbor" }),
      person("P-4", "Dee Person", { role: "Printer" }),
    ],
    withSide,
  );
  renderApp(<People />);
  expect(await row("Ben Person")).toHaveTextContent("Shop");
  expect(await row("Cal Person")).toHaveTextContent("your neighbor");
  expect(await row("Dee Person")).toHaveTextContent("Printer");
});

test("while the people are read the page holds skeleton rows, so the list does not shift the page when it arrives", () => {
  fakeApi({ people: () => new Promise(() => undefined), "people/organizations": () => [] });
  renderApp(<People />);
  expect(document.querySelector("[data-skeleton]")).not.toBeNull();
});

// ---- the page says what it holds, and draws no filter for a short list ---------------------------------------------------

test("a short list of people draws no organization filter and no side strip, and the title says how many people and organizations there are", async () => {
  setFilterBarMin(FILTER_BAR_MIN);
  api([person("P-1", "Ana Person"), person("P-2", "Ben Person")], withSide);
  renderApp(<People />);
  await row("Ana Person");
  expect(screen.queryByRole("combobox", { name: "Organization" })).toBeNull();
  expect(document.querySelector("[data-header-filters]")?.childElementCount ?? 0).toBe(0);
  expect(await screen.findByText("2 people, 2 organizations")).toBeInTheDocument();
});

test("a person is one row with their initials, and a row with nothing to say has the name alone", async () => {
  api([person("P-1", "Ana Person", { role: "Editor" }), person("P-2", "Ben Person")]);
  renderApp(<People />);
  const tr = await row("Ana Person");
  expect(tr.querySelector("[data-avatar]")).toHaveTextContent("AP");
  expect(within(tr).queryByText("Open items:")).toBeNull();
  expect(within(await row("Ben Person")).queryByText(/·/)).toBeNull();
});

test("removing an organization says what was removed, and an organizations list that could not be read says so once instead of saying there are none", async () => {
  const user = userEvent.setup();
  api([], { "POST organizations/ORG-2/remove": () => ({ ok: "ORG-2" }) });
  renderApp(<People />);
  const item = (await screen.findByText("Org two")).closest("tr")!;
  await user.click(within(item).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  expect(await screen.findByText("Removed organization Org two. Its history is kept.")).toBeInTheDocument();
});

test("when only the organizations fail to load, the organizations section says so with Try again and never claims there are none", async () => {
  api([person("P-1", "Ana Person")], { "GET organizations": () => new Refuse(500, "no") });
  renderApp(<People />);
  expect(await screen.findByText("The organizations couldn't be loaded.")).toBeInTheDocument();
  expect(screen.queryByText(/No organizations yet/)).toBeNull();
});

// S-0655: how often the assistant looks at who the person deals with is a line under People's title, with its own dialog.
describe("the weekly look's line under People's title (S-0655)", () => {
  const LOOK = "dispatch.knowledge.person_look_every_days";
  const settingsView = (value: number): S["SettingsView"] =>
    ({
      fingerprint: "fp-1",
      items: [
        {
          key: LOOK,
          file: "dispatch",
          group: "dispatch.knowledge",
          description: "How many days pass between one look at who you deal with and the next.",
          type: "choice",
          options: ["1", "2", "3", "7", "14", "30"],
          value,
          default: 7,
          source: "default",
          locked: false,
          basic: false,
          editable: true,
          page: "advanced",
          topic: "learns",
        },
      ],
    }) as unknown as S["SettingsView"];
  const cost: S["PersonLookCostView"] = { kind: "money", every_days: 7, looks_a_week: 1, per_look_usd: 0.1, per_week_usd: 0.1 };

  test("says how often it looks, names the assistant or not, and Change opens a list with what the looks cost a week at each choice", async () => {
    const user = userEvent.setup();
    const calls = api([person("P-1", "Ana Person")], {
      "GET settings": () => settingsView(7),
      "GET knowledge/person-look-cost": () => cost,
      "POST settings": () => ({ changes: [{ key: LOOK, before: 7, after: 14, is_default: false }], fingerprint: "fp-2", needs_restart: false }),
    });
    renderApp(<People />);
    const line = await screen.findByText(/Helper looks at who you deal with every week\./);
    expect(line.closest("[data-person-look-line]")).not.toBeNull();
    await user.click(within(line.closest("p")!).getByRole("button", { name: "Change how often" }));
    const dialog = await screen.findByRole("dialog", { name: "How often it looks at who you deal with" });
    expect(await within(dialog).findByText("About $0.10 a week (1 look a week).")).toBeInTheDocument();
    await user.selectOptions(within(dialog).getByRole("combobox", { name: "How often it looks" }), "Every 2 weeks");
    expect(within(dialog).getByText("About $0.05 a week (0.5 looks a week).")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST settings")).toBe(true));
    expect((calls.find((c) => c.route === "POST settings")!.body as { changes: Record<string, number> }).changes).toEqual({ [LOOK]: 14 });
  });

  test("while the assistant has no name the line doesn't use one, and a plan with no price says so instead of an amount", async () => {
    const user = userEvent.setup();
    api([person("P-1", "Ana Person")], {
      "GET settings": () => settingsView(1),
      "GET knowledge/person-look-cost": () => ({ ...cost, kind: "runs", per_look_usd: null, per_week_usd: null, every_days: 1, looks_a_week: 7 }),
    });
    renderApp(<People />, {}, { unnamed: true });
    expect(await screen.findByText("Your assistant looks at who you deal with every day.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Change how often" }));
    expect(await screen.findByText("Included in your plan, so no money a week (7 looks a week).")).toBeInTheDocument();
  });
});

test("the detail pane says what waits on a person and how long the longest has, and how to reach them", async () => {
  const user = userEvent.setup();
  api([person("P-1", "Ana Person", { role: "Editor", waiting_on_them: 2, waiting_days: 44, how_to_reach: { email: ["ana@example.com"] } })]);
  renderApp(<People />);
  await user.click(within(await row("Ana Person")).getByText(/Editor/));
  const detail = await screen.findByRole("dialog", { name: "Ana Person" });
  expect(within(detail).getByText("2 things waiting on them · the longest for 44 days")).toBeInTheDocument();
  expect(within(detail).getByText("email: ana@example.com")).toBeInTheDocument();
});

test("with one thing waiting the detail says how long it has waited, and says 'the longest' only with several (U6-10)", async () => {
  const user = userEvent.setup();
  api([person("P-1", "Ana Person", { role: "Editor", waiting_on_them: 1, waiting_days: 44 })]);
  renderApp(<People />);
  await user.click(within(await row("Ana Person")).getByText(/Editor/));
  const detail = await screen.findByRole("dialog", { name: "Ana Person" });
  expect(within(detail).getByText("1 thing waiting on them for 44 days")).toBeInTheDocument();
  expect(within(detail).queryByText(/the longest/)).toBeNull();
});

test("the name opens the person's page in one activation and Preview opens the pane with Edit", async () => {
  const user = userEvent.setup();
  api([person("P-1", "Ana Person", { role: "Editor" })]);
  renderApp(<People />);
  const link = await screen.findByRole("link", { name: "Ana Person" });
  // One plain click is the browser's own: it is not cancelled, so it follows the link to the page, and no pane opens on the way.
  expect(link.getAttribute("href")).toMatch(/#records\/person\/P-1$/);
  expect(fireEvent.click(link)).toBe(true);
  expect(screen.queryByRole("dialog", { name: "Ana Person" })).toBeNull();
  // Preview is its own labeled control on the row, and opens the pane, where Edit is.
  await user.click(screen.getByRole("button", { name: "Preview Ana Person" }));
  const pane = await screen.findByRole("dialog", { name: "Ana Person" });
  expect(within(pane).getByRole("button", { name: "Edit" })).toBeInTheDocument();
  expect(within(pane).getByRole("link", { name: "Open Ana Person's page" })).toBeInTheDocument();
});

// ---- one Add menu, and a filter box over ten rows (S-1357) ----------------------------------------------------------

test("People has one Add button whose menu offers Person and Organization, and the organizations section has no button of its own", async () => {
  const user = userEvent.setup();
  api([person("P-1", "Ana Person")]);
  renderApp(<People />);
  const add = await screen.findByRole("button", { name: "Add" });
  const section = await screen.findByRole("region", { name: "Organizations" });
  expect(within(section).queryByRole("button", { name: /^Add/ })).toBeNull();
  await user.click(add);
  expect((await screen.findAllByRole("menuitem")).map((i) => i.textContent)).toEqual(["Person", "Paste a list of people", "Organization"]);
  await user.click(screen.getByRole("menuitem", { name: "Person" }));
  expect(await screen.findByRole("dialog", { name: "Add a person" })).toBeInTheDocument();
});

test("a filter box over the table appears once there are more than ten people, and narrows the rows by name", async () => {
  const user = userEvent.setup();
  const many = Array.from({ length: 11 }, (_, i) => person(`P-${i + 1}`, i === 4 ? "Zelda Findme" : `Person ${String.fromCharCode(65 + i)}`));
  api(many);
  renderApp(<People />);
  const box = await screen.findByRole("searchbox", { name: "Filter by name" });
  await user.type(box, "zelda");
  expect(await screen.findByRole("link", { name: "Zelda Findme" })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Person A" })).toBeNull();
});

test("with ten people or fewer there is no filter box", async () => {
  api(Array.from({ length: 10 }, (_, i) => person(`P-${i + 1}`, `Person ${String.fromCharCode(65 + i)}`)));
  renderApp(<People />);
  await screen.findByRole("link", { name: "Person A" });
  expect(screen.queryByRole("searchbox", { name: "Filter by name" })).toBeNull();
});

test("the header's button is Add whether or not the people could be read (S-2124)", async () => {
  api([person("P-1", "Ana Person")], { "GET people": () => new Refuse(500, "") });
  renderApp(<People />);
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Add" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Add a person" })).toBeNull();
});

test("someone the assistant added is New, with who added them, why and Undo there, until the entry is opened or the list is left (S-2803, S-3149)", async () => {
  const user = userEvent.setup();
  let people = [person("P-1", "Dana Ortiz", { is_new: true, says_added: true, added_after: 3 }), person("P-2", "Ben Person")];
  const calls = api([], {
    "GET people": () => people,
    "POST people-seen": () => {
      people = people.map((p) => ({ ...p, is_new: undefined }));
      return { ok: "people" };
    },
    "POST people/P-1/take-back": () => ({ ok: "P-1", changeset: "CS-9" }),
    "POST people/P-1/seen": () => {
      people = people.map((p) => ({ ...p, is_new: undefined }));
      return { ok: "P-1" };
    },
    "POST changesets/CS-9/undo": () => ({ restored: [0], skipped: [], kept: [], left: [] }),
  });
  renderApp(<People />);
  const tr = await row("Dana Ortiz");
  expect(within(tr).getByText("New").closest("[data-pill]")).not.toBeNull();
  expect(tr).toHaveTextContent(/Added by .+: you wrote to them 3 times/);
  expect(within(await row("Ben Person")).queryByText("New")).toBeNull();
  await user.click(within(tr).getByRole("button", { name: "Undo adding Dana Ortiz" }));
  await screen.findByText("Took Dana Ortiz out of People. They won't be added again.");
  await undoToast(user);
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-9/undo")).toBe(true));
  // Looking at the list ends "New" once, for the ones in it; the mark stays while this visit lasts, and Undo longer.
  expect(calls.filter((c) => c.route === "POST people-seen").map((c) => c.body)).toEqual([{ people: ["P-1"] }]);
  await user.click(within(await row("Dana Ortiz")).getAllByRole("cell").at(1)!);
  expect(screen.getByText("Where they came from")).toBeInTheDocument();
});

test("someone seen in the list before isn't New on the next visit, and who added them stays with its Undo (S-3149)", async () => {
  const calls = api([person("P-1", "Dana Ortiz", { says_added: true, added_after: 1 }), person("P-2", "Ben Person", { added_after: 4 })]);
  renderApp(<People />);
  const tr = await row("Dana Ortiz");
  expect(within(tr).queryByText("New")).toBeNull();
  expect(within(tr).getByRole("button", { name: "Undo adding Dana Ortiz" })).toBeInTheDocument();
  expect(await row("Ben Person")).not.toHaveTextContent("Added by");
  expect(calls.some((c) => c.route === "POST people-seen")).toBe(false);
});

// ---- a pasted list, here once setup is finished (S-3251) -------------------------------------------------------------

const read = (...names: string[]): S["PeoplePastePreview"] => ({ people: names.map((name) => ({ name, kind: "new", matches: [] })), left_out: [] }) as unknown as S["PeoplePastePreview"];
const pasted = (...names: string[]) => ({ added: names.map((name, n) => ({ id: `P-9${n}`, name })), updated: [], skipped: [], kept: [], asked: [], left_out: [] });

test("a list of people is pasted from Add: who will be added is shown first, on the side picked, and nothing is added before the yes (S-3251)", async () => {
  const user = userEvent.setup();
  const sides = [{ project: "PRJ-2", kind: "business", name: "Maud's Press", removable: false }];
  const calls = api([person("P-1", "Ana Person")], {
    "GET setup/business": () => ({ business: true, name: "Maud's Press", personal: "PRJ-1", sides, chosen: "work" }),
    "GET projects": () => [project("PRJ-1", "Personal"), project("PRJ-2", "Maud's Press")],
    "POST setup/people-paste/preview": () => read("Osric Pell", "Dana Lark"),
    "POST setup/people-paste": () => pasted("Osric Pell", "Dana Lark"),
  });
  renderApp(<People />);
  await user.click(await screen.findByRole("button", { name: "Add" }));
  await user.click(await screen.findByRole("menuitem", { name: "Paste a list of people" }));
  const drawer = await screen.findByRole("dialog", { name: "Paste a list of people" });
  await user.selectOptions(within(drawer).getByLabelText("Add the ticked people to"), "Maud's Press");
  const box = within(drawer).getByLabelText(/^One name per line, added to Maud's Press\./);
  expect(within(drawer).getByRole("button", { name: "Show who will be added" })).toBeDisabled();
  await user.type(box, "Osric Pell{Enter}Dana Lark");
  await user.click(within(drawer).getByRole("button", { name: "Show who will be added" }));
  expect(await within(drawer).findByText("Osric Pell")).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST setup/people-paste")).toHaveLength(0);
  await user.click(within(drawer).getByRole("button", { name: "Add 2 people" }));
  // The words point to each person's entry, not to a list of setup's that isn't here.
  expect(await within(drawer).findByText("Added 2 people. You can say who they are to you on each one's entry.")).toBeInTheDocument();
  expect(calls.find((c) => c.route === "POST setup/people-paste")?.body).toMatchObject({ text: "Osric Pell\nDana Lark", sides: ["PRJ-2"] });
});

test("with no side besides Personal the list has a button of its own, asks for no side, and a refusal is said with the text kept (S-3251)", async () => {
  const user = userEvent.setup();
  api([person("P-1", "Ana Person")], { ...justMe, "POST setup/people-paste/preview": () => new Refuse(422, "The list couldn't be read.") });
  renderApp(<People />);
  await user.click(await screen.findByRole("button", { name: "Paste a list of people" }));
  const drawer = await screen.findByRole("dialog", { name: "Paste a list of people" });
  expect(within(drawer).queryByLabelText("Add the ticked people to")).toBeNull();
  const box = within(drawer).getByLabelText(/^One name per line\./);
  await user.type(box, "Wren Harrow");
  await user.click(within(drawer).getByRole("button", { name: "Show who will be added" }));
  expect(await within(drawer).findByRole("alert")).toHaveTextContent("The list couldn't be read.");
  expect(box).toHaveValue("Wren Harrow");
});
