import { vi } from "vitest";
// "Who is <name>?" from a message comes first in the side panel with its answers together, and the rest of what the
// message added waits in a fold, so the person sees what to do before the long list.
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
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
  const fold = screen.getByRole("button", { name: "Everything else from this message" });
  expect(fold).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText("The order number is kept")).toBeNull();
  await user.click(fold);
  expect(await screen.findByText("The order number is kept")).toBeInTheDocument();
  expect(within(document.body).getAllByRole("button", { name: "It’s a business, not a person" }).length).toBeGreaterThan(0);
});
