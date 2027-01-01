import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { org } from "../lib/records-fixtures";
import { WordingProvider } from "../lib/wording";
import { Refuse, besidePane, fakeApi, renderApp, type Routes } from "../test-utils";
import { People } from "./People";

// Two entries for one company become one (S-3271): from a company's menu, with what moves and what is lost read first, one
// press, and one Undo.

beforeEach(() => besidePane());
afterEach(() => vi.unstubAllGlobals());

const listed = (id: string, name: string, address: string, over: Partial<S["OrganizationView"]> = {}): S["OrganizationView"] => ({ ...org(id, name, 1), addresses: [address], can_join: true, ...over });
const HOUSE = listed("ORG-1", "Fern House", "orders@fernhouse.example");
const PAPER = listed("ORG-2", "Fern Paper", "hello@fernpaper.example");
const choice = (o: S["OrganizationView"]): S["SameOrganizationChoice"] => ({ id: o.id, name: o.name, addresses: o.addresses });
const preview = (stays: S["OrganizationView"], goes: S["OrganizationView"], over: Partial<S["SameOrganizationPreview"]> = {}): S["SameOrganizationPreview"] => ({
  stays: stays.id,
  stays_name: stays.name,
  stays_version: 3,
  goes: goes.id,
  goes_name: goes.name,
  goes_version: 4,
  problem: null,
  people: 3,
  todos: 2,
  questions: 0,
  names: [goes.name],
  lost_notes: null,
  approved: 0,
  ...over,
});

async function openDialog(from = PAPER, other = HOUSE, extra: Routes = {}, justMe = false) {
  const words = justMe ? "company" : "organization";
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET people": () => [],
    "GET organizations": () => [HOUSE, PAPER, other, from].filter((o, i, all) => !all.slice(i + 1).some((x) => x.id === o.id)),
    [`GET organizations/${from.id}/same`]: () => [choice(other)],
    [`GET organizations/${other.id}/same/${from.id}`]: () => preview(other, from),
    [`GET organizations/${from.id}/same/${other.id}`]: () => preview(from, other),
    "POST same-organization/join": (body: unknown) => ({ changeset: "CS-1", organization: (body as { stays: string }).stays, name: "Fern House" }),
    "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  });
  renderApp(
    <WordingProvider justMe={justMe}>
      <People />
    </WordingProvider>,
  );
  const tr = (await screen.findByText(from.addresses[0])).closest("tr")!;
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: `Join with another ${words}…` }));
  const dialog = await screen.findByRole("dialog", { name: new RegExp(`^Join ${from.name}.* with another ${words}$`) });
  return { user, calls, dialog, pick: await within(dialog).findByLabelText("Its other entry") };
}

test("the cursor is in the list, what moves is said before the press, one press joins them, and Undo takes it back", async () => {
  const { user, calls, dialog, pick } = await openDialog();
  await waitFor(() => expect(pick).toHaveFocus());
  expect(within(dialog).getByRole("button", { name: "Join them" })).toBeDisabled();
  await user.selectOptions(pick, HOUSE.id);
  expect(await within(dialog).findByText("3 people and 2 to-dos move to Fern House.")).toBeInTheDocument();
  expect(within(dialog).getByText("Fern House is also found as Fern Paper.")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Join them as Fern House" }));
  expect(await screen.findByText("Fern House has one entry now")).toBeInTheDocument();
  expect(calls.find((c) => c.route === "POST same-organization/join")!.body).toEqual({ stays: "ORG-1", goes: "ORG-2", stays_version: 3, goes_version: 4 });
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("the one it was opened from can stay instead, its lost notes are said, and a refusal keeps the dialog open", async () => {
  const why = "Fern House changed while you were looking. Look again, then join them";
  const { user, calls, dialog, pick } = await openDialog(PAPER, HOUSE, {
    "GET organizations/ORG-2/same/ORG-1": () => preview(PAPER, HOUSE, { people: 1, todos: 0, lost_notes: "Opens at nine" }),
    "POST same-organization/join": () => new Refuse(409, why),
  });
  await user.selectOptions(pick, HOUSE.id);
  await user.click(await within(dialog).findByRole("button", { name: "Keep Fern Paper instead" }));
  expect(await within(dialog).findByText("1 person moves to Fern Paper.")).toBeInTheDocument();
  expect(within(dialog).getByText("Both have notes. Those of Fern Paper stay, and these go: “Opens at nine”")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Join them as Fern Paper" }));
  expect(await screen.findByText(new RegExp(why))).toBeInTheDocument();
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  await waitFor(() => expect(calls.filter((c) => c.route === "GET organizations/ORG-2/same/ORG-1").length).toBeGreaterThan(1));
});

test("two of one name are told apart by their address", async () => {
  const twin = listed("ORG-2", "Fern House", "hello@fernpaper.example");
  const { user, dialog, pick } = await openDialog(twin, HOUSE, { "GET organizations/ORG-1/same/ORG-2": () => preview(HOUSE, twin, { names: [] }) });
  await user.selectOptions(pick, HOUSE.id);
  expect(await within(dialog).findByText("3 people and 2 to-dos move to Fern House (orders@fernhouse.example).")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Keep Fern House (hello@fernpaper.example) instead" })).toBeInTheDocument();
});

test("my own business stays, whichever of the two it was opened from", async () => {
  const mine = { ...HOUSE, side: "PRJ-2", side_kind: "business" as const };
  const { user, dialog, pick } = await openDialog(mine, PAPER);
  await user.selectOptions(pick, PAPER.id);
  expect(await within(dialog).findByText("3 people and 2 to-dos move to Fern House.")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /instead$/ })).toBeNull();
});

test("one that can't be joined says why, and nothing can be pressed", async () => {
  const why = "Fern House and Fern Paper are on different sides, and each side keeps its own entry";
  const { user, dialog, pick } = await openDialog(PAPER, HOUSE, { "GET organizations/ORG-1/same/ORG-2": () => preview(HOUSE, PAPER, { problem: why }) });
  await user.selectOptions(pick, HOUSE.id);
  expect(await within(dialog).findByText(why)).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Join them as Fern House" })).toBeDisabled();
});

test("with no work beside my own life it speaks of companies", async () => {
  const { user, dialog, pick } = await openDialog(
    PAPER,
    HOUSE,
    { "GET organizations/ORG-1/same/ORG-2": () => preview(HOUSE, PAPER, { people: 0, todos: 0 }) },
    true,
  );
  await user.selectOptions(pick, HOUSE.id);
  expect(await within(dialog).findByText("No one works at Fern Paper and nothing is open there, so only its names and its mail go to Fern House.")).toBeInTheDocument();
});

test("the menu doesn't offer it when there is no other one on its side", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET people": () => [], "GET organizations": () => [{ ...HOUSE, can_join: false }] });
  renderApp(<People />);
  await user.click(await screen.findByRole("button", { name: /More actions for Fern House/ }));
  expect(await screen.findByRole("menuitem", { name: "Rename" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: /^Join with/ })).toBeNull();
});
