import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { RestartProvider } from "../lib/restart";
import { forgetMoves } from "../lib/moves";
import { setSideChoice } from "../lib/sides";
import { project, unfiledItem, unfiledView } from "../lib/records-fixtures";
import { fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

// The Today line that asks which side some items belong to, with one other side and with several (design 6.32, 7.7): what
// the assistant couldn't place waits under Personal, and the line opens one question for each side ("These 3 items might be
// <side>'s. Move them there?") with Move, which says what it changes and has Undo, and Keep under Personal. Items filed
// under no project at all are still sorted by choosing a side.

type Line = S["QueueLineView"];

const PERSONAL = project("PRJ-personal", "Personal");
const FIRST: S["SideView"] = { project: "PRJ-first", kind: "business", name: "Orchard Press", removable: false, filed: 0 };
const SECOND: S["SideView"] = { project: "PRJ-second", kind: "job", name: "Lantern Works", removable: false, filed: 0 };

const items = [unfiledItem("note", "N-1", "Printer prefers PDF/X files."), unfiledItem("action", "A-1", "Send the proof to the printer"), unfiledItem("question", "Q-1", "Which week suits the printer?")];

function sortLine(count: number, subject: string | null): Line {
  return { key: "unfiled", group: "review", kind: "unfiled", state: "which_side", subject, count, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
}

function show(line: Line, sides: S["SideView"][], extra: Routes = {}) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const calls = fakeApi({
    "GET today/queue": () => [line],
    "GET changes": () => [],
    "GET followups": () => [],
    "GET plugin-today": () => [],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/todo": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET watch": () => [],
    "GET status": () => statusFixture(),
    "GET runtime-config": () => ({ instance: null }),
    "GET setup/business": () => ({ business: true, name: sides[0].name, personal: PERSONAL.id, sides, chosen: "work" }),
    "GET unfiled": () => unfiledView(...items),
    "GET projects": () => [PERSONAL, ...sides.map((s) => project(s.project, s.name))],
    "GET filing/questions": () => ({ questions: [] }),
    "POST unfiled/file": () => ({ changeset: "CS-1" }),
    "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={vi.fn()} />
    </RestartProvider>,
  );
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
  forgetMoves();
  window.localStorage.clear();
});

const waiting = (side: S["SideView"], ...also: S["SideView"][]): S["FilingQuestion"] => ({
  side: side.project,
  name: side.name,
  sides: [side, ...also].map((s) => ({ side: s.project, name: s.name })),
  items: items.map((i) => ({ kind: i.kind, id: i.id, version: i.version, text: i.text })),
});

const row = async (title: string) => (await screen.findByRole("group", { name: title })) as HTMLElement;

test("with several sides the line asks which side, and its primary opens Personal and each side as a list to pick from", async () => {
  const user = userEvent.setup();
  show(sortLine(3, null), [FIRST, SECOND]);
  const line = await row("These 3 items could belong to one of your sides. Move them?");
  expect(line).toHaveTextContent("The assistant couldn't tell, so these wait under Personal until you say.");
  // One primary on the row: it opens the choice, and "File them" is not offered beside it.
  expect(within(line).getByRole("button", { name: "Look" })).toBeInTheDocument();
  expect(within(line).queryByRole("button", { name: "File them" })).toBeNull();
  await user.click(within(line).getByRole("button", { name: "Look" }));
  const sides = await screen.findByRole("list", { name: "Sides" });
  expect(within(sides).getAllByRole("button").map((b) => b.textContent)).toEqual(["Personal", FIRST.name, SECOND.name]);
  expect(screen.getByText("Which side do these belong to? All 3 go there.")).toBeInTheDocument();
});

test("choosing a side files everything the line stands for under that side's top project, and Undo takes it back", async () => {
  const user = userEvent.setup();
  const calls = show(sortLine(3, null), [FIRST, SECOND]);
  await user.click(within(await row("These 3 items could belong to one of your sides. Move them?")).getByRole("button", { name: "Look" }));
  await user.click(await screen.findByRole("button", { name: SECOND.name }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST unfiled/file")?.body).toMatchObject({ project: SECOND.project }));
  const body = calls.find((c) => c.route === "POST unfiled/file")?.body as S["UnfiledFile"];
  expect(body.items.map((i) => i.id)).toEqual(["N-1", "A-1", "Q-1"]);
  expect(await screen.findByText(`Filed 3 items under ${SECOND.name}.`)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("with one other side the line still names it, and Move and Keep are what the question offers", async () => {
  const user = userEvent.setup();
  show(sortLine(3, FIRST.name), [FIRST], { "GET unfiled": () => unfiledView(), "GET filing/questions": () => ({ questions: [waiting(FIRST)] }) });
  const line = await row(`These 3 items might be ${FIRST.name}'s. Move them there?`);
  await user.click(within(line).getByRole("button", { name: "Look" }));
  const question = await screen.findByLabelText(`These 3 items might be ${FIRST.name}'s. Move them there?`, { selector: "section" });
  expect(within(question).getAllByRole("listitem").map((li) => li.textContent)).toEqual(items.map((i) => i.text));
  // Move says what it changes before it is pressed.
  expect(within(question).getByText(`These 3 items will be visible with ${FIRST.name}'s work.`)).toBeInTheDocument();
  expect(within(question).getAllByRole("button").map((b) => b.textContent)).toEqual(["Move", "Keep under Personal"]);
});

test("Move is the person's own change with Undo, and its toast says what it changed", async () => {
  const user = userEvent.setup();
  const calls = show(sortLine(3, FIRST.name), [FIRST], {
    "GET unfiled": () => unfiledView(),
    "GET filing/questions": () => ({ questions: [waiting(FIRST)] }),
    "POST filing/move": () => ({ changeset: "CS-2", count: 3, rule: null }),
    "POST changesets/CS-2/undo": () => ({ restored: [0], skipped: [] }),
  });
  await user.click(within(await row(`These 3 items might be ${FIRST.name}'s. Move them there?`)).getByRole("button", { name: "Look" }));
  const question = await screen.findByLabelText(`These 3 items might be ${FIRST.name}'s. Move them there?`, { selector: "section" });
  await user.click(within(question).getByRole("button", { name: "Move" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST filing/move")?.body).toEqual({ side: FIRST.project, items: items.map((i) => ({ kind: i.kind, id: i.id, read_version: 1 })), keep: [] }));
  expect(await screen.findByText(`Moved 3 items to ${FIRST.name}. They are now visible with ${FIRST.name}'s work.`)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-2/undo")).toBe(true));
});

// The side question has one tick for each item, all ticked to start; Move moves the ticked ones and keeps the rest where
// they are, says first what it changes, and one Undo covers the whole step.
test("unticking two of five moves three, keeps two under Personal, and the toast and Undo are for the whole step", async () => {
  const user = userEvent.setup();
  const five = [...items, unfiledItem("action", "A-2", "Ask about the paper weight"), unfiledItem("note", "N-2", "The printer closes at five")];
  const question5: S["FilingQuestion"] = { ...waiting(FIRST), items: five.map((i) => ({ kind: i.kind, id: i.id, version: i.version, text: i.text })) };
  const calls = show(sortLine(5, FIRST.name), [FIRST], {
    "GET unfiled": () => unfiledView(...five),
    "GET filing/questions": () => ({ questions: [question5] }),
    "POST filing/move": () => ({ changeset: "CS-2", count: 3, kept: 2, rule: null }),
    "POST changesets/CS-2/undo": () => ({ restored: [0, 1, 2], skipped: [] }),
  });
  await user.click(within(await row(`These 5 items might be ${FIRST.name}'s. Move them there?`)).getByRole("button", { name: "Look" }));
  const question = await screen.findByLabelText(`These 5 items might be ${FIRST.name}'s. Move them there?`, { selector: "section" });
  const ticks = within(question).getAllByRole("checkbox");
  expect(ticks).toHaveLength(5);
  expect(ticks.every((t) => (t as HTMLInputElement).checked)).toBe(true);
  await user.click(within(question).getByRole("checkbox", { name: "Ask about the paper weight" }));
  await user.click(within(question).getByRole("checkbox", { name: "The printer closes at five" }));
  // It says what Move changes before anything is pressed.
  expect(within(question).getByText(`These 3 items will be visible with ${FIRST.name}'s work. The other 2 stay under Personal.`)).toBeInTheDocument();
  await user.click(within(question).getByRole("button", { name: "Move 3" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST filing/move")?.body).toEqual({
      side: FIRST.project,
      items: five.slice(0, 3).map((i) => ({ kind: i.kind, id: i.id, read_version: 1 })),
      keep: five.slice(3).map((i) => ({ kind: i.kind, id: i.id, read_version: 1 })),
    }),
  );
  expect(await screen.findByText(`Moved 3 items to ${FIRST.name}. They are now visible with ${FIRST.name}'s work. 2 items stay under Personal.`)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST changesets/CS-2/undo")).toHaveLength(1));
});

// What is opened under a line is its own: pressing the words beside a tick changes the tick and leaves the line open, ticks and all.
test("pressing the words beside a tick changes the tick and never folds the line shut", async () => {
  const user = userEvent.setup();
  show(sortLine(3, FIRST.name), [FIRST], { "GET unfiled": () => unfiledView(), "GET filing/questions": () => ({ questions: [waiting(FIRST)] }) });
  await user.click(within(await row(`These 3 items might be ${FIRST.name}'s. Move them there?`)).getByRole("button", { name: "Look" }));
  const question = await screen.findByLabelText(`These 3 items might be ${FIRST.name}'s. Move them there?`, { selector: "section" });
  await user.click(within(question).getByText(items[0].text));
  await user.click(within(question).getByText(/items will be visible with/));
  expect(question).toBeInTheDocument();
  expect(within(question).getByRole("checkbox", { name: items[0].text })).not.toBeChecked();
});

test("with nothing ticked Move is off and says so, and Keep leaves every item where it is", async () => {
  const user = userEvent.setup();
  const calls = show(sortLine(3, FIRST.name), [FIRST], {
    "GET unfiled": () => unfiledView(),
    "GET filing/questions": () => ({ questions: [waiting(FIRST)] }),
    "POST filing/keep": () => ({ signal: "SIG-1" }),
  });
  await user.click(within(await row(`These 3 items might be ${FIRST.name}'s. Move them there?`)).getByRole("button", { name: "Look" }));
  const question = await screen.findByLabelText(`These 3 items might be ${FIRST.name}'s. Move them there?`, { selector: "section" });
  for (const tick of within(question).getAllByRole("checkbox")) await user.click(tick);
  expect(within(question).getByRole("button", { name: "Move 0" })).toBeDisabled();
  expect(within(question).getByText(/Nothing is ticked, so nothing will move/)).toBeInTheDocument();
  await user.click(within(question).getByRole("button", { name: "Keep under Personal" }));
  await waitFor(() => expect((calls.find((c) => c.route === "POST filing/keep")?.body as S["FilingMove"]).items).toHaveLength(3));
});

test("a rule a second move added is said in the toast", async () => {
  const user = userEvent.setup();
  show(sortLine(3, FIRST.name), [FIRST], {
    "GET unfiled": () => unfiledView(),
    "GET filing/questions": () => ({ questions: [waiting(FIRST)] }),
    "POST filing/move": () => ({ changeset: "CS-2", count: 3, rule: "RULE-1" }),
  });
  await user.click(within(await row(`These 3 items might be ${FIRST.name}'s. Move them there?`)).getByRole("button", { name: "Look" }));
  const question = await screen.findByLabelText(`These 3 items might be ${FIRST.name}'s. Move them there?`, { selector: "section" });
  await user.click(within(question).getByRole("button", { name: "Move" }));
  expect(await screen.findByText(/their mail goes there from now on. Undo takes that back too/)).toBeInTheDocument();
});

test("Keep leaves the items under Personal and changes nothing", async () => {
  const user = userEvent.setup();
  const calls = show(sortLine(3, FIRST.name), [FIRST], {
    "GET unfiled": () => unfiledView(),
    "GET filing/questions": () => ({ questions: [waiting(FIRST)] }),
    "POST filing/move": () => ({ changeset: "CS-2", count: 3, rule: "RULE-1" }),
    "POST filing/keep": () => ({ signal: "SIG-1" }),
  });
  await user.click(within(await row(`These 3 items might be ${FIRST.name}'s. Move them there?`)).getByRole("button", { name: "Look" }));
  const question = await screen.findByLabelText(`These 3 items might be ${FIRST.name}'s. Move them there?`, { selector: "section" });
  await user.click(within(question).getByRole("button", { name: "Keep under Personal" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST filing/keep")?.body).toMatchObject({ side: FIRST.project }));
  expect(calls.some((c) => c.route === "POST filing/move")).toBe(false);
  expect(await screen.findByText("Kept under Personal.")).toBeInTheDocument();
});

test("items that could be on two sides are one question with a list of those sides, starting on the first, and Move goes to the one picked", async () => {
  const user = userEvent.setup();
  const calls = show(sortLine(3, null), [FIRST, SECOND], {
    "GET unfiled": () => unfiledView(),
    "GET filing/questions": () => ({ questions: [waiting(FIRST, SECOND)] }),
    "POST filing/move": () => ({ changeset: "CS-2", count: 3, rule: null }),
  });
  await user.click(within(await row("These 3 items could belong to one of your sides. Move them?")).getByRole("button", { name: "Look" }));
  const question = await screen.findByLabelText("These 3 items could belong to one of your sides. Where should they go?", { selector: "section" });
  // Each item is listed once, not once for each side.
  expect(within(question).getAllByRole("listitem").map((li) => li.textContent)).toEqual(items.map((i) => i.text));
  const side = within(question).getByRole("combobox", { name: "Move to" });
  expect(side).toHaveValue(FIRST.project);
  // The warning names the side the list is on, and follows it.
  expect(within(question).getByText(`These 3 items will be visible with ${FIRST.name}'s work.`)).toBeInTheDocument();
  await user.selectOptions(side, SECOND.project);
  expect(within(question).getByText(`These 3 items will be visible with ${SECOND.name}'s work.`)).toBeInTheDocument();
  await user.click(within(question).getByRole("button", { name: "Move" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST filing/move")?.body).toMatchObject({ side: SECOND.project }));
  expect(await screen.findByText(`Moved 3 items to ${SECOND.name}. They are now visible with ${SECOND.name}'s work.`)).toBeInTheDocument();
});

test("items the rules filed beside a side on a guess name that side, offer Personal, and Keep leaves them where they are", async () => {
  const user = userEvent.setup();
  const beside: S["FilingQuestion"] = { ...waiting(FIRST), side: PERSONAL.id, name: "Personal", sides: [{ side: PERSONAL.id, name: "Personal" }], kept_under: { side: FIRST.project, name: FIRST.name } };
  const calls = show(sortLine(3, null), [FIRST], {
    "GET unfiled": () => unfiledView(),
    "GET filing/questions": () => ({ questions: [beside] }),
    "POST filing/move": () => ({ changeset: "CS-3", count: 3, rule: null }),
    "POST filing/keep": () => ({ signal: "SIG-2" }),
  });
  const asked = `These 3 items were filed under ${FIRST.name} on a guess. Move them to Personal?`;
  await user.click(within(await row("These 3 items could belong to one of your sides. Move them?")).getByRole("button", { name: "Look" }));
  const question = await screen.findByLabelText(asked, { selector: "section" });
  expect(within(question).getAllByRole("button").map((b) => b.textContent)).toEqual(["Move", `Keep under ${FIRST.name}`]);
  await user.click(within(question).getByRole("button", { name: `Keep under ${FIRST.name}` }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST filing/keep")?.body).toMatchObject({ side: PERSONAL.id }));
  expect(calls.some((c) => c.route === "POST filing/move")).toBe(false);
  expect(await screen.findByText(`Kept under ${FIRST.name}.`)).toBeInTheDocument();
});

test("a side with nothing of its own says so, even while a line that belongs to no side stays under it", async () => {
  const backup: Line = { key: "backup", group: "risk", kind: "backup", state: "unset", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  setSideChoice(FIRST.project);
  show(backup, [FIRST, SECOND]);
  const empty = await waitFor(() => {
    const found = document.querySelector<HTMLElement>('[data-queue-empty="side"]');
    if (!found) throw new Error("not yet");
    return found;
  });
  expect(empty).toHaveTextContent("Orchard Press");
  expect(document.querySelector('[data-queue-line="backup"]')).not.toBeNull();
  // The empty card is the card, never a one-line strip, though other lines follow it; and the heading does not count the app's own
  // line as the side's (the menu's badge counts every side).
  expect(empty.querySelector("[data-brand-mark]")).not.toBeNull();
  expect(screen.getByText(/Nothing on the Orchard Press side needs you/)).toBeInTheDocument();
  // Round 4 (r4-t3): what still follows sits under its own label, so the page never says nothing above what needs the person.
  const label = document.querySelector("[data-not-on-side]")!;
  expect(label).toHaveTextContent("Not on any side");
  expect(empty.compareDocumentPosition(label) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(label.compareDocumentPosition(document.querySelector('[data-queue-line="backup"]')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test("a side with nothing says Nothing for that side, never that setup isn't finished, even with the whole queue empty (S-1323)", async () => {
  setSideChoice(FIRST.project);
  const calls = show(sortLine(0, null), [FIRST, SECOND], { "GET today/queue": () => [], "GET acts": () => ({ acts: [], next: null }), "GET status": () => statusFixture({}, { ai: { state: "none" } as never }) });
  void calls;
  const empty = await waitFor(() => {
    const found = document.querySelector<HTMLElement>('[data-queue-empty="side"]');
    if (!found) throw new Error("not yet");
    return found;
  });
  expect(empty).toHaveTextContent("Orchard Press");
  expect(document.querySelector('[data-queue-empty="setup"]')).toBeNull();
  expect(document.querySelector('[data-queue-empty="connect"]')).toBeNull();
  // The header says the same: the side, not the next step of setup.
  expect(screen.getByText(/Nothing on the Orchard Press side needs you/)).toBeInTheDocument();
  expect(screen.queryByText(/Next in setup/)).toBeNull();
});

test("an area suggested from Personal's items shows under Personal and every side, and under another side it is neither drawn nor counted", async () => {
  const area: Line = { key: "area:AREA-1", group: "review", kind: "area", text: "Garden", subject: "AREA-1", reason: "They are about the garden.", count: 2, names: ["One", "Two"], side: PERSONAL.id, project: PERSONAL.id, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  const drawn = () => document.querySelector('[data-queue-line="area"]');
  setSideChoice(FIRST.project);
  show(area, [FIRST, SECOND], { "GET acts": () => ({ acts: [], next: null }) });
  await waitFor(() => expect(document.querySelector('[data-queue-empty="side"]')).toHaveTextContent("Orchard Press"));
  expect(drawn()).toBeNull();
  expect(screen.queryByText(/on your other sides/)).toBeNull();
  expect(document.querySelector("[data-not-on-side]")).toBeNull();
  act(() => setSideChoice(PERSONAL.id));
  await waitFor(() => expect(drawn()).not.toBeNull());
  expect(document.querySelector("[data-not-on-side]")).toBeNull();
  act(() => setSideChoice("all"));
  await waitFor(() => expect(drawn()).not.toBeNull());
});
