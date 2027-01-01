import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { person, project } from "../lib/records-fixtures";
import { fakeApi, findSideControl, pickSide, Refuse, renderApp, type Routes, snapshotOf, typeMoment } from "../test-utils";
import { SideControl } from "../shell/SideControl";
import { todayOn } from "../lib/dates";
import { chooseFilters } from "../lib/open-items";
import { dateAndTime } from "./ReminderLine";
import { sendKeyTo } from "../lib/keys";
import { OpenItems } from "./OpenItems";
import { BannerSlot } from "../ui/BannerSlot";
import { setSideChoice } from "../lib/sides";
import { onPasteIt, type PasteIt } from "../lib/paste-it";

const WEB = "https" + "://";

const action = (id: string, text: string, over: Partial<S["OpenActionView"]> = {}): S["OpenActionView"] => ({
  id,
  version: 3,
  text,
  state: "open",
  owners: [{ person: "P-1", name: "Quinn Sample" }],
  due: null,
  project: "PRJ-1",
  project_name: "Harbor",
  parent_name: null,
  notes: null,
  since: "2026-10-01",
  on_hold: null,
  blocker: null,
  duplicate: null,
  origin: null,
  untouched_days: null,
  owner_question: null,
  to_send: false,
  needs_you: true,
  ...over,
});

const question = (id: string, title: string, over: Partial<S["OpenQuestionView"]> = {}): S["OpenQuestionView"] => ({
  id,
  version: 2,
  title,
  text: "",
  kind: "question",
  state: "waiting",
  to: "P-2",
  to_name: "Robin Sample",
  project_name: "Harbor",
  projects: ["PRJ-1"],
  since: "2026-10-08",
  waiting_days: 6,
  chases: 0,
  held_until: null,
  yours: false,
  origin: null,
  ...over,
});

const actions = [
  action("A-1", "Send the proof to the printer", {
    due: "2026-10-12",
    state: "overdue",
    parent_name: "Upper Shelf",
    notes: "Ask about the paper too",
    origin: { kind: "link", url: `${WEB}docs.example.com/plan`, source: "S-1" },
  }),
  action("A-2", "Order the sample copies", { owners: [{ person: "P-2", name: "Robin Sample" }], project: "PRJ-2", project_name: "Lighthouse", due: "2026-10-30", needs_you: false }),
  action("A-3", "Tidy the style sheet", { state: "stale", untouched_days: 30 }),
  action("A-4", "Book the room", { owners: [], state: "no_owner", owner_question: "Q-9" }),
  action("A-5", "Wait for the printer's quote", { state: "on_hold", on_hold: "the printer's quote", needs_you: false }),
];
const questions = [
  question("Q-1", "Is the acknowledgments page final?"),
  question("Q-2", "Which cover finish?", { state: "yours", to: "P-1", to_name: "Quinn Sample", yours: true, waiting_days: null, since: "2026-10-10" }),
];

function api(extra: Routes = {}, shown: { actions?: S["OpenActionView"][]; questions?: S["OpenQuestionView"][] } = {}) {
  return fakeApi({
    "GET open-items": () => ({ actions: shown.actions ?? actions, questions: shown.questions ?? questions, stale_days: 21 }),
    "GET people": () => [person("P-1", "Quinn Sample"), person("P-2", "Robin Sample"), person("P-3", "Sam Twin")],
    "GET projects": () => [project("PRJ-1", "Harbor"), project("PRJ-2", "Lighthouse")],
    "POST actions/A-1/status": () => ({ ok: "A-1", request: null }),
    "POST records/edit": () => ({ changeset: "CS-1" }),
    "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }),
    ...extra,
  });
}

async function rows() {
  const list = await screen.findByRole("list", { name: "Open to-dos" });
  return within(list).getAllByRole("listitem").filter((row) => row.hasAttribute("data-row"));
}

test("the time this screen is open and in view is counted as time spent looking over the assistant's work, once, when the person leaves it", async () => {
  const start = Date.now();
  const clock = vi.spyOn(Date, "now").mockReturnValue(start);
  const calls = api({ "POST quality/review-time": () => ({ seconds: 30 }) });
  renderApp(<OpenItems />);
  await rows();
  clock.mockReturnValue(start + 30_000);
  cleanup();
  clock.mockRestore();
  expect(calls.filter((c) => c.route === "POST quality/review-time").map((c) => c.body)).toEqual([{ screen: "open", seconds: 30 }]);
});

test("every open to-do is a row with its owners, due date, project and the project it is part of, and where it came from", async () => {
  api();
  renderApp(<OpenItems />);
  const all = await rows();
  expect(all).toHaveLength(5);
  const first = all[0];
  expect(first).toHaveTextContent("Send the proof to the printer");
  expect(first).toHaveTextContent("Quinn Sample");
  expect(first).toHaveTextContent("Oct 12");
  expect(first).toHaveTextContent("Harbor");
  expect(first).toHaveTextContent("Upper Shelf");
  expect(within(first).getByRole("link", { name: "Where it came from" })).toHaveAttribute("href", `${WEB}docs.example.com/plan`);
  // The group's label says it is late; the row says the day, in words, with an icon.
  expect(first.querySelector("[data-due=late]")).toHaveTextContent(/Oct 12/);
  expect(screen.getByRole("heading", { level: 3, name: "Overdue" })).toBeInTheDocument();
  // Groups: overdue, then what is coming up, then what waits on someone else.
  expect(all[1]).toHaveTextContent("Not touched for 30 days");
  // The state and its days are one pill: the row never says "Not touched in a while" and then the days again.
  expect(all[1]).not.toHaveTextContent("Not touched in a while");
  expect(all[1].textContent!.match(/Not touched/g)).toHaveLength(1);
  expect(all[2]).toHaveTextContent("No owner");
  expect(all[3]).toHaveTextContent("Order the sample copies");
  expect(all[4]).toHaveTextContent("Paused: the printer's quote");
});

test("a to-do has a round button to mark it done", async () => {
  api();
  renderApp(<OpenItems />);
  const [first] = await rows();
  const done = within(first).getByRole("button", { name: /^Mark done: / });
  expect(done.querySelector("span")).toHaveAttribute("aria-hidden", "true");
  expect(within(first).queryByRole("checkbox")).toBeNull();
});

test("a to-do's owner, date and source share one meta line on a phone", async () => {
  api(
    {},
    {
      actions: [
        action("A-1", "Send the venue list", {
          due: "2026-10-12",
          origin: { kind: "link", url: `${WEB}docs.example.com/plan`, source: "S-1" },
        }),
      ],
      questions: [],
    },
  );
  document.documentElement.setAttribute("data-narrow", "");
  try {
    renderApp(<OpenItems />);
    const [first] = await rows();
    const main = first.querySelector(":scope > div:nth-child(2)")!;
    expect(main.querySelectorAll(":scope > p")).toHaveLength(1);
    const origin = within(first).getByRole("link", { name: "Where it came from" });
    expect(origin).toBeVisible();
    expect(origin.closest(".origin")).toHaveClass("inline");
  } finally {
    document.documentElement.removeAttribute("data-narrow");
  }
});

test("the add row is the first line of the to-dos on every width, and its More options opens the day and the side under it, not a second form", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<OpenItems />);
  const list = await screen.findByRole("list", { name: "Open to-dos" });
  const add = within(list).getByRole("textbox", { name: "Add a to-do" });
  expect(add.closest("li")).toBe(list.firstElementChild);
  // It is not a row of the list: it takes no part in the list's count.
  expect(add.closest("li")).not.toHaveAttribute("data-row");
  // There is no second Add button in the header: the row is the one way in, and More options carries the words over.
  expect(screen.queryByRole("button", { name: "Add a to-do" })).toBeNull();
  expect(within(list).queryByRole("button", { name: "More options" })).toBeNull();
  await user.type(add, "Call the printer");
  await user.click(within(list).getByRole("button", { name: "More options" }));
  // The day opens under the box, in the list; no drawer or second form opens.
  expect(await within(list).findByRole("textbox", { name: "Due (optional)" })).toBeInTheDocument();
  expect(screen.queryByRole("textbox", { name: "What to do" })).toBeNull();
  expect(add).toHaveValue("Call the printer");
});

test("the established wide to-do layout has no phone-only inline add row", async () => {
  document.documentElement.removeAttribute("data-narrow");
  api(
    {},
    {
      actions: [
        action("A-1", "Send the venue list", {
          origin: { kind: "link", url: `${WEB}docs.example.com/plan`, source: "S-1" },
        }),
      ],
      questions: [],
    },
  );
  renderApp(<OpenItems />);
  const list = await screen.findByRole("list", { name: "Open to-dos" });
  expect(within(list).queryByRole("button", { name: "Add a to-do…" })).toBeNull();
  expect(within(list).getByRole("link", { name: "Where it came from" }).closest(".origin")).not.toHaveClass("inline");
});

test("the to-do filters remain compact choice controls", async () => {
  api();
  renderApp(<OpenItems />);
  await rows();
  expect(screen.getByRole("combobox", { name: "Who" })).toBeVisible();
  expect(screen.getByRole("combobox", { name: "Showing" })).toBeVisible();
  expect(screen.getByRole("combobox", { name: "Side or project" })).toBeVisible();
});

test("the to-do menu is sectioned and marks Drop as a dangerous action", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<OpenItems />);
  const [first] = await rows();
  await user.click(within(first).getByRole("button", { name: /More actions for Send the proof/ }));
  const menu = await screen.findByRole("menu");
  expect(within(menu).getAllByRole("group")).toHaveLength(3);
  expect(menu.querySelectorAll('[role="separator"]')).toHaveLength(2);
  expect(within(menu).getByRole("menuitem", { name: "Drop" })).toHaveAttribute("data-danger", "");
});

test("Not mine to track is in the menu of a to-do and a question that a watched source handed in, and of no other", async () => {
  const user = userEvent.setup();
  const from = { kind: "source" as const, source: "S-2", watch: "news" };
  api({}, {
    actions: [action("A-1", "Chase the page", { origin: from }), action("A-2", "Typed by me")],
    questions: [question("Q-1", "When is the page due?", { origin: from })],
  });
  renderApp(<OpenItems />);
  const [first, second] = await rows();
  await user.click(within(first).getByRole("button", { name: /More actions for Chase the page/ }));
  expect(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "Not mine to track" })).toBeVisible();
  await user.keyboard("{Escape}");
  await user.click(within(second).getByRole("button", { name: /More actions for Typed by me/ }));
  expect(within(await screen.findByRole("menu")).queryByRole("menuitem", { name: "Not mine to track" })).toBeNull();
});

test("a row whose date is to be checked says so beside the date and is not shown as overdue", async () => {
  api({}, { actions: [action("A-1", "Send the proof", { due: "2026-10-12", due_check: true, state: "open" }), action("A-2", "Review it", { due: "2026-10-12" })] });
  renderApp(<OpenItems />);
  const [first, second] = await rows();
  expect(first).toHaveTextContent(/due Mon, Oct 12 \(check this date\)/);
  expect(within(first).queryByText("Overdue")).toBeNull();
  expect(second).not.toHaveTextContent("check this date");
});

test("a to-do whose owner hasn't been told says to send, and the others don't", async () => {
  api({}, { actions: [action("A-1", "Send the proof", { to_send: true }), action("A-2", "Review it", { to_send: false })] });
  renderApp(<OpenItems />);
  const [first, second] = await rows();
  expect(within(first).getByText("Reminder ready to send")).toBeInTheDocument();
  expect(within(second).queryByText("Reminder ready to send")).toBeNull();
});

test("a row's notes are on hover and read by a screen reader too", async () => {
  api();
  renderApp(<OpenItems />);
  const [first, second] = await rows();
  const title = within(first).getByText("Send the proof to the printer");
  expect(title.closest("[title]")).toHaveAttribute("title", "Ask about the paper too");
  const described = title.closest("[aria-describedby]")!.getAttribute("aria-describedby")!;
  expect(document.getElementById(described)).toHaveTextContent("Ask about the paper too");
  expect(second.querySelector("[title]:not([data-key='primary'])")).toBeNull();
});

test("Questions for you holds only what waits for the person's answer, and Asked by you the questions they sent, each with who it waits on and since when (S-1663)", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<OpenItems />);
  // The tab named for the person counts its own rows; what they asked waits on others, so its tab has no number.
  await rows();
  const forYouTab = screen.getByRole("button", { name: /^Questions for you\b/ });
  expect(forYouTab).toHaveTextContent("1");
  expect(screen.getByRole("button", { name: /^Asked by you/ })).not.toHaveTextContent(/\d/);
  await user.click(forYouTab);
  const [yours, ...more] = within(await screen.findByRole("list", { name: "Open questions" })).getAllByRole("listitem");
  expect(more).toHaveLength(0);
  expect(yours).toHaveTextContent("Which cover finish?");
  expect(yours).toHaveTextContent("Waiting on you");
  expect(yours).toHaveTextContent("since Oct 10");
  expect(screen.queryByText("Is the acknowledgments page final?")).toBeNull();
  await user.click(screen.getByRole("button", { name: /^Asked by you/ }));
  const [waiting, ...others] = within(await screen.findByRole("list", { name: "Questions you asked" })).getAllByRole("listitem");
  expect(others).toHaveLength(0);
  expect(waiting).toHaveTextContent("Is the acknowledgments page final?");
  expect(waiting).toHaveTextContent("Waiting on Robin Sample");
  expect(waiting).toHaveTextContent("since Oct 8");
  expect(waiting).toHaveTextContent("6 days");
  expect(screen.queryByText("Which cover finish?")).toBeNull();
});

test("a question the person sent is on Asked by you whatever its state, and one held for later is on the tab of whoever it waits on (S-1663)", async () => {
  const user = userEvent.setup();
  const notSent = question("Q-3", "Which printer?", { state: "not_sent", waiting_days: null });
  const theirsLater = question("Q-4", "Which venue?", { state: "later", held_until: "2026-10-22", waiting_days: null });
  const mineLater = question("Q-5", "Which handover day?", { state: "later", to: "P-1", to_name: "Quinn Sample", yours: true, held_until: "2026-10-22", waiting_days: null });
  api({}, { questions: [...questions, notSent, theirsLater, mineLater] });
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /^Questions for you\b/ }));
  const forYou = within(await screen.findByRole("list", { name: "Open questions" })).getAllByRole("listitem").map((r) => r.textContent ?? "");
  expect(forYou.join(" ")).toMatch(/Which cover finish\?/);
  expect(forYou.join(" ")).toMatch(/Which handover day\?/);
  expect(forYou).toHaveLength(2);
  await user.click(screen.getByRole("button", { name: /^Asked by you/ }));
  const sent = within(await screen.findByRole("list", { name: "Questions you asked" })).getAllByRole("listitem").map((r) => r.textContent ?? "");
  expect(sent).toHaveLength(3);
  for (const title of ["Is the acknowledgments page final?", "Which printer?", "Which venue?"]) expect(sent.join(" ")).toContain(title);
});

test("with nothing sent, Asked by you says so in its own words, and with nothing put to the person, Questions for you does (S-1663)", async () => {
  const user = userEvent.setup();
  api({}, { questions: [questions[1]] });
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /^Asked by you/ }));
  expect(await screen.findByText("No questions you asked are open. They appear here when you ask someone.")).toBeInTheDocument();
  cleanup();
  api({}, { questions: [questions[0]] });
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /^Questions for you\b/ }));
  expect(await screen.findByText("No questions wait for your answer. They appear here when someone asks you.")).toBeInTheDocument();
});

test("a question the person put off to a later day says so and when it comes back, not that it is to be asked of someone", async () => {
  const user = userEvent.setup();
  const put = question("Q-5", "Which handover day?", { state: "later", to: "P-1", to_name: "Quinn Sample", yours: true, held_until: "2026-10-22", waiting_days: null });
  api({}, { questions: [put] });
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /Questions/ }));
  const [row] = within(await screen.findByRole("list", { name: "Open questions" })).getAllByRole("listitem");
  expect(row).toHaveTextContent("Put off until Oct 22");
  expect(row).not.toHaveTextContent("To ask");
});

test("an answer not judged yet keeps its question in the list, being read has no action and waiting says why and can be changed (S-0813)", async () => {
  const user = userEvent.setup();
  const reading = question("Q-6", "Matte or soft-touch?", { state: "reading", to: "P-1", to_name: "Quinn Sample", yours: true, waiting_days: null });
  const stuck = question("Q-7", "Which proof day?", { state: "answer_waiting", to: "P-1", to_name: "Quinn Sample", yours: true, waiting_days: null, answer_why: "Waiting for an AI account to run on" });
  api({}, { questions: [reading, stuck] });
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /Questions/ }));
  const [first, second] = within(await screen.findByRole("list", { name: "Open questions" })).getAllByRole("listitem");
  expect(first).toHaveTextContent("Reading your answer");
  expect(within(first).queryByRole("button")).toBeNull();
  expect(second).toHaveTextContent("Your answer is waiting to be read");
  expect(second).toHaveTextContent("Waiting for an AI account to run on");
  await user.click(within(second).getByRole("button", { name: "Change your answer" }));
  expect(within(second).getByRole("textbox")).toHaveFocus();
});

test("a question that came back open because the answer points at something not read names it as written with Paste it, and one with nothing to name says nothing (S-0936)", async () => {
  const user = userEvent.setup();
  const heard: PasteIt[] = [];
  const stop = onPasteIt((request) => heard.push(request));
  const gone = `${WEB}example.com/pages/never-saved`;
  const open = question("Q-6", "Which proof day?", {
    state: "yours",
    to: "P-1",
    to_name: "Quinn Sample",
    yours: true,
    waiting_days: null,
    pointed: { read: [], unread: [{ words: gone, reason: "unreadable", limit: null, choices: [] }, { words: "See my comment on the ticket", reason: "unreadable", limit: null, choices: [] }], side: null, project: "PRJ-1" },
  });
  const plain = question("Q-7", "Matte or soft-touch?", { state: "yours", to: "P-1", to_name: "Quinn Sample", yours: true, waiting_days: null });
  api({}, { questions: [open, plain] });
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /Questions/ }));
  const rows = within(await screen.findByRole("list", { name: "Open questions" })).getAllByRole("listitem");
  const first = rows.find((r) => r.textContent?.includes("Which proof day?"))!;
  const second = rows.find((r) => r.textContent?.includes("Matte or soft-touch?"))!;
  expect(first).toHaveTextContent("Your answer points at something that couldn't be read here, so this question stays open.");
  expect(within(first).getByText(`“${gone}”`)).toBeInTheDocument();
  expect(within(first).getByText("“See my comment on the ticket”")).toBeInTheDocument();
  expect(within(first).getAllByText("couldn't be read here")).toHaveLength(2);
  await user.click(within(first).getByRole("button", { name: `Paste it: See my comment on the ticket` }));
  expect(heard).toEqual([{ project: "PRJ-1", words: "See my comment on the ticket" }]);
  expect(second).not.toHaveTextContent("couldn't be read here");
  stop();
});

test("a question waiting on you is answered in its row: a box and Save answer, no trip to Today (S-1329)", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST questions/Q-2/answer": () => ({ ok: "Q-2", request: null }) });
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /Questions/ }));
  const list = await screen.findByRole("list", { name: "Open questions" });
  const yours = within(list).getAllByRole("listitem")[0];
  expect(within(yours).queryByRole("button", { name: "Answer on Today" })).toBeNull();
  const here = window.location.hash;
  await user.click(within(yours).getByRole("button", { name: "Answer" }));
  expect(window.location.hash).toBe(here);
  const box = within(yours).getByRole("textbox", { name: "Your answer" });
  expect(within(yours).getByRole("button", { name: "Save answer" })).toBeDisabled();
  await user.type(box, "Yes, go ahead");
  await user.click(within(yours).getByRole("button", { name: "Save answer" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-2/answer")?.body).toEqual({ text: "Yes, go ahead" }));
});

test("a question waiting on someone else says Write down their answer, and the reply is typed in the row (S-1329)", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST questions/Q-1/reply": () => ({ request: "REQ-1" }) });
  renderApp(<OpenItems />);
  // A question the person asked of someone else is on Asked by you (S-1663).
  await user.click(await screen.findByRole("button", { name: /^Asked by you/ }));
  const list = await screen.findByRole("list", { name: "Questions you asked" });
  const waiting = within(list).getAllByRole("listitem").find((li) => within(li).queryByRole("button", { name: "Write down their answer" }));
  expect(waiting, "a waiting question has the button named for whose answer it is").toBeDefined();
  expect(within(waiting!).queryByRole("button", { name: "Record reply" })).toBeNull();
  await user.click(within(waiting!).getByRole("button", { name: "Write down their answer" }));
  await user.type(within(waiting!).getByRole("textbox"), "They said Tuesday");
  await user.click(within(waiting!).getByRole("button", { name: "Save their answer" }));
  await waitFor(() => expect(calls.some((c) => c.route.startsWith("POST questions/") && c.route.endsWith("/reply"))).toBe(true));
});

async function pressedTwice({ list, tab, open, save, route }: { list: string; tab: RegExp; open: string; save: string; route: string }) {
  const user = userEvent.setup();
  // The answer takes its time, so the form is still open for the second press.
  let finish = () => {};
  const slow = new Promise<void>((done) => (finish = done));
  const calls = api({
    "POST questions/Q-1/reply": () => slow.then(() => ({ request: "REQ-1" })),
    "POST questions/Q-2/answer": () => slow.then(() => ({ ok: "Q-2", request: null })),
  });
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: tab }));
  const found = await screen.findByRole("list", { name: list });
  const row = within(found).getAllByRole("listitem").find((li) => within(li).queryByRole("button", { name: open }))!;
  await user.click(within(row).getByRole("button", { name: open }));
  await user.type(within(row).getByRole("textbox"), "Yes, it is final");
  await user.dblClick(within(row).getByRole("button", { name: save }));
  await waitFor(() => expect(calls.filter((c) => c.route === route).length).toBeGreaterThan(0));
  expect(calls.filter((c) => c.route === route)).toHaveLength(1);
  finish();
  await waitFor(() => expect(within(row).queryByRole("textbox")).toBeNull());
}

test("Save their answer pressed twice hands the reply in once (S-2021)", () =>
  pressedTwice({ list: "Questions you asked", tab: /^Asked by you/, open: "Write down their answer", save: "Save their answer", route: "POST questions/Q-1/reply" }));

test("Save answer pressed twice hands the answer in once (S-2021)", () =>
  pressedTwice({ list: "Open questions", tab: /Questions/, open: "Answer", save: "Save answer", route: "POST questions/Q-2/answer" }));

test("project, person and state each narrow the list, from lists to pick from", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<OpenItems />);
  await rows();
  const project = screen.getByRole("combobox", { name: "Side or project" });
  expect(within(await snapshotOf(project)).getAllByRole("option").map((o) => o.textContent)).toEqual(["All projects", "Harbor", "Lighthouse"]);
  await user.selectOptions(project, "PRJ-2");
  expect(await rows()).toHaveLength(1);
  expect((await rows())[0]).toHaveTextContent("Order the sample copies");
  await user.selectOptions(project, "");
  const who = screen.getByRole("combobox", { name: "Who" });
  expect(within(await snapshotOf(who)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Everyone", "Quinn Sample", "Robin Sample"]);
  await user.selectOptions(who, "P-1");
  expect((await rows()).map((r) => r.textContent).join(" ")).not.toContain("Order the sample copies");
  expect(await rows()).toHaveLength(3);
  await user.selectOptions(who, "");
  await user.selectOptions(screen.getByRole("combobox", { name: "Showing" }), "stale");
  expect(await rows()).toHaveLength(1);
  expect((await rows())[0]).toHaveTextContent("Tidy the style sheet");
});

test("on a phone the person, state and project filters are one Filter sheet, with how many are on", async () => {
  const user = userEvent.setup();
  document.documentElement.setAttribute("data-narrow", "");
  try {
    api();
    renderApp(<OpenItems />);
    await rows();
    expect(screen.queryByRole("combobox", { name: "Side or project" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Filter" }));
    const sheet = await screen.findByRole("dialog", { name: "Filter" });
    await user.selectOptions(within(sheet).getByRole("combobox", { name: "Side or project" }), "PRJ-2");
    await user.click(within(sheet).getByRole("button", { name: "Close" }));
    expect(await screen.findByRole("button", { name: "Filter (1)" })).toBeVisible();
    expect(await rows()).toHaveLength(1);
  } finally {
    document.documentElement.removeAttribute("data-narrow");
  }
});

test("the state list for questions is its own", async () => {
  const user = userEvent.setup();
  // Each question tab offers the states its own rows are in (S-1663).
  const mineLater = question("Q-5", "Which handover day?", { state: "later", to: "P-1", to_name: "Quinn Sample", yours: true, held_until: "2026-10-22", waiting_days: null });
  const notSent = question("Q-3", "Which printer?", { state: "not_sent", waiting_days: null });
  api({}, { questions: [...questions, mineLater, notSent] });
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /Questions/ }));
  const state = await screen.findByRole("combobox", { name: "Showing" });
  expect(within(await snapshotOf(state)).getAllByRole("option").map((o) => o.textContent)).toEqual(["All", "Waiting on you", "For later"]);
  await user.selectOptions(state, "yours");
  const list = await screen.findByRole("list", { name: "Open questions" });
  expect(within(list).getAllByRole("listitem")).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: /^Asked by you/ }));
  const theirs = await screen.findByRole("combobox", { name: "Showing" });
  expect(within(await snapshotOf(theirs)).getAllByRole("option").map((o) => o.textContent)).toEqual(["All", "Waiting on them", "Not sent yet"]);
});

test("Mark done acts at once, and its one Undo is beside the row, not in the toast", async () => {
  const user = userEvent.setup();
  const calls = api();
  renderApp(<OpenItems />);
  const [first] = await rows();
  await user.click(within(first).getByRole("button", { name: /^Mark done: / }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/A-1/status")?.body).toEqual({ status: "done" }));
  expect(await screen.findByText("Marked done: Send the proof to the printer")).toBeInTheDocument();
  // One Undo for the act, beside the row's own words: the toast says what was done and draws no second one.
  const region = screen.getByRole("region", { name: "Notifications" });
  expect(within(region).queryByRole("button", { name: "Undo" })).toBeNull();
});

test("a ticked to-do keeps its place struck through, says it was done just now and has Undo in the row, until the person moves on", async () => {
  const user = userEvent.setup();
  let ticked = false;
  const calls = api({
    "GET open-items": () => ({ actions: ticked ? actions.filter((a) => a.id !== "A-1") : actions, questions, stale_days: 21 }),
    "POST actions/A-1/status": (body) => {
      ticked = (body as { status: string }).status === "done";
      return { ok: "A-1", request: null };
    },
  });
  renderApp(<OpenItems />);
  const [first] = await rows();
  const text = "Send the proof to the printer";
  await user.click(within(first).getByRole("button", { name: /^Mark done: / }));
  const done = await waitFor(() => {
    const found = document.querySelector<HTMLElement>("[data-done-row]");
    if (!found) throw new Error("not yet");
    return found;
  });
  expect(done).toHaveTextContent(text);
  expect(done).toHaveTextContent("Done just now");
  await user.click(within(done).getByRole("button", { name: `Undo: ${text}` }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST actions/A-1/status").pop()?.body).toEqual({ status: "open" }));
  await waitFor(() => expect(document.querySelector("[data-done-row]")).toBeNull());
});

const undated = [
  action("U-1", "Print the agenda", { needs_date: true }),
  action("U-2", "Call the florist", { needs_date: true }),
];
/** The list, whose statuses are kept: a to-do marked done leaves it, and one opened again is back in its place. */
function keptApi(all: S["OpenActionView"][]) {
  const done = new Set<string>();
  return api({
    "GET open-items": () => ({ actions: all.filter((a) => !done.has(a.id)), questions: [], stale_days: 21 }),
    ...Object.fromEntries(
      all.map((a) => [
        `POST actions/${a.id}/status`,
        (body: unknown) => {
          if ((body as { status: string }).status === "done") done.add(a.id);
          else done.delete(a.id);
          return { ok: a.id, request: null };
        },
      ]),
    ),
  });
}
const cursorRow = () => document.activeElement?.closest("[data-cursor-row]")?.getAttribute("data-cursor-row");

test("the message after a tick says how many questions about the to-do closed with it", async () => {
  const user = userEvent.setup();
  api({
    "GET open-items": () => ({ actions: [undated[0]], questions: [], stale_days: 21 }),
    "POST actions/U-1/status": () => ({ ok: "U-1", request: null, questions_closed: 2 }),
  });
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /^Mark done: Print the agenda/ }));
  expect(await screen.findByText("Marked done: Print the agenda (2 questions about it closed)")).toBeInTheDocument();
});

test("a to-do with no date ticked with the mouse keeps its row, struck through with its one Undo, though it was the last of them", async () => {
  const user = userEvent.setup();
  const calls = keptApi([undated[0]]);
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /^Mark done: Print the agenda/ }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST actions/U-1/status")).toBe(true));
  const done = await waitFor(() => {
    const found = document.querySelector<HTMLElement>("[data-needs-date-line] [data-done-row]");
    if (!found) throw new Error("not yet");
    return found;
  });
  expect(done).toHaveTextContent("Print the agenda");
  expect(done).toHaveTextContent("Done just now");
  // No to-do needs a date any more, and nothing else is open, but the row stays for its Undo.
  await waitFor(() => expect(screen.queryByText("1 to-do needs a date")).toBeNull());
  expect(screen.getAllByRole("button", { name: /^Undo/ })).toHaveLength(1);
  await user.click(within(done).getByRole("button", { name: "Undo: Print the agenda" }));
  await waitFor(() => expect(document.querySelector("[data-done-row]")).toBeNull());
  expect(await screen.findByRole("button", { name: /^Mark done: Print the agenda/ })).toBeInTheDocument();
  expect(screen.getByText("1 to-do needs a date")).toBeInTheDocument();
});

test("Undo on the row takes the message that it was marked done off the screen, and says Undone in its place", async () => {
  const user = userEvent.setup();
  keptApi([action("D-1", "Pay the deposit", { due: "2099-10-01" })]);
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /^Mark done: Pay the deposit/ }));
  expect(await screen.findByText("Marked done: Pay the deposit")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo: Pay the deposit" }));
  expect(await screen.findByText("Undone.")).toBeInTheDocument();
  expect(screen.queryByText("Marked done: Pay the deposit")).toBeNull();
});

test("the cursor goes to the row's Undo after a tick, and back to the to-do after Undo, for one with a date and one without", async () => {
  const user = userEvent.setup();
  keptApi([action("D-1", "Pay the deposit", { due: "2099-10-01" }), action("D-2", "Get a quote", { due: "2099-10-02" }), ...undated]);
  renderApp(<OpenItems />);
  for (const [id, text] of [["D-1", "Pay the deposit"], ["U-1", "Print the agenda"]]) {
    await user.click(await screen.findByRole("button", { name: new RegExp(`^Mark done: ${text}`) }));
    await waitFor(() => expect(screen.getByRole("button", { name: `Undo: ${text}` })).toHaveFocus());
    await user.keyboard("{Enter}");
    await waitFor(() => expect(screen.queryByRole("button", { name: `Undo: ${text}` })).toBeNull());
    await waitFor(() => expect(cursorRow()).toBe(id));
  }
});

test("the row reads done the moment the mark is pressed, before the save answers", async () => {
  const user = userEvent.setup();
  let answer: (v: unknown) => void = () => undefined;
  api({ "POST actions/A-1/status": () => new Promise((resolve) => (answer = resolve)) });
  renderApp(<OpenItems />);
  const [first] = await rows();
  await user.click(within(first).getByRole("button", { name: /^Mark done: / }));
  const done = await waitFor(() => {
    const found = document.querySelector<HTMLElement>("[data-done-row]");
    if (!found) throw new Error("not yet");
    return found;
  });
  expect(done).toHaveTextContent("Done just now");
  answer({ ok: "A-1", request: null });
  await waitFor(() => expect(document.querySelector("[data-done-row]")).not.toBeNull());
});

test("a save that fails puts the row back and says so beside it", async () => {
  const user = userEvent.setup();
  api({ "POST actions/A-1/status": () => new Refuse(500, "the disk is full") });
  renderApp(<OpenItems />);
  const [first] = await rows();
  await user.click(within(first).getByRole("button", { name: /^Mark done: / }));
  await waitFor(() => expect(document.querySelector("[data-done-row]")).toBeNull());
  const back = (await rows())[0];
  expect(within(back).getByRole("button", { name: /^Mark done: / })).toBeInTheDocument();
  expect(document.body).toHaveTextContent(/Send the proof to the printer/);
  await waitFor(() => expect(document.querySelector("[data-row-failed]")).not.toBeNull());
  expect(document.body).toHaveTextContent("Not saved");
});

test("a tab with nothing in it says so, and only rows the filters hid say that nothing matches", async () => {
  const user = userEvent.setup();
  api({}, { questions: [] });
  renderApp(<OpenItems />);
  await rows();
  await user.click(screen.getByRole("button", { name: /^Questions/ }));
  expect(await screen.findByText(/No questions wait for your answer/)).toBeInTheDocument();
  expect(screen.queryByText("Nothing matches these filters.")).toBeNull();
});

test("a note typed on Mark done reaches the assistant with the act", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST actions/A-1/status": () => ({ ok: "A-1", request: "R-1" }) });
  renderApp(<OpenItems />);
  const [first] = await rows();
  await user.click(within(first).getByRole("button", { name: /More actions for Send the proof/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Add a note" }));
  const box = await screen.findByRole("textbox", { name: /note/i });
  await waitFor(() => expect(box).toHaveFocus());
  await user.type(box, "Done, the printer has it{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/A-1/status")?.body).toEqual({ status: "done", note: "Done, the printer has it" }));
});

test("Edit has who does it: it picks a person from a list, saves on Save, and says they will be listed to be told", async () => {
  const user = userEvent.setup();
  const calls = api();
  renderApp(<OpenItems />);
  const [first] = await rows();
  await user.click(within(first).getByRole("button", { name: /More actions for Send the proof/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const picker = await screen.findByRole("combobox", { name: "Owner" });
  await user.selectOptions(picker, "P-3");
  // Nothing is saved on choosing: the change waits for Save, and the form says what follows from it.
  expect(calls.some((c) => c.route === "POST records/edit")).toBe(false);
  expect(screen.getByText("Sam Twin will be listed under Follow-ups, for you to tell them. Nothing is sent.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({
      kind: "action",
      id: "A-1",
      read_version: 3,
      fields: { owners: [{ person: "P-3" }] },
    }),
  );
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("on a shared to-do, Edit changes one owner and leaves the rest", async () => {
  const user = userEvent.setup();
  const shared = action("A-7", "Agree on the back-cover copy", {
    owners: [
      { person: "P-1", name: "Quinn Sample" },
      { person: "P-2", name: "Robin Sample" },
    ],
  });
  const calls = api({}, { actions: [shared] });
  renderApp(<OpenItems />);
  const [row] = await rows();
  await user.click(within(row).getByRole("button", { name: /More actions for Agree on the back-cover copy/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  await user.selectOptions(await screen.findByRole("combobox", { name: "Whose part" }), "P-2");
  await user.selectOptions(await screen.findByRole("combobox", { name: "Reassign to" }), "P-3");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")?.body).toMatchObject({ fields: { owners: [{ person: "P-1" }, { person: "P-3" }] } }));
});

test("editing a to-do keeps the team the owner acted for, and the project can be changed in the same form", async () => {
  const user = userEvent.setup();
  const teamed = action("A-6", "Print the posters", { owners: [{ person: "P-1", name: "Quinn Sample", team: "TEAM-1" }] });
  const calls = api({}, { actions: [teamed] });
  renderApp(<OpenItems />);
  const [row] = await rows();
  await user.click(within(row).getByRole("button", { name: /More actions for Print the posters/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  await user.selectOptions(await screen.findByRole("combobox", { name: "Owner" }), "P-3");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")?.body).toMatchObject({ fields: { owners: [{ person: "P-3", team: "TEAM-1" }] } }));
});

test("Edit changes the words and the due date from the row, sending only what changed", async () => {
  const user = userEvent.setup();
  const calls = api();
  renderApp(<OpenItems />);
  const [first] = await rows();
  await user.click(within(first).getByRole("button", { name: /More actions for Send the proof/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const text = await screen.findByRole("textbox", { name: "Title" });
  await waitFor(() => expect(text).toHaveFocus());
  await user.clear(text);
  await user.type(text, "Send the corrected proof to the printer");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({
      kind: "action",
      id: "A-1",
      read_version: 3,
      fields: { text: "Send the corrected proof to the printer" },
    }),
  );
  expect(await screen.findByText("Saved.")).toBeInTheDocument();
});

test("Edit changes the owner from a list, with Undo, and keeps the team the owner acted for", async () => {
  const user = userEvent.setup();
  const teamed = action("A-6", "Print the proofs", { owners: [{ person: "P-1", name: "Quinn Sample (Print)", team: "T-1" }] });
  const calls = api({}, { actions: [teamed] });
  renderApp(<OpenItems />);
  const [row] = await rows();
  await user.click(within(row).getByRole("button", { name: /More actions for Print the proofs/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  await user.selectOptions(await screen.findByRole("combobox", { name: "Owner" }), "P-3");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")?.body).toMatchObject({ fields: { owners: [{ person: "P-3", team: "T-1" }] } }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("a to-do whose owner was a guess from what was learned says who and from which correction, and one click takes it back with Undo", async () => {
  const user = userEvent.setup();
  const guessed = action("A-7", "Send the sponsor letters", {
    owners: [{ person: "P-2", name: "Robin Sample" }],
    guess: { kind_of_work: "what goes out for the fair", learned_on: "2026-11-25", can_take_back: true },
  });
  const calls = api({ "POST actions/A-7/take-back-guess": () => ({ changeset: "CS-1" }) }, { actions: [guessed, actions[2]] });
  renderApp(<OpenItems />);
  const [row, other] = await rows();
  expect(row).toHaveTextContent("Robin Sample, from your correction on Nov 25");
  expect(other).not.toHaveTextContent("from your correction");
  await user.click(within(row).getByRole("button", { name: "Take back who it goes to: Send the sponsor letters" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST actions/A-7/take-back-guess")).toBe(true));
  expect(await screen.findByText(/Taken back\./)).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("a guess whose earlier owners are not known says where it came from and offers no take-back", async () => {
  const guessed = action("A-7", "Send the sponsor letters", { guess: { kind_of_work: "what goes out for the fair", learned_on: "2026-11-25", can_take_back: false } });
  api({}, { actions: [guessed] });
  renderApp(<OpenItems />);
  const [row] = await rows();
  expect(row).toHaveTextContent("from your correction on Nov 25");
  expect(within(row).queryByRole("button", { name: /Take back/ })).toBeNull();
});

test("a to-do the assistant could learn nothing from says so on its row", async () => {
  api(
    {
      "GET knowledge/learned": () => ({ lines: [{ signal: "SIG-1", kind: "change_requested", changeset: null, refs: ["A-3"], state: "nothing" }] }),
    },
    { actions: [actions[2], actions[1]] },
  );
  renderApp(<OpenItems />);
  const [row, other] = await rows();
  await waitFor(() => expect(row).toHaveTextContent("Nothing in it to learn for future to-dos."));
  expect(other).not.toHaveTextContent("Nothing in it to learn");
});

test("a to-do that nearly repeats another offers Merge with it, at once and with one Undo; one that doesn't offers nothing", async () => {
  const user = userEvent.setup();
  const twin = action("A-8", "Order the sample copies today", {
    duplicate: { id: "A-9", text: "Order the sample copies for the reviewers", version: 4 },
  });
  const calls = api({ "POST actions/A-8/merge": () => ({ changeset: "CS-1" }) }, { actions: [twin, actions[1]] });
  renderApp(<OpenItems />);
  const [row, other] = await rows();
  await user.click(within(other).getByRole("button", { name: /More actions for Order the sample copies$/ }));
  expect(screen.queryByRole("menuitem", { name: /Merge with/ })).toBeNull();
  await user.keyboard("{Escape}");
  await user.click(within(row).getByRole("button", { name: /More actions for Order the sample copies today/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Merge with “Order the sample copies for the reviewers”" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/A-8/merge")?.body).toEqual({ other: "A-9", read_version: 3, other_version: 4 }));
  expect(await screen.findByText("Merged: “Order the sample copies for the reviewers” is closed.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("a to-do with no owner asks who, in the row", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST questions/Q-9/answer": () => ({ ok: "Q-9", request: null }) });
  renderApp(<OpenItems />);
  const row = (await rows())[2];
  await user.click(within(row).getByRole("button", { name: "Pick an owner" }));
  await user.selectOptions(await within(row).findByRole("combobox"), "P-2");
  await user.click(within(row).getByRole("button", { name: "Add the to-do" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-9/answer")?.body).toEqual({ person: "P-2" }));
});

test("a question can be answered, reworded, asked of someone else or dropped from its row", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<OpenItems />);
  await user.click(await screen.findByRole("button", { name: /^Asked by you/ }));
  const [waiting] = within(await screen.findByRole("list", { name: "Questions you asked" })).getAllByRole("listitem");
  await user.click(within(waiting).getByRole("button", { name: /More actions for Is the acknowledgments page final/ }));
  const names = (await screen.findAllByRole("menuitem")).map((m) => m.querySelector('[slot="label"]')?.textContent ?? m.textContent);
  expect(names).toEqual(expect.arrayContaining(["Reword", "Ask someone else", "Drop"]));
});

test("with nothing open the screen says so, and a failed load offers to try again", async () => {
  api({}, { actions: [], questions: [] });
  renderApp(<OpenItems />);
  // The empty to-dos are a brand moment: a title, one line, the way to see what was finished and the way to add the next thing.
  expect(await screen.findByText("Nothing is open right now.")).toBeInTheDocument();
  expect(screen.getByText("All done")).toBeInTheDocument();
  // The page's own empty state is the shared card form (r3-s3), not a bare mark and a line.
  expect(document.querySelector("[data-empty]")?.className).toMatch(/card/);
  expect(screen.getByRole("button", { name: "See what you finished" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Add a to-do" })).toBeInTheDocument();
});

test("with no side besides Personal the filters say Area, never Project, and the state list has no No owner", async () => {
  api({
    "GET setup/business": () => ({ business: false, name: null, personal: "PRJ-personal", sides: [], chosen: "me" }),
    "GET projects": () => [project("PRJ-personal", "Personal")],
  });
  renderApp(<OpenItems />);
  await rows();
  expect(await screen.findByRole("combobox", { name: "Area" })).toBeInTheDocument();
  expect(screen.queryByRole("combobox", { name: "Side or project" })).toBeNull();
  expect(within(await snapshotOf(screen.getByRole("combobox", { name: "Area" }))).getByRole("option", { name: "All areas" })).toBeTruthy();
  const states = within(await snapshotOf(screen.getByRole("combobox", { name: "Showing" }))).getAllByRole("option").map((o) => o.textContent);
  expect(states).toEqual(expect.arrayContaining(["Overdue", "Not touched in a while", "Paused"]));
  expect(states).not.toContain("No owner");
});

test("with a side the filters keep Project and No owner", async () => {
  api({ "GET setup/business": () => ({ business: true, name: "Orchard Press", personal: "PRJ-personal", sides: [{ project: "PRJ-side", kind: "business", name: "Orchard Press" }], chosen: "work" }) });
  renderApp(<OpenItems />);
  await rows();
  expect(screen.getByRole("combobox", { name: "Side or project" })).toBeInTheDocument();
  expect(within(await snapshotOf(screen.getByRole("combobox", { name: "Showing" }))).getByRole("option", { name: "No owner" })).toBeTruthy();
});

const BUSINESS = () => ({ business: true, name: "Orchard Press", personal: "PRJ-personal", sides: [{ project: "PRJ-side", kind: "business", name: "Orchard Press" }], chosen: "work" });

test("a to-do filed on a side and in none of its projects shows no project chip, and the project filter lists real projects only", async () => {
  const user = userEvent.setup();
  api(
    { "GET setup/business": BUSINESS, "GET projects": () => [project("PRJ-personal", "Personal", { side: true }), project("PRJ-side", "Orchard Press", { side: true }), project("PRJ-1", "Harbor", { parent: "PRJ-side" }), project("PRJ-2", "Lantern", { parent: "PRJ-side" })] },
    { actions: [action("A-1", "Send the proof"), action("A-2", "Tidy the shelf", { project: "PRJ-side", project_name: "", side_name: "Orchard Press" }), action("A-3", "Order the paper", { project: "PRJ-2", project_name: "Lantern" })], questions: [] },
  );
  renderApp(<OpenItems />);
  const [first, second] = await rows();
  expect(first).toHaveTextContent("Harbor");
  expect(second).not.toHaveTextContent("not in a project");
  expect(second).not.toHaveTextContent("Orchard Press");
  const choice = screen.getByRole("combobox", { name: "Side or project" });
  expect(within(await snapshotOf(choice)).getAllByRole("option").map((o) => o.textContent)).toEqual(["All projects", "Harbor", "Lantern"]);
  await user.selectOptions(choice, "PRJ-1");
  expect(await rows()).toHaveLength(1);
});

test("a filter is drawn when it can change the list, never by how long the list is; with none to draw there is no row and no empty strip (answer 1)", async () => {
  // Two to-dos: one person, one project, one state, no side. Nothing to narrow by, so nothing is drawn.
  api({}, { actions: [action("A-1", "Send the proof"), action("A-2", "Tidy the shelf")], questions: [] });
  renderApp(<OpenItems />);
  await rows();
  expect(screen.queryByRole("combobox")).toBeNull();
  expect(document.querySelector("[data-header-filters]")).toBeNull();
});

test("Who is drawn when the to-dos belong to more than one person, State when they are in more than one state, Project with two projects", async () => {
  api({}, { actions: [action("A-1", "Send the proof"), action("A-2", "Tidy the shelf", { owners: [{ person: "P-2", name: "Robin Sample" }], needs_you: false })], questions: [] });
  renderApp(<OpenItems />);
  await rows();
  expect(screen.getByRole("combobox", { name: "Who" })).toBeInTheDocument();
  expect(screen.queryByRole("combobox", { name: "Showing" })).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Side or project" })).toBeNull();
});

test("a state is offered only when the rows are in more than one state, and only the states they are in", async () => {
  const user = userEvent.setup();
  api({}, { actions: [action("A-1", "Send the proof", { state: "overdue", due: "2026-10-12" }), action("A-2", "Tidy the shelf")], questions: [] });
  renderApp(<OpenItems />);
  await rows();
  const state = screen.getByRole("combobox", { name: "Showing" });
  expect(within(await snapshotOf(state)).getAllByRole("option").map((o) => o.textContent)).toEqual(["All", "Overdue"]);
  await user.selectOptions(state, "overdue");
  expect(await rows()).toHaveLength(1);
  // A filter that is on stays, with Clear, however short the result.
  expect(screen.getByRole("combobox", { name: "Showing" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Clear" }));
  expect(await rows()).toHaveLength(2);
  expect(screen.queryByRole("button", { name: "Clear" })).toBeNull();
});

// ---- the to-do row's own acts: Drop, Correct, a reminder, a hold, what is learned (moved here with the row) ---------------

test("dropping a to-do whose tick was refused takes its message away on the row and at the top", async () => {
  const user = userEvent.setup();
  api({
    "POST actions/A-1/status": () => new Refuse(409, "Something else changed it."),
    "POST actions/A-1/drop": () => ({ changeset: "CS-9", drafts: [], acts: [] }),
  });
  renderApp(
    <>
      <BannerSlot />
      <OpenItems />
    </>,
  );
  const [first] = await rows();
  await user.click(within(first).getByRole("button", { name: /^Mark done: Send the proof/ }));
  await waitFor(() => expect(document.querySelector("[data-not-saved-banner]")).not.toBeNull());
  await user.click(within((await rows())[0]).getByRole("button", { name: /More actions for Send the proof/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Drop" }));
  await user.type(await screen.findByRole("textbox", { name: "Why isn't it needed?" }), "Only a test");
  await user.click(screen.getByRole("button", { name: "Drop it" }));
  await waitFor(() => expect(document.querySelector("[data-not-saved-banner]")).toBeNull());
  expect(document.querySelector("[data-not-saved]")).toBeNull();
});

test("Drop on a to-do asks why with the cursor in the field, acts at once and Undo takes it back", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST actions/A-1/drop": () => ({ changeset: "CS-9", drafts: [], acts: [] }), "POST changesets/CS-9/undo": () => ({ restored: [0], skipped: [] }) });
  renderApp(<OpenItems />);
  const [first] = await rows();
  await user.click(within(first).getByRole("button", { name: /More actions for Send the proof/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Drop" }));
  const field = await screen.findByRole("textbox", { name: "Why isn't it needed?" });
  expect(field).toHaveFocus();
  const form = field.closest("form") as HTMLElement;
  expect(within(form).getByRole("button", { name: "Drop it" })).toBeDisabled();
  await user.type(field, "The index moved to the printer");
  await user.click(within(form).getByRole("button", { name: "Drop it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/A-1/drop")?.body).toEqual({ reason: "The index moved to the printer" }));
  expect(await screen.findByText("Dropped as no longer needed.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-9/undo")).toBe(true));
});

test("a to-do's menu says under Mark done and under Drop what each means, in the circle's own words (S-3248)", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<OpenItems />);
  const [row] = await rows();
  const mark = within(row).getByRole("button", { name: /^Mark done: / });
  await user.tab();
  act(() => mark.focus());
  await waitFor(() => expect(mark).toHaveAccessibleDescription("Mark done: it's finished, and it counts"));
  await user.click(within(row).getByRole("button", { name: /^More actions for/ }));
  expect(within(await screen.findByRole("menuitem", { name: "Mark done" })).getByText("It's finished, and it counts")).toBeInTheDocument();
  expect(within(screen.getByRole("menuitem", { name: "Drop" })).getByText("No longer needed: kept in history, but doesn't count")).toBeInTheDocument();
});

test("Drop on a to-do that reached people reads Drop it and draft a note to them, says a note waits for the yes, and one Undo takes the note and the drop back", async () => {
  const user = userEvent.setup();
  const calls = api(
    {
      "POST actions/A-1/drop": () => ({ changeset: "CS-9", drafts: ["CS-10"], acts: ["XACT-1"], notes: { to: ["Robin Sample"], no_address: ["Casey Moor"] } }),
      "POST changesets/CS-9/undo": () => ({ restored: [0], skipped: [] }),
      "POST changesets/CS-10/undo": () => ({ restored: [0], skipped: [] }),
    },
    { actions: [action("A-1", "Send the proof to the printer", { drop_notes: { to: ["Robin Sample"], no_address: ["Casey Moor"] } }), action("A-2", "Tidy the style sheet")] },
  );
  renderApp(<OpenItems />);
  const [first, second] = await rows();
  await user.click(within(second).getByRole("button", { name: /More actions for Tidy the style sheet/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Drop" }));
  const plain = await screen.findByRole("textbox", { name: "Why isn't it needed?" });
  await user.type(plain, "x");
  expect(within(plain.closest("form") as HTMLElement).getByRole("button", { name: "Drop it" })).toBeInTheDocument();
  expect(within(plain.closest("form") as HTMLElement).queryByRole("button", { name: "Drop it and draft a note to them" })).toBeNull();
  await user.keyboard("{Escape}");
  await user.click(within(first).getByRole("button", { name: /More actions for Send the proof/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Drop" }));
  const field = await screen.findByRole("textbox", { name: "Why isn't it needed?" });
  const form = field.closest("form") as HTMLElement;
  expect(within(form).queryByRole("button", { name: "Drop it" })).toBeNull();
  await user.type(field, "The index moved to the printer");
  // The button says what it does, and the form says the note goes only after its own approval.
  expect(within(form).getByText("This drops it now. A note to Robin Sample is drafted, and goes only after you approve it separately. Casey Moor has no address on file, so tell them yourself.")).toBeInTheDocument();
  await user.click(within(form).getByRole("button", { name: "Drop it and draft a note to them" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/A-1/drop")?.body).toEqual({ reason: "The index moved to the printer" }));
  expect(await screen.findByText("Dropped as no longer needed. A note to Robin Sample is drafted, and goes only after you approve it. Casey Moor has no address on file, so tell them yourself.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route.endsWith("/undo")).map((c) => c.route)).toEqual(["POST changesets/CS-9/undo"]));
});

test("a to-do's menu has one Edit with every field, and no second Reassign or Correct beside it", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<OpenItems />);
  const [first] = await rows();
  await user.click(within(first).getByRole("button", { name: /More actions for Send the proof/ }));
  expect(await screen.findByRole("menuitem", { name: "Edit" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Reassign…" })).toBeNull();
  expect(screen.queryByRole("menuitem", { name: "Correct Helper" })).toBeNull();
});

test("a to-do's title opens its page", async () => {
  api();
  renderApp(<OpenItems />);
  const [first] = await rows();
  expect(within(first).getByRole("link", { name: /^Send the proof/ }).getAttribute("href")).toMatch(/#records\/action\/A-1$/);
});

test("only one editor is open at a time, on a row or across rows, and Escape closes it", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<OpenItems />);
  const [first, second] = await rows();
  await user.click(within(first).getByRole("button", { name: /More actions for Send the proof/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  expect(await screen.findAllByRole("button", { name: "Save" })).toHaveLength(1);
  // A note on the same row closes the edit.
  await user.click(within(first).getByRole("button", { name: /More actions for Send the proof/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Add a note" }));
  expect(within(first).queryByRole("textbox", { name: "Title" })).toBeNull();
  expect(await within(first).findByRole("textbox", { name: "Your note" })).toBeInTheDocument();
  // An edit on another row closes that note.
  await user.click(within(second).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  await waitFor(() => expect(within(first).queryByRole("textbox", { name: "Your note" })).toBeNull());
  const text = await within(second).findByRole("textbox", { name: "Title" });
  await user.click(text);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("textbox", { name: "Title" })).toBeNull());
});

test("what is being learned from a change asked for on a to-do shows on that row", async () => {
  api({
    "GET knowledge/learned": () => ({
      lines: [{ signal: "SIG-1", kind: "change_requested", changeset: null, refs: ["A-2"], state: "learning", waiting: "With the assistant, starting now" }],
    }),
  });
  renderApp(<OpenItems />);
  const row = (await screen.findByText("Order the sample copies")).closest("li")!;
  expect(await within(row).findByRole("status")).toHaveTextContent("Learning from this…");
});

test("a to-do whose blocker is over says who answered and when, and Resume clears it", async () => {
  const user = userEvent.setup();
  const answered = action("A-6", "Ship the proofs", {
    blocker: { kind: "question", id: "Q-4", name: "Can proof copies ship by Nov 3?", who: "Morgan Sample", state: "answered", answered: "2026-10-09" },
  });
  const calls = api({ "POST actions/A-6/unhold": () => ({ ok: "A-6", previous: { waiting_for: "Morgan Sample", since: "2026-10-01", on: "Q-4" } }) }, { actions: [answered] });
  renderApp(<OpenItems />);
  expect(await screen.findByText(/^Unblocked: Morgan Sample answered .*9$/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "More actions for Ship the proofs" }));
  await user.click(await screen.findByRole("menuitem", { name: "Resume" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST actions/A-6/unhold")).toBe(true));
});

test("a blocked to-do says Blocked, waiting on who or what it waits on", async () => {
  api({}, { actions: [action("A-7", "Sign the contract", { state: "on_hold", on_hold: "Morgan Sample", blocker: { kind: "person", id: "PER-9", name: "Morgan Sample", state: "waiting" } })] });
  renderApp(<OpenItems />);
  expect(await screen.findByText(/Blocked, waiting on/)).toHaveTextContent("Blocked, waiting on Morgan Sample");
});

test("a to-do's menu sets a reminder from a day and time, and a set one is said on its row and can be changed or removed", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST reminders/A-1": () => ({ changeset: "CS-6" }) });
  const first = renderApp(<OpenItems />);
  const [row] = await rows();
  await user.click(within(row).getByRole("button", { name: /More actions for Send the proof/ }));
  expect(screen.queryByRole("menuitem", { name: "Remove reminder" })).toBeNull();
  await user.click(screen.getByRole("menuitem", { name: "Remind me…" }));
  const box = await screen.findByLabelText("Remind me at");
  await typeMoment(userEvent.setup(), box, "2026-10-21T10:30");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST reminders/A-1")?.body).toEqual({ at: "2026-10-21T10:30" }));
  first.unmount();

  const at = "2026-10-21T10:30:00-04:00";
  const again = api({ "POST reminders/A-1": () => ({ changeset: "CS-6" }) }, { actions: [action("A-1", "Send the proof to the printer", { remind_at: at })] });
  renderApp(<OpenItems />);
  expect(await screen.findByText(new RegExp(`Reminder ${dateAndTime(at)}`))).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /More actions for Send the proof/ }));
  expect(screen.getByRole("menuitem", { name: "Change reminder…" })).toBeInTheDocument();
  await user.click(screen.getByRole("menuitem", { name: "Remove reminder" }));
  await waitFor(() => expect(again.filter((c) => c.route === "POST reminders/A-1").map((c) => c.body)).toEqual([{}]));
});

test("a reminder is a menu entry, never a second primary button on the row", async () => {
  api();
  renderApp(<OpenItems />);
  const [first] = await rows();
  expect(within(first).queryByRole("button", { name: /Remind me/ })).toBeNull();
  expect(within(first).getAllByRole("button").filter((b) => b.getAttribute("data-key") === "primary")).toHaveLength(1);
});

test("the overdue line's link shows the person's own overdue to-dos and no one else's, as many as the line counts", async () => {
  const mine = [action("A-1", "Send the proof to the printer", { state: "overdue", due: "2026-10-12" }), action("A-8", "Pay the invoice", { state: "overdue", due: "2026-10-10" })];
  const theirs = action("A-2", "Order the sample copies", { state: "overdue", due: "2026-10-09", owners: [{ person: "P-2", name: "Robin Sample" }] });
  api({}, { actions: [theirs, ...mine, action("A-3", "Tidy the style sheet")] });
  chooseFilters({ state: "overdue", person: "P-1" });
  renderApp(<OpenItems />);
  const listed = await rows();
  expect(listed).toHaveLength(2);
  expect(listed.map((r) => r.textContent).join(" ")).toMatch(/Send the proof to the printer.*Pay the invoice|Pay the invoice.*Send the proof/);
  expect(screen.queryByText("Order the sample copies")).toBeNull();
});

test("the line under the title counts the open tab's own rows: yours on the to-dos tab, questions for you on the questions tab (S-0539, S-1304)", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<OpenItems />);
  // Five to-dos and two questions are listed, under no filter: each counted tab says the rows it holds. Three of the to-dos wait on the
  // person (two of theirs and one with no owner yet), two don't; one question is for them, and its tab holds that one alone (S-1663).
  expect(await screen.findByRole("button", { name: /^To-dos\b.*5/ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Questions\b/ })).toHaveTextContent("1");
  // The header is the open count, what is overdue and what is due today: no "yours" part.
  expect(await screen.findByText("5 open")).toBeInTheDocument();
  expect(screen.queryByText(/yours/)).toBeNull();
  expect(screen.queryByText(/question for you/)).toBeNull();
  await user.click(screen.getByRole("button", { name: /^Questions\b/ }));
  // Every row there is for the person, so the line is its count alone, never "1 open · 1 question for you".
  expect(await screen.findByText("1 open")).toBeInTheDocument();
  expect(screen.queryByText(/question for you/)).toBeNull();
  expect(screen.queryByText(/yours/)).toBeNull();
});

test("when every open to-do is the person's own, the line does not add a 'yours' count, and 143 is written 143 (S-1304)", async () => {
  const many = Array.from({ length: 143 }, (_, i) => action(`M-${i}`, `Own to-do ${i}`, { due: "2099-10-30" }));
  api({}, { actions: many, questions: [] });
  renderApp(<OpenItems />);
  expect(await screen.findByText("143 open")).toBeInTheDocument();
  expect(document.querySelector("[data-need-count]")).toBeNull();
  expect(screen.getByRole("button", { name: /^To-dos\b/ })).toHaveTextContent("143");
});

test("under the title it says how many the open tab holds and how many of them are overdue, from the rows listed, and follows the tab (VS10)", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<OpenItems />);
  expect(await screen.findByText("5 open")).toBeInTheDocument();
  expect(document.querySelector("[data-open-parts]")).toHaveTextContent(/· 1 overdue/);
  // The questions tab counts questions, with no to-do figures beside it.
  await user.click(screen.getByRole("button", { name: /^Questions\b/ }));
  expect(await screen.findByText("1 open")).toBeInTheDocument();
  expect(screen.queryByText(/overdue/)).toBeNull();
});

// ---- The 4.6 `todos` mockup (section 316) ---------------------------------------------------------------------------------

const TODAY_ISO = todayOn(new Date());
const mixed = [
  action("G-1", "Pay the deposit", { due: "2026-01-05", state: "overdue" }),
  action("G-2", "Get a catering quote", { due: TODAY_ISO }),
  action("G-3", "Take the tablets", { due: TODAY_ISO, repeat: undefined }),
  action("G-4", "Mail the claim forms", { due: "2099-10-30" }),
  action("G-5", "Book the fitting", { due: "2099-11-05" }),
  action("G-6", "Revised offsite budget", { owners: [{ person: "P-2", name: "Robin Sample" }], needs_you: false, due: "2099-11-01" }),
  action("G-7", "Print the agenda", { needs_date: true }),
];
const groupLabels = () => within(screen.getByRole("list", { name: "Open to-dos" })).getAllByRole("heading", { level: 3 });

test("the to-dos are grouped Overdue, Today, Coming up and Waiting on others, each with its count, in that order", async () => {
  api({}, { actions: mixed });
  renderApp(<OpenItems />);
  await screen.findByRole("list", { name: "Open to-dos" });
  expect(groupLabels().map((g) => g.textContent)).toEqual(["Overdue1", "Today2", "Coming up2", "Waiting on others1"]);
  expect(groupLabels()[0]).toHaveAttribute("data-tone", "danger");
  const names = (await rows()).filter((r) => !r.hasAttribute("data-needs-row")).map((r) => r.querySelector("[data-row-title]")?.textContent);
  expect(names).toEqual(["Pay the deposit", "Get a catering quote", "Take the tablets", "Mail the claim forms", "Book the fitting", "Revised offsite budget"]);
  // The undated one is in the slim "needs a date" section at the foot, as the same kind of row (a circle to tick it done, its title,
  // the date picker as its primary and the menu), not among the dated groups.
  const needs = within(screen.getByRole("region", { name: /Needs a date/ }));
  const undated = needs.getByRole("link", { name: "Print the agenda" }).closest("[data-row]") as HTMLElement;
  expect(within(undated).getByRole("button", { name: /^Mark done|Done: Print the agenda/ })).toBeInTheDocument();
  expect(within(undated).getByRole("button", { name: /More actions for Print the agenda/ })).toBeInTheDocument();
  // The overdue line says its day with an icon; the group says it too, so the row has no Overdue pill of its own.
  const first = (await rows())[0];
  expect(first.querySelector("[data-due=late] [data-icon=alert]")).not.toBeNull();
  expect(within(first).queryByText("Overdue")).toBeNull();
  expect((await rows())[1].querySelector("[data-due=today]")).toHaveTextContent("Due today");
});

test("a day still to be checked that has passed is not counted as due today", async () => {
  api({}, { actions: [mixed[1], action("G-8", "Hear the sample", { due: "2026-01-05", due_check: true })] });
  renderApp(<OpenItems />);
  await screen.findByRole("list", { name: "Open to-dos" });
  expect(screen.getByRole("link", { name: "Hear the sample" })).toBeInTheDocument();
  expect(document.querySelector("[data-open-parts]")).toHaveTextContent("· 1 due today");
});

test("the counts agree: the tab, the line under the title, the groups with the line for those that need a date, and the footer", async () => {
  api({}, { actions: mixed, questions });
  renderApp(<OpenItems />);
  await screen.findByRole("list", { name: "Open to-dos" });
  // 7 to-dos and 2 questions are open, one of them for the person: each counted tab says the rows it holds, and the line says the facts
  // the list can be narrowed by, which add up to its number.
  expect(screen.getByRole("button", { name: /^To-dos/ })).toHaveTextContent("7");
  expect(screen.getByRole("button", { name: /^Questions/ })).toHaveTextContent("1");
  expect(screen.getByText("7 open")).toBeInTheDocument();
  expect(document.querySelector("[data-open-parts]")).toHaveTextContent("· 1 overdue · 2 due today");
  // The parts no longer add up to the open count: later, waiting and no-date to-dos are not parts.
  expect(document.querySelector("[data-open-parts]")).not.toHaveTextContent(/coming up|waiting|need a date/);
  const grouped = groupLabels().reduce((n, g) => n + Number(g.querySelector("[data-group-count]")?.textContent), 0);
  expect(grouped).toBe(6);
  expect(screen.getByText("1 to-do needs a date")).toBeInTheDocument();
  expect(grouped + 1).toBe(7);
  // How many of the seven wait on the person is said once, in the line under the title, not in a footer.
  expect(document.querySelector("[data-need-count]")).toBeNull();
});

test("those that need a date are listed at the foot of the list under one line, with a date picker beside each and no button to press", async () => {
  api({}, { actions: mixed });
  renderApp(<OpenItems />);
  const line = await screen.findByText("1 to-do needs a date");
  expect(line.closest("[data-needs-date-line]")).not.toBeNull();
  const group = await screen.findByRole("region", { name: /Needs a date/ });
  expect(within(group).getByLabelText(/^Date for /)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Give them dates|Hide them/ })).toBeNull();
});

test("a question has no check box or round tick: only a to-do can be marked done from its row", async () => {
  const user = userEvent.setup();
  api({}, { actions: mixed, questions });
  renderApp(<OpenItems />);
  expect((await rows())[0].querySelector("[aria-label^='Mark done']")).not.toBeNull();
  for (const [tab, name] of [[/^Questions/, "Open questions"], [/^Asked by you/, "Questions you asked"]] as const) {
    await user.click(screen.getByRole("button", { name: tab }));
    const list = await screen.findByRole("list", { name });
    expect(within(list).getAllByRole("listitem").length).toBe(1);
    expect(within(list).queryByRole("button", { name: /^Mark done/ })).toBeNull();
    expect(within(list).queryByRole("checkbox")).toBeNull();
    for (const q of Array.from(list.querySelectorAll("[data-row-lead]"))) expect(q.children).toHaveLength(0);
  }
});

test("the header's Filter by side counts the open tab's own rows (not the screen's total), and the page draws no side control of its own", async () => {
  const user = userEvent.setup();
  const many = Array.from({ length: 12 }, (_, i) => action(`A-${i + 10}`, `To-do number ${i + 1}`, { side: "PRJ-side" }));
  const own = action("A-30", "Tidy the shelf", { side: "PRJ-personal", state: "overdue", due: "2026-10-12" });
  api({ "GET setup/business": BUSINESS, "GET views": () => [], "GET waiting": () => ({ changed: { total: 0 }, followups: { total: 0 }, handled: { total: 0 }, open: { total: 14, sides: [{ side: "PRJ-side", count: 14 }] } }) }, { actions: [...many, own], questions: [question("Q-1", "Which cover finish?", { side: "PRJ-side", state: "yours", to: "P-1", to_name: "Quinn Sample", yours: true }), question("Q-8", "Which venue?", { side: "PRJ-side" })] });
  renderApp(
    <>
      <SideControl />
      <OpenItems />
    </>,
  );
  await rows();
  expect(screen.getByRole("combobox", { name: "Showing" })).toBeInTheDocument();
  // The to-dos' own count (12), not the screen's 14.
  await user.click(await findSideControl());
  expect(await screen.findByRole("radio", { name: "Orchard Press, 12 waiting" })).toBeInTheDocument();
  await user.keyboard("{Escape}");
  expect(document.querySelectorAll("[data-side-choices]")).toHaveLength(0);
  // The questions are all on one side and in one state: nothing to narrow, so nothing is drawn over them; the header counts them.
  await user.click(screen.getByRole("button", { name: /^Questions/ }));
  await waitFor(() => expect(screen.queryByRole("combobox", { name: "Showing" })).toBeNull());
  expect(document.querySelector("[data-header-filters]")).toBeNull();
  await user.click(await findSideControl());
  expect(await screen.findByRole("radio", { name: "Orchard Press, 1 waiting" })).toBeInTheDocument();
  await user.keyboard("{Escape}");
  // What the person asked waits on others: on Asked by you the header counts nothing (S-1663).
  await user.click(screen.getByRole("button", { name: /^Asked by you/ }));
  await screen.findByRole("list", { name: "Questions you asked" });
  await user.click(await findSideControl());
  expect(await screen.findByRole("radio", { name: "Orchard Press" })).toBeInTheDocument();
  expect(screen.queryByRole("radio", { name: /waiting/ })).toBeNull();
});

test("three to-dos on two sides: a side picked in the header narrows the list, Who is not drawn, and All shows them again (answer 1)", async () => {
  const user = userEvent.setup();
  const three = [action("A-1", "Send the proof", { side: "PRJ-side" }), action("A-2", "Order the samples", { side: "PRJ-side" }), action("A-3", "Tidy the shelf", { side: "PRJ-personal" })];
  api({ "GET setup/business": BUSINESS, "GET views": () => [] }, { actions: three, questions: [] });
  renderApp(
    <>
      <SideControl />
      <OpenItems />
    </>,
  );
  await rows();
  expect(screen.queryByRole("combobox", { name: "Who" })).toBeNull();
  await pickSide(user, "Personal");
  await waitFor(async () => expect(await rows()).toHaveLength(1));
  await pickSide(user, "All");
  await waitFor(async () => expect(await rows()).toHaveLength(3));
});

test("only Personal and only the person's own to-dos draw no filter row at all (answer 1)", async () => {
  const own = [action("A-1", "Send the proof"), action("A-2", "Tidy the shelf"), action("A-3", "Order the samples")];
  api({ "GET setup/business": () => ({ business: false, name: "", personal: "PRJ-personal", sides: [], chosen: "personal" }) }, { actions: own, questions: [] });
  renderApp(<OpenItems />);
  await rows();
  expect(document.querySelector("[data-header-filters]")).toBeNull();
});

const named = (pattern: RegExp) => within(screen.getByRole("list", { name: "Open to-dos" })).queryAllByText(pattern);

test("To-dos comes in pages that run through its groups: the heading stands again on the next page with the count of the whole group", async () => {
  const user = userEvent.setup();
  const later = Array.from({ length: 9 }, (_, i) => action(`L-${i}`, `Later to-do ${i}`, { due: "2099-12-01" }));
  const today = Array.from({ length: 5 }, (_, i) => action(`T-${i}`, `Today to-do ${i}`, { due: TODAY_ISO }));
  api({}, { actions: [...today, ...later], questions: [] });
  renderApp(<OpenItems />, {}, { listRows: 6 });
  await rows();
  expect(named(/^Today to-do/)).toHaveLength(5);
  expect(named(/^Later to-do/)).toHaveLength(1);
  // The count of a group and of the tab is of the whole list, never of the page.
  expect(groupLabels().find((g) => g.textContent?.startsWith("Coming up"))).toHaveTextContent("9");
  expect(screen.getByRole("button", { name: /^To-dos/ })).toHaveTextContent("14");
  expect(document.querySelector("[data-show-more]")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Next page" }));
  expect(named(/^Today to-do/)).toHaveLength(0);
  expect(named(/^Later to-do/)).toHaveLength(6);
  expect(groupLabels()).toHaveLength(1);
  expect(groupLabels()[0]).toHaveTextContent("Coming up");
  expect(groupLabels()[0]).toHaveTextContent("9");
  await user.click(screen.getByRole("button", { name: "Next page" }));
  expect(screen.getByText("Page 3 of 3")).toBeInTheDocument();
  expect(named(/^Later to-do/)).toHaveLength(2);
});

test("leaving a tab of To-dos starts the next one at its first page", async () => {
  const user = userEvent.setup();
  const later = Array.from({ length: 12 }, (_, i) => action(`L-${i}`, `Later to-do ${i}`, { due: "2099-12-01" }));
  api({}, { actions: later, questions: [] });
  renderApp(<OpenItems />, {}, { listRows: 5 });
  await rows();
  await user.click(screen.getByRole("button", { name: "Next page" }));
  expect(screen.getByText("Page 2 of 3")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /^Asked by you/ }));
  await user.click(screen.getByRole("button", { name: /^To-dos/ }));
  expect(screen.getByText("Page 1 of 3")).toBeInTheDocument();
});

test("a list that fits on one page has no foot", async () => {
  const later = Array.from({ length: 5 }, (_, i) => action(`L-${i}`, `Later to-do ${i}`, { due: "2099-12-01" }));
  api({}, { actions: later, questions: [] });
  renderApp(<OpenItems />, {}, { listRows: 5 });
  await rows();
  expect(named(/^Later to-do/)).toHaveLength(5);
  expect(document.querySelector("[data-pager]")).toBeNull();
});

test("while the list could not be loaded the tabs show no count, never a false 0 beside the error", async () => {
  api({ "GET open-items": () => new Refuse(500, "no") });
  renderApp(<OpenItems />);
  await screen.findByText(/To-dos and questions couldn't be loaded/);
  expect(screen.getByRole("button", { name: /^To-dos/ })).not.toHaveTextContent(/\d/);
  expect(screen.getByRole("button", { name: /^Questions/ })).not.toHaveTextContent(/\d/);
});

test("a to-do's edit refused because it changed since the editor opened keeps what was typed, shows old, new and theirs, and the choice saves against the new version", async () => {
  const user = userEvent.setup();
  let moved = false;
  const current = () => actions.map((a) => (a.id === "A-1" && moved ? { ...a, version: 4, text: "Send the proof to the binder" } : a));
  const calls = api({
    "GET open-items": () => ({ actions: current(), questions, stale_days: 21 }),
    "POST records/edit": (body) => {
      if ((body as { read_version: number }).read_version === 3) {
        moved = true;
        return new Refuse(409, "This record changed after you opened it.");
      }
      return { changeset: "CS-2" };
    },
  });
  renderApp(<OpenItems />);
  const [first] = await rows();
  await user.click(within(first).getByRole("button", { name: /More actions for Send the proof/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Edit" }));
  const title = await screen.findByRole("textbox", { name: "Title" });
  await user.clear(title);
  await user.type(title, "Send the proof to the press");
  await user.click(screen.getByRole("button", { name: "Save" }));
  const box = (await screen.findByText("Changed somewhere else")).closest("[data-changed-elsewhere]") as HTMLElement;
  expect(box.querySelector("[data-was]")).toHaveTextContent("Send the proof to the printer");
  expect(box.querySelector("[data-now]")).toHaveTextContent("Send the proof to the binder");
  expect(box).toHaveTextContent("Yours: Send the proof to the press");
  // No toast offers to run the same stale save again.
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  await user.click(within(box).getByRole("button", { name: "Keep mine" }));
  expect(screen.queryByText("Changed somewhere else")).toBeNull();
  expect(screen.getByRole("textbox", { name: "Title" })).toHaveValue("Send the proof to the press");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST records/edit")[1]?.body).toMatchObject({ read_version: 4, fields: { text: "Send the proof to the press" } }));
});

// Q12: a row's grey line starts with its side, as a dot and a name (not a chip), when there is more than one side and the list
// is not narrowed to one.
const sideMark = (row: HTMLElement) => row.querySelector<HTMLElement>("[data-side-mark]");
const TWO_SIDES = { "GET setup/business": BUSINESS };
const filed = () => ({ actions: [action("A-1", "Send the proof", { side: "PRJ-side", due: "2026-12-30" }), action("A-2", "Tidy the shelf", { side: "PRJ-personal" })], questions: [] });

test("with two sides and the list unfiltered, each row's grey line starts with its side, named", async () => {
  setSideChoice("all");
  api(TWO_SIDES, filed());
  renderApp(<OpenItems />);
  const [first, second] = await rows();
  expect(sideMark(first)).toHaveTextContent("Orchard Press");
  expect(sideMark(second)).toHaveTextContent("Personal");
  // It comes first in the line, before the due date, and is not a filter chip.
  const meta = sideMark(first)!.parentElement!;
  expect(meta.firstElementChild).toBe(sideMark(first));
  expect(sideMark(first)!.closest("button")).toBeNull();
});

test("a long side name is never cut by a count (the line cuts it by its room), whole to a screen reader and on hover, and a due phrase is one unbreakable unit", async () => {
  setSideChoice("all");
  const LONG = "Harborview Community Support Partnership Incorporated";
  api(
    { "GET setup/business": () => ({ business: true, name: LONG, personal: "PRJ-personal", sides: [{ project: "PRJ-side", kind: "business", name: LONG }], chosen: "work" }) },
    { actions: [action("A-1", "Pay the deposit", { side: "PRJ-side", due: "2099-12-30" })], questions: [] },
  );
  renderApp(<OpenItems />);
  const [first] = await rows();
  // Round 4 (r4-s2): the text is the whole name; only the line's width may cut it, with an ellipsis in CSS.
  const mark = sideMark(first)!;
  expect(mark).toHaveAttribute("title", LONG);
  expect(mark.textContent).toBe(LONG);
  expect(within(mark).getByText(LONG)).toBeInTheDocument();
  const due = first.querySelector("[data-row-title] ~ p [class*=unit], p [class*=unit]");
  expect(due).not.toBeNull();
});

test("r4-s2: no dot stands before a side mark or ends the line, and the mark is set off from what follows it by a dot", async () => {
  setSideChoice("all");
  api(TWO_SIDES, filed());
  renderApp(<OpenItems />);
  const [first] = await rows();
  const unit = sideMark(first)!.parentElement!;
  // The side's name never runs into the part after it (here, the owner).
  expect(unit.textContent).toMatch(/Orchard Press\s*·\s*$/);
  expect(unit.nextElementSibling).toHaveTextContent("Quinn Sample");
  expect(unit.previousElementSibling?.textContent ?? "").not.toMatch(/·\s*$/);
  const line = unit.parentElement!;
  expect(line.textContent!.trim()).not.toMatch(/·$/);
});

test("filtered to one side, no row shows its side", async () => {
  setSideChoice("PRJ-side");
  api(TWO_SIDES, filed());
  renderApp(<OpenItems />);
  const [first] = await rows();
  expect(sideMark(first)).toBeNull();
  setSideChoice("all");
});

test("with only Personal, no row shows a side", async () => {
  setSideChoice("all");
  api({}, { actions: [action("A-1", "Send the proof", { side: "PRJ-personal" })], questions: [] });
  renderApp(<OpenItems />);
  const [first] = await rows();
  expect(sideMark(first)).toBeNull();
});

test("a to-do waiting on someone has Nudge when Follow-ups holds a drafted message that lists it, and no other row does", async () => {
  const user = userEvent.setup();
  window.location.hash = "";
  const section = { person: "P-2", name: "Robin Sample", is_pm: false, questions: [], actions: [], message: "", to_send: 0, nudge: { text: "Hi Robin", round: 1, question_ids: [], action_ids: ["A-2"] } };
  api({ "GET followups": () => [section] });
  renderApp(<OpenItems />);
  const all = await rows();
  const waiting = all.find((r) => r.textContent?.includes("Order the sample copies"))!;
  const nudge = await within(waiting).findByRole("button", { name: "Remind" });
  for (const row of all.filter((r) => r !== waiting)) expect(within(row).queryByRole("button", { name: "Remind" })).toBeNull();
  await user.click(nudge);
  // Nothing on this screen holds the message, so the person is taken to it.
  expect(window.location.hash).toContain("followups");
});

test("a waiting to-do with no drafted message has no Nudge, and one that was followed up says so and stays open", async () => {
  const followed = action("A-2", "Order the sample copies", { owners: [{ person: "P-2", name: "Robin Sample" }], needs_you: false, followed_up: "2026-10-12" });
  api({ "GET followups": () => [] }, { actions: [followed], questions: [] });
  renderApp(<OpenItems />);
  const [row] = await rows();
  expect(within(row).queryByRole("button", { name: "Remind" })).toBeNull();
  expect(row).toHaveTextContent(/Followed up .*12/);
  expect(within(row).getByRole("button", { name: /^Mark done: / })).toBeInTheDocument();
});

test("an overdue row is tinted and edged (with its words and icon too); a row due later is not", async () => {
  api({}, { actions: mixed });
  renderApp(<OpenItems />);
  const list = await rows();
  expect(list[0]).toHaveAttribute("data-state", "danger");
  expect(list[3]).not.toHaveAttribute("data-state", "danger");
  expect(list[0].querySelector("[data-due=late] [data-icon=alert]")).not.toBeNull();
});

test("a row's second line starts with its due date, and no part of it starts with a dot", async () => {
  api({}, { actions: [action("D-1", "Order the cake", { due: "2099-10-30", owners: [{ person: "P-2", name: "Robin Sample" }], needs_you: false })], questions: [] });
  renderApp(<OpenItems />);
  const row = (await rows())[0];
  const line = row.querySelector("[data-row-title]")?.parentElement?.querySelector("p")?.textContent ?? "";
  expect(line.trimStart()).toMatch(/^Due /);
  expect(line.trimStart()).not.toMatch(/^·/);
  expect(line.indexOf("Due")).toBeLessThan(line.indexOf("Robin Sample"));
});

// S-0539: the two numbers the page says for what is the person's own add up.
test("what waits on the person adds up (the menu's badge), and the questions tab says how many questions are for them", async () => {
  const user = userEvent.setup();
  const { workCounts } = await import("../lib/open-items");
  api();
  renderApp(<OpenItems />);
  expect(await screen.findByText("5 open")).toBeInTheDocument();
  const sum = workCounts(actions, questions);
  expect(sum).toEqual({ yours: 3, asked: 1, sum: 4 });
  // The questions for the person are their tab's own number (S-1663).
  expect(screen.getByRole("button", { name: /^Questions\b/ })).toHaveTextContent(String(sum.asked));
  await user.click(screen.getByRole("button", { name: /^Questions\b/ }));
  expect(await screen.findByText(`${sum.asked} open`)).toBeInTheDocument();
});

test("To-dos opens on everything, a filter from a Today line lasts that visit only, the counts follow the filters and an empty filter names itself", async () => {
  const user = userEvent.setup();
  api({}, { actions: [action("A-3", "Tidy the style sheet", { due: "2026-12-01" }), action("A-1", "Send the proof", { due: "2026-12-05" })] });
  // A filter a line chose empties the list: the empty state says which one, with a way to clear it, and the tab counts what is shown.
  chooseFilters({ state: "overdue", person: "P-1" });
  const first = renderApp(<OpenItems />);
  expect(await screen.findByText("No overdue to-dos.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^To-dos\b/ })).toHaveTextContent("0");
  await user.click(screen.getByRole("button", { name: "Clear filter" }));
  expect((await rows()).length).toBe(2);
  first.unmount();
  // Opening the screen again later shows everything, soonest due first: nothing was kept.
  renderApp(<OpenItems />);
  const listed = await rows();
  expect(listed.map((r) => r.textContent).join(" ")).toMatch(/Tidy the style sheet.*Send the proof/);
  expect(screen.queryByText("No overdue to-dos.")).toBeNull();
});

test("every row has its check, a row waiting for an owner too, and one rule says whose owner a row names (U6-6, U6-7)", async () => {
  api(
    { "GET people": () => [person("P-1", "Quinn Sample", { is_pm: true }), person("P-2", "Robin Sample")] },
    {
      actions: [
        action("A-1", "Own dated to-do", { due: "2026-10-30", state: "open" }),
        action("A-2", "Own undated to-do", { due: null, state: "open" }),
        action("A-3", "Robin's undated to-do", { due: null, owners: [{ person: "P-2", name: "Robin Sample" }], state: "open", needs_you: false }),
        action("A-4", "Book the room", { owners: [], due: null, state: "no_owner", owner_question: "Q-9" }),
      ],
      questions: [],
    },
  );
  renderApp(<OpenItems />);
  const all = await rows();
  expect(all).toHaveLength(4);
  for (const r of all) expect(within(r).getByRole("button", { name: /^Mark done: / })).toBeInTheDocument();
  const by = (title: string) => all.find((r) => r.textContent?.includes(title))!;
  // The person's own to-dos never name their owner, dated or not; another person's always does. Who the person is comes from the
  // people read, which a row asks for once it is drawn, so the check waits for that read rather than for the rows alone.
  await waitFor(() => expect(by("Own dated")).not.toHaveTextContent("Quinn Sample"));
  expect(by("Own undated")).not.toHaveTextContent("Quinn Sample");
  expect(by("Robin's undated")).toHaveTextContent("Robin Sample");
  // The row waiting for an owner keeps Pick an owner as its one primary.
  expect(within(by("Book the room")).getByRole("button", { name: "Pick an owner" })).toBeInTheDocument();
});

test("a to-do whose owner the app is asking about says the name, and the answer opens under its row (S-3137)", async () => {
  const user = userEvent.setup();
  api(
    { "GET people": () => [person("P-1", "Quinn Sample", { is_pm: true })] },
    {
      actions: [
        action("A-4", "Order the lanterns", { owners: [], due: null, state: "no_owner", asked_who: { question: "Q-9", name: "Wren Harrow", part: "owner", options: [] } }),
        action("A-5", "Hang the banner", { due: null, state: "open", asked_who: { question: "Q-10", name: "Wren Harrow", part: "to", options: [] } }),
      ],
      questions: [],
    },
  );
  renderApp(<OpenItems />);
  const all = await rows();
  const by = (title: string) => all.find((r) => r.textContent?.includes(title))!;
  expect(by("Order the lanterns")).toHaveTextContent("Who is this?");
  expect(by("Order the lanterns")).toHaveTextContent("Wren Harrow");
  expect(by("Order the lanterns")).not.toHaveTextContent("No owner");
  expect(by("Hang the banner")).toHaveTextContent("for Wren Harrow");
  await user.click(within(by("Order the lanterns")).getByRole("button", { name: "Say who Wren Harrow is" }));
  expect(await screen.findByRole("button", { name: /^Add Wren Harrow/ })).toBeInTheDocument();
});

test("a to-do with a change that waits for an answer says the question on its row (S-3154)", async () => {
  const user = userEvent.setup();
  const line = { key: "held:CS-1:0", group: "decide", kind: "held", changeset: "CS-1", request: "REQ-1", op: 0, title: null, waiting: "waits", held: { ask: "move", item: "Receive the floor plan", record: "A-1", value: "2026-11-07", quote: "Saturday is fine" } };
  api({ "GET today/queue": () => [line] }, { actions: [action("A-1", "Receive the floor plan", { due: null }), action("A-2", "Hang the banner", { due: null })], questions: [] });
  renderApp(<OpenItems />);
  const all = await rows();
  const by = (title: string) => all.find((r) => r.textContent?.includes(title))!;
  expect(await within(by("Receive the floor plan")).findByText(/^Move .Receive the floor plan. to /)).toBeInTheDocument();
  expect(by("Hang the banner").querySelector("[data-waits-for-answer]")).toBeNull();
  await user.click(within(by("Receive the floor plan")).getByRole("button", { name: /^Answer: Move/ }));
  expect(await within(by("Receive the floor plan")).findByText(/Saturday is fine/)).toBeInTheDocument();
});

// ---- S-1358: the day and the owner on the row change in place; the circle is the row's one way to finish it ----------------

test("the due day on a row is a chip: choosing a day in its box saves at once and says what moved, with Undo", async () => {
  const user = userEvent.setup();
  const calls = api({}, { actions: [action("A-1", "Pay the deposit", { due: "2099-10-30", version: 4 })], questions: [] });
  renderApp(<OpenItems />);
  await rows();
  await user.click(await screen.findByRole("button", { name: "Change the day of Pay the deposit" }));
  const box = await screen.findByRole("textbox", { name: "Change the day of Pay the deposit" });
  fireEvent.change(box, { target: { value: "2099-11-12" } });
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({ kind: "action", id: "A-1", fields: { due: "2099-11-12", due_words: null, due_check: false }, read_version: 4 }));
  expect(await screen.findByText(/Moved Pay the deposit to/)).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Undo" })).toBeInTheDocument();
});

test("a to-do that is someone else's shows that person as a chip that opens the change in the row, not a drawer", async () => {
  const user = userEvent.setup();
  api({}, { actions: [action("A-6", "Revised offsite budget", { owners: [{ person: "P-2", name: "Robin Sample" }], needs_you: false, due: "2099-11-01" })], questions: [] });
  renderApp(<OpenItems />);
  await rows();
  await user.click(await screen.findByRole("button", { name: "Change who does Revised offsite budget" }));
  // The edit form opens inside the row: its Owner field is there, in the list, and no drawer opened.
  const row = (await rows())[0];
  expect(await within(row).findByText("Owner")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("the circle is the row's one control that finishes a to-do, and the row's menu and its key do the same (S-2732)", async () => {
  const user = userEvent.setup();
  const calls = api({}, { actions: [action("A-1", "Pay the deposit", { due: "2099-10-30" }), action("A-2", "Order the paper", { due: "2099-10-31" }), action("A-3", "Book the hall", { due: "2099-11-01" })], questions: [] });
  const done = (id: string) => calls.filter((c) => c.route === `POST actions/${id}/status`).map((c) => c.body);
  renderApp(<OpenItems />);
  const all = await rows();
  for (const row of all) {
    const buttons = within(row).getAllByRole("button").filter((b) => /mark done/i.test(`${b.getAttribute("aria-label") ?? ""} ${b.textContent}`));
    expect(buttons.map((b) => b.getAttribute("aria-label"))).toEqual([expect.stringMatching(/^Mark done: /)]);
  }
  // The circle has the row's keyboard stop and a name that says which to-do it finishes.
  const circle = within(all[0]).getByRole("button", { name: "Mark done: Pay the deposit" });
  circle.focus();
  await user.keyboard("{Enter}");
  await waitFor(() => expect(done("A-1")).toEqual([{ status: "done" }]));
  await user.click(within(all[1]).getByRole("button", { name: /More actions for Order the paper/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Mark done" }));
  await waitFor(() => expect(done("A-2")).toEqual([{ status: "done" }]));
  // The key for a row's main action, sent as the app sends it.
  sendKeyTo(all[2], "primary");
  await waitFor(() => expect(done("A-3")).toEqual([{ status: "done" }]));
});

test("a to-do and a question on no side ask for it on their own rows, and one that has its place doesn't (S-3214)", async () => {
  fakeApi({
    "GET setup/business": () => ({ business: true, name: null, personal: "PRJ-1", chosen: "both", sides: [{ project: "PRJ-2", kind: "business", name: "Hale Upholstery", organization: null, removable: true, filed: 0 }] }),
    "GET projects": () => [project("PRJ-1", "Personal", { side: true }), project("PRJ-2", "Hale Upholstery", { side: true })],
    "GET people": () => [person("P-1", "Quinn Sample")],
    "GET open-items": () => ({ actions: [action("A-1", "Send the proof", { project: null, project_name: undefined }), action("A-3", "Tidy the style sheet")], questions: [question("Q-1", "Which paper?", { project_name: undefined, projects: [], yours: true, state: "yours" })] }),
    "GET unfiled": () => ({
      count: 2,
      items: [
        { kind: "action", id: "A-1", version: 3, text: "Send the proof", created_at: null, trust: "trusted" },
        { kind: "question", id: "Q-1", version: 2, text: "Which paper?", created_at: null, trust: "trusted" },
      ],
    }),
  } as Routes);
  renderApp(<OpenItems />);
  const loose = (await screen.findByRole("link", { name: /Send the proof/ })).closest<HTMLElement>("[data-cursor-row]")!;
  expect(await within(loose).findByText("Not on a side yet")).toBeInTheDocument();
  expect(within(loose).getByRole("button", { name: /Hale Upholstery/ })).toBeInTheDocument();
  expect(within(screen.getByRole("link", { name: /Tidy the style sheet/ }).closest<HTMLElement>("[data-cursor-row]")!).queryByText("Not on a side yet")).toBeNull();
});
