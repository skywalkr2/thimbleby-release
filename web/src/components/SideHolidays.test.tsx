import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, Refuse, renderApp, type Routes } from "../test-utils";
import { SideHolidays } from "./SideHolidays";

const SIDE = "PRJ-side";
const business = () => ({ business: true, name: "Side one", personal: "PRJ-personal", sides: [{ project: SIDE, kind: "job", name: "Side one" }] });
async function openList(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "Change" }));
}
const holiday = (name: string, over: Partial<S["SideHolidayView"]> = {}): S["SideHolidayView"] => ({ name, label: name, observed: true, chosen: false, ...over });

function api(holidays: S["SideHolidayView"][], extra: Routes = {}, personal = false) {
  return fakeApi({
    "GET setup/business": business,
    [`GET sides/${SIDE}/holidays`]: () => ({ side: SIDE, personal, calendar: "en-US", holidays, read_version: 4 }),
    ...extra,
  });
}

test("each holiday is a row saying whether the side takes it off, and whether that is the person's choice or the calendar's", async () => {
  api([holiday("Veterans Day"), holiday("Labor Day", { observed: false, chosen: true })]);
  renderApp(<SideHolidays side={SIDE} />);
  const user = userEvent.setup();
  await openList(user);
  expect(await screen.findByRole("heading", { name: "Holidays" })).toBeInTheDocument();
  const veterans = screen.getByText("Veterans Day").closest("li")!;
  expect(veterans).toHaveTextContent("From your holiday calendar");
  expect(within(veterans).getByRole("combobox", { name: /Veterans Day/ })).toHaveTextContent("Day off");
  const labor = screen.getByText("Labor Day").closest("li")!;
  expect(labor).toHaveTextContent("Your choice");
  expect(within(labor).getByRole("combobox", { name: /Labor Day/ })).toHaveTextContent("Working day");
});

test("choosing Working day acts at once with the version it read, says so, and Undo undoes it", async () => {
  const user = userEvent.setup();
  const calls = api([holiday("Veterans Day")], {
    [`POST sides/${SIDE}/holidays/Veterans%20Day`]: () => ({ changeset: "CS-1" }),
    "POST changesets/CS-1/undo": () => ({ restored: [SIDE], skipped: [] }),
  });
  renderApp(<SideHolidays side={SIDE} />);
  await openList(user);
  await user.click(await screen.findByRole("combobox", { name: /Veterans Day/ }));
  await user.click(await screen.findByRole("option", { name: "Working day" }));
  await waitFor(() => expect(calls.find((c) => c.route.startsWith(`POST sides/${SIDE}/holidays`))?.body).toEqual({ observed: false, read_version: 4 }));
  expect(await screen.findByText("Veterans Day is a working day here.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("As the calendar has it is offered only on the person's own choice, and sends null", async () => {
  const user = userEvent.setup();
  const calls = api([holiday("Veterans Day"), holiday("Labor Day", { chosen: true })], {
    [`POST sides/${SIDE}/holidays/Labor%20Day`]: () => ({ changeset: "CS-2" }),
  });
  renderApp(<SideHolidays side={SIDE} />);
  await openList(user);
  await user.click(await screen.findByRole("combobox", { name: /Veterans Day/ }));
  expect(screen.queryByRole("option", { name: "As the calendar has it" })).toBeNull();
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("combobox", { name: /Labor Day/ }));
  await user.click(await screen.findByRole("option", { name: "As the calendar has it" }));
  await waitFor(() => expect(calls.find((c) => c.route.endsWith("holidays/Labor%20Day"))?.body).toEqual({ observed: null, read_version: 4 }));
});

test("a refused change says why in plain words", async () => {
  const user = userEvent.setup();
  api([holiday("Veterans Day")], {
    [`POST sides/${SIDE}/holidays/Veterans%20Day`]: () => new Refuse(409, "Personal keeps the workspace's holidays."),
  });
  renderApp(<SideHolidays side={SIDE} />);
  await openList(user);
  await user.click(await screen.findByRole("combobox", { name: /Veterans Day/ }));
  await user.click(await screen.findByRole("option", { name: "Working day" }));
  expect(await screen.findByText(/Personal keeps the workspace's holidays\./)).toBeInTheDocument();
});

test("nothing is drawn for Personal, which keeps the calendar, or for a project that is not a side", async () => {
  api([holiday("Veterans Day")], {}, true);
  const personal = renderApp(<SideHolidays side={SIDE} />);
  await waitFor(() => expect(personal.container.querySelector("[data-side-holidays]")).toBeNull());
  api([holiday("Veterans Day")]);
  const other = renderApp(<SideHolidays side="PRJ-other" />);
  await waitFor(() => expect(other.container.querySelector("[data-side-holidays]")).toBeNull());
});

test("a calendar with no holidays says so", async () => {
  api([]);
  renderApp(<SideHolidays side={SIDE} />);
  expect(await screen.findByText("Your holiday calendar has no holidays to choose from.")).toBeInTheDocument();
});

test("twelve holidays are one line with a Change button until the person opens them (S-1355)", async () => {
  const user = userEvent.setup();
  api(Array.from({ length: 12 }, (_, i) => holiday(`Holiday ${i + 1}`)));
  renderApp(<SideHolidays side={SIDE} />);
  expect(await screen.findByText("12 holidays on your calendar.")).toBeInTheDocument();
  expect(screen.queryByText("Holiday 1")).toBeNull();
  await openList(user);
  expect(screen.getByText("Holiday 12")).toBeInTheDocument();
});
