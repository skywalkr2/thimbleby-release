import "@testing-library/jest-dom/vitest";
import userEvent from "@testing-library/user-event";
import { screen, waitFor, within } from "@testing-library/react";
import type { S } from "../lib/api";
import { fakeApi, renderApp } from "../test-utils";
import { PersonSides } from "./PersonSides";

const own = (over: Partial<S["SidePerson"]>): S["SidePerson"] => ({ id: "P-1", version: 1, name: "Ana Person", roles: [], stance: null, org: null, org_name: null, team: null, team_name: null, why_they_matter: null, track_only: false, since: null, dates: [], ...over });

test("a person on two sides has one section for each, with only that side's roles", async () => {
  fakeApi({
    "GET settings": () => ({ items: [] }),
    "GET people/P-1/memberships": () => ({
      person: "P-1",
      sides: [
        { side: "PRJ-job", side_name: "The job", person: own({ roles: [{ name: "peer consultant", note: null }], stance: "alongside" }) },
        { side: "PRJ-biz", side_name: "The gig", person: own({ roles: [{ name: "beta reader", note: null }, { name: "beta tester", note: null }] }) },
      ],
    }),
  });
  renderApp(<PersonSides person="P-1" version={1} stance={null} trackOnly={false} />);
  const job = await screen.findByRole("region", { name: "On The job" });
  const biz = screen.getByRole("region", { name: "On The gig" });
  expect(job).toHaveTextContent("peer consultant");
  expect(job).not.toHaveTextContent("beta");
  expect(biz).toHaveTextContent("beta reader, beta tester");
  expect(biz).not.toHaveTextContent("peer consultant");
  expect(within(biz).getByRole("button", { name: "Edit" })).toBeInTheDocument();
});

test("a person on no side, or when the sides cannot be read, keeps the one stance choice", async () => {
  fakeApi({ "GET settings": () => ({ items: [] }), "GET people/P-1/memberships": () => ({ person: "P-1", sides: [] }) });
  renderApp(<PersonSides person="P-1" version={1} stance={null} trackOnly={false} />);
  expect(await screen.findByRole("combobox", { name: "How you work with them" })).toBeInTheDocument();
});

test("S-1126: the Personal side is a section of its own whose Edit holds the important dates and asks no work question, and a work side keeps none", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET settings": () => ({ items: [] }),
    "GET setup/business": () => ({ business: true, name: "Shop", personal: "PRJ-personal", sides: [{ project: "PRJ-shop", name: "Shop", kind: "business" }], chosen: "both" }),
    "GET people/P-1/memberships": () => ({
      person: "P-1",
      sides: [
        { side: "PRJ-personal", side_name: "Personal", person: own({ dates: [{ name: "Birthday", month: 3, day: 14, year: null, next_on: "2027-03-14" }] }) },
        { side: "PRJ-shop", side_name: "Shop", person: own({ roles: [{ name: "supplier", note: null }] }) },
      ],
    }),
  });
  renderApp(<PersonSides person="P-1" version={1} stance={null} trackOnly={false} />);
  const personal = await screen.findByRole("region", { name: "On Personal" });
  const shop = screen.getByRole("region", { name: "On Shop" });
  // The work question is asked of the work side only.
  expect(within(shop).getByRole("combobox", { name: "How you work with them" })).toBeInTheDocument();
  await waitFor(() => expect(within(personal).queryByRole("combobox", { name: "How you work with them" })).toBeNull());
  await user.click(within(personal).getByRole("button", { name: "Edit" }));
  expect(await screen.findByRole("button", { name: "Remove this date" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await user.click(within(shop).getByRole("button", { name: "Edit" }));
  await screen.findByRole("textbox", { name: "Role 1" });
  expect(screen.queryByRole("button", { name: "Add a date" })).toBeNull();
});
