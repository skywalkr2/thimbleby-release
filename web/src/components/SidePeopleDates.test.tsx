import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { SidePeople } from "./SidePeople";

const OWN = "PRJ-personal";
const WORK = "PRJ-work";
const business = () => ({ business: true, name: "Side one", personal: OWN, sides: [{ project: WORK, kind: "job", name: "Side one" }] });
const member = (id: string, name: string, dates: S["SidePerson"]["dates"] = []): S["SidePerson"] => ({
  id, version: 1, name, roles: [], stance: null, org: null, org_name: null, team: null, team_name: null, why_they_matter: null, track_only: false, since: null, dates,
});
const birthday = { name: "Birthday", month: 3, day: 14, year: null, next_on: "2027-03-14" };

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

test("S-1007: a friend's row on the Personal list shows the nearest date and how many more, and offers Add a date", async () => {
  api(OWN, true, [member("P-1", "Ana Person", [birthday, { name: "Anniversary", month: 9, day: 2, year: 2010, next_on: "2027-09-02" }])]);
  renderApp(<SidePeople side={OWN} />);
  const row = (await screen.findByRole("link", { name: "Ana Person" })).closest("li")!;
  expect(row).toHaveTextContent("Birthday · every year, next on");
  expect(row).toHaveTextContent("and 1 more date");
  expect(within(row).getByRole("button", { name: "Add a date for Ana Person" })).toBeInTheDocument();
});

test("S-1007: a work side's row shows no date and offers none, and its editor has no Dates section", async () => {
  const user = userEvent.setup();
  const calls = api(WORK, false, [member("P-1", "Ana Person", [birthday])], { [`POST sides/${WORK}/people/P-1`]: () => ({ changeset: "CS-9" }) });
  renderApp(<SidePeople side={WORK} />);
  const row = (await screen.findByRole("link", { name: "Ana Person" })).closest("li")!;
  expect(row).not.toHaveTextContent("Birthday");
  expect(within(row).queryByRole("button", { name: /Add a date/ })).toBeNull();
  await user.click(within(row).getByRole("button", { name: /More actions for Ana Person/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const form = await screen.findByRole("form", { name: "What Ana Person is here" });
  expect(within(form).queryByText("Important dates")).toBeNull();
  await user.type(within(form).getByRole("textbox", { name: "Role 1" }), "peer");
  await user.click(within(form).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === `POST sides/${WORK}/people/P-1`)?.body).toEqual({ roles: [{ name: "peer", note: null }], read_version: 1 }));
});

test("S-1007: Add a date opens the form with a new date and the cursor in its name and Save sends the whole list and Undo undoes it", async () => {
  const user = userEvent.setup();
  const calls = api(OWN, true, [member("P-1", "Ana Person", [birthday])], {
    [`POST sides/${OWN}/people/P-1`]: () => ({ changeset: "CS-5" }),
    "POST changesets/CS-5/undo": () => ({ restored: ["P-1"], skipped: [] }),
  });
  renderApp(<SidePeople side={OWN} />);
  await user.click(await screen.findByRole("button", { name: "Add a date for Ana Person" }));
  const form = await screen.findByRole("form", { name: "What Ana Person is here" });
  await waitFor(() => expect(within(form).getByRole("combobox", { name: "Date 2" })).toHaveFocus());
  await pick(user, form, "Date 2", "Anniversary");
  await pick(user, form, "Month of date 2", "February");
  await pick(user, form, "Day of date 2", "29");
  await user.click(within(form).getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === `POST sides/${OWN}/people/P-1`)?.body).toEqual({
      read_version: 1,
      dates: [
        { name: "Birthday", month: 3, day: 14, year: null },
        { name: "Anniversary", month: 2, day: 29, year: null },
      ],
    }),
  );
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-5/undo")).toBe(true));
});

test("S-1007: the day list follows the month (30 for April), and a date missing its day is not saved", async () => {
  const user = userEvent.setup();
  const calls = api(OWN, true, [member("P-1", "Ana Person")]);
  renderApp(<SidePeople side={OWN} />);
  await user.click(await screen.findByRole("button", { name: "Add a date for Ana Person" }));
  const form = await screen.findByRole("form", { name: "What Ana Person is here" });
  await pick(user, form, "Month of date 1", "April");
  await user.click(within(form).getByRole("combobox", { name: "Day of date 1" }));
  expect(await screen.findByRole("option", { name: "30" })).toBeInTheDocument();
  expect(screen.queryByRole("option", { name: "31" })).toBeNull();
  await user.keyboard("{Escape}");
  await user.click(within(form).getByRole("button", { name: "Save" }));
  expect(await within(form).findByRole("alert")).toHaveTextContent("Pick a name, a month and a day for date 1");
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
});

test("S-1007: Another opens a text box for its own name, and removing the last date sends an empty list", async () => {
  const user = userEvent.setup();
  const calls = api(OWN, true, [member("P-1", "Ana Person", [{ name: "Moved in", month: 6, day: 1, year: 2015, next_on: "2027-06-01" }, birthday])], {
    [`POST sides/${OWN}/people/P-1`]: () => ({ changeset: "CS-6" }),
  });
  renderApp(<SidePeople side={OWN} />);
  await user.click(await screen.findByRole("button", { name: /More actions for Ana Person/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const form = await screen.findByRole("form", { name: "What Ana Person is here" });
  expect(within(form).getByRole("textbox", { name: "Name of date 1" })).toHaveValue("Moved in");
  const removers = within(form).getAllByRole("button", { name: "Remove this date" });
  expect(removers).toHaveLength(2);
  await user.click(removers[1]);
  await user.click(within(form).getByRole("button", { name: "Remove this date" }));
  await user.click(within(form).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === `POST sides/${OWN}/people/P-1`)?.body).toEqual({ dates: [], read_version: 1 }));
});
