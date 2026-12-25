import { useQuery } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { api, type S } from "../lib/api";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { PeopleOffersLine, isPeopleOffer } from "./LearnedToday";

/** The people lines of the queue on their own, as the Today queue draws them among the others. */
function PeopleLines() {
  const queue = useQuery({ queryKey: ["today", "queue", "all"], queryFn: () => api.todayQueue() });
  const lines = (queue.data ?? []).filter(isPeopleOffer);
  return lines.map((line) => <PeopleOffersLine key={line.key} line={line} />);
}

function line(over: Partial<S["QueueLineView"]> = {}): S["QueueLineView"] {
  return { key: "people_offers", group: "review", kind: "people_offers", count: 3, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over };
}

function show(lines: S["QueueLineView"][], routes: Routes = {}) {
  const calls = fakeApi({ "GET today/queue": () => lines, ...routes });
  renderApp(<PeopleLines />);
  return calls;
}

const posted = (calls: { route: string; body: unknown }[], route: string) => calls.find((c) => c.route === route)?.body;

const offer = (over: Partial<S["PersonOfferView"]> = {}): S["PersonOfferView"] => ({
  id: "POFR-1",
  version: 1,
  name: "Dana Sample",
  address: "dana@example.com",
  why: "Writes to you every week and you reply: likely your accountant.",
  relation: "your accountant",
  sides: ["Work"],
  count: 12,
  offered: true,
  copies: 0,
  messages: [],
  business: false,
  ...over,
});

test("a person the assistant offered is a row of its own line on Today, and Add to People adds them in one change with Undo (S-0534, H5-78)", async () => {
  const user = userEvent.setup();
  const calls = show([line({ count: 1 })], {
    "GET knowledge/people": () => ({ people: [offer()] }),
    "POST knowledge/people/POFR-1/keep": () => ({ changeset: "CS-31" }),
    "POST changesets/CS-31/undo": () => ({ restored: [0], skipped: [] }),
  });
  expect(await screen.findByRole("region", { name: "People" })).toHaveTextContent("Pick whether to add the person found in your mail");
  await user.click(await screen.findByRole("button", { name: "Pick" }));
  const drawer = await screen.findByRole("dialog", { name: "People found in your mail" });
  const row = await within(drawer).findByRole("listitem");
  expect(row).toHaveTextContent("Dana Sample");
  expect(row).toHaveTextContent("Added as your accountant · On Work · 12 messages between you");
  await user.click(within(row).getByRole("button", { name: "Add to People" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST knowledge/people/POFR-1/keep")).toBe(true));
  expect(await screen.findByText("Added Dana Sample to People.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-31/undo")).toBe(true));
});

test("Not this one leaves the offered person out, with Undo", async () => {
  const user = userEvent.setup();
  const calls = show([line({ count: 1 })], {
    "GET knowledge/people": () => ({ people: [offer({ relation: null, sides: [] })] }),
    "POST knowledge/people/POFR-1/not-this-one": () => ({ changeset: "CS-32" }),
    "POST changesets/CS-32/undo": () => ({ restored: [0], skipped: [] }),
  });
  await user.click(await screen.findByRole("button", { name: "Pick" }));
  const row = await within(await screen.findByRole("dialog", { name: "People found in your mail" })).findByRole("listitem");
  expect(row).not.toHaveTextContent("Added as");
  await user.click(within(row).getByRole("button", { name: "More actions for Dana Sample" }));
  await user.click(await screen.findByRole("menuitem", { name: "Not this one" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST knowledge/people/POFR-1/not-this-one")).toBe(true));
  expect(await screen.findByText("Left out Dana Sample. They won't be offered again.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-32/undo")).toBe(true));
});

const heldOnly = (over: Partial<S["PersonOfferView"]> = {}) =>
  offer({
    id: "hold:CS-7:0",
    name: "Sender Agent",
    address: "agent@example.com",
    why: "",
    relation: null,
    sides: [],
    count: 0,
    offered: false,
    hold: { changeset: "CS-7", op: 0 },
    copies: 7,
    messages: ["Listing one", "Listing two"],
    ...over,
  });

test("a sender seven messages name is one row that says so, with the messages and no label calling them a person (S-1288)", async () => {
  const user = userEvent.setup();
  show([line({ count: 1 })], {
    "GET knowledge/people": () => ({ people: [heldOnly({ group: "House search" })] }),
  });
  await user.click(await screen.findByRole("button", { name: "Pick" }));
  const drawer = await screen.findByRole("dialog", { name: "People found in your mail" });
  const rows = await within(drawer).findAllByRole("listitem");
  expect(rows).toHaveLength(1);
  expect(rows[0]).toHaveTextContent("Sender Agent");
  expect(rows[0]).toHaveTextContent("Named in 7 messages");
  expect(rows[0]).toHaveTextContent("Named in: Listing one, Listing two");
  expect(rows[0]).toHaveTextContent("Their mail is in the offer \u201cHouse search\u201d, which waits beside this.");
  expect(drawer).not.toHaveTextContent(/A person/);
});

test("Add to People on a person only messages name answers the first held add and Undo takes the yes back (S-1288)", async () => {
  const user = userEvent.setup();
  const calls = show([line({ count: 1 })], {
    "GET knowledge/people": () => ({ people: [heldOnly()] }),
    "POST changesets/CS-7/ops/0/release": () => ({ ok: "CS-7" }),
    "POST changesets/CS-7/ops/0/unrelease": () => ({ restored: [0], skipped: [], kept: [] }),
  });
  await user.click(await screen.findByRole("button", { name: "Pick" }));
  const row = await within(await screen.findByRole("dialog", { name: "People found in your mail" })).findByRole("listitem");
  await user.click(within(row).getByRole("button", { name: "Add to People" }));
  await waitFor(() => expect(posted(calls, "POST changesets/CS-7/ops/0/release")).toEqual({ person: null }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-7/ops/0/unrelease")).toBe(true));
});

test("a name that is a business on file says so and its one answer adds nobody (S-1288)", async () => {
  const user = userEvent.setup();
  const calls = show([line({ count: 1 })], {
    "GET knowledge/people": () => ({ people: [heldOnly({ name: "Corner Books", copies: 1, business: true })] }),
    "POST changesets/CS-7/ops/0/decline": () => ({ ok: "CS-7", request: null }),
    "POST changesets/CS-7/ops/0/undecline": () => ({ ok: "CS-7" }),
  });
  await user.click(await screen.findByRole("button", { name: "Pick" }));
  const row = await within(await screen.findByRole("dialog", { name: "People found in your mail" })).findByRole("listitem");
  expect(row).toHaveTextContent("A business");
  expect(within(row).queryByRole("button", { name: "Add to People" })).toBeNull();
  await user.click(within(row).getByRole("button", { name: "It's a business" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-7/ops/0/decline")).toBe(true));
  expect(await screen.findByText("Corner Books is a business, not a person. They won't be offered again.")).toBeInTheDocument();
});

test("with nobody left to add, the open list says so", async () => {
  const user = userEvent.setup();
  show([line({ count: 1 })], { "GET knowledge/people": () => ({ people: [] }) });
  await user.click(await screen.findByRole("button", { name: "Pick" }));
  expect(await within(await screen.findByRole("dialog")).findByText("Nobody is left to add.")).toBeInTheDocument();
});
