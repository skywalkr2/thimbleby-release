import { vi } from "vitest";
// "Who is <name>?" from a message comes first in the side panel with its answers together, and the rest of what the
// message added waits in a fold, so the person sees what to do before the long list.
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { day } from "../lib/dates";
import { besidePane, fakeApi, renderApp } from "../test-utils";
import { LineDetail } from "./TodayDetail";

type Line = S["QueueLineView"];

beforeEach(() => besidePane());
afterEach(() => vi.unstubAllGlobals());

function op(index: number, title: string, extra: Partial<S["ChangeItem"]["changeset"] & object> | object = {}) {
  return { index, op: "fact", status: "applied", reason: null, group: `op${index}`, title, meta: { owners: [] }, evidence: null, record: { kind: "fact", id: `FACT-${index}` }, ask: null, ...extra };
}

const asked = op(0, "Pay for the book order", {
  op: "action.add",
  status: "held",
  reason: "Waiting for you to say who this is",
  record: null,
  ask: { id: "Q-1", status: "open", about: "held-op", name: "Example Books", options: [] },
});

const item = {
  id: "R-1",
  version: 1,
  dismissed: false,
  stage_task: false,
  first_go: false,
  refused: false,
  state: "review",
  waiting: null,
  created_at: "2026-10-09T14:00:00Z",
  note: null,
  source: null,
  source_title: "Your order",
  changeset: { id: "CS-1", summary: "", status: "held", reviewed: false, trust: "untrusted", ops: [asked, op(1, "The order number is kept")] },
} as unknown as S["ChangeItem"];

const line: Line = { key: "question:Q-1", group: "decide", kind: "who_is", count: 1, untrusted: true, unpriced: 0, actions: [], questions: [], outcome: {}, request: "R-1", question: "Q-1", changeset: "CS-1", op: 0 } as Line;

test("who a name is comes first with its answers, and the rest of the message is folded until opened", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET followups": () => [], "GET people": () => [], "GET changes/asking/Q-1": () => item, "GET changes/R-1": () => item });
  renderApp(<LineDetail line={line} />);
  expect(await screen.findByRole("button", { name: "It’s a business, not a person" })).toBeInTheDocument();
  const fold = await screen.findByRole("button", { name: "Everything from this message (2)" });
  expect(fold.querySelector("svg")).not.toBeNull();
  expect(fold).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText("The order number is kept")).toBeNull();
  await user.click(fold);
  expect(await screen.findByText("The order number is kept")).toBeInTheDocument();
  expect(within(document.body).getAllByRole("button", { name: "It’s a business, not a person" }).length).toBeGreaterThan(0);
});

test("the question and its answers stand first, then the to-do with its words, and its owner, day and who it was promised to are each said once (S-3140)", async () => {
  const todo = {
    ...asked,
    title: "Send the signed hire form",
    status: "applied",
    reason: null,
    record: { kind: "action", id: "ACT-1" },
    meta: { owners: [], due: "2026-10-13", promised_to: ["Robin Vale"] },
    evidence: { quote: "Dana Lark will send the signed hire form" },
    ask: { id: "Q-1", status: "open", about: "held-op", name: "Dana Lark", options: [] },
  };
  const note = { ...item, source: "SRC-1", changeset: { ...item.changeset!, trust: "trusted", ops: [todo] } };
  const promise = { action: "ACT-1", version: 1, text: todo.title, status: "open", quote: todo.evidence.quote, owners: [], mine: false, promised_to: [{ id: "PER-1", name: "Robin Vale" }], promised: true, due: "2026-10-13", due_words: null, due_check: false, basis: "said", said_by: null, origin: null, news: [] };
  fakeApi({
    "GET followups": () => [],
    "GET people": () => [{ id: "PER-1", name: "Robin Vale", is_pm: true }],
    "GET changes/asking/Q-1": () => note,
    "GET changes/R-1": () => note,
    "GET promises/ACT-1": () => promise,
  });
  const { container } = renderApp(<LineDetail line={line} />);
  const title = await screen.findByText("Send the signed hire form");
  const add = await screen.findByRole("button", { name: "Add Dana Lark" });
  await screen.findByText("Promised to");
  expect(add.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const said = (words: string) => container.textContent!.split(words).length - 1;
  await vi.waitFor(() => expect(said("You")).toBe(1));
  expect(said(day("2026-10-13"))).toBe(1);
  expect(said("Robin Vale")).toBe(0);
  expect(said("No owner yet")).toBe(1);
  expect(said(todo.evidence.quote)).toBe(1);
  // What can be changed is the same quiet Change as on a to-do's own page.
  expect(container.querySelectorAll("[data-value-line] [data-change]")).toHaveLength(4);
  expect(container.querySelector("[data-promise-line]")).toBeNull();
});

test("the fold says it is from my note when I wrote it, and is not there when the question is about all of it (S-3139)", async () => {
  const note = { ...item, changeset: { ...item.changeset!, trust: "trusted" } };
  const calls = { "GET followups": () => [], "GET people": () => [], "GET changes/asking/Q-1": () => note };
  fakeApi({ ...calls, "GET changes/R-1": () => note });
  const { unmount } = renderApp(<LineDetail line={line} />);
  expect(await screen.findByRole("button", { name: "Everything from this note (2)" })).toBeInTheDocument();
  unmount();
  fakeApi({ ...calls, "GET changes/R-1": () => ({ ...note, changeset: { ...note.changeset, ops: [asked] } }) });
  renderApp(<LineDetail line={line} />);
  expect(await screen.findByRole("button", { name: "It’s a business, not a person" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Everything from/ })).toBeNull();
});
