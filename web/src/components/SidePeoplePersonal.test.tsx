import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { SidePeople } from "./SidePeople";

const OWN = "PRJ-personal";
const WORK = "PRJ-work";
const business = () => ({ business: true, name: "Side one", personal: OWN, sides: [{ project: WORK, kind: "job", name: "Side one" }] });
const member = (over: Partial<S["SidePerson"]> = {}): S["SidePerson"] => ({
  id: "P-1", version: 1, name: "Ana Person", roles: [], stance: null, org: null, org_name: null, team: null, team_name: null, why_they_matter: null, track_only: false, since: null, dates: [], ...over,
});

function api(side: string, personal: boolean, people: S["SidePerson"][], extra: Routes = {}) {
  return fakeApi({
    "GET setup/business": business,
    [`GET sides/${side}/people`]: () => ({ side, personal, people, addable: [] }),
    "GET organizations": () => [],
    "GET teams": () => [],
    ...extra,
  });
}
const pick = async (user: ReturnType<typeof userEvent.setup>, scope: HTMLElement, name: string, option: string) => {
  await user.click(within(scope).getByRole("combobox", { name }));
  await user.click(await screen.findByRole("option", { name: option }));
};
const openEdit = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(await screen.findByRole("button", { name: /More actions for Ana Person/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  return screen.findByRole("form", { name: "What Ana Person is here" });
};

test("S-1272: on Personal the form asks how you know them first, then dates and one note, and keeps the work fields under a closed More details", async () => {
  const user = userEvent.setup();
  api(OWN, true, [member()]);
  renderApp(<SidePeople side={OWN} />);
  const form = await openEdit(user);
  const order = Array.from(form.querySelectorAll("label, [data-dates-editor] > span, summary")).map((n) => n.textContent?.replace(/\s+/g, " ").trim());
  expect(order.slice(0, 4)).toEqual(["How you know them", "Important dates", "Anything to remember", "More details"]);
  const more = form.querySelector("details")!;
  expect(more.open).toBe(false);
  expect(more).toContainElement(within(form).getByLabelText("How you work with them here", { selector: "button" }));
  expect(within(form).queryByText("Why they matter here")).toBeNull();
  expect(within(form).getAllByRole("button", { name: /^Save$|^Cancel$/ })).toHaveLength(2);
});

test("S-1272: More details is open when the person already has a role, and a work side shows the work fields as they were with no relation or dates", async () => {
  const user = userEvent.setup();
  api(OWN, true, [member({ roles: [{ name: "neighbor", note: null }] })]);
  const { unmount } = renderApp(<SidePeople side={OWN} />);
  const form = await openEdit(user);
  expect(form.querySelector("details")!.open).toBe(true);
  unmount();
  api(WORK, false, [member({ why_they_matter: "runs the shop" })]);
  renderApp(<SidePeople side={WORK} />);
  const work = await openEdit(user);
  expect(work.querySelector("details")).toBeNull();
  expect(within(work).getByRole("textbox", { name: "Role 1" })).toBeInTheDocument();
  expect(within(work).getByText("Why they matter here")).toBeInTheDocument();
  expect(within(work).queryByText("How you know them")).toBeNull();
  expect(within(work).queryByText("Important dates")).toBeNull();
});

test("S-1272: family then asks which relative, and Save writes the relation in plain words together with a date added on its one line", async () => {
  const user = userEvent.setup();
  const calls = api(OWN, true, [member()], { [`POST sides/${OWN}/people/P-1`]: () => ({ changeset: "CS-1" }) });
  renderApp(<SidePeople side={OWN} />);
  const form = await openEdit(user);
  expect(within(form).queryByRole("combobox", { name: "Which relative" })).toBeNull();
  await pick(user, form, "How you know them", "Family");
  await pick(user, form, "Which relative", "Daughter");
  await user.click(within(form).getByRole("button", { name: "Add a date" }));
  // While a date is being added there is no second Add a date.
  expect(within(form).queryByRole("button", { name: "Add a date" })).toBeNull();
  await pick(user, form, "Month of date 1", "March");
  await pick(user, form, "Day of date 1", "9");
  await user.click(within(form).getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === `POST sides/${OWN}/people/P-1`)?.body).toEqual({
      read_version: 1,
      relation: "my daughter",
      dates: [{ name: "Birthday", month: 3, day: 9, year: null }],
    }),
  );
});

test("S-1272: a relation held as free text shows as Other with its words kept, and saving something else leaves it unsent", async () => {
  const user = userEvent.setup();
  const calls = api(OWN, true, [member({ relation: "my accountant" })], { [`POST sides/${OWN}/people/P-1`]: () => ({ changeset: "CS-2" }) });
  renderApp(<SidePeople side={OWN} />);
  const form = await openEdit(user);
  expect(within(form).getByRole("combobox", { name: "How you know them" })).toHaveTextContent("Other");
  expect(within(form).getByRole("textbox", { name: "Who they are to you, in your words" })).toHaveValue("my accountant");
  await user.type(within(form).getByRole("textbox", { name: "Anything to remember" }), "likes tea");
  await user.click(within(form).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === `POST sides/${OWN}/people/P-1`)?.body).toEqual({ why_they_matter: "likes tea", read_version: 1 }));
});

test("S-1272: a relation already stored as a kind or a relative reads back into the lists", async () => {
  const user = userEvent.setup();
  api(OWN, true, [member({ relation: "my sister" })]);
  renderApp(<SidePeople side={OWN} />);
  const form = await openEdit(user);
  expect(within(form).getByRole("combobox", { name: "How you know them" })).toHaveTextContent("Family");
  expect(within(form).getByRole("combobox", { name: "Which relative" })).toHaveTextContent("Sister");
});

test("S-1272: a saved date shows its name and next day, and the row's Add a date goes while the form is open", async () => {
  const user = userEvent.setup();
  api(OWN, true, [member({ dates: [{ name: "Birthday", month: 1, day: 9, year: null, next_on: "2027-01-09" }] }), member({ id: "P-2", name: "Bo Person" })]);
  renderApp(<SidePeople side={OWN} />);
  expect(await screen.findAllByRole("button", { name: /Add a date for/ })).toHaveLength(2);
  const form = await openEdit(user);
  expect(within(form).getByText(/^Birthday · .*Jan.* 9/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Add a date for/ })).toBeNull();
});

test("a stored free-text relation keeps its Other box while the words are cleared, and the retyped words are saved", async () => {
  const user = userEvent.setup();
  const calls = api(OWN, true, [member({ relation: "colleague" })], { [`POST sides/${OWN}/people/P-1`]: () => ({ changeset: "CS-2" }) });
  renderApp(<SidePeople side={OWN} />);
  const form = await openEdit(user);
  const words = within(form).getByRole("textbox", { name: "Who they are to you, in your words" });
  expect(words).toHaveValue("colleague");
  await user.clear(words);
  const still = within(form).getByRole("textbox", { name: "Who they are to you, in your words" });
  expect(still).toHaveValue("");
  expect(still).toHaveFocus();
  await user.type(still, "mentor");
  await user.click(within(form).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === `POST sides/${OWN}/people/P-1`)?.body).toEqual({ relation: "mentor", read_version: 1 }));
});
