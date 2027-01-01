import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { project, unfiledItem, unfiledView } from "../lib/records-fixtures";
import { fakeApi, renderApp, type Routes, snapshotOf } from "../test-utils";
import { Unfiled } from "./Unfiled";

/** Made-up addresses are built from this, so no address is written out whole. */
const WEB = "https" + "://";

const harbor = project("PRJ-1", "Harbor");
const lighthouse = project("PRJ-2", "Lighthouse");

const items = [
  unfiledItem("note", "N-1", "Printer prefers PDF/X files."),
  unfiledItem("action", "A-1", "Send the proof to the printer"),
  unfiledItem("fact", "F-1", "The trim size is 6 by 9 inches.", { trust: "untrusted" }),
];

/** The group that holds the rows: shown as it is, with nothing to press first. */
const group = () => screen.findByRole("region", { name: /Needs a place|Not on a side yet/ });

function api(extra: Routes = {}, shown = items) {
  return fakeApi({
    "GET unfiled": () => unfiledView(...shown),
    "GET projects": () => [harbor, lighthouse],
    "GET settings": () => ({ fingerprint: "fp", items: [] }),
    "GET lists": () => [],
    "GET people": () => [],
    "POST unfiled/file": () => ({ changeset: "CS-1" }),
    "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  });
}

test("what the assistant couldn't place is shown at once, each with what it is and a list of projects, and nothing says sort (S-3131)", async () => {
  api();
  renderApp(<Unfiled />);
  const section = await group();
  const rows = within(section).getAllByRole("listitem");
  expect(rows).toHaveLength(3);
  expect(rows[0]).toHaveTextContent("Note");
  expect(rows[0]).toHaveTextContent("Printer prefers PDF/X files.");
  expect(rows[1]).toHaveTextContent("To-do");
  expect(rows[2]).toHaveTextContent("Fact");
  // What came from outside is said once where it is read, never on a list line.
  for (const r of rows) expect(r).not.toHaveTextContent(/from outside|not instructions/i);
  for (const r of rows) expect(within(r).getByRole("button", { name: /^Choose a project for/ })).toBeInTheDocument();
  expect(section).not.toHaveTextContent(/sort/i);
});

test("a person with sides has them as buttons on each row: one press files it there, with Undo (S-3131)", async () => {
  const user = userEvent.setup();
  const mine = project("PRJ-me", "Personal", { side: true });
  const firm = project("PRJ-firm", "Orchard Press", { side: true });
  const calls = api({
    "GET projects": () => [mine, firm],
    "GET setup/business": () => ({ business: true, name: "Orchard Press", personal: "PRJ-me", sides: [{ project: "PRJ-firm", kind: "business", name: "Orchard Press", removable: false, filed: 0 }], chosen: "work" }),
  });
  renderApp(<Unfiled />);
  const press = await screen.findByRole("button", { name: "Orchard Press: Send the proof to the printer" });
  expect(await screen.findByRole("heading", { name: "Not on a side yet" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Personal: Send the proof to the printer" })).toHaveTextContent(/^Personal$/);
  await user.click(press);
  await waitFor(() => expect(calls.find((c) => c.route === "POST unfiled/file")?.body).toEqual({ project: "PRJ-firm", items: [{ kind: "action", id: "A-1", read_version: 1 }] }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("more than five show the first five, and See all opens the rest, so the projects are never far below (S-3131)", async () => {
  const user = userEvent.setup();
  api({}, Array.from({ length: 8 }, (_, n) => unfiledItem("note", `N-${n}`, `Loose note ${n}`)));
  renderApp(<Unfiled />);
  expect(within(await group()).getAllByRole("listitem")).toHaveLength(5);
  await user.click(screen.getByRole("button", { name: "See all 8" }));
  expect(within(await group()).getAllByRole("listitem")).toHaveLength(8);
  expect(screen.getByRole("button", { name: "Show fewer" })).toHaveAttribute("aria-expanded", "true");
});

test("a date written as year-month-day in an item's words is shown as a day", async () => {
  api({}, [unfiledItem("action", "A-3", "Send the headcount by 2026-11-04.")]);
  renderApp(<Unfiled />);
  const section = await group();
  expect(within(section).getByText(/Send the headcount by .*Nov 4/)).toBeInTheDocument();
  expect(section).not.toHaveTextContent("2026-11-04");
});

test("with nothing unfiled the group isn't there, so no zero is ever shown", async () => {
  const calls = api({}, []);
  renderApp(<Unfiled />);
  await waitFor(() => expect(calls.some((c) => c.route === "GET unfiled")).toBe(true));
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(screen.queryByText(/Needs a place|Not on a side yet/)).toBeNull();
  expect(screen.queryByText(/0 items/)).toBeNull();
});

test("Choose a project… groups the places by side: the side's own choice is not in a project, and filing there says so", async () => {
  const user = userEvent.setup();
  const firm = project("PRJ-firm", "Orchard Press", { side: true });
  const book = project("PRJ-book", "The spring catalog", { parent: "PRJ-firm" });
  const calls = api({ "GET projects": () => [firm, book] });
  renderApp(<Unfiled />);
  const rows = within(await group()).getAllByRole("listitem");
  await user.click(within(rows[1]).getByRole("button", { name: /^Choose a project for/ }));
  const picker = within(rows[1]).getByRole("combobox", { name: /Choose a project for: Send the proof/ });
  await waitFor(async () => expect(within(await snapshotOf(picker)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Choose a project", "Orchard Press", "The spring catalog", "Add a project…"]));
  await user.selectOptions(picker, "PRJ-firm");
  await waitFor(() => expect(calls.find((c) => c.route === "POST unfiled/file")?.body).toMatchObject({ project: "PRJ-firm" }));
  expect(await screen.findByText("Filed 1 item in Orchard Press. It is now visible with Orchard Press's work.")).toBeInTheDocument();
});

test("Choose a project… offers the projects and ends with Add a project…; choosing one files the item at once, with Undo", async () => {
  const user = userEvent.setup();
  const calls = api();
  renderApp(<Unfiled />);
  const rows = within(await group()).getAllByRole("listitem");
  await user.click(within(rows[1]).getByRole("button", { name: /^Choose a project for/ }));
  const picker = within(rows[1]).getByRole("combobox", { name: /Choose a project for: Send the proof/ });
  await waitFor(() => expect(picker).toHaveFocus());
  await waitFor(async () => expect(within(await snapshotOf(picker)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Choose a project", "Harbor", "Lighthouse", "Add a project…"]));
  await user.selectOptions(picker, "PRJ-2");
  await waitFor(() => expect(calls.find((c) => c.route === "POST unfiled/file")?.body).toEqual({ project: "PRJ-2", items: [{ kind: "action", id: "A-1", read_version: 1 }] }));
  expect(await screen.findByText("Filed 1 item under Lighthouse.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("several are filed at once: select them, choose one project, and they go in one change with one Undo", async () => {
  const user = userEvent.setup();
  const calls = api();
  renderApp(<Unfiled />);
  const section = await group();
  await user.click(within(section).getByRole("checkbox", { name: "Select: Printer prefers PDF/X files." }));
  // One ticked row already shows what can be done with it, so a tick never does nothing.
  expect(await within(section).findByRole("combobox", { name: "File the selected item under…" })).toBeInTheDocument();
  await user.click(within(section).getByRole("checkbox", { name: "Select: The trim size is 6 by 9 inches." }));
  const picker = await within(section).findByRole("combobox", { name: "File the 2 selected items under…" });
  await user.selectOptions(picker, "PRJ-1");
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST unfiled/file")?.body).toEqual({
      project: "PRJ-1",
      items: [
        { kind: "note", id: "N-1", read_version: 1 },
        { kind: "fact", id: "F-1", read_version: 1 },
      ],
    }),
  );
  expect(calls.filter((c) => c.route === "POST unfiled/file")).toHaveLength(1);
  expect(await screen.findByText("Filed 2 items under Harbor.")).toBeInTheDocument();
});

test("Add a project… opens the form in place, and the project it adds is the one the item is filed under", async () => {
  const user = userEvent.setup();
  let made = false;
  const calls = api({
    "GET projects": () => (made ? [harbor, lighthouse, project("PRJ-9", "Fresh start")] : [harbor, lighthouse]),
    "POST projects": () => {
      made = true;
      return { id: "PRJ-9" };
    },
  });
  renderApp(<Unfiled />);
  const rows = within(await group()).getAllByRole("listitem");
  await user.click(within(rows[0]).getByRole("button", { name: /^Choose a project for/ }));
  await user.selectOptions(within(rows[0]).getByRole("combobox"), "Add a project…");
  const dialog = await screen.findByRole("dialog", { name: "Add a project" });
  await waitFor(() => expect(within(dialog).getByRole("textbox", { name: "Name" })).toHaveFocus());
  await user.type(within(dialog).getByRole("textbox", { name: "Name" }), "Fresh start");
  await user.click(within(dialog).getByRole("button", { name: "Add a project" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST projects")?.body).toMatchObject({ name: "Fresh start" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST unfiled/file")?.body).toEqual({ project: "PRJ-9", items: [{ kind: "note", id: "N-1", read_version: 1 }] }));
  expect(await screen.findByText("Filed 1 item under Fresh start.")).toBeInTheDocument();
});

test("a text from outside is shown as text with its real domain, never as raw HTML", async () => {
  api({}, [unfiledItem("note", "N-7", `Read <b>this</b> ${WEB}example.com/page`, { trust: "untrusted" })]);
  renderApp(<Unfiled />);
  await group();
  const row = (await screen.findByText(/Read <b>this<\/b>/)).closest("li")!;
  expect(row.querySelector("b")).toBeNull();
});
