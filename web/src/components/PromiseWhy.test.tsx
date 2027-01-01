import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { day } from "../lib/dates";
import { fakeApi, Refuse, renderApp, type Routes, snapshotOf } from "../test-utils";
import { PromiseWhy } from "./PromiseWhy";

// Every promise shows why, and each part of it is one click to correct from a list (design 6.33).

const people = [
  { id: "PER-1", name: "Ana Person" },
  { id: "PER-2", name: "Robin Sample" },
  { id: "PER-3", name: "Casey Moor" },
] as S["PersonView"][];

const view = (over: Partial<S["PromiseView"]> = {}): S["PromiseView"] => ({
  action: "ACT-1",
  version: 4,
  text: "Send the floor plan",
  status: "open",
  quote: "I will send the floor plan by Tuesday.",
  owners: [{ id: "PER-2", name: "Robin Sample (Print)" }],
  mine: false,
  promised_to: [{ id: "PER-1", name: "Ana Person" }],
  promised: true,
  due: "2026-10-13",
  due_words: "by Tuesday",
  due_check: false,
  basis: "inferred",
  said_by: null,
  origin: { kind: "source", source: "SRC-1" },
  news: [],
  ...over,
});

function show(found: S["PromiseView"], extra: Routes = {}, props: { quiet?: boolean; omitQuote?: boolean; line?: boolean } = {}) {
  const calls = fakeApi({
    "GET promises/ACT-1": () => found,
    "GET people": () => people,
    "POST promises/ACT-1/correct": () => ({ changeset: "CS-9" }),
    "POST changesets/CS-9/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  });
  const rendered = renderApp(<PromiseWhy action="ACT-1" {...props} />);
  return { calls, ...rendered };
}

const row = (name: string) => document.querySelector(`[data-promise="${name}"]`) as HTMLElement;

test("it shows the exact words, who owes it to whom, the day with its words, where it came from and how it is known", async () => {
  show(view());
  expect(await screen.findByText("I will send the floor plan by Tuesday.")).toBeInTheDocument();
  expect(row("owner")).toHaveTextContent("Robin Sample (Print)");
  expect(row("to")).toHaveTextContent("Ana Person");
  expect(row("due")).toHaveTextContent(`${day("2026-10-13")} from “by Tuesday”`);
  expect(row("basis")).toHaveTextContent("Worked out");
  expect(screen.getByRole("button", { name: "Where it came from" })).toBeInTheDocument();
  // Never a score, and a certain date has no doubt flag.
  expect(screen.queryByText(/confidence|score|%/i)).toBeNull();
  expect(screen.queryByText("Check this date")).toBeNull();
});

test("the person themselves is You, never their own full name, in the rows and in the one line", async () => {
  const mine = [{ ...people[0], is_pm: true }, ...people.slice(1)];
  const { unmount } = show(view({ owners: [{ id: "PER-1", name: "Ana Person" }], promised_to: [{ id: "PER-3", name: "Casey Moor" }, { id: "PER-1", name: "Ana Person" }] }), { "GET people": () => mine });
  await waitFor(() => expect(row("owner")).toHaveTextContent("You"));
  expect(row("to")).toHaveTextContent("Casey Moor, You");
  expect(screen.queryByText(/Ana Person/)).toBeNull();
  unmount();
  show(view({ owners: [{ id: "PER-2", name: "Robin Sample" }] }), { "GET people": () => mine }, { line: true });
  expect(await screen.findByRole("button", { name: /^promised to you/ })).toBeInTheDocument();
  expect(screen.queryByText(/Ana Person/)).toBeNull();
});

test("a said promise says who said it; a doubtful date says to check it", async () => {
  show(view({ basis: "said", said_by: "Ana Person", due_check: true }));
  await screen.findByText("I will send the floor plan by Tuesday.");
  // The speaker is its own row, said once: never inside the basis as well.
  expect(row("basis")).toHaveTextContent(/^How it is knownSaid\s*Change$/);
  expect(row("said_by")).toHaveTextContent("Said by" + "Ana Person");
  expect(screen.getAllByText(/Ana Person/).filter((el) => el.closest('[data-promise="basis"]'))).toEqual([]);
  expect(row("due")).toHaveTextContent("Check this date");
});

test("who owes it is a list of people with the cursor in it, and picking one corrects it with Undo", async () => {
  const user = userEvent.setup();
  const { calls } = show(view());
  await user.click(await screen.findByRole("button", { name: "Change: Who owes it" }));
  const list = screen.getByRole("combobox", { name: "Who owes it" });
  expect(list).toHaveFocus();
  expect(within(await snapshotOf(list)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Ana Person", "Robin Sample", "Casey Moor"]);
  await user.selectOptions(list, "PER-3");
  await waitFor(() => expect(calls.find((c) => c.route === "POST promises/ACT-1/correct")?.body).toEqual({ read_version: 4, owner: "PER-3" }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-9/undo")).toBe(true));
});

test("a to-do somebody only asked for says whom it is for, never that it was promised (S-3235)", async () => {
  show(view({ basis: null, promised: false }));
  expect(await screen.findByRole("button", { name: "Change: For" })).toBeInTheDocument();
  expect(screen.getByText("For", { selector: "dt" }).nextElementSibling).toHaveTextContent("Ana Person");
  cleanup();
  show(view({ basis: null, promised: false }), {}, { line: true });
  expect(await screen.findByRole("button", { name: /^for Ana Person/ })).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent(/promised/i);
});

test("promised to is a list that can say no one", async () => {
  const user = userEvent.setup();
  const { calls } = show(view());
  await user.click(await screen.findByRole("button", { name: "Change: Promised to" }));
  const list = screen.getByRole("combobox", { name: "Promised to" });
  expect(within(await snapshotOf(list)).getAllByRole("option")[0]).toHaveTextContent("No one in particular");
  await user.selectOptions(list, "");
  await waitFor(() => expect(calls.find((c) => c.route === "POST promises/ACT-1/correct")?.body).toEqual({ read_version: 4, promised_to: [] }));
});

test("how it is known is the two values to pick from", async () => {
  const user = userEvent.setup();
  const { calls } = show(view());
  await user.click(await screen.findByRole("button", { name: "Change: How it is known" }));
  const list = screen.getByRole("combobox", { name: "How it is known" });
  expect(within(await snapshotOf(list)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Said", "Worked out"]);
  await user.selectOptions(list, "said");
  await waitFor(() => expect(calls.find((c) => c.route === "POST promises/ACT-1/correct")?.body).toEqual({ read_version: 4, basis: "said" }));
});

test("the day is a date picker with the cursor in it, and saving sends the new day", async () => {
  const user = userEvent.setup();
  const { calls } = show(view());
  await user.click(await screen.findByRole("button", { name: "Change: Due" }));
  const picker = screen.getByRole("textbox", { name: "Due" });
  expect(picker).toHaveAttribute("data-kind", "date");
  expect(picker).toHaveFocus();
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  fireEvent.change(picker, { target: { value: "2026-11-03" } });
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST promises/ACT-1/correct")?.body).toEqual({ read_version: 4, due: "2026-11-03" }));
});

test("what was heard since is newest first, and a delivered part reads as done and credited to the owners", async () => {
  show(
    view({
      news: [
        { place: 1, on: "2026-10-15", text: "Sent the draft", delivered: true, credited: ["Robin Sample (Print)"], quote: "the draft is attached" },
        { place: 0, on: "2026-10-12", text: "Replied but gave no date", delivered: false, credited: [], quote: null },
      ],
    }),
  );
  const items = await screen.findAllByRole("listitem");
  expect(items[0]).toHaveTextContent(`${day("2026-10-15")}: Delivered: Sent the draft. Credit goes to Robin Sample (Print).`);
  expect(items[0]).toHaveTextContent("“the draft is attached”");
  expect(items[1]).toHaveTextContent(`${day("2026-10-12")}: Replied but gave no date`);
});

test("news that is about something else is taken off from its menu, with Undo; a delivered part has none (S-2996)", async () => {
  const user = userEvent.setup();
  const news = [
    { place: 1, on: "2026-10-15", text: "Sent the draft", delivered: true, credited: ["Robin Sample"], quote: null },
    { place: 0, on: "2026-10-12", text: "The lamp was sent", delivered: false, credited: [], quote: "Your lamp is on its way" },
  ];
  const { calls } = show(view({ news }), { "POST promises/ACT-1/news/off": () => ({ changeset: "CS-9" }), "POST changesets/CS-9/undo": () => ({ restored: [0], skipped: [] }) });
  await screen.findByText(/The lamp was sent/);
  expect(screen.queryByRole("button", { name: /Sent the draft/ })).toBeNull();
  await user.click(screen.getByRole("button", { name: /The lamp was sent/ }));
  await user.click(await screen.findByRole("menuitem", { name: "That's not about this" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST promises/ACT-1/news/off")?.body).toEqual({ place: 0, read_version: 4 }));
  expect(await screen.findByText("Taken off this to-do. The message is still where it came in.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-9/undo")).toBe(true));
});

test("a plain to-do has no why to show when quiet, and the words are left out when the place already shows them", async () => {
  const plain = view({ quote: null, basis: null, promised_to: [], due_words: null, origin: null });
  const { unmount } = show(plain, {}, { quiet: true });
  await waitFor(() => expect(document.querySelector("[data-promise-why]")).toBeNull());
  unmount();
  show(view(), {}, { quiet: true, omitQuote: true });
  await screen.findByRole("region", { name: "Why this is here" });
  expect(screen.queryByText("I will send the floor plan by Tuesday.")).toBeNull();
});

test("a day changed elsewhere while the date is being picked is not written over: it is said, the day picked stays, and Save again keeps it (S-2050)", async () => {
  const user = userEvent.setup();
  let now = view();
  const { calls, client } = show(view(), {
    "GET promises/ACT-1": () => now,
    "POST promises/ACT-1/correct": (body) =>
      (body as S["PromiseCorrection"]).read_version < now.version ? new Refuse(409, "That changed since you last looked. It is up to date now, so look again and choose again.", { "X-Cockpit-Needs": "look-again" }) : { changeset: "CS-9" },
  });
  await screen.findByText("I will send the floor plan by Tuesday.");
  await user.click(within(row("due")).getByRole("button", { name: /Change/ }));
  const picker = within(row("due")).getByLabelText("Due");
  fireEvent.change(picker, { target: { value: "2026-10-20" } });
  now = view({ version: 5, due: "2026-10-15", due_words: null });
  await client.invalidateQueries();
  await waitFor(() => expect(calls.filter((c) => c.route === "GET promises/ACT-1").length).toBeGreaterThan(1));
  await user.click(within(row("due")).getByRole("button", { name: "Save" }));
  expect(await screen.findByText(/so nothing was saved/)).toBeInTheDocument();
  const sent = () => calls.filter((c) => c.route.endsWith("/correct")).map((c) => c.body);
  expect(sent()).toEqual([{ due: "2026-10-20", read_version: 4 }]);
  await user.click(within(row("due")).getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent()).toHaveLength(2));
  expect(sent()[1]).toEqual({ due: "2026-10-20", read_version: 5 });
});

const TWO_OWE = [{ id: "PER-1", name: "Ana Person" }, { id: "PER-2", name: "Robin Sample" }];

for (const line of [false, true]) {
  test(`a new owner of a promise two people owe is asked whose part they take, and the other is never taken off${line ? ", on the one-line form too" : ""} (S-2055)`, async () => {
    const user = userEvent.setup();
    const { calls } = show(view({ owners: TWO_OWE }), {}, { line });
    await user.click(await screen.findByRole("button", { name: line ? /Who owes it/ : "Change: Who owes it" }));
    const part = await screen.findByRole("combobox", { name: "Whose part" });
    await waitFor(() => expect(part).toHaveFocus());
    await user.selectOptions(screen.getByRole("combobox", { name: "Who owes it" }), "PER-3");
    expect(part).toHaveAccessibleDescription("Whose part does Casey Moor take? Everyone else stays.");
    expect(calls.some((c) => c.route.endsWith("/correct"))).toBe(false);
    await user.selectOptions(part, "PER-2");
    await waitFor(() => expect(calls.find((c) => c.route === "POST promises/ACT-1/correct")?.body).toEqual({ read_version: 4, owner: "PER-3", part: "PER-2" }));
  });
}

test("a promise made to two people keeps the other when one of them is changed (S-2055)", async () => {
  const user = userEvent.setup();
  const { calls } = show(view({ promised_to: TWO_OWE }));
  await user.click(await screen.findByRole("button", { name: "Change: Promised to" }));
  await user.selectOptions(await screen.findByRole("combobox", { name: "In place of" }), "PER-1");
  await user.selectOptions(screen.getByRole("combobox", { name: "Promised to" }), "PER-3");
  await waitFor(() => expect(calls.find((c) => c.route === "POST promises/ACT-1/correct")?.body).toEqual({ read_version: 4, promised_to: ["PER-3", "PER-2"] }));
});

test("one of two people a promise was made to can be taken off with nobody in their place (S-2055)", async () => {
  const user = userEvent.setup();
  const { calls } = show(view({ promised_to: TWO_OWE }));
  await user.click(await screen.findByRole("button", { name: "Change: Promised to" }));
  await user.selectOptions(screen.getByRole("combobox", { name: "Promised to" }), "No one in particular");
  const from = screen.getByRole("combobox", { name: "In place of" });
  expect(from).toHaveAccessibleDescription("Who comes off? Everyone else stays.");
  await user.selectOptions(from, "PER-1");
  await waitFor(() => expect(calls.find((c) => c.route === "POST promises/ACT-1/correct")?.body).toEqual({ read_version: 4, promised_to: ["PER-2"] }));
});
