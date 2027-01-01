// Today's first screen and one row per thing (design 7.7, batch B-7): the backup reminder is an At risk line and not a bar,
// the week is the inspector's and never a list in the Schedule card, a person waited on is one follow-up line, the phone folds
// the rail's cards to one line each, and what came from outside is never a tag on a line: the details say it once.
import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { forgetBackup } from "../lib/backup-now";
import { todayOn } from "../lib/dates";
import { fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

type Line = S["QueueLineView"];

function line(kind: Line["kind"], over: Partial<Line> = {}): Line {
  const group: Line["group"] = kind === "send" || kind === "nudge" ? "send" : kind === "review" ? "review" : "risk";
  return { key: `${kind}:1`, group, kind, count: 1, overdue: 0, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over };
}

const weekFixture: S["ThisWeekView"] = {
  first: "2026-10-19",
  last: "2026-10-23",
  due: [{ action: "ACT-1", text: "Send the proofs", due: "2026-10-21", project: null, project_name: null, owners: [], mine: true, kind: "due" }],
  waiting: [],
  meetings: [],
};

function show(lines: Line[], extra: Routes = {}, over: { narrow?: boolean } = {}) {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.length < 0, addEventListener: () => undefined, removeEventListener: () => undefined }));
  if (over.narrow) document.documentElement.setAttribute("data-narrow", "");
  else document.documentElement.removeAttribute("data-narrow");
  const calls = fakeApi({
    "GET today/queue": () => lines,
    "GET changes": () => [],
    "GET followups": () => [],
    "GET plugin-today": () => [],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET today/week": () => weekFixture,
    "GET setup": () => ({ finished: false, steps: [], settled: 0, total: 3 }),
    "GET watch": () => [],
    "GET projects": () => [],
    "GET status": () => statusFixture(),
    "GET runtime-config": () => ({ instance: null }),
    ...extra,
  });
  const onOpenGuide = vi.fn();
  const onView = vi.fn();
  renderApp(<Today workspace="Workspace" onView={onView} onAddSource={vi.fn()} onOpenGuide={onOpenGuide} onOpenRecord={vi.fn()} />);
  return { calls, onOpenGuide, onView };
}

afterEach(() => {
  cleanup();
  document.documentElement.removeAttribute("data-narrow");
});

// ---- the backup reminder is a line ------------------------------------------------------------------------------------

const row = (kind: string) => document.querySelector(`[data-queue-line="${kind}"]`) as HTMLElement;

/** A meeting today, so the Schedule card has something to draw. */
const todayDay = (): string => todayOn(new Date());
const meeting = (): S["AgendaItemView"] => ({ snapshot: "EVT-1", source: "", title: "Print sync", start: new Date().toISOString(), all_day: true, cancelled: false, own: true, open_items: 0, days: [todayDay()] });
const agenda = { "GET today/agenda": () => [meeting()] };

test("a backup that has never worked is a gap in setup, a plain line whose one action is a quiet text button, and no bar above the queue", async () => {
  const { calls } = show([line("backup", { key: "backup", group: "setup", state: "never" })], { "POST backup": () => statusFixture() });
  const found = await screen.findByRole("group", { name: "Back up your work" });
  expect(found).toBe(row("backup"));
  expect(within(found).getByText("Not run yet")).toBeInTheDocument();
  expect(found).toHaveTextContent("No backup has worked yet");
  expect(found).not.toHaveTextContent("No backup yet");
  expect(screen.queryByRole("region", { name: "Backup" })).toBeNull();
  expect(found.closest("section")).toHaveAccessibleName(/^Finish setting up/);
  // Round 4 (r4-t1): a gap keeps its one way on, drawn quiet, and no menu; the group's Continue setup is the one outlined button.
  const own = within(found).getByRole("button", { name: "Back up now" });
  expect(own).toHaveAttribute("data-weight", "plain");
  expect(within(found).getAllByRole("button")).toHaveLength(1);
  expect(calls.some((c) => c.route === "POST backup")).toBe(false);
});

test("a line's Back up now is grayed and says it runs until the backup is done (S-3218)", async () => {
  const user = userEvent.setup();
  let finish: () => void = () => undefined;
  show([line("backup", { key: "backup", state: "overdue", age_hours: 100 })], { "POST backup": () => new Promise((resolve) => (finish = () => resolve(statusFixture()))) });
  const found = await screen.findByRole("group", { name: "Back up your work" });
  await user.click(within(found).getByRole("button", { name: "Back up now" }));
  expect(await screen.findByRole("button", { name: "Backing up…" })).toHaveAttribute("aria-disabled", "true");
  finish();
  await waitFor(() => expect(screen.queryByRole("button", { name: "Backing up…" })).toBeNull(), { timeout: 3000 });
});

test("a backup that ran and then stopped is an At risk line", async () => {
  show([line("backup", { key: "backup", state: "overdue", age_hours: 100 })]);
  const found = await screen.findByRole("group", { name: "Back up your work" });
  expect(found).toHaveTextContent("Backup overdue");
  // Its title starts with its own verb, so no word stands before it; its status says it is at risk, once.
  expect(within(found).getAllByText("At risk")).toHaveLength(1);
  expect(found.querySelector("[data-row-type]")).toBeNull();
});

test("with no folder chosen the line's button opens the setup step", async () => {
  const user = userEvent.setup();
  const { onOpenGuide } = show([line("backup", { key: "backup", state: "unset" })]);
  const found = await screen.findByRole("group", { name: "Pick a backup folder" });
  // The line starts with a verb (S-0801), and Not now says when it comes back.
  expect(found).toHaveTextContent("Keep a copy off this computer");
  await user.click(within(found).getByRole("button", { name: "Pick a folder" }));
  expect(onOpenGuide).toHaveBeenCalledWith("backup");
});

test("S-1120: backups going to a folder with no key are one line, Lock your backups, that opens Settings, Backups, and Not now ends it for good", async () => {
  const user = userEvent.setup();
  const { calls, onView } = show([line("backup", { key: "backup_lock", group: "setup", state: "unlocked", subject: "drive" })], { "POST suggestions/not-now": () => ({ signal: "SIG-1", until: null }) });
  const found = await screen.findByRole("group", { name: "Lock your backups" });
  expect(found).toHaveTextContent("aren't locked with a key");
  expect(within(found).getByText("Not locked")).toBeInTheDocument();
  await user.click(within(found).getByRole("button", { name: "Lock them" }));
  expect(onView).toHaveBeenCalledWith("settings/backups");
  await user.click(within(found).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Not now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST suggestions/not-now")).toBe(true));
});

test("S-1129: a copy stopped because the backup settings can't be read says that reason on the line, not the general words", async () => {
  show([line("backup", { key: "backup", state: "failed", text: "the backup settings can't be read (the file has a mistake in it)" })]);
  const failed = await screen.findByRole("group", { name: "Back up your work" });
  expect(failed).toHaveTextContent("Nothing was copied, because the backup settings can't be read (the file has a mistake in it). Correct the setting in Settings, then try again");
  expect(failed).not.toHaveTextContent("The last try didn't work");
});

test("a failed backup and an overdue one are each said in words, the overdue one with how long ago", async () => {
  show([line("backup", { key: "backup", state: "failed" })]);
  // The title is the verb (S-0759); the line under it names the state once, then says what happened in other words.
  const failed = await screen.findByRole("group", { name: "Back up your work" });
  expect(failed).toHaveTextContent("Backup failed · The last try didn't work");
  cleanup();
  show([line("backup", { key: "backup", state: "overdue", age_hours: 100 })]);
  expect(await screen.findByRole("group", { name: "Back up your work" })).toHaveTextContent("Backup overdue · The last backup was 4 days ago");
});

// ---- the week is not in the Schedule card ------------------------------------------------------------------------------

test("the Schedule card holds today's agenda and not the week, which is never a section above the queue either", async () => {
  show([line("send", { key: "send:PER-2", person: "PER-2", person_name: "Robin Sample", count: 1, questions: ["Q-2"] })], agenda);
  const panel = await screen.findByRole("region", { name: "Schedule" });
  expect(panel.closest("[data-col='schedule']")).not.toBeNull();
  expect(panel.closest("[aria-label='Schedule and mail']")).not.toBeNull();
  expect(await within(panel).findByText("Print sync")).toBeInTheDocument();
  expect(within(panel).queryByText("Send the proofs")).toBeNull();
  expect(document.querySelector("[data-week='section']")).toBeNull();
});

// ---- one follow-up line per person ------------------------------------------------------------------------------------

test("a person waited on is one follow-up line naming what is overdue with its day, with Write a reminder", async () => {
  const user = userEvent.setup();
  const waiting: S["FollowupSection"] = {
    person: "PER-2",
    name: "Robin Sample",
    is_pm: false,
    questions: [],
    actions: [
      { id: "ACT-2", text: "Send the index", due: "2026-10-13", project_name: "", told: "2026-10-01", to_send: false, told_days: 18, followed_up: null, chase_due: true, chases: 0 },
      { id: "ACT-3", text: "Book the room", due: "2026-10-15", project_name: "", told: null, to_send: false, told_days: null, followed_up: null, chase_due: true, chases: 0 },
    ],
    message: "",
    to_send: 0,
    nudge: { text: "Hi Sam,\n\nTwo things.", round: 1, question_ids: [], action_ids: ["ACT-2", "ACT-3"] },
  };
  show([line("nudge", { key: "nudge:PER-2", person: "PER-2", person_name: "Robin Sample", count: 2, overdue: 2, due: "2026-10-13", waiting_days: 18, actions: ["ACT-2", "ACT-3"], due_items: [{ id: "ACT-2", text: "Send the index", due: "2026-10-13", overdue: true }, { id: "ACT-3", text: "Book the room", due: "2026-10-15", overdue: true }] })], {
    "GET followups": () => [waiting],
  });
  const found = await screen.findByRole("group", { name: "Follow up with Robin Sample" });
  expect(found).toHaveTextContent("Still to come from them: Send the index, was due Tue, Oct 13 · Still to come from them: Book the room, was due Thu, Oct 15");
  expect(found).not.toHaveTextContent("and ");
  expect(document.querySelectorAll("[data-queue-line]")).toHaveLength(1);
  await user.click(within(found).getByRole("button", { name: "Write a reminder" }));
  expect(await screen.findByRole("textbox", { name: /Message to Robin Sample/ })).toHaveValue("Hi Sam,\n\nTwo things.");
  // A promise they owe that was never sent to them is a row of its own below the message, with its own Followed up.
  const rows = await screen.findAllByText("Book the room");
  expect(rows.length).toBeGreaterThanOrEqual(2);
  expect(screen.getAllByRole("button", { name: "Followed up" }).length).toBeGreaterThanOrEqual(2);
});

test("a follow-up names a to-do due soon as due, a late one as overdue since, and a question only as waiting", async () => {
  show([
    line("nudge", {
      key: "nudge:PER-2",
      person: "PER-2",
      person_name: "Robin Sample",
      count: 2,
      overdue: 1,
      due: "2026-10-13",
      waiting_days: 5,
      actions: ["ACT-2", "ACT-3"],
      due_items: [
        { id: "ACT-2", text: "Send the floor plan", due: "2026-10-13", overdue: true },
        { id: "ACT-3", text: "Order the signs", due: "2026-10-27", overdue: false },
      ],
    }),
  ]);
  const found = await screen.findByRole("group", { name: "Follow up with Robin Sample" });
  expect(found).toHaveTextContent("Still to come from them: Send the floor plan, was due Tue, Oct 13 · Still to come from them: Order the signs, due Tue, Oct 27");
  // Never an "action" or a "task": a to-do is a to-do.
  expect(found).not.toHaveTextContent(/\b(action|task)\b/i);
});

test("more than two dated to-dos name the first two, earliest first, then how many more", async () => {
  show([
    line("nudge", {
      key: "nudge:PER-2",
      person: "PER-2",
      person_name: "Robin Sample",
      count: 5,
      overdue: 1,
      due: "2026-10-13",
      waiting_days: 5,
      actions: ["ACT-1", "ACT-2", "ACT-3"],
      questions: ["Q-1", "Q-2"],
      due_items: [
        { id: "ACT-1", text: "Send the floor plan", due: "2026-10-13", overdue: true },
        { id: "ACT-2", text: "Order the signs", due: "2026-10-20", overdue: false },
        { id: "ACT-3", text: "Print the badges", due: "2026-10-22", overdue: false },
      ],
    }),
  ]);
  const found = await screen.findByRole("group", { name: "Follow up with Robin Sample" });
  expect(found).toHaveTextContent("Still to come from them: Send the floor plan, was due Tue, Oct 13 · Still to come from them: Order the signs, due Tue, Oct 20 · and 3 more (open this to see them)");
  expect(found).not.toHaveTextContent("Print the badges");
});

test("one dated to-do among others waiting says how many more wait", async () => {
  show([line("nudge", { key: "nudge:PER-2", person: "PER-2", person_name: "Robin Sample", count: 2, waiting_days: 5, actions: ["ACT-2"], questions: ["Q-1"], due_items: [{ id: "ACT-2", text: "Send the index", due: "2026-10-27", overdue: false }] })]);
  expect(await screen.findByRole("group", { name: "Follow up with Robin Sample" })).toHaveTextContent("Still to come from them: Send the index, due Tue, Oct 27 · and 1 more (open this to see it)");
});

test("a follow-up with no dated to-do reads as waiting: the count and the longest wait", async () => {
  show([line("nudge", { key: "nudge:PER-2", person: "PER-2", person_name: "Robin Sample", count: 2, waiting_days: 6, questions: ["Q-1", "Q-2"] })]);
  expect(await screen.findByRole("group", { name: "Follow up with Robin Sample" })).toHaveTextContent("Waiting 6 days · 2 items awaiting a reply");
});

test("a follow-up says what they were asked, so it is understood without opening it (S-3260)", async () => {
  show([line("nudge", { key: "nudge:PER-2", person: "PER-2", person_name: "Robin Sample", count: 2, waiting_days: 14, actions: ["ACT-1", "ACT-2"], text: "Send a copy of the parish register." })]);
  const found = await screen.findByRole("group", { name: "Follow up with Robin Sample" });
  expect(found).toHaveTextContent("Waiting 14 days · Still to come from them: Send a copy of the parish register · and 1 more (open this to see it)");
});

test("a follow-up nobody has waited a day for says nothing was heard yet, never that it was sent or waited zero days", async () => {
  show([line("nudge", { key: "nudge:PER-2", person: "PER-2", person_name: "Robin Sample", count: 2, waiting_days: 0, questions: ["Q-1", "Q-2"] })]);
  const found = await screen.findByRole("group", { name: "Follow up with Robin Sample" });
  expect(found).not.toHaveTextContent("Sent today");
  expect(found).toHaveTextContent("Nothing heard yet · 2 items awaiting a reply");
  expect(found).not.toHaveTextContent(/0 days/);
});

// ---- the rail has no filled button -----------------------------------------------------------------------------------

test("no filled button is anywhere in the rail; the Schedule card's compact action is Add an entry", async () => {
  show([line("send", { key: "send:PER-2", person: "PER-2", person_name: "Robin Sample", count: 1, questions: ["Q-2"] })], agenda);
  const rail = await screen.findByRole("group", { name: "Schedule and mail" });
  await within(rail).findByText("Print sync");
  expect(rail.querySelectorAll("button[data-key='primary'], [data-variant='primary']")).toHaveLength(0);
  expect(within(rail).getByRole("button", { name: "Add an entry" })).toBeInTheDocument();
});

// ---- the phone folds the rail's panels ---------------------------------------------------------------------------------

test("on the phone each card below the queue is one line that says what is in it, and a press opens it", async () => {
  const user = userEvent.setup();
  show([line("send", { key: "send:PER-2", person: "PER-2", person_name: "Robin Sample", count: 1, questions: ["Q-2"] })], {
    ...agenda,
    "GET today/arrived": () => ({ items: [{ snapshot: "SNAP-1", source: "mail-1", title: "Proof is ready", sender: "Robin Sample", received: new Date().toISOString(), unread: true }], left_out: 0, set_aside: 0 }),
  }, { narrow: true });
  const schedule = await screen.findByRole("button", { name: /^Schedule · / });
  expect(schedule).toHaveAttribute("aria-expanded", "false");
  const cameIn = await screen.findByRole("button", { name: "Came in 1 message today" });
  expect(screen.queryByText("Proof is ready")).toBeNull();
  expect(screen.queryByRole("button", { name: "Add an entry" })).toBeNull();
  await user.click(cameIn);
  expect(cameIn).toHaveAttribute("aria-expanded", "true");
  expect(await screen.findByText("Proof is ready")).toBeInTheDocument();
  await user.click(schedule);
  expect(await screen.findByRole("button", { name: "Add an entry" })).toBeInTheDocument();
});

test("off the phone the cards are open", async () => {
  show([], agenda);
  const schedule = await screen.findByRole("region", { name: "Schedule" });
  expect(await within(schedule).findByRole("button", { name: "Add an entry" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Schedule ·/ })).toBeNull();
});

// ---- "Outside" ---------------------------------------------------------------------------------------------------------

test("a queue line made from outside content carries no Outside tag and no 'not instructions' words", async () => {
  show([line("review", { key: "review:REQ-1", count: 2, request: "REQ-1", changeset: "CS-1", untrusted: true, outcome: { actions_added: 2 } })]);
  const found = await waitFor(() => {
    const el = row("review");
    expect(el).not.toBeNull();
    return el;
  });
  expect(within(found).queryByText("Outside")).toBeNull();
  expect(found.textContent).not.toMatch(/from outside|not instructions/i);
});

test("a backup folder that isn't there is one line that starts with the verb, and says the copy kept here is safe", async () => {
  const user = userEvent.setup();
  const { onOpenGuide } = show([line("backup", { key: "backup", state: "folder_missing", subject: "cloud folder", since: "2026-10-19T17:08:00", age_hours: 2 })]);
  const found = await screen.findByRole("group", { name: "Reconnect the backup folder" });
  expect(found).toHaveTextContent("Backup folder missing · a copy from 5:08 PM is on this computer");
  expect(found).not.toHaveTextContent("Backup failed");
  // The one action mends the folder; Back up now (a copy kept here meanwhile) is not under "Reconnect the backup folder"'s button.
  expect(within(found).queryByRole("button", { name: "Back up now" })).toBeNull();
  await user.click(within(found).getByRole("button", { name: "Pick a folder" }));
  expect(onOpenGuide).toHaveBeenCalledWith("backup");
  await user.click(within(found).getByRole("button", { name: /More|menu/i }));
  expect(await screen.findByRole("menuitem", { name: "Back up now" })).toBeInTheDocument();
});

test("Back up now in the menu of a missing folder's line is gray and says it is backing up while a backup runs", async () => {
  const user = userEvent.setup();
  show([line("backup", { key: "backup", state: "folder_missing", subject: "cloud folder" })], { "POST backup": () => new Promise(() => {}) });
  const found = await screen.findByRole("group", { name: "Reconnect the backup folder" });
  await user.click(within(found).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Back up now" }));
  await user.click(within(found).getByRole("button", { name: /More|menu/i }));
  expect(await screen.findByRole("menuitem", { name: "Backing up…" })).toHaveAttribute("aria-disabled", "true");
  forgetBackup();
});

test("a backup folder that isn't there with no copy time known never says no backup has worked", async () => {
  show([line("backup", { key: "backup", state: "folder_missing", subject: "cloud folder" })]);
  const found = await screen.findByRole("group", { name: "Reconnect the backup folder" });
  expect(found).toHaveTextContent("Backup folder missing · the folder isn't there, so copies stay on this computer for now");
  expect(found).not.toHaveTextContent("No backup has worked yet");
});

test("Not now on the folder nudge says the day it comes back, also inside Finish setting up", async () => {
  const user = userEvent.setup();
  show([line("backup", { key: "backup", group: "setup", state: "unset" })], { "POST suggestions/not-now": () => ({ signal: "SIG-3", until: "2026-11-07T12:00:00+00:00" }) });
  const found = await screen.findByRole("group", { name: "Pick a backup folder" });
  await user.click(within(found).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Not now" }));
  expect(await screen.findByText(/^Back on Today on /)).toBeInTheDocument();
});
