// "What's right instead?" after That's wrong (S-2847), on every screen that takes out something learned: one box in the
// entry's place, which can be left alone; what is typed then stands there; words that give power are read over first.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { learnedEntry, learnedLine, project } from "../lib/learned-fixtures";
import { fakeSettings, settingItem } from "../lib/settings-fixtures";
import { fakeApi, Refuse, renderApp, type Routes } from "../test-utils";
import { HandledLearned } from "./HandledLearned";
import { Knowledge } from "./Knowledge";
import { LearnedLines } from "./Learned";

const EVERY: S["Scope"] = { scope: "workspace", task_kinds: [], records: [], filter: {}, projects: [], people: [], except: [] };
const GUESS = "Offers of contract work are to-dos.";
const RIGHT = "Only when a day is named.";
const REVIEW: S["RuleReviewView"] = { days: 30, flagged: [], stable_chars: 100, stable_budget: 6000, moved: 0, due: false };

/** The entries a server holds, and what That's wrong, the person's words and Undo do to them. */
function server(first: S["KnowledgeView"][], answer?: (words: string, confirmed: boolean) => unknown) {
  const state = { entries: first };
  const set = (id: string, over: Partial<S["KnowledgeView"]>) => (state.entries = state.entries.map((e) => (e.id === id ? { ...e, ...over, version: e.version + 1 } : e)));
  const inUse = () => state.entries.filter((e) => e.status === "active");
  const id = first[0].id;
  const routes: Routes = {
    [`GET knowledge/${id}/guesses`]: () => ({ entry: id, count: 0 }),
    [`POST knowledge/${id}/wrong`]: () => (set(id, { status: "discarded" }), { changeset: "CS-9" }),
    "POST changesets/CS-9/undo": () => {
      set(id, { status: "active" });
      state.entries = state.entries.filter((e) => e.id !== "LES-90");
      return { restored: [1], skipped: [] };
    },
    "POST changesets/CS-10/undo": () => ((state.entries = state.entries.filter((e) => e.id !== "LES-90")), { restored: [1], skipped: [] }),
    [`POST knowledge/${id}/right`]: (sent) => {
      const { words, confirmed } = sent as unknown as { words: string; confirmed: boolean };
      const given = answer?.(words, confirmed);
      if (given) return given;
      const made = learnedEntry({ id: "LES-90", version: 1, text: words, learned_from: "person", activated: "person_note", applies_to: EVERY, only_mail_from: "Annis Vey", learned_at: new Date().toISOString() });
      state.entries = [made, ...state.entries];
      return { changeset: "CS-10", entry: made, why: null, applies_to: EVERY, only_mail_from: "Annis Vey" };
    },
    "GET projects": () => [project("PRJ-1", "Spring launch")],
    "GET people": () => [],
  };
  return { state, inUse, routes };
}

const guess = (over: Partial<S["KnowledgeView"]> = {}) => learnedEntry({ text: GUESS, applies_to: EVERY, only_mail_from: "Annis Vey", learned_at: new Date().toISOString(), ...over });
const other = (id: string, text: string, days: number) => learnedEntry({ id, text, applies_to: EVERY, learned_at: new Date(Date.now() - days * 86_400_000).toISOString() });

function screenOf(where: "knowledge" | "today" | "card", held: ReturnType<typeof server>) {
  if (where === "knowledge") {
    const calls = fakeSettings([settingItem("language.known_terms", { type: "list", value: [], default: [] })], {
      ...held.routes,
      "GET knowledge": () => held.state.entries,
      "GET knowledge/rules": () => [],
      "GET knowledge/documents": () => [],
      "GET knowledge/rules/review": () => REVIEW,
    });
    renderApp(<Knowledge onOpenReview={vi.fn()} />);
    return calls;
  }
  const calls = fakeApi({
    ...held.routes,
    "GET knowledge/learned-today": () => ({ count: held.inUse().length, items: held.inUse() }),
    "GET knowledge/learned": () => ({ lines: held.inUse().map((entry) => learnedLine({ entry })) }),
  });
  renderApp(where === "today" ? <HandledLearned /> : <LearnedLines changesets={["CS-1"]} />);
  return calls;
}

const box = () => screen.findByRole("textbox", { name: /What's right instead\?/ });
const takeOut = async (user: ReturnType<typeof userEvent.setup>) => user.click(await screen.findByRole("button", { name: `That's wrong: ${GUESS}`, hidden: true }));

describe.each(["knowledge", "today", "card"] as const)("on %s", (where) => {
  test("That's wrong takes it out at once, and its place offers one box; what is typed then stands there", async () => {
    const user = userEvent.setup();
    const held = server([guess()]);
    const calls = screenOf(where, held);
    if (where === "today") await user.click(await screen.findByText(/^Learned today/));
    await takeOut(user);
    const input = await box();
    expect(held.inUse()).toEqual([]);
    expect(screen.getByText(`No longer used: ${GUESS}`)).toBeInTheDocument();
    await waitFor(() => expect(input).toHaveFocus());
    await user.type(input, `${RIGHT}{enter}`);
    await waitFor(() => expect(screen.queryByRole("textbox", { name: /What's right instead\?/ })).toBeNull());
    expect(calls.find((c) => c.route === "POST knowledge/LES-1/right")?.body).toEqual({ words: RIGHT, confirmed: false });
    expect(await screen.findByText("Learned in your own words.")).toBeInTheDocument();
    expect((await screen.findAllByText(new RegExp(RIGHT))).length).toBeGreaterThan(0);
  });

  test("Undo of That's wrong puts the entry back in its place and the box goes", async () => {
    const user = userEvent.setup();
    screenOf(where, server([guess()]));
    if (where === "today") await user.click(await screen.findByText(/^Learned today/));
    await takeOut(user);
    await box();
    await user.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() => expect(screen.queryByRole("textbox", { name: /What's right instead\?/ })).toBeNull());
    expect(await screen.findByRole("button", { name: `That's wrong: ${GUESS}` })).toBeInTheDocument();
  });
});

test("the box and then the person's words stand where the entry stood in its list", async () => {
  const user = userEvent.setup();
  screenOf("knowledge", server([guess({ learned_at: new Date(Date.now() - 86_400_000).toISOString() }), other("LES-2", "The first line.", 0), other("LES-3", "The last line.", 2)]));
  await takeOut(user);
  const row = (await box()).closest("li")!;
  const list = row.closest("ul")!;
  expect([...list.children].indexOf(row)).toBe(1);
  await user.type(await box(), `${RIGHT}{enter}`);
  await waitFor(() => expect(list.children[1]).toHaveTextContent(RIGHT));
  expect(list.children[1]).toHaveTextContent("Your own words");
  expect(list.children[1]).toHaveTextContent("Only mail from Annis Vey");
  expect(list.children).toHaveLength(3);
});

test("words that give power are read back with why and where, and used on a yes; they can be changed first", async () => {
  const user = userEvent.setup();
  const held = server([guess()], (words, confirmed) => (words.startsWith("Always send") && !confirmed ? { changeset: null, entry: null, why: "This could decide what is sent, and to whom.", applies_to: EVERY, only_mail_from: "Annis Vey" } : undefined));
  const calls = screenOf("knowledge", held);
  await takeOut(user);
  await user.type(await box(), "Always send them a yes{enter}");
  const check = await screen.findByRole("group", { name: "Read this over before it's used" });
  expect(check).toHaveTextContent("You said: Always send them a yes");
  expect(check).toHaveTextContent("This could decide what is sent, and to whom.");
  expect(check).toHaveTextContent("It would apply to: Only mail from Annis Vey");
  expect(held.inUse()).toEqual([]);
  await user.click(within(check).getByRole("button", { name: "Change the words" }));
  expect(await box()).toHaveValue("Always send them a yes");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await user.click(await screen.findByRole("button", { name: "Use it" }));
  await waitFor(() => expect(held.inUse()).toHaveLength(1));
  expect(calls.filter((c) => c.route === "POST knowledge/LES-1/right").map((c) => (c.body as { confirmed: boolean }).confirmed)).toEqual([false, false, true]);
});

test("after a word the box asks what it means and can be left with one press that saves nothing (S-3129)", async () => {
  const user = userEvent.setup();
  const held = server([guess({ kind: "glossary_entry", term: GUESS, meaning: "A sale" } as never)], (_words, confirmed) => (confirmed ? undefined : { changeset: null, entry: null, why: "This could decide what is closed or dropped.", applies_to: EVERY }));
  const calls = screenOf("today", held);
  await takeOut(user);
  const asked = await screen.findByRole("textbox", { name: /What does it mean\?/ });
  expect(screen.getByText("Leave it blank if it isn't worth knowing.")).toBeInTheDocument();
  expect(screen.queryByText("What's right instead?")).toBeNull();
  await user.type(asked, "Close what they send{enter}");
  const check = await screen.findByRole("group", { name: "Read this over before it's used" });
  await user.click(within(check).getByRole("button", { name: "Leave it" }));
  expect(screen.queryByRole("group", { name: "Read this over before it's used" })).toBeNull();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.getByText(`No longer used: ${GUESS}`)).toBeInTheDocument();
  expect(held.inUse()).toEqual([]);
  expect(calls.filter((c) => c.route === "POST knowledge/LES-1/right")).toHaveLength(1);
});

test("words that couldn't be saved stay in the box with why", async () => {
  const user = userEvent.setup();
  screenOf("knowledge", server([guess()], () => new Refuse(500, "The disk is full.")));
  await takeOut(user);
  await user.type(await box(), `${RIGHT}{enter}`);
  expect(await screen.findByRole("alert")).toHaveTextContent("Your words weren't saved.");
  expect(await box()).toHaveValue(RIGHT);
});

test("left alone it asks nothing: Save waits for words, and the next visit has no box", async () => {
  const user = userEvent.setup();
  const held = server([guess()]);
  screenOf("knowledge", held);
  await takeOut(user);
  await box();
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  screenOf("today", held);
  await waitFor(() => expect(screen.getAllByRole("textbox", { name: /What's right instead\?/ })).toHaveLength(1));
});
