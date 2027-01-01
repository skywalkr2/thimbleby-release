import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { person } from "../lib/records-fixtures";
import { fakeApi, Refuse, renderApp } from "../test-utils";
import { InlineAddTodo } from "./InlineAddTodo";

function api(extra = {}) {
  return fakeApi({
    "GET people": () => [{ ...person("P-1", "Quinn Sample"), is_pm: true }],
    "GET setup/business": () => ({ business: false, personal: null, sides: [] }),
    "POST todos": () => ({ action: "A-9", changesets: ["CS-9"] }),
    "POST changesets/CS-9/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  });
}

const row = () => renderApp(<ul><InlineAddTodo /></ul>);

test("typing a title and pressing Enter adds the to-do as the person's own, with Undo, and the cursor stays in the row for the next one", async () => {
  const user = userEvent.setup();
  const calls = api();
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Call the printer{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Call the printer", owners: ["P-1"] }));
  await waitFor(() => expect(field).toHaveValue(""));
  expect(field).toHaveFocus();
  expect(await screen.findByRole("button", { name: "Undo" })).toBeVisible();
  // The next one goes the same way.
  await user.type(field, "Send the proof{Enter}");
  await waitFor(() => expect(calls.filter((c) => c.route === "POST todos")).toHaveLength(2));
});

test("Enter pressed before the list of people has come back waits for it and adds the to-do, never dropping it", async () => {
  // A busy server answers the people list late; the row used to drop the Enter silently, words left in the box.
  const user = userEvent.setup();
  let answer: (value: unknown) => void = () => undefined;
  const late = new Promise((resolve) => (answer = resolve));
  const calls = api({ "GET people": () => late });
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await user.type(field, "Call the printer{Enter}");
  expect(calls.some((c) => c.route === "POST todos")).toBe(false);
  answer([{ ...person("P-1", "Quinn Sample"), is_pm: true }]);
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Call the printer", owners: ["P-1"] }));
  await waitFor(() => expect(field).toHaveValue(""));
});

test("nothing is added for an empty title or for words past the limit, which are said in words", async () => {
  const user = userEvent.setup();
  const calls = api();
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await user.type(field, "{Enter}");
  await user.click(field);
  await user.paste("x".repeat(320));
  await user.keyboard("{Enter}");
  expect(await screen.findByRole("status")).toHaveTextContent(/20/);
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(calls.some((c) => c.route === "POST todos")).toBe(false);
});

test("with several sides and none picked Enter files it on no side (Not sure), and no form opens", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET setup/business": () => ({ business: true, personal: "PRJ-0", sides: [{ project: "PRJ-1", name: "Harbor" }] }),
  });
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET setup/business")).toBe(true));
  await user.type(field, "Call the printer{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Call the printer", owners: ["P-1"] }));
  expect(screen.queryByRole("textbox", { name: "What to do" })).toBeNull();
});

test("More options opens under the box with one date box, and the day typed there is the day saved", async () => {
  const user = userEvent.setup();
  const calls = api({
    "POST todos/day": (body: unknown) => ((body as { words: string }).words === "Friday" ? { status: "ok", day: "2026-11-06" } : { status: "unclear", day: null }),
  });
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Call the printer");
  await user.click(screen.getByRole("button", { name: "More options" }));
  await user.type(await screen.findByRole("textbox", { name: "Due (optional)" }), "2026-11-06");
  await user.tab();
  await user.click(field);
  await user.keyboard("{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Call the printer", owners: ["P-1"], when: "2026-11-06" }));
});

test("with More options open there is an Add button, and pressing it saves the to-do with its day, never needing Enter (S-1682)", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST todos/day": () => ({ status: "ok", day: "2026-11-06" }) });
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  // Closed, the row is the box alone: Enter adds.
  expect(screen.queryByRole("button", { name: "Add" })).toBeNull();
  await user.type(field, "Call the printer");
  await user.click(screen.getByRole("button", { name: "More options" }));
  await user.type(await screen.findByRole("textbox", { name: "Due (optional)" }), "2026-11-06");
  await user.click(screen.getByRole("button", { name: "Add" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Call the printer", owners: ["P-1"], when: "2026-11-06" }));
  expect(calls.filter((c) => c.route === "POST todos")).toHaveLength(1);
});

test("the Add button under More options adds nothing for an empty title (S-1682)", async () => {
  const user = userEvent.setup();
  const calls = api();
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Call");
  await user.click(screen.getByRole("button", { name: "More options" }));
  await user.clear(field);
  const add = screen.queryByRole("button", { name: "Add" });
  if (add) await user.click(add);
  expect(calls.some((c) => c.route === "POST todos")).toBe(false);
});

// ---- a date said at the end of the title ------------------------------------------------------------------------------

type Read = Record<string, unknown>;
/** What the server reads each title as, on a fixed Monday (2026-11-02): the add row asks it and shows the answer (the table of what
 * it reads is `tests/test_todo_title.py`). */
const reads = (title: string, phrase: string, day: string, more: Read = {}): Read => ({ status: "ok", title, phrase, day, time: null, repeat: "", shape: null, ...more });
const WEEKLY = { repeat: "every Friday", shape: { kind: "weekly", interval: 1, weekday: "friday" } };
const TITLES: Record<string, Read> = {
  "Send the headcount by Friday": reads("Send the headcount", "by Friday", "2026-11-06"),
  "Call the printer tomorrow": reads("Call the printer", "tomorrow", "2026-11-03"),
  "Call the plumber tomorrow": reads("Call the plumber", "tomorrow", "2026-11-03"),
  "Pay the deposit on the 12th": reads("Pay the deposit", "on the 12th", "2026-11-12"),
  "Buy a present for Friday": reads("Buy a present for Friday", "Friday", "2026-11-06"),
  "Clean the house every Friday": reads("Clean the house", "every Friday", "2026-11-06", WEEKLY),
  "Finish the report by Friday at 3": reads("Finish the report by Friday at 3", "by Friday at 3", "2026-11-06", { time: "15:00" }),
  "Send the papers Jan 5": reads("Send the papers", "Jan 5", "2027-01-05"),
};

function withDays(extra = {}) {
  return api({
    "POST todos/title": (body: unknown) => {
      const text = (body as { text: string }).text;
      return TITLES[text] ?? { status: "none", title: text, phrase: "", day: null, time: null, repeat: "", shape: null };
    },
    ...extra,
  });
}

test.each([
  ["Send the headcount by Friday", "Due Fri, Nov 6. The title will be “Send the headcount”.", { text: "Send the headcount", when: "2026-11-06" }, "Added: Send the headcount, due Fri, Nov 6"],
  ["Pay the deposit on the 12th", "Due Thu, Nov 12. The title will be “Pay the deposit”.", { text: "Pay the deposit", when: "2026-11-12" }, "Added: Pay the deposit, due Thu, Nov 12"],
  ["Buy a present for Friday", "Due Fri, Nov 6", { text: "Buy a present for Friday", when: "2026-11-06" }, "Added: Buy a present for Friday, due Fri, Nov 6"],
  ["Send the papers Jan 5", "Due Tue, Jan 5, 2027. The title will be “Send the papers”.", { text: "Send the papers", when: "2027-01-05" }, "Added: Send the papers, due Tue, Jan 5, 2027"],
  ["Clean the house every Friday", "Every Friday, starting November 6. The title will be “Clean the house”.", { text: "Clean the house", repeat: "every Friday" }, "Added: Clean the house. Every Friday, starting November 6."],
  ["Finish the report by Friday at 3", "Due Fri, Nov 6. The time, 3:00 PM, stays in the title.", { text: "Finish the report by Friday at 3", when: "2026-11-06" }, "Added: Finish the report by Friday at 3, due Fri, Nov 6"],
])("%s: what is read is shown before Enter, is what is saved, and the toast says it", async (typed, shown, body, toast) => {
  const user = userEvent.setup();
  const calls = withDays();
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, typed);
  const found = await screen.findByText(shown);
  expect(found.closest("[data-date-found]")).not.toBeNull();
  await user.keyboard("{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ ...body, owners: ["P-1"] }));
  await waitFor(() => expect(field).toHaveValue(""));
  expect(await screen.findByText(toast)).toBeVisible();
});

test("a repeat found can be dropped before Enter: the whole words are added once", async () => {
  const user = userEvent.setup();
  const calls = withDays();
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Clean the house every Friday");
  await user.click(await screen.findByRole("button", { name: "Don't repeat it from “every Friday”" }));
  await user.keyboard("{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Clean the house every Friday", owners: ["P-1"] }));
});

test("Enter right after the last letter still saves the day, and says it", async () => {
  const user = userEvent.setup();
  const calls = withDays();
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Call the printer tomorrow{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Call the printer", when: "2026-11-03", owners: ["P-1"] }));
  expect(await screen.findByText("Added: Call the printer, due Tue, Nov 3")).toBeVisible();
});

test.each([
  ["never comes", () => new Promise(() => undefined)],
  ["fails", () => new Refuse(500, "no")],
])("a reading that %s saves the words as typed, with nothing taken out", async (_, answer) => {
  const user = userEvent.setup();
  const calls = withDays({ "POST todos/title": answer });
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Send the headcount by Friday{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Send the headcount by Friday", owners: ["P-1"] }));
  await waitFor(() => expect(field).toHaveValue(""));
});

test("the date found can be dropped before Enter: the whole words are added with no day", async () => {
  const user = userEvent.setup();
  const calls = withDays();
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Send the headcount by Friday");
  await screen.findByText(/^Due Fri, Nov 6\./);
  await user.click(screen.getByRole("button", { name: "Don't set a date from “by Friday”" }));
  expect(screen.queryByText(/Due Fri, Nov 6/)).toBeNull();
  await user.keyboard("{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Send the headcount by Friday", owners: ["P-1"] }));
});

test("a title with no date goes in as it is, to Needs a date, and shows no date", async () => {
  const user = userEvent.setup();
  const calls = withDays();
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Call the printer{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Call the printer", owners: ["P-1"] }));
  expect(document.querySelector("[data-date-found]")).toBeNull();
});

test("a phrase the server can't read is not taken out of the title", async () => {
  const user = userEvent.setup();
  const calls = withDays();
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Visit Sam on Friday{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Visit Sam on Friday", owners: ["P-1"] }));
});

test("words that clearly mean a day nobody can read are named before Enter, and go when the person gives the day (S-2553)", async () => {
  const user = userEvent.setup();
  const calls = withDays({
    "POST todos/title": (body: unknown) => ({ status: "unread", title: (body as { text: string }).text, phrase: "by mid-June", day: null, time: null, repeat: "", shape: null }),
    "POST todos/day": () => ({ status: "ok", day: "2026-11-06" }),
  });
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Send the papers by mid-June");
  const said = "No day was read from “by mid-June”. You can set one under More options.";
  expect(await screen.findByText(said)).toBeVisible();
  expect(document.querySelector("[data-date-found]")).toBeNull();
  await user.click(screen.getByRole("button", { name: "More options" }));
  await user.type(await screen.findByRole("textbox", { name: "Due (optional)" }), "2026-11-06");
  await user.tab();
  await waitFor(() => expect(screen.queryByText(said)).toBeNull());
  await user.click(field);
  await user.keyboard("{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Send the papers by mid-June", owners: ["P-1"], when: "2026-11-06" }));
});

test("entered before its reading was shown, a title whose day can't be read says so in the toast (S-2575)", async () => {
  const user = userEvent.setup();
  const calls = withDays({
    "POST todos/title": (body: unknown) => ({ status: "unread", title: (body as { text: string }).text, phrase: "by mid-June", day: null, time: null, repeat: "", shape: null }),
  });
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Send the papers by mid-June{Enter}");
  expect(await screen.findByText("Added: Send the papers by mid-June. No day was read from “by mid-June”.")).toBeInTheDocument();
  expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Send the papers by mid-June", owners: ["P-1"] });
});

test("words that can't be read, typed over a day chosen before, hold the add: the earlier day isn't saved in their place", async () => {
  const user = userEvent.setup();
  const calls = withDays({ "POST todos/day": () => ({ status: "unread" }) });
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Send the papers");
  await user.click(screen.getByRole("button", { name: "More options" }));
  const due = await screen.findByRole("textbox", { name: "Due (optional)" });
  await user.type(due, "2026-11-06");
  await user.tab();
  // Typed over the marked day, as a box entered with the Tab key has it: the box is never empty in between.
  await user.type(due, "when the moon is full", { initialSelectionStart: 0, initialSelectionEnd: (due as HTMLInputElement).value.length });
  await user.tab();
  await waitFor(() => expect(due).toHaveAttribute("aria-invalid", "true"));
  await user.click(field);
  await user.keyboard("{Enter}");
  await waitFor(() => expect(due).toHaveFocus());
  expect(due).toHaveValue("when the moon is full");
  expect(calls.filter((c) => c.route === "POST todos")).toEqual([]);
});

// ---- a save that fails ------------------------------------------------------------------------------------------------

test("a failed add keeps the words in the row, says Not saved without the server's own words, and Try again adds it", async () => {
  const user = userEvent.setup();
  let fail = true;
  const calls = api({ "POST todos": () => (fail ? new Refuse(500, "The app couldn't write to its folder.") : { action: "A-9", changesets: ["CS-9"] }) });
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET people")).toBe(true));
  await user.type(field, "Pay the deposit{Enter}");
  const note = await screen.findByRole("alert");
  expect(note).toHaveTextContent("Not saved");
  expect(note).toHaveTextContent("“Pay the deposit” wasn't saved.");
  // A 500's own words are never shown (batch 15, S-0294): the wording sheet's plain lines say what happened.
  expect(note).not.toHaveTextContent("The app couldn't write to its folder.");
  // Nothing is lost: the words are still in the row, and no toast took the failure.
  expect(field).toHaveValue("Pay the deposit");
  fail = false;
  await user.click(within(note).getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(field).toHaveValue(""));
  expect(calls.filter((c) => c.route === "POST todos")).toHaveLength(2);
  expect(screen.queryByText("Not saved")).toBeNull();
});

test("text typed while the add is still answering stays in the row for the next to-do", async () => {
  const user = userEvent.setup();
  let answer: (value: unknown) => void = () => undefined;
  const held = new Promise((resolve) => (answer = resolve));
  const calls = api({ "POST todos": () => held });
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await user.type(field, "Call the printer{Enter}");
  await waitFor(() => expect(calls.some((c) => c.route === "POST todos")).toBe(true));
  await user.type(field, "Send the proof");
  answer({ action: "A-9", changesets: ["CS-9"] });
  expect(await screen.findByRole("button", { name: "Undo" })).toBeVisible();
  await waitFor(() => expect(calls.filter((c) => c.route === "GET people").length).toBeGreaterThan(0));
  expect(field).toHaveValue("Call the printerSend the proof");
});

test("with several sides and none picked, a day said in the title is filed with the title without it", async () => {
  const user = userEvent.setup();
  const calls = withDays({
    "GET setup/business": () => ({ business: true, personal: "PRJ-0", sides: [{ project: "PRJ-1", name: "Harbor" }] }),
  });
  row();
  const field = await screen.findByRole("textbox", { name: "Add a to-do" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET setup/business")).toBe(true));
  await user.type(field, "Call the plumber tomorrow ");
  await screen.findByText("Due Tue, Nov 3. The title will be “Call the plumber”.");
  await user.keyboard("{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST todos")?.body).toEqual({ text: "Call the plumber", owners: ["P-1"], when: "2026-11-03" }));
});
