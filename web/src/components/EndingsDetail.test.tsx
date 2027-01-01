import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { RestartProvider } from "../lib/restart";
import { fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

// The endings one message asks for are one line of Today (design 7.7, S-3173): a box for each to-do, one button for what is ticked, and
// one Undo for all of it.

type Line = S["QueueLineView"];

const SAID = "the refund came through, so the whole order is settled";
const WHY = "This rests on something worked out, not something anyone said.";
const TITLE: S["ItemTitle"] = { kind: "email", person: null, person_name: null, sender: "Lantern Store", topic: "Your refund" };
const ITEMS = ["Chase the refund", "Send the lamp back", "Ask Maud Orrin about the receipt", "Call Lantern Store"];

const part = (n: number, over: Partial<S["HeldAsk"]> = {}, line: Partial<Line> = {}): Line => ({
  key: `held:CS-1:${n}`, group: "decide", kind: "held", count: 1, untrusted: true, unpriced: 0, actions: [], questions: [], outcome: {}, changeset: "CS-1", request: "REQ-1", op: n, waiting: WHY, title: TITLE,
  held: { ask: "close", item: ITEMS[n], record: `ACT-${n}`, record_kind: "action", owners: [], told: [], quote: SAID, ...over },
  ...line,
});
const endings = (parts: Line[]): Line => ({ key: "endings:CS-1", group: "decide", kind: "endings", count: parts.length, untrusted: true, unpriced: 0, actions: parts.map((p) => p.held!.record!), questions: [], outcome: {}, changeset: "CS-1", request: "REQ-1", title: TITLE, parts });
const FOUR = endings([0, 1, 2, 3].map((n) => part(n)));

function show(line: Line, extra: Routes = {}) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const calls = fakeApi({
    "GET today/queue": () => [line],
    "GET changes": () => [],
    "GET changes/REQ-1": () => ({ id: "REQ-1", version: 1, state: "done", created_at: "2026-10-09T14:00:00Z", source: null, title: TITLE, changeset: { id: "CS-1", summary: "", status: "held", reviewed: false, trust: "untrusted", ops: [] } }),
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
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={vi.fn()} />
    </RestartProvider>,
  );
  return calls;
}

const open = async () => {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Look over" }));
  await screen.findAllByRole("checkbox");
  return user;
};
const done = (over: Partial<S["EndingsDone"]> = {}): S["EndingsDone"] => ({ closed: [], kept: [], left: [], ...over });

afterEach(() => vi.unstubAllGlobals());

test("the line says how many to-dos the message settles and names it, and opens to a ticked box for each with the words once", async () => {
  show(FOUR);
  const row = await screen.findByRole("group", { name: "Close 4 to-dos this message settles" });
  expect(within(row).getByText(/Your refund/)).toBeInTheDocument();
  await open();
  const boxes = screen.getAllByRole("checkbox");
  expect(boxes.map((box) => box.closest("label")!.textContent)).toEqual(ITEMS.map((item) => `Close '${item}'?`));
  for (const box of boxes) expect(box).toBeChecked();
  expect(screen.getAllByText(new RegExp(SAID))).toHaveLength(1);
  expect(screen.getByText(WHY)).toBeInTheDocument();
});

test("one press closes what is ticked and keeps the rest open, and one Undo asks for each of them back", async () => {
  const back = () => ({ restored: [0], skipped: [], kept: [] });
  const calls = show(FOUR, {
    "POST changesets/CS-1/endings": () => done({ closed: [0, 2, 3], kept: [1] }),
    "POST changesets/CS-1/ops/0/unrelease": back,
    "POST changesets/CS-1/ops/2/unrelease": back,
    "POST changesets/CS-1/ops/3/unrelease": back,
    "POST changesets/CS-1/ops/1/undecline": () => ({ ok: "CS-1" }),
  });
  const user = await open();
  expect(screen.getByRole("button", { name: "Close 4" })).toBeInTheDocument();
  await user.click(screen.getByRole("checkbox", { name: `Close '${ITEMS[1]}'?` }));
  await user.click(screen.getByRole("button", { name: "Close 3" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/CS-1/endings")?.body).toEqual({ close: [0, 2, 3], keep: [1] }));
  expect(await screen.findByText("Closed 3 to-dos. 1 stays open.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => /un(release|decline)$/.test(c.route)).map((c) => c.route.split("/ops/")[1])).toEqual(["0/unrelease", "2/unrelease", "3/unrelease", "1/undecline"]));
});

test("with nothing ticked the button says that they all stay open", async () => {
  const calls = show(FOUR, { "POST changesets/CS-1/endings": () => done({ kept: [0, 1, 2, 3] }) });
  const user = await open();
  for (const box of screen.getAllByRole("checkbox")) await user.click(box);
  expect(screen.queryByRole("button", { name: /^Close \d/ })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Keep all 4 open" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/CS-1/endings")?.body).toEqual({ close: [], keep: [0, 1, 2, 3] }));
  expect(await screen.findByText("4 stay open.")).toBeInTheDocument();
});

test("one that couldn't be closed is named with its reason", async () => {
  show(FOUR, { "POST changesets/CS-1/endings": () => done({ closed: [0, 1, 2], left: [{ index: 3, item: ITEMS[3], reason: "it was already answered" }] }) });
  const user = await open();
  await user.click(screen.getByRole("button", { name: "Close 4" }));
  expect(await screen.findByText(`Closed 3 to-dos. '${ITEMS[3]}' wasn't changed: it was already answered.`)).toBeInTheDocument();
});

test("a to-do that isn't needed any more says so at its box, and each words the message gives stand once over what rests on them", async () => {
  const other = "never mind about the receipt";
  show(endings([part(0), part(1, { ask: "drop", quote: other }), part(2, { ask: "drop", quote: other }), part(3, { quote: SAID }, { copies: 2 })]));
  await open();
  expect(screen.getByRole("checkbox", { name: /Drop 'Send the lamp back'\?.*closes as no longer needed/ })).toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: /Close 'Chase the refund'\?.*marked done/ })).toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: /Close 'Call Lantern Store'\?.*Made by 2 messages/ })).toBeInTheDocument();
  const lists = screen.getAllByRole("list").filter((list) => list.hasAttribute("aria-label") && within(list).queryAllByRole("checkbox").length > 0);
  expect(lists.map((list) => [list.getAttribute("aria-label"), within(list).getAllByRole("checkbox").length])).toEqual([
    [`“${SAID}”`, 2],
    [`“${other}”`, 2],
  ]);
});
