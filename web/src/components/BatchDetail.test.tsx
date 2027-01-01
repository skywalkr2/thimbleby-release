import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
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
  expect(document.querySelector("[data-item-key='item:CS-1:0']")).toHaveTextContent(/Email from Pat Example/);
  expect(screen.getByText(/Launch/)).toBeInTheDocument();
  expect(screen.getByText(/Robin Sample/)).toBeInTheDocument();
  expect(screen.getByText("Week one: the spine.")).toBeInTheDocument();
});

test("an item the person dropped since says so with Undo and offers no Correct, and an owner who is the person reads as you", async () => {
  const dropped: Line = { ...item, settled: "dropped", settled_by_you: true, settled_change: "CS-9", settled_op: 2, person_name: "Robin Sample", person_you: true };
  const other: Line = { ...item, key: "item:CS-1:1", text: "Book the room", op: 1, settled: "dropped", settled_by_you: false };
  const calls = fakeApi({ "POST changesets/CS-9/undo": () => ({ undone: [], skipped: [] }) });
  const user = userEvent.setup();
  renderApp(<BatchDetail line={{ ...batch, items: [dropped, other] }} />);
  expect(screen.getByText(/You dropped this/)).toBeInTheDocument();
  expect(screen.getByText("This was dropped")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Correct/ })).not.toBeInTheDocument();
  expect(screen.getByText("Owner: you")).toBeInTheDocument();
  expect(screen.queryByText(/Robin Sample/)).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /Undo: Send two spine options/ }));
  const undos = calls.filter((c) => c.route === "POST changesets/CS-9/undo");
  expect(undos).toHaveLength(1);
  // Only the op that dropped it is taken back, never the rest of that change.
  expect(undos[0].body).toEqual({ ops: [2] });
});

test("a dropped item whose op in the change is unknown offers no Undo, so the whole change is never taken back", () => {
  const dropped: Line = { ...item, settled: "dropped", settled_by_you: true, settled_change: "CS-9", settled_op: null };
  fakeApi({});
  renderApp(<BatchDetail line={{ ...batch, items: [dropped] }} />);
  expect(screen.getByText(/You dropped this/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Undo/ })).not.toBeInTheDocument();
});

test("the items are a plain list: no pager, no range and no picker to go to one", () => {
  const many: Line[] = Array.from({ length: 20 }, (_, n) => ({ ...item, key: `item:CS-1:${n}`, text: `Thing number ${n}`, op: n }));
  renderApp(<BatchDetail line={{ ...batch, items: many }} />);
  expect(screen.getAllByRole("listitem")).toHaveLength(20);
  expect(screen.queryByText(/^Items \d+ to \d+ of/)).not.toBeInTheDocument();
  expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Go to item/ })).not.toBeInTheDocument();
});

test("a person to add is asked in the person's words, never as Do it anyway", async () => {
  const held: Line = {
    ...item,
    key: "held:CS-8:0",
    kind: "held",
    changeset: "CS-8",
    op: 0,
    text: "Add Ada Example",
    held: { ask: "person", item: "Ada Example", quote: "Ada wrote to me" },
  };
  fakeApi({ "GET changes": () => [] });
  renderApp(<BatchDetail line={{ ...batch, items: [held] }} />);
  expect(await screen.findByRole("button", { name: "Add them" })).toBeInTheDocument();
  expect(screen.getByText("Yes: Ada Example is added to your people.")).toBeInTheDocument();
  expect(screen.queryByText("Do it anyway")).not.toBeInTheDocument();
});

test("Correct is a quiet link on the item's row, never a second button beside the primary action", () => {
  renderApp(<BatchDetail line={batch} />);
  expect(screen.getByRole("button", { name: /Correct: Send two spine options/ })).toHaveAttribute("data-variant", "quiet");
  expect(screen.queryByRole("button", { name: /^Keep/ })).toBeNull();
});

test("a draft in a batch is named by what it is for, never as the person's note, and nothing asks to be kept", () => {
  const draft: Line = { ...item, key: "item:CS-1:1", what: "draft", text: "The writing for 'Pay the installment'", draft: "Hello.", op: 1, title: { kind: "task", task: "action-work", subject: "Pay the installment", topic: "" } };
  renderApp(<BatchDetail line={{ ...batch, items: [draft] }} />);
  expect(screen.queryByRole("button", { name: /^Keep/ })).toBeNull();
  expect(screen.getAllByText("The writing for 'Pay the installment'").length).toBeGreaterThan(0);
  expect(screen.queryByText("Your note")).toBeNull();
  expect(screen.queryByText(/Draft new text/)).toBeNull();
});


test("something that could not be added is listed apart, with nothing to send back", () => {
  const refused: Line = { ...item, key: "item:CS-1:2", what: "refused", text: "Pay the first installment", op: 2 };
  renderApp(<BatchDetail line={{ ...batch, items: [item, refused] }} />);
  expect(screen.getByRole("heading", { name: "1 couldn't be added" })).toBeInTheDocument();
  expect(screen.getByText("Nothing was changed. Add it as a to-do if it matters, or leave it.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Correct: Pay the first installment/ })).toBeNull();
  expect(screen.queryByText(/isn't listed|aren't listed/)).toBeNull();
  expect(screen.getByRole("button", { name: "Dismiss" })).toBeInTheDocument();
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

test("Correct and an exact approval each give their own receipt, each said once", async () => {
  const held: Line = {
    ...item,
    key: "held:CS-8:0",
    kind: "held",
    changeset: "CS-8",
    op: 0,
    text: "Drop 'Confirm the seating plan'",
    held: { ask: "drop", item: "Confirm the seating plan", quote: "no longer needed", owners: [], told: ["Casey Moor"], drop_notes: { to: ["Casey Moor"], no_address: [] } },
  };
  fakeApi({
    "GET changes": () => [],
    "POST changesets/CS-1/send-back": () => ({ request: "REQ-2" }),
    "POST changesets/CS-8/ops/0/release-with-note": () => ({ acts: [] }),
  });
  const user = userEvent.setup();
  renderApp(<BatchDetail line={{ ...batch, changesets: [], items: [item, held] }} />);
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
  expect(receipts()[0]).toMatch(/Confirm the seating plan/);
});

test("Dismiss lets go of what couldn't be recorded, says where it stays, and Undo brings the line back", async () => {
  const refused: Line = { ...item, key: "item:CS-1:1", what: "refused", text: "Pay the first installment", op: 1 };
  const calls = fakeApi({
    "POST changesets/dismiss": () => ({ changesets: ["CS-1"], signals: ["SIG-1"] }),
    "POST changesets/bring-back": () => ({ reopened: 1 }),
  });
  const user = userEvent.setup();
  renderApp(<BatchDetail line={{ ...batch, items: [item, refused] }} />);
  await user.click(screen.getByRole("button", { name: "Dismiss" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/dismiss")?.body).toEqual({ changesets: ["CS-1"] }));
  expect(await screen.findByText("Dismissed. It stays in What Helper did, under Changes.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/bring-back")?.body).toEqual({ changesets: ["CS-1"], signals: ["SIG-1"] }));
});

test("when the last item is sent back the cursor is on the line that says nothing is left, never lost to the page", async () => {
  fakeApi({ "POST changesets/CS-1/send-back": () => ({ request: "REQ-2" }) });
  const user = userEvent.setup();
  renderApp(<BatchDetail line={{ ...batch, changesets: [] }} />);
  await user.click(screen.getByRole("button", { name: /Correct: Send two spine options/ }));
  await user.type(screen.getByLabelText(/differently about: Send two spine options/), "Not a to-do");
  await user.click(screen.getByRole("button", { name: "Send correction" }));
  await waitFor(() => expect(screen.getByText("Nothing is left here.")).toHaveFocus());
});

test("beside something that waits for the person's answer, what was done asks for nothing and nothing can be dismissed", async () => {
  const held: Line = {
    ...item,
    key: "held:CS-8:0",
    kind: "held",
    changeset: "CS-8",
    op: 0,
    text: "Drop 'Confirm the seating plan'",
    held: { ask: "drop", item: "Confirm the seating plan", quote: "no longer needed", owners: [], told: ["Casey Moor"], drop_notes: { to: ["Casey Moor"], no_address: [] } },
  };
  const question: Line = { ...item, key: "item:CS-1:1", what: "question", text: "Which room?", op: 1 };
  fakeApi({ "GET changes": () => [] });
  renderApp(<BatchDetail line={{ ...batch, changesets: [], items: [item, question, held] }} />);
  expect(await screen.findByRole("button", { name: "Drop it and draft a note to them" })).toBeInTheDocument();
  // The one Keep is the waiting question's own other answer.
  expect(document.querySelector("[data-batch-end]")).toBeNull();
  expect(screen.queryByRole("button", { name: "Dismiss" })).toBeNull();
});


// ---- B3.6: a refused item is never one to look over -------------------------------------------------------------------------

test("a batch whose every item was refused offers each a way on and Dismiss, and one with something made counts each apart", () => {
  const refused = (n: number): Line => ({ ...item, key: `item:CS-1:${n}`, what: "refused", text: `Pay installment ${n}`, op: n });
  const { unmount } = renderApp(<BatchDetail line={{ ...batch, items: [refused(0), refused(1)] }} />);
  expect(screen.getAllByText(/^Nothing was changed\./)).toHaveLength(1);
  expect(screen.getAllByRole("button", { name: /^Add as a to-do: Pay installment/ })).toHaveLength(2);
  expect(screen.queryByRole("button", { name: /^Keep/ })).toBeNull();
  expect(screen.getByRole("button", { name: "Dismiss" })).toBeInTheDocument();
  unmount();
  renderApp(<BatchDetail line={{ ...batch, items: [item, refused(1)] }} />);
  expect(screen.getAllByRole("heading").map((h) => h.textContent)).toEqual(["1 couldn't be added", "1 added"]);
  expect(document.body).not.toHaveTextContent(/not done/);
  expect(screen.queryByRole("button", { name: /^Keep/ })).toBeNull();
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

test("a second note put away right after the first keeps the list's height: the first one's late release is not its own", () => {
  vi.useFakeTimers();
  fakeApi({});
  renderApp(
    <div data-queue-inspector="">
      <section>
        <div>
          <BatchDetail line={batch} />
        </div>
      </section>
    </div>,
  );
  const correct = () => screen.getByRole("button", { name: /Correct: Send two spine options/ });
  const height = () => correct().closest("ul")!.style.minHeight;
  const putAway = () => fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  fireEvent.click(correct());
  putAway();
  vi.runAllTimers();
  expect(height()).not.toBe("");
  // Opened and put away again before the first click's release has run.
  fireEvent.click(correct());
  putAway();
  vi.runAllTimers();
  expect(height()).not.toBe("");
  // The person's next touch lets go of it.
  fireEvent.wheel(document.body);
  vi.runAllTimers();
  expect(height()).toBe("");
});

// ---- S-2740: what was done with a mail is said before what waits; S-2748: each waiting thing says what it is -----------------

const op = (index: number, over: Partial<S["OpView"]>): S["OpView"] => ({ index, op: "action.add", status: "applied", reason: null, group: "g", title: "", meta: { owners: [] }, ...over }) as S["OpView"];
const changeOf = (request: string, changeset: string, ops: S["OpView"][], topic = "Pallet slots"): S["ChangeItem"] =>
  ({ id: request, version: 1, state: "review", created_at: "2026-10-10T09:00:00Z", source: null, title: { kind: "email", person_name: "Robin Sample", topic }, changeset: { id: changeset, summary: "", status: "held", reviewed: false, trust: "untrusted", ops } }) as unknown as S["ChangeItem"];
const MAIL = { kind: "email", person_name: "Robin Sample", topic: "Pallet slots" } as S["ItemTitle"];
const MEANING = "the long shed by the east gate, where the printer's pallets are kept until the van comes on a Thursday, and never in the week of the fair because the gate is shut and the van goes round by the river road to the second yard instead of waiting there";
const waitingWord = (n: number, over: Partial<Line> = {}): Line => ({
  ...item,
  key: `held:CS-1:${n}`,
  kind: "held",
  what: undefined,
  op: n,
  text: `Glossary: Tidemark ${n}`,
  title: MAIL,
  waiting: "It came from a mail, so it waits for your yes.",
  held: { ask: "step", step: "learn", item: `Tidemark ${n}: ${MEANING}`, quote: `the Tidemark ${n} slot is on Thursday` } as S["HeldAsk"],
  ...over,
});

test("the review of a mail names it and says each thing recorded from it, with a link, before what waits for an answer (S-2740)", async () => {
  fakeApi({
    "GET changes/REQ-1": () =>
      changeOf("REQ-1", "CS-1", [
        op(0, { op: "source", title: "The mail" }),
        op(1, { title: "Close the case once the parcel arrives", record: { kind: "action", id: "ACT-1" } }),
        op(2, { op: "action.news", title: "Ask the shop about the parcel", record: { kind: "action", id: "ACT-2" } }),
        op(3, { op: "glossary.add", status: "held", title: "Glossary: Tidemark" }),
      ]),
  });
  renderApp(<BatchDetail line={{ ...batch, title: MAIL, changesets: [], items: [waitingWord(3)] }} />);
  const made = await screen.findByRole("list", { name: "Already recorded" });
  expect([...made.querySelectorAll("li")].map((li) => li.textContent)).toEqual(["Added a to-do: Close the case once the parcel arrives", "Added news to a to-do: Ask the shop about the parcel"]);
  expect(screen.getByRole("link", { name: "Close the case once the parcel arrives" })).toHaveAttribute("href", expect.stringContaining("ACT-1"));
  expect(screen.getByRole("link", { name: "Ask the shop about the parcel" })).toHaveAttribute("href", expect.stringContaining("ACT-2"));
  const [mail] = screen.getAllByText("Email from Robin Sample · Pallet slots");
  const question = screen.getByRole("heading", { name: /^Remember 'Tidemark 3/ });
  const before = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
  expect(before(mail, made) && before(made, question)).toBe(true);
});

test("a to-do made and told more about in one mail stands once, as its own row or in the list above (S-3207)", async () => {
  const record = { kind: "action", id: "ACT-1" };
  const ops = [op(0, { op: "action.add", title: "Send the cover files", record }), op(1, { op: "action.news", title: "Send the cover files", record }), op(2, { op: "glossary.add", status: "held", title: "Glossary: Tidemark" })];
  fakeApi({ "GET changes/REQ-1": () => changeOf("REQ-1", "CS-1", ops) });
  const shown = (items: Line[]) => renderApp(<BatchDetail line={{ ...batch, title: MAIL, changesets: [], items }} />);
  const { unmount } = shown([waitingWord(2), { ...item, text: "Send the cover files", op: 0, record }]);
  await waitFor(() => expect(document.querySelector("[data-recorded] [aria-busy]")).toBeNull());
  expect(screen.getAllByText("Send the cover files")).toHaveLength(1);
  expect(screen.queryByRole("list", { name: "Already recorded" })).toBeNull();
  expect(screen.queryByText("Nothing was recorded from it yet.")).toBeNull();
  unmount();
  shown([waitingWord(2)]);
  expect((await screen.findByRole("list", { name: "Already recorded" })).querySelectorAll("li")).toHaveLength(1);
});

test("news that couldn't be added to a to-do I have says why and opens it, and never offers a second one (S-3207)", () => {
  fakeApi({});
  const row = { ...item, key: "item:CS-1:3", what: "refused" as const, op: 3, text: "Add news to 'Send the cover files'", record: { kind: "action", id: "ACT-1" }, not_added: { why: "words" } };
  renderApp(<BatchDetail line={{ ...batch, title: MAIL, changesets: [], items: [row as Line] }} />);
  expect(screen.getByText("The words it rested on couldn't be found in what was read.")).toBeInTheDocument();
  expect(screen.getByText("Nothing was changed. Open the to-do to change it yourself, or leave it.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Open the to-do/ })).toBeInTheDocument();
  expect(screen.queryByText(/Add it as a to-do/)).toBeNull();
});

test("a mail nothing was recorded from says so before what waits, and a read that failed says nothing of it (S-2740)", async () => {
  fakeApi({ "GET changes/REQ-1": () => changeOf("REQ-1", "CS-1", [op(3, { op: "glossary.add", status: "held", title: "Glossary: Tidemark" })]) });
  const { unmount } = renderApp(<BatchDetail line={{ ...batch, title: MAIL, changesets: [], items: [waitingWord(3)] }} />);
  expect(await screen.findByText("Nothing was recorded from it yet.")).toBeInTheDocument();
  unmount();
  const calls = fakeApi({});
  renderApp(<BatchDetail line={{ ...batch, title: MAIL, changesets: [], items: [waitingWord(3)] }} />);
  await waitFor(() => expect(calls.some((c) => c.route === "GET changes/REQ-1")).toBe(true));
  expect(screen.queryByText("Nothing was recorded from it yet.")).toBeNull();
});

test("a second try after a send-back never says nothing was recorded, since what the first one left standing still is", async () => {
  const again = { ...changeOf("REQ-2", "CS-2", [op(3, { op: "glossary.add", status: "held", title: "Glossary: Tidemark" })]), id: "REQ-1", redoes: "CS-1" };
  const calls = fakeApi({ "GET changes/REQ-1": () => again });
  renderApp(<BatchDetail line={{ ...batch, title: MAIL, changesets: [], items: [waitingWord(3)] }} />);
  await waitFor(() => expect(calls.some((c) => c.route === "GET changes/REQ-1")).toBe(true));
  expect(await screen.findByRole("heading", { name: /^Remember 'Tidemark 3/ })).toBeInTheDocument();
  await waitFor(() => expect(document.querySelector("[data-recorded] [aria-busy]")).toBeNull());
  expect(screen.queryByText("Nothing was recorded from it yet.")).toBeNull();
});

test("several mails in one review say once what was recorded from them, each with its mail, and a row that was made opens it (S-2740)", async () => {
  fakeApi({
    "GET changes/REQ-1": () => changeOf("REQ-1", "CS-1", [op(1, { title: "Book the van", record: { kind: "action", id: "ACT-1" } }), op(2, { status: "held", op: "glossary.add" })]),
    "GET changes/REQ-2": () => changeOf("REQ-2", "CS-2", [op(0, { op: "note", title: "The gate is shut", record: { kind: "note", id: "NOTE-1" } }), op(1, { status: "held", op: "glossary.add" })], "The fair"),
  });
  const made: Line = { ...item, text: "Book the van", op: 1, record: { kind: "action", id: "ACT-1" } };
  renderApp(<BatchDetail line={{ ...batch, kind: "intake_review", request: null, changeset: null, changesets: [], items: [waitingWord(2), made, waitingWord(1, { key: "held:CS-2:1", request: "REQ-2", changeset: "CS-2" })] }} />);
  const list = await screen.findByRole("list", { name: "Already recorded" });
  expect(list).toHaveTextContent("The gate is shut · Email from Robin Sample · The fair");
  // What the review shows as a row of its own is not said twice; its words open it. What is asked comes first.
  expect(list).not.toHaveTextContent("Book the van");
  expect(screen.getByRole("link", { name: "Book the van" })).toHaveAttribute("href", expect.stringContaining("ACT-1"));
  const row = document.querySelector("[data-item-key='item:CS-1:0']")!;
  expect(row).toHaveTextContent("Book the van");
  const question = screen.getAllByRole("heading", { name: /^Remember '/ })[0];
  expect(question.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(row.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test("each waiting word in a batch has its question as a heading with its whole meaning, and what is the same for all is said once (S-2748)", async () => {
  fakeApi({});
  renderApp(<BatchDetail line={{ ...batch, changesets: [], items: [1, 2, 3, 4, 5, 6].map((n) => waitingWord(n)) }} />);
  const headings = screen.getAllByRole("heading");
  expect(headings.map((h) => h.textContent)).toEqual([1, 2, 3, 4, 5, 6].map((n) => `Remember 'Tidemark ${n}: ${MEANING}'?`));
  const shown = document.querySelector("[data-batch]")!.textContent!;
  expect(shown).not.toContain("…");
  expect(shown).not.toContain("Glossary");
  expect(shown).not.toMatch(/' is used in later work/);
  // Said once, above the items, and the words stay with each; the one mail is named above them all.
  expect(shown.split("It came from a mail, so it waits for your yes.")).toHaveLength(2);
  expect(document.querySelectorAll("[data-unanswered]")).toHaveLength(1);
  expect([...document.querySelectorAll("[data-held-words]")].map((e) => e.textContent)).toEqual([1, 2, 3, 4, 5, 6].map((n) => `“the Tidemark ${n} slot is on Thursday”`));
});

test("when the reasons differ each waiting thing keeps its own, and one that waits alone says its own (S-2748)", () => {
  fakeApi({});
  const { unmount } = renderApp(<BatchDetail line={{ ...batch, changesets: [], items: [waitingWord(1), waitingWord(2, { waiting: "Two entries have this name." })] }} />);
  expect(document.querySelectorAll("[data-why]")).toHaveLength(2);
  expect(screen.getByText("Two entries have this name.").closest("li")).toHaveTextContent("Tidemark 2");
  expect(document.querySelectorAll("[data-unanswered]")).toHaveLength(1);
  unmount();
  renderApp(<BatchDetail line={{ ...batch, changesets: [], items: [waitingWord(1)] }} />);
  expect(screen.getByText("It came from a mail, so it waits for your yes.").closest("li")).not.toBeNull();
  expect(screen.getByRole("heading", { name: /^Remember 'Tidemark 1/ })).toBeInTheDocument();
});

test("in reviews folded into one line each waiting thing still has its question, one level under its own review's heading (S-2748)", () => {
  fakeApi({});
  const part = (n: number): Line => ({ ...batch, key: `review:REQ-${n}`, request: `REQ-${n}`, title: MAIL, changesets: [], outcome: { held: 1 }, items: [waitingWord(n)] });
  renderApp(<BatchDetail line={{ ...item, key: "batches", kind: "batches", count: 2, parts: [part(1), part(2)] }} />);
  expect(screen.getAllByRole("heading", { level: 4 })).toHaveLength(2);
  expect(screen.getAllByRole("heading", { level: 5 }).map((h) => h.textContent)).toEqual([1, 2].map((n) => `Remember 'Tidemark ${n}: ${MEANING}'?`));
});

// ---- S-2760: what needs a look says what is asked, why, and what each answer does ---------------------------------------------------

const ask = (n: number, held: S["HeldAsk"], over: Partial<Line> = {}): Line => ({
  ...item,
  key: `held:CS-${n}:0`,
  kind: "held",
  what: undefined,
  request: `REQ-${n}`,
  changeset: `CS-${n}`,
  op: 0,
  text: "x",
  title: { kind: "email", person_name: "Dana Sample", topic: `Letter ${n}` },
  untrusted: true,
  held,
  ...over,
});
const asked = () => [
  ask(1, { ask: "close", item: "Send the invoice", quote: "we paid it on Tuesday", reporter: "Dana Sample", record: "ACT-1" }),
  ask(2, { ask: "date", item: "Book the hall", value: "2026-10-22", from_value: "2026-10-20", quote: "Thursday suits us better", reporter: "Robin Example" }, { waiting: "You set this day yourself." }),
  ask(3, { ask: "person", item: "Ada Example", quote: "Ada runs the desk now" }),
];

test("each thing asked starts with its question, then the words it rests on, what a yes does and why, with no label before any of them (S-2760)", () => {
  fakeApi({});
  renderApp(<BatchDetail line={{ ...batch, kind: "intake_review", request: null, changeset: null, changesets: [], items: asked() }} />);
  const rows = [...document.querySelectorAll<HTMLElement>("[data-held-decision]")];
  expect(rows.map((row) => row.firstElementChild!.textContent)).toEqual(["Close 'Send the invoice'?", "Change the due date of 'Book the hall' to Thu, Oct 22?", "Add Ada Example to your people?"]);
  expect(document.querySelectorAll("dt")).toHaveLength(0);
  // The message is the writer's own, so they are named once; someone else quoted in it is named with their words.
  expect(rows[0].querySelector("[data-held-words]")).toHaveTextContent("“we paid it on Tuesday”Email from Dana Sample · Letter 1");
  expect(rows[1].querySelector("[data-held-words]")).toHaveTextContent("Robin Example: “Thursday suits us better”");
  expect(rows.map((row) => row.querySelector("[data-effect]")!.textContent)).toEqual([
    "Yes: It is marked done and leaves your open list.",
    "Yes: Its due date changes from Tue, Oct 20 to Thu, Oct 22.",
    "Yes: Ada Example is added to your people.",
  ]);
  // Only a reason about the thing itself is said, on its own row; a row the server gives none has none.
  expect(rows.map((row) => row.querySelector("[data-why]")?.textContent ?? null)).toEqual([null, "You set this day yourself.", null]);
  // The buttons name what each answer does; a way to look comes after them.
  expect([...rows[0].querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Keep it open", "Close it", "Add a note", "Open it to change it"]);
  expect([...rows[2].querySelectorAll("button")].map((b) => b.textContent)).toEqual(["Don't add them", "Add them"]);
});

test("what is the same for every thing asked is said once for the list, and the list has no line that counts what was done and not done (S-2760)", () => {
  fakeApi({});
  const missed: Line = { ...item, key: "item:CS-4:0", changeset: "CS-4", request: "REQ-4", what: "refused", text: "Bring the signed form" };
  renderApp(<BatchDetail line={{ ...batch, kind: "intake_review", request: null, changeset: null, changesets: [], items: [missed, ...asked()] }} />);
  expect(screen.getAllByText("Nothing changes until you answer, and a no leaves things as they are.")).toHaveLength(1);
  // What is asked comes first, and each kind is counted in the words Today's line uses.
  expect(screen.getAllByRole("heading").map((h) => h.textContent)).toEqual(["3 to answer", "Close 'Send the invoice'?", "Change the due date of 'Book the hall' to Thu, Oct 22?", "Add Ada Example to your people?", "1 couldn't be added"]);
  expect(document.body).not.toHaveTextContent(/not done|Not recorded|yourself in To-dos/);
});

test("a row that couldn't be added is added as a to-do from the row, with the day its words say, and Undo takes it back (S-2760)", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET people": () => [{ id: "PER-1", name: "Pat Example", is_pm: true }],
    "POST todos/title": () => ({ status: "ok", title: "Bring the signed form", phrase: "on Friday", day: "2026-10-23", repeat: "" }),
    "POST todos": () => ({ action: "ACT-9", changesets: ["CS-90"] }),
    "POST changesets/dismiss": () => ({ changesets: ["CS-4"], signals: [] }),
    "POST changesets/bring-back": () => ({ ok: true }),
    "POST changesets/CS-90/undo": () => ({ restored: [0], skipped: [] }),
    "GET sources/SRC-4": () => ({ id: "SRC-4", title: "Letter 4", received_at: "2026-10-20T09:00:00Z", url: null, text: "Please bring the signed form on Friday.", trust: "untrusted" }),
  });
  const missed: Line = { ...item, key: "item:CS-4:0", changeset: "CS-4", request: "REQ-4", what: "refused", text: "Bring the signed form on Friday", evidence_source: "SRC-4", quote: "bring the signed form" };
  const about: Line = { ...missed, key: "item:CS-5:0", changeset: "CS-5", request: "REQ-5", text: "Move the hall visit", record: { kind: "action", id: "ACT-2" }, evidence_source: null, quote: null };
  renderApp(<BatchDetail line={{ ...batch, kind: "intake_review", request: null, changeset: null, changesets: ["CS-4", "CS-5"], items: [missed, about] }} />);
  // The message opens on the row, and a to-do it was about is the way on for the other.
  await user.click(screen.getByRole("button", { name: "Show source: Bring the signed form on Friday" }));
  expect(await screen.findByText("bring the signed form", { selector: "mark" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Open the to-do: Move the hall visit" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Add as a to-do: Move the hall visit" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Add as a to-do: Bring the signed form on Friday" }));
  expect(await screen.findByText("Added to your to-dos")).toBeInTheDocument();
  expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Bring the signed form", owners: ["PER-1"], when: "2026-10-23" });
  // Nothing else is left in that change, so it is let go of too, and Undo brings both back.
  expect(calls.find((c) => c.route === "POST changesets/dismiss")?.body).toEqual({ changesets: ["CS-4"] });
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  expect(await screen.findByRole("button", { name: "Add as a to-do: Bring the signed form on Friday" })).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST changesets/CS-90/undo") && calls.some((c) => c.route === "POST changesets/bring-back")).toBe(true);
});

test("a to-do that couldn't be saved leaves the row as it was, with the way on still there (S-2760)", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET people": () => [{ id: "PER-1", name: "Pat Example", is_pm: true }] });
  const missed: Line = { ...item, what: "refused", text: "Bring the signed form" };
  renderApp(<BatchDetail line={{ ...batch, items: [missed] }} />);
  await user.click(screen.getByRole("button", { name: "Add as a to-do: Bring the signed form" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST todos")).toBe(true));
  expect(screen.queryByText("Added to your to-dos")).toBeNull();
  expect(screen.getByRole("button", { name: "Add as a to-do: Bring the signed form" })).toBeEnabled();
  expect(calls.some((c) => c.route === "POST changesets/dismiss")).toBe(false);
});

test("each row that couldn't be added says why in plain words, or in the app's own sentence (S-3230)", () => {
  fakeApi({});
  const missed: Line = { ...item, key: "item:CS-4:0", what: "refused", text: "Bring the signed form", not_added: { why: "words", said: null } };
  const later: Line = { ...missed, key: "item:CS-4:1", op: 1, text: "Book the van", not_added: { why: "said", said: "A later try at the same request replaced this." } };
  renderApp(<BatchDetail line={{ ...batch, items: [missed, later] }} />);
  expect(screen.getByRole("listitem", { name: "Bring the signed form" })).toHaveTextContent("The words it rested on couldn't be found in what was read.");
  expect(screen.getByRole("listitem", { name: "Book the van" })).toHaveTextContent("A later try at the same request replaced this.");
});

test.each([
  ["applied", true],
  ["refused", false],
] as const)("sending a review back offers undoing first only when something was done: %s (S-3230)", async (status, offered) => {
  fakeApi({ "GET changes/REQ-1": () => ({ id: "REQ-1", changeset: { id: "CS-1", ops: [{ op: "action.add", status }] } }) });
  renderApp(<BatchDetail line={{ ...batch, request: "REQ-1", changeset: "CS-1" }} sendBack />);
  await screen.findByRole("button", { name: "Send correction" });
  if (offered) expect(await screen.findByRole("checkbox", { name: "Undo what it did first" })).toBeInTheDocument();
  else {
    await waitFor(() => expect(screen.queryByRole("checkbox", { name: "Undo what it did first" })).toBeNull());
  }
});
