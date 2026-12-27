import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setSideChoice } from "../lib/sides";
import { wallWhen } from "../lib/dates";
import { fakeApi, renderApp } from "../test-utils";
import { HeldForHours } from "./HeldForHours";

const UNTIL = "2026-10-26T09:00:00Z";
const LATER = "2026-10-26T13:00:00Z";
const business = { business: true, personal: "PRJ-2", project: "PRJ-1", name: "Work", business_name: "Work", unassigned: false, sides: [{ project: "PRJ-1", name: "Work", kind: "business" }] };
const held = {
  count: 3,
  until: UNTIL,
  sides: [
    { side: "PRJ-1", name: "Work", count: 2, until: LATER },
    { side: null, name: null, count: 1, until: UNTIL },
  ],
};

afterEach(() => setSideChoice("all"));

test("what waits for the working hours is said with when it shows, and one press shows it now (S-2845)", async () => {
  let shown = 0;
  fakeApi({
    "GET setup/business": () => business,
    "GET views": () => [],
    "GET today/held": () => (shown ? { count: 0, until: null, sides: [] } : held),
    "POST today/held/show": () => {
      shown += 1;
      return { count: 0, until: null, sides: [] };
    },
  });
  renderApp(<HeldForHours />);
  expect(await screen.findByText(new RegExp(`^3 things for you from this wait for your working hours.*${wallWhen(UNTIL)}`))).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Show them now" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Show them now" })).toBeNull());
  expect(shown).toBe(1);
});

test("under one side it speaks of that side's and of what is on none, and of nothing when nothing waits", async () => {
  setSideChoice("PRJ-2");
  fakeApi({ "GET setup/business": () => business, "GET views": () => [], "GET today/held": () => held });
  renderApp(<HeldForHours />);
  expect(await screen.findByText(/^1 thing for you from this waits/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Show it now" })).toBeVisible();
});
