import "@testing-library/jest-dom/vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { RestartProvider } from "../lib/restart";
import { forgetMoves } from "../lib/moves";
import { besidePane, fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

// One decision is one Today line (design 7.6, 7.7, 7.14): a held op is asked once, under Decide, and its details hold only
// that decision; the review line of its change says how many wait there; what the assistant did is said in the past tense.

type Line = S["QueueLineView"];

function line(kind: Line["kind"], over: Partial<Line> = {}): Line {
  const group: Line["group"] = kind === "held" ? "decide" : "review";
  return { key: `${kind}:1`, group, kind, count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over };
}

const TITLE: S["ItemTitle"] = { kind: "email", person: "PER-2", person_name: "Pat Example", sender: null, topic: "Send two spine options" };
const ASK: S["HeldAsk"] = { ask: "close", item: "Send two spine options", record: "ACT-1", owners: ["Robin Sample"], told: [], quote: "both spines are in the shared folder", reporter: "Robin Sample" };
const WHY = "This rests on something worked out, not something anyone said.";

const heldLine = (over: Partial<Line> = {}) =>
  line("held", { key: "held:CS-1:1", changeset: "CS-1", request: "REQ-1", op: 1, text: "Close 'Send two spine options'", waiting: WHY, held: ASK, title: TITLE, ...over });

const reviewLine = (over: Partial<Line> = {}) =>
  line("review", {
    key: "review:REQ-1",
    request: "REQ-1",
    changeset: "CS-1",
    count: 1,
    subject: "Drop 'Settle the endpaper color'",
    did: { op: "action.drop", item: "Settle the endpaper color" },
    outcome: { actions_closed: 1 },
    deciding: ["held:CS-1:1"],
    title: TITLE,
    ...over,
  });

/** The change both lines come from: one op done and one waiting. */
const change = (): S["ChangeItem"] => ({
  id: "REQ-1",
  version: 1,
  dismissed: false,
  stage_task: false,
  first_go: false,
  refused: false,
  state: "review",
  waiting: null,
  created_at: "2026-10-09T14:00:00Z",
  note: null,
  source: "SRC-1",
  source_title: "Email from Pat Example",
  title: TITLE,
  changeset: {
    id: "CS-1",
    summary: "Dropped one to-do and closed another.",
    status: "applied",
    reviewed: false,
    trust: "untrusted",
    ops: [
      { index: 0, op: "action.drop", status: "applied", reason: null, group: "op0", title: "Settle the endpaper color", meta: { owners: [] }, evidence: null, record: { kind: "action", id: "ACT-2" }, ask: null },
      { index: 1, op: "action.close", status: "held", reason: WHY, group: "op1", title: "Send two spine options", meta: { owners: [] }, evidence: { quote: "both spines are in the shared folder" }, record: { kind: "action", id: "ACT-1" }, ask: null, held: ASK },
    ],
  },
});

const openAnswer = vi.fn();

function show(lines: Line[], extra: Routes = {}) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const calls = fakeApi({
    "GET today/queue": () => lines,
    "GET changes": () => [change()],
    "GET changes/REQ-1": () => change(),
    "GET followups": () => [],
    "GET plugin-today": () => [],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/todo": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET watch": () => [],
    "GET projects": () => [],
    "GET status": () => statusFixture(),
    "GET runtime-config": () => ({ instance: null }),
    ...extra,
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={vi.fn()} onOpenAnswer={openAnswer} />
    </RestartProvider>,
  );
  return calls;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  forgetMoves();
});

const rowOf = async (title: string) => (await screen.findByRole("group", { name: title })) as HTMLElement;
const detailOf = (row: HTMLElement) => row.querySelector<HTMLElement>("[id^='detail-']:not([id$='-title'])")!;

test("a review line says what the assistant did in the past tense, with its name, never as an order", async () => {
  show([reviewLine()]);
  const row = await rowOf("Helper dropped 'Settle the endpaper color'");
  // The row's type says it once; the row does not repeat it as a status.
  expect(within(row).queryByText("Review")).toBeNull();
  expect(within(row).getAllByText("Look over").filter((el) => el.hasAttribute("data-row-type"))).toHaveLength(1);
  expect(screen.queryByText("Drop 'Settle the endpaper color'")).toBeNull();
});

test("a review line with no past-tense words for what was done keeps its own label", async () => {
  show([reviewLine({ did: { op: "plugin/unknown", item: "x" }, subject: "Do the other thing", deciding: [] })]);
  expect(await rowOf("Do the other thing")).toBeInTheDocument();
});

test("the decision stays a question under Decide, and the review line beside it says it waits there", async () => {
  show([heldLine(), reviewLine()]);
  const decide = await rowOf("Close 'Send two spine options'?");
  expect(within(decide).getByRole("button", { name: "Close it" })).toBeInTheDocument();
  const review = await rowOf("Helper dropped 'Settle the endpaper color'");
  expect(review).toHaveTextContent("1 to answer, under Decide");
  // The held decision is on one line only: the review line has no button that would settle it.
  expect(within(review).queryByRole("button", { name: /Close it|Keep it open/ })).toBeNull();
});

test("Go to what waits opens the held line's details", async () => {
  const user = userEvent.setup();
  show([heldLine(), reviewLine()]);
  const review = await rowOf("Helper dropped 'Settle the endpaper color'");
  await user.click(within(review).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Go to what waits" }));
  const decide = await rowOf("Close 'Send two spine options'?");
  expect(await within(decide).findByText(WHY)).toBeInTheDocument();
});

test("a held line opens on only its decision: the question, the words and who said them, where it came from, why it waits, and the two answers", async () => {
  const user = userEvent.setup();
  show([heldLine(), reviewLine()]);
  const row = await rowOf("Close 'Send two spine options'?");
  await user.click(within(row).getByText("Needs you"));
  const detail = detailOf(row);
  expect(detail).toHaveTextContent("Robin Sample: “both spines are in the shared folder”");
  expect(detail).toHaveTextContent("Email from Pat Example · Send two spine options");
  expect(detail).toHaveTextContent(WHY);
  expect(within(detail).getByRole("button", { name: "Close it" })).toBeInTheDocument();
  expect(within(detail).getByRole("button", { name: "Keep it open" })).toBeInTheDocument();
  // What else came of the same mail is one line above it (S-2740); the decision itself is never the change it came from: not its Looks
  // good, not its other ops, not a label that says something was already done.
  expect(await within(detail).findByRole("list", { name: "Already recorded" })).toHaveTextContent("Dropped a to-do: Settle the endpaper color");
  const decision = within(detail).getByRole("region", { name: "Close 'Send two spine options'?" });
  expect(within(detail).queryByRole("button", { name: /Looks good/ })).toBeNull();
  expect(decision).not.toHaveTextContent("Settle the endpaper color");
  expect(decision).not.toHaveTextContent("Dropped a to-do");
  expect(detail).not.toHaveTextContent("Closed a to-do");
});

test("a held line's details do not say the question again: it is in the line's title once", async () => {
  const user = userEvent.setup();
  show([heldLine(), reviewLine()]);
  const row = await rowOf("Close 'Send two spine options'?");
  await user.click(within(row).getByText("Needs you"));
  const detail = detailOf(row);
  expect(await within(detail).findByText(WHY)).toBeInTheDocument();
  expect(within(detail).queryByText("Close 'Send two spine options'?")).toBeNull();
  expect(within(row).getAllByText("Close 'Send two spine options'?")).toHaveLength(1);
  // The section is still named by the question for a screen reader, without repeating it as text.
  expect(within(detail).getByRole("region", { name: "Close 'Send two spine options'?" })).toBeInTheDocument();
});

test("an opened line shows its two answers once: inside, with one button on the row that folds it again", async () => {
  const user = userEvent.setup();
  show([heldLine()]);
  const row = await rowOf("Close 'Send two spine options'?");
  const answers = ["Close it", "Keep it open"];
  for (const name of answers) expect(within(row).getAllByRole("button", { name })).toHaveLength(1);
  await user.click(within(row).getByText("Needs you"));
  const detail = detailOf(row);
  for (const name of answers) {
    expect(within(row).getAllByRole("button", { name })).toHaveLength(1);
    expect(within(detail).getByRole("button", { name })).toBeInTheDocument();
  }
  await user.click(within(row).getByRole("button", { name: "Hide details" }));
  for (const name of answers) expect(within(row).getAllByRole("button", { name })).toHaveLength(1);
});

test("the answers in the details are the line's own answers, and the first one applies the held op", async () => {
  const user = userEvent.setup();
  const calls = show([heldLine()], { "POST changesets/CS-1/ops/1/release": () => ({ ok: "CS-1" }) });
  const row = await rowOf("Close 'Send two spine options'?");
  await user.click(within(row).getByText("Needs you"));
  await user.click(within(detailOf(row)).getByRole("button", { name: "Close it" }));
  await vi.waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/ops/1/release")).toBe(true));
});

test("a held op the engine doesn't shape as a question opens as its own row, labelled as what it would do, and nothing around it", async () => {
  const user = userEvent.setup();
  const item = change();
  item.changeset!.ops[1] = { ...item.changeset!.ops[1], op: "person.contact", held: null, title: "A way to reach Jordan", reason: "A way to reach someone waits for your confirmation." };
  show([heldLine({ held: null, text: "Add a way to reach Jordan", waiting: "A way to reach someone waits for your confirmation." }), reviewLine()], { "GET changes": () => [item], "GET changes/REQ-1": () => item });
  const row = await rowOf("Add a way to reach Jordan");
  await user.click(within(row).getByText("Needs you"));
  const detail = detailOf(row);
  expect(await within(detail).findByText("Would add a way to reach someone")).toBeInTheDocument();
  expect(within(detail).getByText("A way to reach Jordan")).toBeInTheDocument();
  expect(within(detail).queryByRole("button", { name: "Looks good" })).toBeNull();
  expect(detail).not.toHaveTextContent("Settle the endpaper color");
});

test("a held op's label on its change's card says what it would do, and the op that was done says what it did", async () => {
  besidePane({ room: true });
  const { WhatChanged } = await import("./WhatChanged");
  fakeApi({ "GET changes": () => [change()] });
  renderApp(<WhatChanged />);
  expect(await screen.findByText("Would close a to-do")).toBeInTheDocument();
  expect(screen.getByText("Dropped a to-do")).toBeInTheDocument();
  expect(screen.queryByText("Closed a to-do")).toBeNull();
});

test("the lines that stop or ask for something are rows of the queue (ui/Row), so every title starts in line and none keeps a layout of its own", () => {
  const read = (...parts: string[]) => readFileSync(join(__dirname, ...parts), "utf8");
  // The held lines and the lines about an account's models are all the one HeldRow, which is a row.
  for (const code of [read("..", "shell", "HeldRow.tsx"), read("LearnedToday.tsx")]) expect(code).toMatch(/<Row\b/);
  for (const code of [read("..", "shell", "HeldLines.tsx"), read("..", "shell", "ModelLines.tsx")]) expect(code).toMatch(/<HeldRow\b/);
  for (const css of [read("..", "shell", "HeldLines.module.css"), read("Learned.module.css")]) expect(css).not.toMatch(/grid-template-columns:\s*var\(--row-pill-w\)/);
  // The row has no column held for a mark: a mark stands after the title's words. The leading slot is always there and always 24px, so
  // every title starts on one edge whether or not a row has something to put in it.
  const row = read("..", "ui", "Row.module.css");
  expect(row).not.toMatch(/--row-pill-w/);
  expect(row).toMatch(/\.lead \{[^}]*flex: none;[^}]*width: var\(--row-lead-w\)/);
  expect(row).not.toMatch(/\.leads\b/);
});

test("an answer to the person's question is a line that starts with Read, opens the answer, and has no approve button", async () => {
  const user = userEvent.setup();
  show([line("answer", { key: "answer:REQ-5", request: "REQ-5", text: "what is the knowledge panel?" })]);
  const row = await rowOf("Read the answer: what is the knowledge panel?");
  expect(within(row).queryByRole("button", { name: /looks good/i })).toBeNull();
  await user.click(within(row).getByRole("button", { name: "Read" }));
  expect(openAnswer).toHaveBeenCalledWith("REQ-5");
});

test("a question that ended with no answer is a line that says to ask again and opens it (S-3185)", async () => {
  const user = userEvent.setup();
  show([line("answer", { key: "answer:REQ-5", request: "REQ-5", state: "none", text: "what is the knowledge panel?" })]);
  const row = await rowOf("Ask again: what is the knowledge panel?");
  expect(within(row).getByText("No answer")).toBeInTheDocument();
  await user.click(within(row).getByRole("button", { name: "Open" }));
  expect(openAnswer).toHaveBeenCalledWith("REQ-5");
});

test("Esc closes a line opened under itself and puts the cursor back on its row", async () => {
  const user = userEvent.setup();
  show([heldLine(), reviewLine()]);
  const row = await rowOf("Close 'Send two spine options'?");
  await user.click(within(row).getByText("Needs you"));
  expect(await within(row).findByText(WHY)).toBeInTheDocument();
  await user.keyboard("{Escape}");
  expect(within(row).queryByText(WHY)).toBeNull();
  expect(row.contains(document.activeElement)).toBe(true);
});

test("a question the assistant wrote for someone else is said to be for the person to send, and asked only once it went (S-2673)", async () => {
  show([reviewLine({ did: { op: "question.add", item: "Which paper?", unsent: "waits" }, subject: "Which paper?", deciding: [] })]);
  expect(await rowOf("Helper wrote a question for you to send: 'Which paper?'")).toBeInTheDocument();
  expect(screen.queryByText(/Helper asked/)).toBeNull();
});
