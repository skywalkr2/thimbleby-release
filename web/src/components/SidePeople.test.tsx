import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { SidePeople } from "./SidePeople";

const SIDE = "PRJ-side";
const business = () => ({ business: true, name: "Side one", personal: "PRJ-personal", sides: [{ project: SIDE, kind: "job", name: "Side one" }] });

function member(id: string, name: string, over: Partial<S["SidePerson"]> = {}): S["SidePerson"] {
  return { id, version: 1, name, roles: [], stance: null, org: null, org_name: null, team: null, team_name: null, why_they_matter: null, track_only: false, since: null, dates: [], ...over };
}

function api(people: S["SidePerson"][], addable: { id: string; name: string }[] = [], extra: Routes = {}) {
  return fakeApi({
    "GET setup/business": business,
    [`GET sides/${SIDE}/people`]: () => ({ side: SIDE, people, addable }),
    "GET organizations": () => [{ id: "ORG-1", name: "Org one", aliases: [], notes: null, people: 0, side: null, side_kind: null }],
    "GET teams": () => [{ id: "TM-1", name: "Team one", people: [] }],
    ...extra,
  });
}

test("a person on the side is one row with their roles, stance, organization and team, and the name links to their page", async () => {
  api([member("P-1", "Ana Person", { roles: [{ name: "peer consultant", note: null }], stance: "alongside", org: "ORG-1", org_name: "Org one", team_name: "Team one" })]);
  renderApp(<SidePeople side={SIDE} />);
  const link = await screen.findByRole("link", { name: "Ana Person" });
  expect(link.getAttribute("href")).toMatch(/#records\/person\/P-1$/);
  const row = link.closest("li")!;
  expect(row).toHaveTextContent("peer consultant");
  expect(row).toHaveTextContent("I work alongside them");
  expect(row).toHaveTextContent("Org one");
  expect(row).toHaveTextContent("Team one");
});

test("a side with only the person says no one else, and still offers the saved people to add", async () => {
  api([], [{ id: "P-9", name: "Zed Saved" }]);
  renderApp(<SidePeople side={SIDE} />);
  expect(await screen.findByText("No one else is on this side yet.")).toBeInTheDocument();
  expect(screen.getByRole("combobox", { name: "Add someone" })).toBeInTheDocument();
});

test("nothing is drawn for a project that is not a side", async () => {
  api([]);
  const { container } = renderApp(<SidePeople side="PRJ-other" />);
  await waitFor(() => expect(container.querySelector("[data-side-people]")).toBeNull());
});

test("adding someone is picked from the saved people, adds them with no typing and opens what they are here with the cursor in it", async () => {
  const user = userEvent.setup();
  let joined = false;
  const calls = api([], [{ id: "P-9", name: "Zed Saved" }], {
    [`POST sides/${SIDE}/people`]: () => {
      joined = true;
      return { changeset: "CS-3" };
    },
    [`GET sides/${SIDE}/people`]: () => ({ side: SIDE, people: joined ? [member("P-9", "Zed Saved")] : [], addable: joined ? [] : [{ id: "P-9", name: "Zed Saved" }] }),
  });
  renderApp(<SidePeople side={SIDE} />);
  await user.click(await screen.findByRole("combobox", { name: "Add someone" }));
  await user.click(await screen.findByRole("option", { name: "Zed Saved" }));
  await waitFor(() => expect(calls.find((c) => c.route === `POST sides/${SIDE}/people`)?.body).toEqual({ person: "P-9", fields: {} }));
  const form = await screen.findByRole("form", { name: "What Zed Saved is here" });
  await waitFor(() => expect(within(form).getByRole("textbox", { name: "Role 1" })).toHaveFocus());
});

test("Edit saves only the fields that changed, with the roles as a list, and Undo undoes it", async () => {
  const user = userEvent.setup();
  const calls = api([member("P-1", "Ana Person", { roles: [{ name: "beta reader", note: null }] })], [], {
    [`POST sides/${SIDE}/people/P-1`]: () => ({ changeset: "CS-1" }),
    "POST changesets/CS-1/undo": () => ({ restored: ["P-1"], skipped: [] }),
  });
  renderApp(<SidePeople side={SIDE} />);
  await user.click(await screen.findByRole("button", { name: /More actions for Ana Person/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const form = await screen.findByRole("form", { name: "What Ana Person is here" });
  await user.click(within(form).getByRole("button", { name: "Add a role" }));
  await user.type(within(form).getByRole("textbox", { name: "Role 2" }), "beta tester");
  await user.click(within(form).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === `POST sides/${SIDE}/people/P-1`)?.body).toEqual({ roles: [{ name: "beta reader", note: null }, { name: "beta tester", note: null }], read_version: 1 }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("Cancel closes the form and sends nothing", async () => {
  const user = userEvent.setup();
  const calls = api([member("P-1", "Ana Person")]);
  renderApp(<SidePeople side={SIDE} />);
  await user.click(await screen.findByRole("button", { name: /More actions for Ana Person/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  await user.click(await screen.findByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("form")).toBeNull();
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
});

test("Remove from this side acts at once with an Undo toast", async () => {
  const user = userEvent.setup();
  const calls = api([member("P-1", "Ana Person")], [], {
    [`POST sides/${SIDE}/people/P-1/remove`]: () => ({ changeset: "CS-2" }),
    "POST changesets/CS-2/undo": () => ({ restored: ["P-1"], skipped: [] }),
  });
  renderApp(<SidePeople side={SIDE} />);
  await user.click(await screen.findByRole("button", { name: /More actions for Ana Person/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove from this side" }));
  await waitFor(() => expect(calls.some((c) => c.route === `POST sides/${SIDE}/people/P-1/remove`)).toBe(true));
  expect(await screen.findByText("Took Ana Person off this side.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-2/undo")).toBe(true));
});

test("a removed person's row leaves when the removal is answered, before the list is read again", async () => {
  const user = userEvent.setup();
  let reads = 0;
  // The first read answers; every read after it never does, as on a server too busy to answer the list soon.
  const calls = api([member("P-1", "Ana Person"), member("P-2", "Ben Other")], [], {
    [`GET sides/${SIDE}/people`]: () => {
      reads += 1;
      return reads === 1
        ? { side: SIDE, people: [member("P-1", "Ana Person"), member("P-2", "Ben Other")], addable: [] }
        : new Promise(() => undefined);
    },
    [`POST sides/${SIDE}/people/P-1/remove`]: () => ({ changeset: "CS-2" }),
  });
  renderApp(<SidePeople side={SIDE} />);
  await user.click(await screen.findByRole("button", { name: /More actions for Ana Person/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove from this side" }));
  expect(await screen.findByText("Took Ana Person off this side.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("link", { name: "Ana Person" })).not.toBeInTheDocument());
  expect(screen.getByRole("link", { name: "Ben Other" })).toBeInTheDocument();
  expect(calls.some((c) => c.route === `POST sides/${SIDE}/people/P-1/remove`)).toBe(true);
});


test("Undo of Remove brings the row back when the Undo is answered, before the list is read again", async () => {
  const user = userEvent.setup();
  let reads = 0;
  // The first read answers; every read after it never does.
  const calls = api([member("P-1", "Ana Person"), member("P-2", "Ben Other")], [], {
    [`GET sides/${SIDE}/people`]: () => {
      reads += 1;
      return reads === 1 ? { side: SIDE, people: [member("P-1", "Ana Person"), member("P-2", "Ben Other")], addable: [] } : new Promise(() => undefined);
    },
    [`POST sides/${SIDE}/people/P-1/remove`]: () => ({ changeset: "CS-2" }),
    "POST changesets/CS-2/undo": () => ({ restored: ["P-1"], skipped: [] }),
  });
  renderApp(<SidePeople side={SIDE} />);
  await user.click(await screen.findByRole("button", { name: /More actions for Ana Person/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove from this side" }));
  await waitFor(() => expect(screen.queryByRole("link", { name: "Ana Person" })).not.toBeInTheDocument());
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  expect(await screen.findByRole("link", { name: "Ana Person" })).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST changesets/CS-2/undo")).toBe(true);
});

test("a project that is no side never asks for the people of one (S-2812)", async () => {
  const calls = fakeApi({ "GET setup/business": business });
  renderApp(<SidePeople side="PRJ-plain" />);
  await waitFor(() => expect(calls.some((c) => c.route === "GET setup/business")).toBe(true));
  await new Promise((done) => window.setTimeout(done, 30));
  expect(calls.filter((c) => c.route.startsWith("GET sides/"))).toEqual([]);
});
