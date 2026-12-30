// The question about whom something is from (design 6.7): who first, from the people on file who could fit, then their side;
// a business is asked about by its mail; one answer is one press with Undo.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { besidePane, fakeApi, renderApp, type Routes } from "../test-utils";
import { LineDetail } from "./TodayDetail";

type Line = S["QueueLineView"];

beforeEach(() => besidePane());
afterEach(() => vi.unstubAllGlobals());

const HOME = { side: "PRJ-1", name: "Home" };
const SHOP = { side: "PRJ-2", name: "The shop" };
const known = { id: "P-2", name: "Wren Aldous", full_name: "Wren Aldous", display_name: "Wren Aldous", status: "active", is_pm: false } as unknown as S["PersonView"];
const other = { ...known, id: "P-3", name: "Tamsin Orrell", full_name: "Tamsin Orrell", display_name: "Tamsin Orrell" } as S["PersonView"];

function question(over: Partial<S["WhoseQuestion"]> = {}): S["WhoseQuestion"] {
  return {
    key: "who:wren@quarry.example.com",
    about: "who",
    name: "W. Aldous",
    address: "wren@quarry.example.com",
    person: null,
    person_name: null,
    forged: false,
    items: [
      { kind: "action", id: "ACT-1", text: "Send the form back" },
      { kind: "action", id: "ACT-2", text: "Book the room" },
    ],
    candidates: [{ person: "P-2", name: "Wren Aldous", why: "first_name" }],
    ...over,
  };
}

function open(q: S["WhoseQuestion"], extra: Routes = {}) {
  const line = { key: `whose:${q.key}`, group: "decide", kind: "whose", state: q.about, count: q.items.length, untrusted: true, unpriced: 0, actions: [], questions: [], outcome: {} } as unknown as Line;
  const calls = fakeApi({
    "GET whose": () => ({ questions: [q], sides: [HOME, SHOP] }),
    "GET people": () => [known, other],
    "POST whose/answer": () => ({ changeset: "CS-1", count: 2, side: "The shop", person: "P-2", person_name: "Wren Aldous" }),
    "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [], kept: [] }),
    ...extra,
  });
  renderApp(<LineDetail line={line} />);
  return () => calls.filter((c) => c.route === "POST whose/answer").map((c) => c.body);
}

test("who it is from: the person who could fit is one press, with why, and what waits is listed", async () => {
  const user = userEvent.setup();
  const sent = open(question());
  expect(await screen.findByText("This came from W. Aldous (wren@quarry.example.com).")).toBeInTheDocument();
  const waits = screen.getByRole("list", { name: "The 2 things that wait for your answer" });
  expect(within(waits).getAllByRole("listitem")).toHaveLength(2);
  expect(within(screen.getByRole("list", { name: "People it could be" })).getByText("The name fits")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "It's Wren Aldous" }));
  await waitFor(() => expect(sent()).toEqual([{ key: "who:wren@quarry.example.com", person: "P-2", business: false, sides: [] }]));
  expect(await screen.findByText(/Filed 2 things under The shop/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
});

test("someone new is a name to confirm, and nothing goes with the name empty", async () => {
  const user = userEvent.setup();
  const sent = open(question({ candidates: [] }));
  const box = await screen.findByRole("textbox", { name: "Someone new" });
  expect(box).toHaveValue("W. Aldous");
  await user.clear(box);
  expect(screen.getByRole("button", { name: "Add them" })).toBeDisabled();
  await user.type(box, "Idris Venn{Enter}");
  await waitFor(() => expect(sent()).toEqual([{ key: "who:wren@quarry.example.com", name: "Idris Venn", business: false, sides: [] }]));
});

test("a name typed as someone new that somebody on file has asks first: that's them, or someone else with the name", async () => {
  const user = userEvent.setup();
  const sent = open(question({ candidates: [] }));
  const box = await screen.findByRole("textbox", { name: "Someone new" });
  await user.clear(box);
  await user.type(box, "Tamsin Orrell{Enter}");
  expect(await screen.findByText("Tamsin Orrell is saved already. Is that them?")).toBeInTheDocument();
  expect(sent()).toEqual([]);
  await user.click(screen.getByRole("button", { name: "Someone else with the same name" }));
  await waitFor(() => expect(sent()).toEqual([{ key: "who:wren@quarry.example.com", name: "Tamsin Orrell", distinct: true, business: false, sides: [] }]));
});

test("a business has no person: its mail gets one side", async () => {
  const user = userEvent.setup();
  const sent = open(question({ candidates: [] }));
  await user.click(await screen.findByRole("button", { name: "It's a business or a service" }));
  await user.click(within(screen.getByRole("list", { name: "Which side is its mail for?" })).getByRole("button", { name: "The shop" }));
  await waitFor(() => expect(sent()).toEqual([{ key: "who:wren@quarry.example.com", business: true, sides: ["PRJ-2"] }]));
});

test("a person can be on more than one side; a side has to be chosen to save", async () => {
  const user = userEvent.setup();
  const sent = open(question({ key: "side:P-2", about: "side", person: "P-2", person_name: "Wren Aldous", candidates: [] }));
  await user.click(await screen.findByRole("button", { name: "More than one" }));
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  await user.click(screen.getByRole("checkbox", { name: "Home" }));
  await user.click(screen.getByRole("checkbox", { name: "The shop" }));
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent()).toEqual([{ key: "side:P-2", business: false, sides: ["PRJ-1", "PRJ-2"] }]));
});

test("a forged message says so and asks only where what is listed goes", async () => {
  open(question({ key: "item:SRC-1", about: "item", forged: true, candidates: [] }));
  expect(await screen.findByText(/the mail service found it isn't/)).toBeInTheDocument();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.queryByRole("button", { name: "More than one" })).toBeNull();
});

test("a question about one item doesn't say its words again, and says what an answer does; one about two lists both", async () => {
  const [first, second] = question({}).items;
  open(question({ key: "item:ACT-1", about: "item", items: [first], candidates: [] }));
  expect(await screen.findByText("Nothing in it says which. Your answer files this one and nothing else.")).toBeInTheDocument();
  expect(screen.queryByText(first.text)).toBeNull();
  open(question({ key: "item:SRC-1", about: "item", items: [first, second], candidates: [] }));
  expect(await screen.findByText("Nothing in it says which. Your answer files these and nothing else.")).toBeInTheDocument();
  expect(screen.getByText(first.text)).toBeInTheDocument();
  expect(screen.getByText(second.text)).toBeInTheDocument();
});

test("a question that was answered already says it is gone", async () => {
  open(question(), { "GET whose": () => ({ questions: [], sides: [HOME, SHOP] }) });
  await waitFor(() => expect(screen.queryByRole("button", { name: "It's Wren Aldous" })).toBeNull());
  expect(screen.queryByRole("textbox")).toBeNull();
});

const NEW = { key: "who:wren@quarry.example.com", about: "new", name: "Wren Aldous", candidates: [] } as const;

test("someone new the message names is one press on a side, with no name to type", async () => {
  const user = userEvent.setup();
  const sent = open(question({ ...NEW, candidates: [] }));
  expect(await screen.findByText("This came from Wren Aldous (wren@quarry.example.com).")).toBeInTheDocument();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.getByRole("button", { name: "More than one" })).toBeInTheDocument();
  await user.click(within(screen.getByRole("list", { name: "Choose a side" })).getByRole("button", { name: "The shop" }));
  await waitFor(() => expect(sent()).toEqual([{ key: NEW.key, business: false, sides: ["PRJ-2"] }]));
});

test("someone new can be a business, or someone the person knows, picked from the people on file", async () => {
  const user = userEvent.setup();
  const sent = open(question({ ...NEW, candidates: [] }));
  await user.click(await screen.findByRole("button", { name: "It's a business or a service" }));
  expect(screen.getByRole("list", { name: "Which side is its mail for?" })).toBeInTheDocument();
  expect(screen.queryByRole("list", { name: "Choose a side" })).toBeNull(); // one list of sides at a time, so a press can only mean one thing
  await user.click(screen.getByRole("button", { name: "It's someone I know" }));
  expect(screen.queryByRole("list", { name: "Which side is its mail for?" })).toBeNull();
  await user.click(await screen.findByRole("combobox", { name: "Someone you know" }));
  await user.click(await screen.findByRole("option", { name: /Tamsin Orrell/ }));
  await waitFor(() => expect(sent()).toEqual([{ key: NEW.key, person: "P-3", business: false, sides: [] }]));
});
