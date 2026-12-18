import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { fakeApi, renderApp } from "../test-utils";
import { BatchDetail } from "./BatchDetail";

type Line = S["QueueLineView"];

const item: Line = {
  key: "item:CS-1:0",
  group: "review",
  kind: "batch_item",
  count: 1,
  untrusted: false,
  unpriced: 0,
  actions: [],
  questions: [],
  outcome: {},
  what: "action",
  text: "Send two spine options",
  request: "REQ-1",
  changeset: "CS-1",
  op: 0,
};
const batch: Line = { ...item, key: "review:REQ-1", kind: "review", changesets: ["CS-1"], items: [item] };

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

test("the review pane on Today counts the time it is open, and says so once when it closes", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-10-28T09:00:00Z"));
  const calls = fakeApi({ "POST quality/review-time": () => ({ seconds: 95 }) });
  const { unmount } = renderApp(<BatchDetail line={batch} />);
  expect(screen.getByText("Send two spine options")).toBeInTheDocument();
  vi.setSystemTime(new Date("2026-10-28T09:01:35Z"));
  unmount();
  expect(calls.filter((c) => c.route === "POST quality/review-time").map((c) => c.body)).toEqual([{ screen: "today", seconds: 95 }]);
});

test("Correct is about one item: the box names it, only it is sent back, and it leaves the list at once", async () => {
  const second: Line = { ...item, key: "item:CS-1:1", text: "Book the room", op: 1 };
  const two: Line = { ...batch, items: [item, second] };
  const calls = fakeApi({ "POST changesets/CS-1/send-back": () => ({ request: "REQ-2" }) });
  const user = userEvent.setup();
  renderApp(<BatchDetail line={two} />);
  await user.click(screen.getByRole("button", { name: /Correct: Send two spine options/ }));
  await user.type(screen.getByLabelText(/differently about: Send two spine options/), "Not a to-do");
  await user.click(screen.getByRole("button", { name: "Send correction" }));
  expect(calls.filter((c) => c.route === "POST changesets/CS-1/send-back").map((c) => c.body)).toEqual([{ note: "Not a to-do", ops: [0] }]);
  await waitFor(() => expect(screen.queryByText("Send two spine options")).not.toBeInTheDocument());
  expect(screen.getByText("Book the room")).toBeInTheDocument();
});

test("Correct on one item says that sending it asks the assistant to revisit that item, and shows the estimate", async () => {
  const priced: Line = { ...batch, items: [{ ...item, estimate_usd: 0.4 }] };
  fakeApi({});
  const user = userEvent.setup();
  renderApp(<BatchDetail line={priced} />);
  await user.click(screen.getByRole("button", { name: /Correct: Send two spine options/ }));
  expect(screen.getByText(/asks Helper to revisit this item\. The whole note runs again with your correction\./)).toBeInTheDocument();
  expect(screen.getByText(/About \$0\.40/)).toBeInTheDocument();
});

test("each item shows where it came from, its side and its owner, and a draft shows its text", () => {
  const todo: Line = {
    ...item,
    title: { kind: "email", person_name: "Pat Example", topic: "Spine options" },
    project_name: "Launch",
    side_name: "Work",
    person_name: "Robin Sample",
  };
  const draft: Line = { ...item, key: "item:CS-1:1", what: "draft", text: "Draft new text for the week plan", draft: "Week one: the spine.", op: 1 };
  renderApp(<BatchDetail line={{ ...batch, items: [todo, draft] }} />);
  expect(screen.getByText(/Email from Pat Example/)).toBeInTheDocument();
  expect(screen.getByText(/Launch/)).toBeInTheDocument();
  expect(screen.getByText(/Robin Sample/)).toBeInTheDocument();
  expect(screen.getByText("Week one: the spine.")).toBeInTheDocument();
});

test("Correct is a quiet link on the item's row, never a second button beside the primary action", () => {
  renderApp(<BatchDetail line={batch} />);
  expect(screen.getByRole("button", { name: /Correct: Send two spine options/ })).toHaveAttribute("data-variant", "quiet");
  expect(screen.getByRole("button", { name: /^Keep (it|all \d+)$/ })).toHaveAttribute("data-variant", "primary");
});

test("a batch of only drafts is kept as drafts, and says what keeping does", () => {
  const draft: Line = { ...item, key: "item:CS-1:1", what: "draft", text: "The writing for 'Pay the installment'", draft: "Hello.", op: 1, title: { kind: "task", task: "action-work", subject: "Pay the installment", topic: "" } };
  renderApp(<BatchDetail line={{ ...batch, items: [draft] }} />);
  expect(screen.getByRole("button", { name: "Keep this draft" })).toHaveAttribute("data-variant", "primary");
  expect(screen.getByText(/Keeping marks it as looked over.*nothing is sent/)).toBeInTheDocument();
  // the draft is named by what it is for, never as the person's note
  expect(screen.getAllByText("The writing for 'Pay the installment'").length).toBeGreaterThan(0);
  expect(screen.queryByText("Your note")).toBeNull();
  expect(screen.queryByText(/Draft new text/)).toBeNull();
});

test("a batch with a to-do in it keeps its own words", () => {
  const draft: Line = { ...item, key: "item:CS-1:1", what: "draft", text: "The writing for 'X'", draft: "Hello.", op: 1 };
  renderApp(<BatchDetail line={{ ...batch, items: [item, draft] }} />);
  expect(screen.getByRole("button", { name: "Keep all 2" })).toBeInTheDocument();
});

test("something that could not be recorded is listed as a row that says so, with nothing to send back", () => {
  const refused: Line = { ...item, key: "item:CS-1:2", what: "refused", text: "Pay the first installment", op: 2 };
  renderApp(<BatchDetail line={{ ...batch, items: [item, refused] }} />);
  expect(screen.getByText("Not recorded")).toBeInTheDocument();
  expect(screen.getByText(/Nothing was changed\. If it matters, add it yourself in To-dos\./)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Correct: Pay the first installment/ })).toBeNull();
  expect(screen.queryByText(/isn't listed|aren't listed/)).toBeNull();
  // The refused row is not counted in what Keep all keeps.
  expect(screen.getByRole("button", { name: /^Keep (it|all 1)$/ })).toBeInTheDocument();
});

test("an item's full words are shown, wrapped, and every control and the item itself are named by the full words, not a short title", () => {
  const words = "Confirm in writing that the venue's loading dock closes at four so the proof boxes have to arrive before the afternoon shift and the hall manager wants the signed floor plan confirmed";
  const long: Line = { ...item, text: words, quote: "the loading dock closes at four", evidence_source: "SRC-1" };
  renderApp(<BatchDetail line={{ ...batch, items: [long] }} />);
  expect(screen.getByText(words)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: `Correct: ${words}` })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: `Show evidence: ${words}` })).toBeInTheDocument();
  expect(screen.getByRole("listitem", { name: words })).toBeInTheDocument();
});

const HOST = "tracking.example.com";
const LINK = "https://" + HOST + "/m/long/path?id=9";

test("an item's evidence opens and closes in place with the exact quote and a link to the source that shows its real domain, never raw HTML", async () => {
  const cited: Line = { ...item, quote: "send two spine options by Friday", evidence_source: "SRC-1" };
  const plain: Line = { ...item, key: "item:CS-1:1", text: "Book the room", op: 1 };
  fakeApi({
    "GET sources/SRC-1": () => ({
      id: "SRC-1",
      title: "Spine options",
      kind: "email",
      trust: "untrusted",
      received_at: "2026-10-12T09:00:00Z",
      url: LINK,
      text: `Hi, please send two spine options by Friday. <b>bold</b> ${LINK}`,
      limit: null,
    }),
  });
  const user = userEvent.setup();
  renderApp(<BatchDetail line={{ ...batch, items: [cited, plain] }} />);
  expect(screen.queryByRole("button", { name: /Show evidence: Book the room/ })).toBeNull();
  const toggle = screen.getByRole("button", { name: "Show evidence: Send two spine options" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  await user.click(toggle);
  expect(await screen.findByRole("link", { name: "Open the original" })).toHaveAttribute("href", LINK);
  expect(screen.getByRole("blockquote")).toHaveTextContent("send two spine options by Friday");
  expect(screen.getByText(`(${HOST})`)).toBeInTheDocument();
  expect(screen.getByText(/<b>bold<\/b>/)).toBeInTheDocument();
  expect(document.querySelector("[data-evidence] b")).toBeNull();
  const hide = screen.getByRole("button", { name: "Hide evidence: Send two spine options" });
  expect(hide).toHaveAttribute("aria-expanded", "true");
  await user.click(hide);
  expect(screen.queryByRole("blockquote")).toBeNull();
  expect(screen.queryByRole("link", { name: "Open the original" })).toBeNull();
});

test("Keep, Correct and an exact approval each give their own receipt, each said once", async () => {
  const held: Line = {
    ...item,
    key: "held:CS-8:0",
    kind: "held",
    changeset: "CS-8",
    op: 0,
    text: "Drop 'Confirm the seating plan'",
    held: { ask: "drop", item: "Confirm the seating plan", quote: "no longer needed", owners: [], told: ["Casey Moor"] },
  };
  const second: Line = { ...item, key: "item:CS-1:1", text: "Book the room", op: 1 };
  fakeApi({
    "GET changes": () => [],
    "POST changesets/CS-1/send-back": () => ({ request: "REQ-2" }),
    "POST changesets/CS-8/ops/0/release-with-note": () => ({ acts: [] }),
    "POST changesets/confirm": () => ({ signals: [] }),
  });
  const user = userEvent.setup();
  renderApp(<BatchDetail line={{ ...batch, items: [item, second, held] }} />);
  const receipts = () => [...document.querySelectorAll("[data-toast]")].map((t) => t.textContent ?? "");
  await user.click(screen.getByRole("button", { name: /Correct: Send two spine options/ }));
  await user.type(screen.getByLabelText(/differently about: Send two spine options/), "Not a to-do");
  await user.click(screen.getByRole("button", { name: "Send correction" }));
  await waitFor(() => expect(receipts()).toHaveLength(1));
  const corrected = receipts()[0];
  expect(corrected).toMatch(/Sent your correction\..*revisit: Send two spine options/);
  await user.click(screen.getByRole("button", { name: /Drop it and draft a note to them|Drop it/ }));
  await waitFor(() => expect(receipts()[0]).not.toBe(corrected));
  expect(receipts()).toHaveLength(1);
  const approved = receipts()[0];
  expect(approved).toMatch(/Confirm the seating plan/);
  await user.click(document.querySelector<HTMLElement>("[data-batch-end] button")!);
  await waitFor(() => expect(receipts()[0]).not.toBe(approved));
  expect(receipts()).toHaveLength(1);
  expect(new Set([corrected, approved, receipts()[0]]).size).toBe(3);
});

test("Keep all counts what it keeps and names it beside an item that waits for the person's own yes, which keeps its own control", async () => {
  const held: Line = {
    ...item,
    key: "held:CS-8:0",
    kind: "held",
    changeset: "CS-8",
    op: 0,
    text: "Drop 'Confirm the seating plan'",
    held: { ask: "drop", item: "Confirm the seating plan", quote: "no longer needed", owners: [], told: ["Casey Moor"] },
  };
  const second: Line = { ...item, key: "item:CS-1:1", text: "Book the room", op: 1 };
  fakeApi({ "GET changes": () => [] });
  renderApp(<BatchDetail line={{ ...batch, items: [item, second, held] }} />);
  expect(await screen.findByRole("button", { name: "Keep all 2 to-dos" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Keep all 2" })).toBeNull();
  expect(screen.getByRole("button", { name: "Drop it and draft a note to them" })).toBeInTheDocument();
});

test("beside an item that waits for the person's yes, a mix of kinds is kept as review items, and the waiting item keeps its own control", async () => {
  const held: Line = {
    ...item,
    key: "held:CS-8:0",
    kind: "held",
    changeset: "CS-8",
    op: 0,
    text: "Drop 'Confirm the seating plan'",
    held: { ask: "drop", item: "Confirm the seating plan", quote: "no longer needed", owners: [], told: ["Casey Moor"] },
  };
  const question: Line = { ...item, key: "item:CS-1:1", what: "question", text: "Which room?", op: 1 };
  const draft: Line = { ...item, key: "item:CS-1:2", what: "draft", text: "The writing for 'X'", draft: "Hello.", op: 2 };
  const onlyQuestions: Line = { ...question, key: "item:CS-1:3", text: "Which day?", op: 3 };
  fakeApi({ "GET changes": () => [] });
  const { unmount } = renderApp(<BatchDetail line={{ ...batch, items: [item, question, draft, held] }} />);
  expect(await screen.findByRole("button", { name: "Keep 3 review items" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Drop it and draft a note to them" })).toBeInTheDocument();
  unmount();
  renderApp(<BatchDetail line={{ ...batch, items: [question, onlyQuestions, held] }} />);
  expect(await screen.findByRole("button", { name: "Keep all 2 questions" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Drop it and draft a note to them" })).toBeInTheDocument();
});

// ---- B3.6: a refused item is never one to look over -------------------------------------------------------------------------

test("a batch whose every item was refused says nothing was done and offers nothing to keep, and a mixed one says how many of each", () => {
  const refused = (n: number): Line => ({ ...item, key: `item:CS-1:${n}`, what: "refused", text: `Pay installment ${n}`, op: n });
  const { unmount } = renderApp(<BatchDetail line={{ ...batch, changesets: [], items: [refused(0), refused(1)] }} />);
  expect(screen.getByText(/Nothing was done\./)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Keep/ })).toBeNull();
  expect(screen.queryByText(/not done$/)).toBeNull();
  unmount();
  // Even with a change on the line, nothing refused is offered as kept.
  const again = renderApp(<BatchDetail line={{ ...batch, items: [refused(0), refused(1)] }} />);
  expect(screen.queryByRole("button", { name: /^Keep/ })).toBeNull();
  again.unmount();
  renderApp(<BatchDetail line={{ ...batch, items: [item, refused(1)] }} />);
  expect(screen.getByText("1 done, 1 not done")).toBeInTheDocument();
  expect(screen.queryByText(/Nothing was done\./)).toBeNull();
  expect(screen.getByRole("button", { name: /^Keep (it|all 1)$/ })).toBeInTheDocument();
});

// ---- B3.1: a correction settles once, in place, announced, with the cursor on the replacement -------------------------------

function Swap(props: { first: Line; then: Line }) {
  const [line, setLine] = useState(props.first);
  return (
    <>
      <button onClick={() => setLine(props.then)}>swap</button>
      <BatchDetail line={line} />
    </>
  );
}

const keptA: Line = { ...item, key: "item:CS-1:0", text: "Send two spine options", op: 0 };
const sentBack: Line = { ...item, key: "item:CS-1:1", text: "Book the wrong room", op: 1 };
const keptB: Line = { ...item, key: "item:CS-1:2", text: "Pay the printer", op: 2 };
const replacement: Line = { ...item, key: "item:CS-2:0", text: "Book the right room", request: "REQ-2", changeset: "CS-2", op: 0 };
const before: Line = { ...batch, items: [keptA, sentBack, keptB], changesets: ["CS-1"] };
const settled: Line = {
  ...batch,
  key: "review:REQ-2",
  request: "REQ-2",
  changeset: "CS-2",
  replaces: ["review:REQ-1"],
  changesets: ["CS-2", "CS-1"],
  items: [keptA, replacement, keptB],
};

test("when a correction settles, its replacement is announced politely and takes the cursor, and nothing is listed twice", async () => {
  fakeApi({ "GET changes": () => [] });
  const user = userEvent.setup();
  renderApp(<Swap first={before} then={settled} />);
  await user.click(screen.getByRole("button", { name: "swap" }));
  const row = await screen.findByText("Book the right room");
  await waitFor(() => expect(row.closest("li")).toBe(document.activeElement));
  const status = (await screen.findByText(/Your correction is ready\. The new item is: Book the right room/)).closest("[role=status]");
  expect(status).toHaveAttribute("aria-live", "polite");
  expect(screen.queryByText("Book the wrong room")).toBeNull();
  const texts = [...document.querySelectorAll("[data-item-key]")].map((li) => li.querySelector("span:nth-of-type(2)")?.textContent);
  expect(texts).toEqual(["Send two spine options", "Book the right room", "Pay the printer"]);
});

test("a correction that added nothing says so, and the cursor goes to the nearest item that is left, not to the page", async () => {
  fakeApi({ "GET changes": () => [] });
  const user = userEvent.setup();
  renderApp(<Swap first={before} then={{ ...settled, items: [keptA, keptB] }} />);
  await user.click(screen.getByRole("button", { name: "swap" }));
  expect(await screen.findByText(/It added nothing new, so you are on the nearest item that is left\./)).toBeInTheDocument();
  await waitFor(() => expect(document.activeElement?.getAttribute("data-item-key")).not.toBeNull());
});

// ---- B3.3: a note being written is kept -------------------------------------------------------------------------------------

test("a correction note survives its batch being drawn again under a new line, and is still the open one", async () => {
  fakeApi({ "GET changes": () => [] });
  const user = userEvent.setup();
  renderApp(<Swap first={before} then={settled} />);
  await user.click(screen.getByRole("button", { name: /Correct: Pay the printer/ }));
  await user.type(screen.getByLabelText(/differently about: Pay the printer/), "Wrong printer");
  await user.click(screen.getByRole("button", { name: "swap" }));
  expect(await screen.findByDisplayValue("Wrong printer")).toBeInTheDocument();
});

test("a note whose item left the list is kept with a choice, and an item whose words changed offers the same choice", async () => {
  fakeApi({ "GET changes": () => [] });
  const user = userEvent.setup();
  const { unmount } = renderApp(<Swap first={before} then={{ ...settled, items: [keptA, replacement] }} />);
  await user.click(screen.getByRole("button", { name: /Correct: Pay the printer/ }));
  await user.type(screen.getByLabelText(/differently about: Pay the printer/), "Wrong printer");
  await user.click(screen.getByRole("button", { name: "swap" }));
  const kept = await screen.findByDisplayValue("Wrong printer");
  expect(kept).toHaveAttribute("readonly");
  expect(screen.getByText(/no longer in the list\. Your note is kept here/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Keep my note" }));
  expect(screen.queryByText(/no longer in the list/)).toBeNull();
  expect(screen.getByDisplayValue("Wrong printer")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Discard my note" }));
  expect(screen.queryByDisplayValue("Wrong printer")).toBeNull();
  unmount();

  const reworded: Line = { ...keptB, text: "Pay the printer in full" };
  renderApp(<Swap first={before} then={{ ...settled, items: [keptA, replacement, reworded] }} />);
  await user.click(screen.getByRole("button", { name: /Correct: Pay the printer/ }));
  await user.type(screen.getByLabelText(/differently about: Pay the printer/), "Wrong printer");
  await user.click(screen.getByRole("button", { name: "swap" }));
  expect(await screen.findByText(/This item changed while you were writing\. Your note is kept\./)).toBeInTheDocument();
  expect(screen.getByDisplayValue("Wrong printer")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Keep my note" }));
  expect(screen.queryByText(/changed while you were writing/)).toBeNull();
  expect(screen.getByDisplayValue("Wrong printer")).toBeInTheDocument();
});
