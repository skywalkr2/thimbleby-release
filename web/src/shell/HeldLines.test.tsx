import "@testing-library/jest-dom/vitest";
import { useQuery } from "@tanstack/react-query";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { api, type S } from "../lib/api";
import { addDays, holdPresentYear, localDate, setClockZone, todayOn } from "../lib/dates";
import { OpenReportProvider } from "../lib/open-report";
import { RestartProvider } from "../lib/restart";
import { Refuse, fakeApi, renderApp, statusFixture, wholeText } from "../test-utils";
import { onWhatsNewRequest } from "../lib/whats-new";
import { HeldLine, isHeld, isWarning } from "./HeldLines";
import sheet from "../wording/en.json";

// The person's own zone, which the app sets from the workspace: a time the server writes at -05:00 is said as written.
beforeEach(() => setClockZone("Etc/GMT+5"));
afterEach(() => setClockZone(undefined));

/** The held lines of the queue on their own, as the Today queue draws them among the others. */
function HeldLines(props: {
  onOpenAiAccounts: () => void;
  onOpenHandover: () => void;
  onOpenRules?: () => void;
  onOpenKnowledge?: () => void;
  onAddAccount?: () => void;
  onOpenSources?: () => void;
}) {
  const queue = useQuery({ queryKey: ["today", "queue", "all"], queryFn: () => api.todayQueue() });
  const lines = (queue.data ?? []).filter(isHeld);
  if (!lines.length) return null;
  return (
    <div data-held-lines="">
      {lines.map((line) => (
        <HeldLine key={line.key} line={line} {...props} />
      ))}
    </div>
  );
}

function line(kind: S["QueueLineView"]["kind"], over: Partial<S["QueueLineView"]> = {}): S["QueueLineView"] {
  return { key: kind, group: kind === "restart" ? "decide" : "risk", kind, count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over };
}

const paused = (over: Partial<S["QueueLineView"]> = {}) =>
  line("paused", { key: "paused:main", account: "main", until: `${todayOn(new Date())}T15:30:00-05:00`, ...over });

function show(lines: S["QueueLineView"][], routes: Record<string, (body: unknown) => unknown> = {}, canRestart = true, openReport?: (words: string) => void) {
  const calls = fakeApi({
    "GET today/queue": () => lines,
    "GET status": () => statusFixture({ can_restart: canRestart }),
    "GET runtime-config": () => ({ instance: null }),
    ...routes,
  });
  const onOpenAiAccounts = vi.fn();
  const onOpenHandover = vi.fn();
  const onOpenRules = vi.fn();
  const onOpenKnowledge = vi.fn();
  const onAddAccount = vi.fn();
  const onOpenSources = vi.fn();
  renderApp(
    <OpenReportProvider value={openReport}>
      <RestartProvider hellos={1}>
        <HeldLines onOpenAiAccounts={onOpenAiAccounts} onOpenHandover={onOpenHandover} onOpenRules={onOpenRules} onOpenKnowledge={onOpenKnowledge} onAddAccount={onAddAccount} onOpenSources={onOpenSources} />
      </RestartProvider>
    </OpenReportProvider>,
  );
  return { calls, onOpenAiAccounts, onOpenHandover, onOpenRules, onOpenKnowledge, onAddAccount, onOpenSources };
}

test("nothing is drawn while the queue has neither a restart nor a paused line", async () => {
  const { calls } = show([line("failed", { group: "risk" }), line("overdue", { group: "risk" })]);
  await waitFor(() => expect(calls.some((c) => c.route === "GET today/queue")).toBe(true));
  expect(screen.queryByRole("region", { name: "Restart needed" })).toBeNull();
  expect(screen.queryByRole("region", { name: "Paused account" })).toBeNull();
  expect(document.querySelector("[data-held-lines]")).toBeNull();
});

test("held work is a line that starts with the restart and counts the waiting requests", async () => {
  show([line("restart", { count: 3 })]);
  const row = await screen.findByRole("region", { name: "Restart needed" });
  expect(row).toHaveTextContent("Restart to resume 3 waiting tasks");
  expect(row).toHaveTextContent("Anything the assistant does waits until you restart the app.");
});

test("one waiting request is said in the singular", async () => {
  show([line("restart", { count: 1 })]);
  expect(await screen.findByRole("region", { name: "Restart needed" })).toHaveTextContent("Restart to resume 1 waiting task");
});

test("Restart now calls the restart route, and only the click does", async () => {
  const user = userEvent.setup();
  const { calls } = show([line("restart", { count: 2 })], { "POST restart": () => ({ restarting: true }) });
  const row = await screen.findByRole("region", { name: "Restart needed" });
  await waitFor(() => expect(calls.some((c) => c.route === "GET status")).toBe(true));
  expect(calls.some((c) => c.route === "POST restart")).toBe(false);
  await user.click(await within(row).findByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST restart")).toHaveLength(1));
  // The restart flow takes over: the line says it is restarting and the button waits.
  await waitFor(() => expect(row).toHaveTextContent("Restarting to use the new settings"));
  expect(within(row).getByRole("button", { name: "Restart now" })).toBeDisabled();
});

test("when the app can't restart itself the line says to close and start it, with no button", async () => {
  show([line("restart", { count: 2 })], {}, false);
  const row = await screen.findByRole("region", { name: "Restart needed" });
  await waitFor(() => expect(row).toHaveTextContent("The app needs to restart for this change. Close it and open it again; the assistant waits until you do."));
  expect(within(row).queryByRole("button")).toBeNull();
});

test("a paused account is a line that names the account, the reset time and the count, and opens the AI accounts", async () => {
  const user = userEvent.setup();
  const { onOpenAiAccounts } = show([paused({ count: 2 })]);
  const row = await screen.findByRole("region", { name: "Paused account" });
  expect(row).toHaveTextContent(/Pick another account, or wait: main's limit resets at 3:30\s?PM \(2 requests waiting\)/);
  expect(row).toHaveTextContent("The assistant carries on when the limit resets.");
  expect(row.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
  await user.click(within(row).getByRole("button", { name: "Open AI accounts" }));
  expect(onOpenAiAccounts).toHaveBeenCalledTimes(1);
});

test("an account out of credit says so and what to do, with no reset time", async () => {
  show([paused({ count: 8, until: "9999-01-01T00:00:00+00:00" })]);
  const row = await screen.findByRole("region", { name: "Paused account" });
  expect(row).toHaveTextContent("main is out of credit. 8 tasks are waiting.");
  expect(row).toHaveTextContent(
    "Pending work is saved. Helper will continue when credit is restored and the account is checked, or when another eligible account is available.",
  );
  expect(row.textContent).not.toMatch(/9999|Jan/);
});

test("a subscription with its allowance used up says so, never out of credit, with no reset time", async () => {
  show([paused({ count: 3, until: "9999-01-01T00:00:00+00:00", subscription: true })]);
  const row = await screen.findByRole("region", { name: "Paused account" });
  expect(row).toHaveTextContent("main's plan allowance is used up. 3 tasks are waiting.");
  expect(row).toHaveTextContent("Pending work is saved. Helper will continue when the allowance renews and the account is checked");
  expect(row.textContent).not.toMatch(/credit|9999|Jan/);
});

test("an account its lock-down check holds says so and what to do, never out of credit (S-1791)", async () => {
  show([paused({ count: 3, until: "9999-01-01T00:00:00+00:00", hold_cause: "unsafe" })]);
  const row = await screen.findByRole("region", { name: "Paused account" });
  expect(row).toHaveTextContent("main can't be used safely yet. 3 tasks are waiting.");
  expect(row).toHaveTextContent("Change its command so its tools are off, or choose another account");
  expect(row.textContent).not.toMatch(/credit|allowance|9999|Jan/);
});

test("an account held for a refused key says so and what to do, never out of credit (S-1739)", async () => {
  show([paused({ count: 40, until: "9999-01-01T00:00:00+00:00", hold_cause: "auth" })]);
  const row = await screen.findByRole("region", { name: "Paused account" });
  expect(row).toHaveTextContent("main refused its key. 40 tasks are waiting.");
  expect(row).toHaveTextContent("Give it a new key under AI accounts");
  expect(row.textContent).not.toMatch(/credit|allowance|9999|Jan/);
  // The guide's section for this moment is one click away, free (S-1851).
  expect(within(row).getByRole("link", { name: "What to do when something goes wrong" }).getAttribute("href")).toMatch(/#guide\/when-something-goes-wrong$/);
});

test("an agent whose sign-in ended says so, never out of credit (S-1739)", async () => {
  show([paused({ count: 1, until: "9999-01-01T00:00:00+00:00", subscription: true, hold_cause: "signed_out" })]);
  const row = await screen.findByRole("region", { name: "Paused account" });
  expect(row).toHaveTextContent("main isn't signed in. 1 task is waiting.");
  expect(row).toHaveTextContent("Sign in to it again");
  expect(row.textContent).not.toMatch(/credit|allowance/);
});

test("a no-reset instant shifted into the previous year is still credit, never a calendar date", async () => {
  show([paused({ count: 8, until: "9998-12-31T19:00:00-05:00" })]);
  const row = await screen.findByRole("region", { name: "Paused account" });
  expect(row).toHaveTextContent("main is out of credit. 8 tasks are waiting.");
  expect(row.textContent).not.toMatch(/Dec|31|9998|9999/);
});

test("a reset on another day names the day with the time, and one waiting request is singular", async () => {
  holdPresentYear(Number(addDays(todayOn(new Date()), 1).slice(0, 4)));
  show([paused({ count: 1, until: `${addDays(todayOn(new Date()), 1)}T08:05:00-05:00` })]);
  const row = await screen.findByRole("region", { name: "Paused account" });
  expect(row).toHaveTextContent(/wait until \w{3}, \w{3} \d{1,2}, 8:05\s?AM, when main's limit resets\. 1 task is waiting\./);
});

test("each paused account has its own line, and both kinds can show together", async () => {
  show([line("restart", { count: 1 }), paused({ account: "main" }), paused({ key: "paused:second", account: "second" })]);
  expect(await screen.findByRole("region", { name: "Restart needed" })).toBeInTheDocument();
  const rows = await screen.findAllByRole("region", { name: "Paused account" });
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent("main's limit");
  expect(rows[1]).toHaveTextContent("second's limit");
});

test("work waiting for an internet connection is one line that starts with checking the connection, with the count and since when", async () => {
  show([line("offline", { key: "offline", waiting_since: `${todayOn(new Date())}T14:05:00-05:00`, count: 3 })]);
  const row = await screen.findByRole("region", { name: "Waiting for the network" });
  // The line starts with what to do; its mark stands after the words.
  expect(row).toHaveTextContent(/^Check your internet connection: 3 tasks have been waiting since 2:05\s?PMWaiting for the network/);
  expect(row).toHaveTextContent("The assistant carries on by itself when it is back.");
  expect(row.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
  expect(within(row).queryByRole("button")).toBeNull();
});

test("one request waiting for an internet connection is singular, and the line is gone once the queue no longer has it", async () => {
  holdPresentYear(Number(addDays(todayOn(new Date()), -1).slice(0, 4)));
  show([line("offline", { key: "offline", waiting_since: `${addDays(todayOn(new Date()), -1)}T08:05:00-05:00` })]);
  const row = await screen.findByRole("region", { name: "Waiting for the network" });
  expect(row).toHaveTextContent(/1 task has been waiting since \w{3}, \w{3} \d{1,2}, 8:05\s?AM/);
});

test("nothing is drawn for the network when the queue has no such line", async () => {
  const { calls } = show([line("overdue", { group: "risk" })]);
  await waitFor(() => expect(calls.some((c) => c.route === "GET today/queue")).toBe(true));
  expect(screen.queryByRole("region", { name: "Waiting for the network" })).toBeNull();
});

const handover = (state: "diverged" | "chosen" | "unreadable" | "newer" | "elsewhere" | "taken", text: string | null = "Other laptop") =>
  line("handover", { key: "handover", group: "decide", state, text });

test("copies that disagree are a line that starts with the choice and opens the page that settles it", async () => {
  const user = userEvent.setup();
  const { onOpenHandover } = show([handover("diverged")]);
  const row = await screen.findByRole("region", { name: "Two copies" });
  expect(row).toHaveTextContent("Choose which copy to keep: this computer and the synced folder have different changes");
  expect(row).toHaveTextContent("Nothing is written to the folder until you choose.");
  expect(within(row).queryByRole("button", { name: "Restart now" })).toBeNull();
  await user.click(within(row).getByRole("button", { name: "Choose a copy" }));
  expect(onOpenHandover).toHaveBeenCalledTimes(1);
});

test("once a copy is chosen the line asks for the restart, which only the click starts", async () => {
  const user = userEvent.setup();
  const { calls, onOpenHandover } = show([handover("chosen")], { "POST restart": () => ({ restarting: true }) });
  const row = await screen.findByRole("region", { name: "Two copies" });
  expect(row).toHaveTextContent("Restart to keep the copy you chose");
  await waitFor(() => expect(calls.some((c) => c.route === "GET status")).toBe(true));
  expect(calls.some((c) => c.route === "POST restart")).toBe(false);
  await user.click(await within(row).findByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST restart")).toHaveLength(1));
  await user.click(within(row).getByRole("button", { name: "Review your choice" }));
  expect(onOpenHandover).toHaveBeenCalledTimes(1);
});

test("what another computer changed while this copy was open is loaded by Restart now, on the line itself (S-2979)", async () => {
  const user = userEvent.setup();
  const { calls } = show([handover("newer")], { "POST restart": () => ({ restarting: true }) });
  expect(await screen.findByText("Restart to load what Other laptop changed")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST restart")).toBe(true));
});

test("a copy that lost the workspace to another computer names it and offers the details, not a restart", async () => {
  show([handover("elsewhere")]);
  const row = await screen.findByRole("region", { name: "Two copies" });
  expect(row).toHaveTextContent("Close this copy: Other laptop opened the workspace, so this copy stopped saving to the synced folder");
  expect(within(row).getByRole("button", { name: "See details" })).toBeInTheDocument();
  expect(within(row).queryByRole("button", { name: "Restart now" })).toBeNull();
});

test("a copy that another copy of the app took over says nothing more is saved and offers the details", async () => {
  show([handover("taken", "This laptop")]);
  const row = await screen.findByRole("region", { name: "Two copies" });
  expect(row).toHaveTextContent("Close this copy: another copy of the app took over the workspace, so this copy stopped saving");
  expect(row).toHaveTextContent("Nothing you change here is saved.");
  expect(within(row).queryByRole("button", { name: "Restart now" })).toBeNull();
});

test("a synced folder whose history can't be read stays a line with the refusal's own words, and opens what to do", async () => {
  const user = userEvent.setup();
  const words = "The synced folder's history can't be opened: the backup file is damaged. Nothing was loaded.";
  const { onOpenHandover } = show([handover("unreadable", words)]);
  const row = await screen.findByRole("region", { name: "Two copies" });
  expect(row).toHaveTextContent("Fix the synced folder or stop using it: its history can't be read");
  expect(row).toHaveTextContent(words);
  expect(row).toHaveTextContent("This computer's copy is open. Nothing is read from or written to the folder.");
  await user.click(within(row).getByRole("button", { name: "See what to do" }));
  expect(onOpenHandover).toHaveBeenCalledTimes(1);
});

test("an unknown other computer is said without a name", async () => {
  show([handover("elsewhere", null)]);
  expect(await screen.findByRole("region", { name: "Two copies" })).toHaveTextContent("Close this copy: another computer opened the workspace");
});

const backup = (over: Partial<S["QueueLineView"]> = {}) =>
  line("account_check", { key: "account_check:routine:second/default", account: "second", tier: "routine", model: "default", check_failed: false, ...over });

test("a backup account that was never checked is a line that starts with checking it, for the work it would stand in for", async () => {
  show([backup()]);
  const row = await screen.findByRole("region", { name: "Check an account" });
  expect(row).toHaveTextContent("Check second before it stands in for everyday work");
  expect(row).toHaveTextContent("Test this backup account before it handles the work.");
  expect(row.textContent).not.toMatch(/routine|tier|fallback/i);
});

test("a failed check says so, and another kind of work is named in plain words", async () => {
  show([backup({ check_failed: true, tier: "deep" }), backup({ key: "other", tier: "something-new", account: "third" })]);
  const rows = await screen.findAllByRole("region", { name: "Check an account" });
  expect(rows[0]).toHaveTextContent("Check second before it stands in for harder work");
  expect(rows[0]).toHaveTextContent("Fix the account and test again, or remove it as a backup in Settings.");
  expect(rows[1]).toHaveTextContent("Check third before it stands in for this kind of work");
});

test("Check now runs the account's test for that work, and the line is gone once the queue no longer has it", async () => {
  const user = userEvent.setup();
  let checked = false;
  const lines = () => (checked ? [] : [backup()]);
  const { calls } = show([], {
    "GET today/queue": () => lines(),
    "POST ai/accounts/second/test?tier=routine&model=default": () => {
      checked = true;
      return [{ tier: "account", account: "second", main: true, ok: true, detail: "answered" }];
    },
  });
  const row = await screen.findByRole("region", { name: "Check an account" });
  await user.click(within(row).getByRole("button", { name: "Check second for everyday work" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/accounts/second/test?tier=routine&model=default")).toBe(true));
  expect(await screen.findByText("second passed. It can stand in for everyday work.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("region", { name: "Check an account" })).toBeNull());
});

test("a check that doesn't pass says why and leaves the line", async () => {
  const user = userEvent.setup();
  show([backup()], { "POST ai/accounts/second/test?tier=routine&model=default": () => [{ tier: "account", account: "second", main: true, ok: false, detail: "the key was refused" }] });
  const row = await screen.findByRole("region", { name: "Check an account" });
  await user.click(within(row).getByRole("button", { name: "Check second for everyday work" }));
  expect(await screen.findByText("second didn't pass: the key was refused")).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Check an account" })).toBeInTheDocument();
});

test("rules to look over are a line that starts with the look and opens the review", async () => {
  const user = userEvent.setup();
  const { onOpenRules } = show([line("rule_review", { key: "rule_review", group: "review", count: 3, days: 30, rules: ["RULE-1"] })]);
  const row = await screen.findByRole("region", { name: "Rules" });
  expect(row).toHaveTextContent("Review 3 rules unused in the last 30 days");
  await user.click(within(row).getByRole("button", { name: "Look over" }));
  expect(onOpenRules).toHaveBeenCalledTimes(1);
});

test("the rules review has one button, Look over, and Not now is in its menu with what it does under it", async () => {
  const user = userEvent.setup();
  const { onOpenKnowledge } = show([line("rule_review", { key: "rule_review", group: "review", count: 2, days: 30, rules: ["RULE-1"], until: "2026-10-22T09:00:00+00:00" })]);
  const row = await screen.findByRole("region", { name: "Rules" });
  expect(within(row).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual(["Look over", "More actions for Rules"]);
  expect(within(row).queryByRole("button", { name: "Not now" })).toBeNull();
  await user.click(within(row).getByRole("button", { name: "More actions for Rules" }));
  const items = await screen.findAllByRole("menuitem");
  expect(items.map((i) => i.querySelector("[slot=label]")?.textContent)).toEqual(["Not now", "Open what Helper has learned"]);
  // The consequence is said before the click.
  expect(items[0]).toHaveTextContent(/Back on Today on .*22/);
  await user.click(items[1]);
  expect(onOpenKnowledge).toHaveBeenCalledTimes(1);
});

test("Not now puts the review off for its week, the toast says until when, and Undo brings the line back", async () => {
  const user = userEvent.setup();
  let putOff = false;
  const { calls, onOpenRules } = show([], {
    "GET today/queue": () => (putOff ? [] : [line("rule_review", { key: "rule_review", group: "review", count: 2, days: 30, rules: ["RULE-1", "RULE-2"], until: "2026-10-22T09:00:00+00:00" })]),
    "POST knowledge/rules/review/not-now": () => {
      putOff = true;
      return { until: "2026-10-22T09:00:00+00:00", signal: "SIG-7" };
    },
    "POST knowledge/rules/review/not-now/SIG-7/undo": () => {
      putOff = false;
      return { ok: "SIG-7" };
    },
  });
  const row = await screen.findByRole("region", { name: "Rules" });
  await user.click(within(row).getByRole("button", { name: "More actions for Rules" }));
  await user.click(await screen.findByRole("menuitem", { name: /Not now/ }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST knowledge/rules/review/not-now")).toHaveLength(1));
  expect(await screen.findByText(/Off Today until .*22/)).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("region", { name: "Rules" })).toBeNull());
  expect(onOpenRules).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST knowledge/rules/review/not-now/SIG-7/undo")).toBe(true));
  expect(await screen.findByRole("region", { name: "Rules" })).toBeInTheDocument();
});

test("an assistant that worked and then lost its account has stopped, and says so in At risk", async () => {
  show([line("no_account", { key: "no_account", group: "risk", count: 2, tier: "routine", names: ["routine"] })]);
  const row = await screen.findByRole("region", { name: "Stopped" });
  expect(row).toHaveTextContent("Helper has stopped: add an AI account");
});

test("work with no AI account is a line that starts with the step that fixes it", async () => {
  const user = userEvent.setup();
  const { onAddAccount } = show([line("no_account", { key: "no_account", group: "setup", count: 2, tier: "routine", names: ["routine", "deep"] })]);
  const row = await screen.findByRole("region", { name: "Not set up" });
  expect(row).toHaveTextContent("Add an AI account so Helper can work");
  expect(row).toHaveTextContent("Its work waits until one is added.");
  expect(within(row).getAllByRole("button")).toHaveLength(1);
  await user.click(within(row).getByRole("button", { name: "Add one" }));
  expect(onAddAccount).toHaveBeenCalledTimes(1);
});

test("what was handed in with no AI account is counted on the line with the true reason and listed under it, and Remove takes one off with Undo (S-1803)", async () => {
  const user = userEvent.setup();
  let waiting = [
    { request: "req-2", version: 1, words: "Hello there, the meeting moved to Thursday.", at: "2026-12-22T09:30:00Z" },
    { request: "req-1", version: 1, words: "Ring the plumber about the boiler", at: "2026-12-21T16:00:00Z" },
  ];
  const { calls } = show([line("no_account", { key: "no_account", group: "setup", count: 2, tier: "routine", names: ["routine", "deep"] })], {
    "GET handin/waiting": () => waiting,
    "POST requests/req-1/dismiss": () => {
      waiting = waiting.filter((w) => w.request !== "req-1");
      return { request: "req-1", version: 2 };
    },
    "POST requests/req-1/undismiss": () => ({ request: "req-1", version: 3 }),
  });
  const row = await screen.findByRole("region", { name: "Not set up" });
  // The count is of things waiting, not kinds of work, and the reason is the true one.
  expect(await within(row).findByText(/2 things you handed in wait until one is added: there is no AI account to read them\./)).toBeInTheDocument();
  const list = within(row).getByRole("list", { name: "What you handed in, waiting" });
  expect(within(list).getAllByRole("listitem")).toHaveLength(2);
  expect(list).toHaveTextContent("Hello there, the meeting moved to Thursday.");
  expect(list).toHaveTextContent("Ring the plumber about the boiler");
  await user.click(within(list).getByRole("button", { name: /Remove.*Ring the plumber/ }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST requests/req-1/dismiss")).toBe(true));
  expect(calls.find((c) => c.route === "POST requests/req-1/dismiss")?.body).toEqual({ read_version: 1 });
  expect(await screen.findByText("Removed. It won't be read.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST requests/req-1/undismiss")?.body).toEqual({ read_version: 2 }));
});

test("one rule to look over is singular", async () => {
  show([line("rule_review", { key: "one", group: "review", count: 1, days: 14 })]);
  expect(await screen.findByRole("region", { name: "Rules" })).toHaveTextContent("Review 1 rule unused in the last 14 days");
});

test("the catch-up learning runs are one line with the count and the total, and Go starts them all", async () => {
  const user = userEvent.setup();
  let started = false;
  const { calls } = show([], {
    "GET today/queue": () => (started ? [] : [line("catch_up_go", { key: "catch_up_go", group: "decide", count: 3, estimate_usd: 0.42 })]),
    "POST knowledge/catch-up/go": () => {
      started = true;
      return { started: 3 };
    },
  });
  const row = await screen.findByRole("region", { name: "Waiting for you to start it" });
  expect(row).toHaveTextContent("Learn from 3 kinds of earlier correction. About $0.42 in all.");
  expect(row).toHaveTextContent("Nothing is spent until you press Start.");
  await user.click(within(row).getByRole("button", { name: "Start" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST knowledge/catch-up/go")).toHaveLength(1));
  expect(await screen.findByText("Learning from your earlier corrections has started.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("region", { name: "Waiting for you to start it" })).toBeNull());
});

test("a new source's intake is one line with its items and days and the total, and Go starts that source's items", async () => {
  const user = userEvent.setup();
  let started = false;
  const { calls } = show([], {
    "GET today/queue": () => (started ? [] : [line("intake_go", { key: "intake_go:m", group: "decide", source: "m", subject: "Inbox", count: 12, days: 14, estimate_usd: 0.42 })]),
    "POST watch/m/intake/go": () => {
      started = true;
      return { started: 12 };
    },
  });
  const row = await screen.findByRole("region", { name: "Waiting for you to start it" });
  expect(row).toHaveTextContent("Take in Inbox: 12 items from the last 14 days");
  expect(row).toHaveTextContent("About $0.42 in all. Nothing is spent until you press Start.");
  await user.click(within(row).getByRole("button", { name: "Start" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST watch/m/intake/go")).toHaveLength(1));
  expect(await screen.findByText("Taking in Inbox has started.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("region", { name: "Waiting for you to start it" })).toBeNull());
});

test("a read of older mail that gave up is one line that says what was taken in, and Read now carries it on", async () => {
  const user = userEvent.setup();
  let carried = false;
  const { calls } = show([], {
    "GET today/queue": () => (carried ? [] : [line("older_read", { key: "older_read:m", group: "risk", source: "m", subject: "Your inbox", count: 412, problem_kind: "outage" })]),
    "POST watch/m/older-read/continue": () => {
      carried = true;
      return { days: 0, from_date: "2026-10-19", count: 0, reaches: true, unpriced: 0, capped: false, estimate: false, unknown: false, expected: 0, expected_estimate: false, gave: 0, short: false, gave_up: false, taken: 0, started: false };
    },
  });
  const row = await screen.findByRole("region", { name: "Needs you" });
  expect(row).toHaveTextContent("Read the rest of Your inbox's older mail");
  expect(row).toHaveTextContent("412 older items are taken in already.");
  await user.click(within(row).getByRole("button", { name: "Read now" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST watch/m/older-read/continue")).toHaveLength(1));
  expect(await screen.findByText("Reading the rest of Your inbox's older mail.")).toBeInTheDocument();
});

const PAY_PER_USE = { "GET ai/accounts": () => [{ name: "paid", subscription: null } as unknown as S["AiAccountView"]] };
const FLAT_PLAN = { "GET ai/accounts": () => [{ name: "plan", subscription: true } as unknown as S["AiAccountView"]] };

test("a source with no mail says items without days, one item and one day are singular, and no price says the price is unknown", async () => {
  show(
    [
      line("intake_go", { key: "intake_go:pages", group: "decide", source: "pages", subject: "Pages", count: 3, days: null, estimate_usd: null, unpriced: 3 }),
      line("intake_go", { key: "intake_go:m", group: "decide", source: "m", subject: "Inbox", count: 2, days: 1, estimate_usd: 0.2, estimate_max_usd: 0.3, unpriced: 1 }),
    ],
    PAY_PER_USE,
  );
  const rows = await screen.findAllByRole("region", { name: "Waiting for you to start it" });
  expect(rows[0]).toHaveTextContent("Take in Pages: 3 items");
  expect(rows[0]).not.toHaveTextContent("from the last");
  expect(rows[0]).toHaveTextContent("Price unknown. Nothing is spent until you press Start.");
  expect(rows[1]).toHaveTextContent("Take in Inbox: 2 items from the last day");
  // The subtotal and the maximum are the priced work's only; the rest has no known price, never a plan's allowance.
  expect(rows[1]).toHaveTextContent("About $0.20 for the priced work, at most $0.30 for that work. Price unknown for the rest. Nothing is spent until you press Start.");
  for (const row of rows) expect(row).not.toHaveTextContent("allowance");
});

test("work with no price says it uses the plan's allowance only when every account is a flat-rate plan", async () => {
  show([line("intake_go", { key: "intake_go:m", group: "decide", source: "m", subject: "Inbox", count: 2, days: 1, estimate_usd: 0.2, unpriced: 1 })], FLAT_PLAN);
  const row = await screen.findByRole("region", { name: "Waiting for you to start it" });
  // The accounts are read after the line is drawn; until they say every account is a flat plan, the rest's price is unknown.
  await waitFor(() => expect(row).toHaveTextContent("About $0.20 for the priced work. The rest uses your plan's allowance. Nothing is spent until you press Start."));
});

const unpricedRuns = () => line("catch_up_go", { key: "catch_up_go", group: "decide", count: 1, estimate_usd: null, unpriced: 1 });

test("catch-up runs with no price say the price is unknown", async () => {
  show([unpricedRuns()], PAY_PER_USE);
  const row = await screen.findByRole("region", { name: "Waiting for you to start it" });
  expect(row).toHaveTextContent("Learn from 1 kind of earlier correction. Price unknown.");
  expect(row).not.toHaveTextContent("allowance");
});

test("catch-up runs with no price say they use the plan's allowance only on a flat plan", async () => {
  show([unpricedRuns()], FLAT_PLAN);
  const row = await screen.findByRole("region", { name: "Waiting for you to start it" });
  await waitFor(() => expect(row).toHaveTextContent("Learn from 1 kind of earlier correction. It uses your plan's allowance."));
});

test("a kind of file that isn't being read is one line with its kind and why, and no button", async () => {
  show([line("extractor", { key: "extractor:pdf", file_kind: "pdf", text: "the PDF is locked with a password" })]);
  const row = await screen.findByRole("region", { name: "Reading files" });
  expect(row).toHaveTextContent("Reading PDFs isn't working: the PDF is locked with a password");
  expect(row).toHaveTextContent("This notice clears after one is read successfully.");
  expect(within(row).queryByRole("button")).toBeNull();
});

test("a file that couldn't be read is named with its reason, opens, and is put away with undo", async () => {
  const calls: unknown[] = [];
  show([line("extractor", { key: "extractor:file:a", subject: "receipt.pdf", file: "FILE-7", file_kind: "pdf", unread: ["a"], text: "the PDF has no text in it" })], {
    "POST files/unread/put-away": (body: unknown) => (calls.push(["away", body]), { ok: "1" }),
    "POST files/unread/put-back": (body: unknown) => (calls.push(["back", body]), { ok: "1" }),
  });
  const row = await screen.findByRole("region", { name: "Reading files" });
  expect(row).toHaveTextContent("Look at receipt.pdf yourself: the PDF has no text in it");
  expect(row).not.toHaveTextContent("isn't working");
  expect(within(row).getByRole("link", { name: "Open receipt.pdf" })).toHaveAttribute("href", "api/files/FILE-7/content");
  await userEvent.click(within(row).getByRole("button", { name: "More actions for receipt.pdf" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "Put away" }));
  await userEvent.click(await screen.findByRole("button", { name: /undo/i }));
  await waitFor(() => expect(calls).toEqual([["away", { files: ["a"] }], ["back", { files: ["a"] }]]));
});

test("unread files past the ones named are one line with how many, put away together", async () => {
  const calls: unknown[] = [];
  show([line("extractor", { key: "extractor:files", count: 9, unread: ["b", "c"] })], {
    "POST files/unread/put-away": (body: unknown) => (calls.push(body), { ok: "2" }),
  });
  const row = await screen.findByRole("region", { name: "Reading files" });
  expect(row).toHaveTextContent("9 more files couldn't be read");
  await userEvent.click(within(row).getByRole("button", { name: "Put away" }));
  await waitFor(() => expect(calls).toEqual([{ files: ["b", "c"] }]));
});

test("a kind of file an add-on named itself is shown as the add-on called it", async () => {
  show([line("extractor", { key: "extractor:Drawings", file_kind: "Drawings", text: "it stopped" })]);
  expect(await screen.findByRole("region", { name: "Reading files" })).toHaveTextContent("Reading Drawings isn't working: it stopped");
});

const borrow = (over: Partial<S["QueueLineView"]> = {}) =>
  line("borrow", {
    key: "borrow:routine",
    group: "decide",
    account: "second",
    model: "default",
    tier: "routine",
    text: "main",
    until: `${todayOn(new Date())}T15:30:00-05:00`,
    count: 2,
    estimate_usd: 0.31,
    ...over,
  });

test("borrowing another kind of work's account is a question with the account, the reset time and the estimate", async () => {
  show([borrow()]);
  const row = await screen.findByRole("region", { name: "Account choice" });
  expect(row).toHaveTextContent(/Use second for everyday work until main's limit resets at 3:30\s?PM\?/);
  expect(row).toHaveTextContent("Process 2 waiting items for About $0.31 total, only after you approve.");
  expect(row.textContent).not.toMatch(/tier|fallback/i);
});

test("an account with no price says it would use the plan's allowance", async () => {
  show([borrow({ estimate_usd: null, unpriced: 2, count: 1, tier: "other-kind" })]);
  const row = await screen.findByRole("region", { name: "Account choice" });
  expect(row).toHaveTextContent("for this kind of work until main's limit resets");
  expect(row).toHaveTextContent("Process 1 waiting item using this account's allowance, only after you approve.");
});

test("yes sends the answer with the account the question offered, and nothing is sent before the click", async () => {
  const user = userEvent.setup();
  let answered = false;
  const calls = show([], {
    "GET today/queue": () => (answered ? [] : [borrow()]),
    "POST ai/borrow": () => {
      answered = true;
      return { released: 2 };
    },
  }).calls;
  const row = await screen.findByRole("region", { name: "Account choice" });
  expect(calls.some((c) => c.route === "POST ai/borrow")).toBe(false);
  await user.click(within(row).getByRole("button", { name: "Use second for everyday work until the limit resets" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST ai/borrow")).toHaveLength(1));
  expect(calls.find((c) => c.route === "POST ai/borrow")?.body).toEqual({ tier: "routine", account: "second", model: "default", use: true });
  expect(await screen.findByText(/second is doing the waiting work until/)).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("region", { name: "Account choice" })).toBeNull());
});

test("no keeps the work waiting and sends the answer as a no", async () => {
  const user = userEvent.setup();
  let answered = false;
  const calls = show([], {
    "GET today/queue": () => (answered ? [] : [borrow()]),
    "POST ai/borrow": () => {
      answered = true;
      return { released: 0 };
    },
  }).calls;
  const row = await screen.findByRole("region", { name: "Account choice" });
  await user.click(within(row).getByRole("button", { name: "No, wait" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/borrow")?.body).toEqual({ tier: "routine", account: "second", model: "default", use: false }));
  expect(await screen.findByText("Work is waiting for main.")).toBeInTheDocument();
});

const credential = (over: Partial<S["QueueLineView"]> = {}) =>
  line("credential", {
    key: "credential:account:main",
    credential_kind: "account",
    credential_name: "main",
    due: "2027-01-31",
    waiting_days: 5,
    places: ["the AI account main", "the AI account backup", "the key that locks the backups"],
    ...over,
  });

test("a key about to end is a line that starts with renewing it and names every other place it is used", async () => {
  const user = userEvent.setup();
  const { onOpenAiAccounts } = show([credential()]);
  const row = await screen.findByRole("region", { name: "Access key ending" });
  expect(row).toHaveTextContent(/Replace the access key for the AI account main before .*31/);
  expect(row).toHaveTextContent("Replace this access key everywhere it is used:");
  const places = within(row).getAllByRole("listitem").map((i) => i.textContent);
  expect(places).toEqual(["the AI account backup", "the key that locks the backups"]);
  await user.click(within(row).getByRole("button", { name: "Open AI accounts" }));
  expect(onOpenAiAccounts).toHaveBeenCalledTimes(1);
});

test("a key used in one place only says so, and one that has already ended says when it stopped", async () => {
  show([credential({ places: ["the AI account main"], waiting_days: -2 })]);
  const row = await screen.findByRole("region", { name: "Access key ending" });
  expect(row).toHaveTextContent(/Replace the access key for the AI account main: it expired on .*31/);
  expect(row).toHaveTextContent("This access key isn't used elsewhere.");
  expect(within(row).queryAllByRole("listitem")).toHaveLength(0);
});

test("a sign-in about to end offers to sign in again, and names what reads through it", async () => {
  const user = userEvent.setup();
  const assign = vi.fn();
  // The app's own window must never navigate to a service: only the opened window's address is set.
  vi.stubGlobal("location", {
    ...window.location,
    assign: () => {
      throw new Error("The app's window went to a service");
    },
  });
  vi.stubGlobal("open", () => ({
    closed: false,
    close: () => undefined,
    location: {
      set href(value: string) {
        assign(value);
      },
    },
  }));
  const calls = show(
    [credential({ key: "credential:sign_in:p/s", credential_kind: "sign_in", credential_name: "p/s", credential_account: "pat@example.com", places: ["the Mail sign-in", "Inbox"] })],
    { "POST sign-ins/p/s/start": () => ({ url: "about:blank#signin" }) },
  ).calls;
  const row = await screen.findByRole("region", { name: "Sign-in ending" });
  expect(row).toHaveTextContent(/Sign in again before .*31, 2027 so these keep working:/);
  expect(row).not.toHaveTextContent("Replace this access key");
  expect(row).not.toHaveTextContent("the source");
  expect(row).toHaveTextContent(/Sign in again to renew the Mail sign-in before .*31/);
  expect(within(row).getAllByRole("listitem").map((i) => i.textContent)).toEqual(["Inbox"]);
  await user.click(within(row).getByRole("button", { name: "Sign in again" }));
  await waitFor(() => expect(assign).toHaveBeenCalledWith("about:blank#signin"));
  // The line signs in again as the account whose sign-in is ending, so what that account had (sending) is asked again.
  expect(calls.some((c) => c.route === "POST sign-ins/p/s/start?account=pat%40example.com")).toBe(true);
});

const switchFailed = (over: Partial<S["QueueLineView"]> = {}) =>
  line("switch_failed", { key: "switch_failed:routine", account: "second", text: "first", tier: "routine", count: 2, names: ["A date in a pasted thread", "A reply that closes one question"], ...over });

test("a failed switch check names the new and the earlier account, what didn't come out right, and the two ways forward", async () => {
  show([switchFailed()]);
  const row = await screen.findByRole("region", { name: "Review account change" });
  expect(row).toHaveTextContent("Switch second back, or keep it, for everyday work");
  expect(row).toHaveTextContent("The account-change test found 2 failed cases. First:");
  expect(within(row).getAllByRole("listitem").map((i) => i.textContent)).toEqual(["A date in a pasted thread", "A reply that closes one question"]);
  expect(within(row).getAllByRole("button").map((b) => b.textContent)).toEqual(["Switch back", "Keep it"]);
});

test("Switch back puts the earlier choice back with the current settings and the line goes", async () => {
  const user = userEvent.setup();
  let lines = [switchFailed()];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "POST ai/switch/routine/back": () => {
      lines = [];
      return { changes: [], fingerprint: "fp-2", needs_restart: false };
    },
  });
  await user.click(within(await screen.findByRole("region", { name: "Review account change" })).getByRole("button", { name: "Switch everyday work back to first" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/switch/routine/back")?.body).toEqual({ fingerprint: "fp-1" }));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Review account change" })).toBeNull());
  expect(await screen.findByText("everyday work is back with first.")).toBeInTheDocument();
});

test("Switch back on a failed switch shows an Undo toast, and Undo puts the switch back (S-1479)", async () => {
  const user = userEvent.setup();
  const { calls } = show([switchFailed()], {
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "POST ai/switch/routine/back": () => ({ changes: [{ key: "ai.tiers.routine.use", before: "second/quick", after: "first/quick", was_default: false, is_default: false }], fingerprint: "fp-2", needs_restart: false }),
    "POST settings": () => ({ changes: [], fingerprint: "fp-3", needs_restart: false }),
  });
  await user.click(within(await screen.findByRole("region", { name: "Review account change" })).getByRole("button", { name: "Switch everyday work back to first" }));
  expect(await screen.findByText("everyday work is back with first.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST settings")?.body).toEqual({ changes: { "ai.tiers.routine.use": "second/quick" }, reset: [], fingerprint: "fp-2" }));
});

test("Keep it leaves the switch and the line goes", async () => {
  const user = userEvent.setup();
  let lines = [switchFailed({ count: 1, names: ["A date in a pasted thread"] })];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "POST ai/switch/routine/keep": () => {
      lines = [];
      return { ok: "routine" };
    },
  });
  const row = await screen.findByRole("region", { name: "Review account change" });
  expect(row).toHaveTextContent("The account-change test found 1 failed case:");
  await user.click(within(row).getByRole("button", { name: "Keep second for everyday work" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/switch/routine/keep")).toBe(true));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Review account change" })).toBeNull());
});

test("a check that couldn't finish says so and names no cases", async () => {
  show([switchFailed({ count: 0, names: [], check_failed: true })]);
  const row = await screen.findByRole("region", { name: "Review account change" });
  expect(row).toHaveTextContent("The test couldn't finish. The new account's performance is unknown.");
  expect(within(row).queryAllByRole("listitem")).toHaveLength(0);
});

const identityLine = (over: Partial<S["QueueLineView"]> = {}) =>
  line("identity", { key: "identity:second", group: "decide", account: "second", text: "sam@example.com", subject: "alex@example.com", state: "changed", ...over });

test("a changed sign-in says which account now runs as whom and offers Sign in again and Keep it", async () => {
  const { onOpenAiAccounts } = show([identityLine()]);
  const row = await screen.findByRole("region", { name: "Check a sign-in" });
  expect(row).toHaveTextContent("The second agent now runs as sam@example.com: keep it or sign in again?");
  expect(row).toHaveTextContent("Anything above open material waits until you answer.");
  expect(within(row).getAllByRole("button").map((b) => b.textContent)).toEqual(["Sign in again", "Keep it"]);
  await userEvent.setup().click(within(row).getByRole("button", { name: "Sign in again for second" }));
  expect(onOpenAiAccounts).toHaveBeenCalled();
});

test("Keep it records the new sign-in for the account, says so, and the line goes", async () => {
  const user = userEvent.setup();
  let lines = [identityLine()];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "POST ai/accounts/second/identity/keep": () => {
      lines = [];
      return { ok: "second" };
    },
  });
  const row = await screen.findByRole("region", { name: "Check a sign-in" });
  await user.click(within(row).getByRole("button", { name: "Keep sam@example.com for second" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/accounts/second/identity/keep")).toBe(true));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Check a sign-in" })).toBeNull());
  expect(await screen.findByText(wholeText("second now runs as sam@example.com."))).toBeInTheDocument();
});

test("work above the levels a sign-in is set for says so, with how much waits, and opens the account", async () => {
  const { onOpenAiAccounts } = show([identityLine({ key: "identity:second:level", state: "level", subject: null, count: 2, names: ["restricted"] })]);
  const row = await screen.findByRole("region", { name: "Check a sign-in" });
  expect(row).toHaveTextContent("The second agent runs as sam@example.com, which isn't set for private material");
  expect(row).toHaveTextContent("2 pieces of work wait.");
  expect(within(row).getAllByRole("button").map((b) => b.textContent)).toEqual(["Open the account"]);
  await userEvent.setup().click(within(row).getByRole("button", { name: "Open second" }));
  expect(onOpenAiAccounts).toHaveBeenCalled();
});

test("a paused account and a check are named as the person named the account, and the answer still goes to its id", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET today/queue": () => [paused({ account: "acct-1" }), line("account_check", { key: "check", account: "acct-2", tier: "routine", model: "default", group: "risk" })],
    "GET status": () => statusFixture(),
    "GET runtime-config": () => ({ instance: null }),
    "GET ai/accounts": () => [
      { name: "acct-1", label: "Main account", kind: null, adapter: "x", models: {}, used_for: [], backup_for: [], has_key: true, key_state: "saved", key_ending: false, spent_today_usd: 0, equivalent_today_usd: 0 },
      { name: "acct-2", label: "Second account", kind: null, adapter: "x", models: {}, used_for: [], backup_for: [], has_key: true, key_state: "saved", key_ending: false, spent_today_usd: 0, equivalent_today_usd: 0 },
    ],
    "GET ai/endpoints": () => [],
    "POST ai/accounts/acct-2/test?tier=routine&model=default": () => [{ tier: "account", account: "acct-2", main: true, ok: true, detail: "answered" }],
  });
  renderApp(
    <RestartProvider hellos={1}>
      <HeldLines onOpenAiAccounts={() => undefined} onOpenHandover={() => undefined} />
    </RestartProvider>,
  );
  const pausedRow = await screen.findByRole("region", { name: "Paused account" });
  await waitFor(() => expect(pausedRow).toHaveTextContent("Main account's limit resets"));
  expect(pausedRow).not.toHaveTextContent("acct-1");
  const check = await screen.findByRole("region", { name: "Check an account" });
  expect(check).toHaveTextContent("Check Second account before it stands in for everyday work");
  await user.click(within(check).getByRole("button", { name: /Check Second account/ }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/accounts/acct-2/test?tier=routine&model=default")).toBe(true));
});

const unreadSource = (over: Partial<S["QueueLineView"]> = {}) =>
  line("source_unread", {
    key: "source_unread:work-mail",
    source: "work-mail",
    subject: "Work mail",
    problem_kind: "auth",
    text: "The sign-in was withdrawn. Sign in to it again, then it is read on its next turn.",
    waiting_since: `${addDays(todayOn(new Date()), -1)}T18:00:00-05:00`,
    ...over,
  });

test("a source that couldn't be read for too long is a line that starts with what to do, says since when and opens Connections", async () => {
  const user = userEvent.setup();
  const { onOpenSources } = show([unreadSource()]);
  const row = await screen.findByRole("region", { name: "Connection not read" });
  expect(row).toHaveTextContent(/^Sign in to Work mail again: not read since yesterday.*Connection not read/);
  expect(row).toHaveTextContent("The sign-in was withdrawn. Sign in to it again, then it is read on its next turn.");
  await user.click(within(row).getByRole("button", { name: "Open Connections" }));
  expect(onOpenSources).toHaveBeenCalledTimes(1);
});

test("a source whose own data is old says how old, never when it was last read or that nothing is new", async () => {
  show([unreadSource({ problem_kind: "old_data", days_old: 49, text: "The copy it reads was made before its normal refresh." })]);
  const row = await screen.findByRole("region", { name: "Connection not read" });
  expect(row).toHaveTextContent("Work mail's data is 49 days old");
  expect(row).not.toHaveTextContent(/not read since|nothing new/i);
});

test("a failing account is a state row: the warning edge, an icon and the words, never the color alone", async () => {
  show([unreadSource()]);
  const row = await screen.findByRole("region", { name: "Connection not read" });
  expect(row).toHaveAttribute("data-state", "warn");
  const mark = row.querySelector("[data-state-mark]");
  expect(mark).toHaveAttribute("data-tone", "warn");
  expect(mark).toHaveTextContent("Connection not read");
  expect(mark?.querySelector("svg")).not.toBeNull();
});

test("a source line for a kind of failure with no verb of its own still starts with one", async () => {
  show([unreadSource({ problem_kind: "outage" })]);
  expect(await screen.findByRole("region", { name: "Connection not read" })).toHaveTextContent(/Check Work mail: not read since/);
});

test("a failing account's line never says its address, only its connection's wording", async () => {
  show([unreadSource({ subject: "robin.hart@example.com", count: 2 })], {
    "GET watch": () => [{ id: "work-mail", label: "Work mail", connector: "k", connector_label: "Example mail", account: "robin.hart@example.com", enabled: true, reads: ["mail"], every_minutes: 10, items: 0, failures: 0, problem: null }],
  });
  const row = await screen.findByRole("region", { name: "Connection not read" });
  await waitFor(() => expect(row).toHaveTextContent(/^Sign in to Example mail again/));
  expect(row).not.toHaveTextContent(/robin|@/);
});

const workAccess = (over: Partial<S["QueueLineView"]> = {}) => line("work_access", { key: "work_access:second", group: "decide", account: "second", ...over });

test("an account the person said Not now about is a line that starts with Let, names it and has one button, Allow", async () => {
  show([workAccess()]);
  const row = await screen.findByRole("region", { name: "Access" });
  expect(row).toHaveTextContent("Let second read your mail, notes and calendar, including private ones");
  expect(within(row).getAllByRole("button").map((b) => b.textContent)).toEqual(["Allow"]);
  expect(within(row).getByRole("button", { name: "Allow second to read your mail, notes and calendar, including private ones" })).toBeInTheDocument();
});

test("Allow gives the yes with the current settings, says so, the line goes and Undo puts the answer back", async () => {
  const user = userEvent.setup();
  let lines = [workAccess()];
  const changes = [
    { key: "ai.providers.second.allowed_data", before: ["open"], after: ["open", "internal"], was_default: false, is_default: false },
    { key: "ai.providers.second.work_data", before: "not_now", after: "", was_default: false, is_default: true },
  ];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "POST ai/accounts/second/allow-work": () => {
      lines = [];
      return { changes, fingerprint: "fp-2", needs_restart: false };
    },
    "POST settings": () => {
      lines = [workAccess()];
      return { changes: [], fingerprint: "fp-3", needs_restart: false };
    },
  });
  const row = await screen.findByRole("region", { name: "Access" });
  await user.click(within(row).getByRole("button", { name: "Allow second to read your mail, notes and calendar, including private ones" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/second/allow-work")?.body).toEqual({ fingerprint: "fp-1" }));
  expect(await screen.findByText("second can now read your mail, notes and calendar, including private ones.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("region", { name: "Access" })).toBeNull());
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST settings")?.body).toEqual({
      changes: { "ai.providers.second.allowed_data": ["open"], "ai.providers.second.work_data": "not_now" },
      reset: [],
      fingerprint: "fp-2",
    }),
  );
  expect(await screen.findByRole("region", { name: "Access" })).toBeInTheDocument();
});

// ---- the lines about accounts' models and connections --------------------------------------------------------------

const accountMove = (over: Partial<S["QueueLineView"]> = {}) =>
  line("account_move", { key: "account_move:main", group: "decide", account: "main", subject: "Service", ...over });
const readback = (over: Partial<S["AiMoveReadback"]> = {}): S["AiMoveReadback"] => ({
  account: "main", service: "Service", key_ending: "wxyz", key_known: true, key_differs: false, address: "api.example.com", address_was: "api.example.com", address_differs: false, ...over,
});

test("an account that could move offers Move and Not now, and Move shows what the new connection signs in as before anything runs", async () => {
  const user = userEvent.setup();
  const { calls } = show([accountMove()], { "GET ai/accounts/main/move": () => readback() });
  const row = await screen.findByRole("region", { name: "Account connection" });
  expect(row).toHaveTextContent("Move main to its service's own connection");
  expect(within(row).getAllByRole("button").map((b) => b.textContent)).toEqual(["Move", "Not now"]);
  expect(calls.some((c) => c.route.startsWith("GET ai/accounts/main/move"))).toBe(false);
  await user.click(within(row).getByRole("button", { name: "Move main to its service's own connection" }));
  const list = await within(row).findByRole("list", { name: "What the new connection would sign in as" });
  expect(within(list).getAllByRole("listitem").map((i) => i.textContent)).toEqual(["The same key, ending wxyz", "The same address, api.example.com", "The same account name, main"]);
  expect(calls.some((c) => c.route === "POST ai/accounts/main/move")).toBe(false);
  expect(within(row).getAllByRole("button").map((b) => b.textContent)).toEqual(["Check and move", "Not yet"]);
});

test("the read-back says plainly when the key or the address would differ, or the key can't be read", async () => {
  const user = userEvent.setup();
  const body = readback({ key_differs: true, key_ending: "abcd", address_differs: true, address: "new.example.com", address_was: "old.example.com" });
  show([accountMove()], { "GET ai/accounts/main/move": () => body });
  const row = await screen.findByRole("region", { name: "Account connection" });
  await user.click(within(row).getByRole("button", { name: /^Move main/ }));
  const items = async () => (await within(row).findAllByRole("listitem")).map((i) => i.textContent);
  expect(await items()).toEqual(["Not the key main uses now: a different one, ending abcd", "The address new.example.com, not old.example.com", "The same account name, main"]);
});

test("a key that can't be read is said so, and a key too short to show shows none of itself", async () => {
  const user = userEvent.setup();
  show([accountMove()], { "GET ai/accounts/main/move": () => readback({ key_known: false, key_ending: "" }) });
  const row = await screen.findByRole("region", { name: "Account connection" });
  await user.click(within(row).getByRole("button", { name: /^Move main/ }));
  expect((await within(row).findAllByRole("listitem"))[0]).toHaveTextContent("A key that can't be read right now");
});

test("the yes runs the check and a passed one moves the account, with Undo", async () => {
  const user = userEvent.setup();
  let lines = [accountMove()];
  const changes = [{ key: "ai.providers.main.adapter", before: "generic", after: "own", was_default: false, is_default: false }];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "GET ai/accounts/main/move": () => readback(),
    "POST ai/accounts/main/move": () => {
      lines = [];
      return { moved: true, saved: { changes, fingerprint: "fp-2", needs_restart: false } };
    },
    "POST settings": () => {
      lines = [accountMove()];
      return { changes: [], fingerprint: "fp-3", needs_restart: false };
    },
  });
  const row = await screen.findByRole("region", { name: "Account connection" });
  await user.click(within(row).getByRole("button", { name: /^Move main/ }));
  await user.click(await within(row).findByRole("button", { name: "Check main on the new connection and move it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/main/move")?.body).toEqual({ fingerprint: "fp-1" }));
  expect(await screen.findByText("main now uses its service's own connection.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("region", { name: "Account connection" })).toBeNull());
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST settings")?.body).toEqual({ changes: { "ai.providers.main.adapter": "generic" }, reset: [], fingerprint: "fp-2" }));
  expect(await screen.findByRole("region", { name: "Account connection" })).toBeInTheDocument();
});

test("a failed check leaves the account as it was, says why, and the line stays", async () => {
  const user = userEvent.setup();
  show([accountMove()], {
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "GET ai/accounts/main/move": () => readback(),
    "POST ai/accounts/main/move": () => ({ moved: false, detail: "the service didn't accept the key", saved: null }),
  });
  const row = await screen.findByRole("region", { name: "Account connection" });
  await user.click(within(row).getByRole("button", { name: /^Move main/ }));
  await user.click(await within(row).findByRole("button", { name: /^Check main/ }));
  expect(await within(row).findByRole("status")).toHaveTextContent("main stays as it was. The check said: the service didn't accept the key");
  expect(within(row).getByRole("button", { name: /^Check main/ })).toBeEnabled();
});

test("Not now puts the move off and the line goes", async () => {
  const user = userEvent.setup();
  let lines = [accountMove()];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "POST ai/accounts/main/move/not-now": () => {
      lines = [];
      return { ok: "main" };
    },
  });
  await user.click(within(await screen.findByRole("region", { name: "Account connection" })).getByRole("button", { name: "Don't move main now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/accounts/main/move/not-now")).toBe(true));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Account connection" })).toBeNull());
});

const modelWatch = (over: Partial<S["QueueLineView"]> = {}) =>
  line("model_watch", { key: "model_watch:main:newer", group: "decide", account: "main", state: "newer", names: ["routine"], candidates: { routine: "model-new" }, reason: "asks", usd_per_day: -0.4, ...over });
const accountsWith = () => [
  { name: "main", label: "", kind: null, adapter: "x", models: { default: "model-old", harder: "model-big" }, used_for: [], backup_for: [], has_key: true, key_state: "saved", key_ending: false, spent_today_usd: 0, equivalent_today_usd: 0 },
];

test.each([
  [{ reason: "asks", usd_per_day: -0.4 }, "It would cost about $0.40 a day less at your current use."],
  [{ reason: "asks", usd_per_day: 0 }, "It would cost about the same at your current use."],
  [{ reason: "costs_more", usd_per_day: 1.25 }, "It costs about $1.25 a day more at your current use, so it isn't switched to on its own."],
  [{ reason: "price_unknown", usd_per_day: null }, "Its price isn't known yet, so it isn't switched to on its own."],
  [{ reason: "check_failed", count: 2 }, "Its check found 2 cases that didn't come out right, so it wasn't switched to."],
  [{ reason: "check_failed", check_failed: true }, "Its check couldn't finish, so it wasn't switched to."],
  [{ reason: "check_cost", estimate_usd: 5 }, "Its check costs about $5.00, which is above the amount you asked to be asked about. Switch to go ahead."],
])("a newer model says what it would change in cost and why it isn't switched to on its own (%j)", async (over, sub) => {
  show([modelWatch(over as Partial<S["QueueLineView"]>)], { "GET ai/accounts": accountsWith, "GET ai/endpoints": () => [] });
  const row = await screen.findByRole("region", { name: "Newer model" });
  expect(row).toHaveTextContent("Look at a newer model for everyday work");
  expect(row).toHaveTextContent(sub);
  expect(row).not.toHaveTextContent("model-new");
  expect(within(row).getAllByRole("button").map((b) => b.textContent).filter(Boolean)).toEqual(["Switch", "Not now"]);
});

test("a newer model's menu has the always choice: it saves the setting that lets later ones switch without asking, then switches this one", async () => {
  const user = userEvent.setup();
  let lines = [modelWatch()];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "GET ai/accounts": accountsWith,
    "GET ai/endpoints": () => [],
    "POST settings": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }),
    "POST ai/accounts/main/switch-check": () => {
      lines = [];
      return { saved: { changes: [], fingerprint: "fp-3", needs_restart: false }, checking: true };
    },
  });
  const row = await screen.findByRole("region", { name: "Newer model" });
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
  await user.click(within(row).getByRole("button", { name: "More actions for the newer model" }));
  await user.click(await screen.findByRole("menuitem", { name: /Always switch to newer models after a check/ }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST settings")?.body).toEqual({ changes: { "ai.models.follow_newest": true }, fingerprint: "fp-1" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/accounts/main/switch-check")).toBe(true));
});

test("Switch goes through the settings' own switch with its check, for every tier the line names, and nothing is sent before it", async () => {
  const user = userEvent.setup();
  let lines = [modelWatch({ names: ["routine", "deep"], candidates: { routine: "model-new", deep: "model-big" } })];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "GET ai/accounts": accountsWith,
    "GET ai/endpoints": () => [],
    "POST ai/accounts/main/switch-check": () => {
      lines = [];
      return { saved: { changes: [], fingerprint: "fp-2", needs_restart: false }, checking: true };
    },
  });
  const row = await screen.findByRole("region", { name: "Newer model" });
  expect(row).toHaveTextContent("everyday work and harder work");
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
  await user.click(await within(row).findByRole("button", { name: "Switch everyday work and harder work to the newer model" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST ai/accounts/main/switch-check")?.body).toEqual({
      fingerprint: "fp-1",
      models: { default: "model-old", harder: "model-big", "model-new": "model-new" },
      use: { routine: "model-new", deep: "harder" },
      confirmed: false,
    }),
  );
  await waitFor(() => expect(screen.queryByRole("region", { name: "Newer model" })).toBeNull());
});

test("a switch whose check costs more than the person asked to be asked about says so on the line, and the next press is the go", async () => {
  const user = userEvent.setup();
  let lines = [modelWatch()];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "GET ai/accounts": accountsWith,
    "GET ai/endpoints": () => [],
    "POST ai/accounts/main/switch-check": (body: unknown) => {
      if (!(body as S["AiAccountChange"]).confirmed) return new Refuse(409, "This would cost about $3.00.", { "X-Cockpit-Needs": "go" });
      lines = [];
      return { saved: { changes: [], fingerprint: "fp-2", needs_restart: false }, checking: true };
    },
  });
  const row = await screen.findByRole("region", { name: "Newer model" });
  await user.click(await within(row).findByRole("button", { name: /^Switch .+ to the newer model$/ }));
  await waitFor(() => expect(row).toHaveTextContent("This would cost about $3.00. Switch to go ahead."));
  await user.click(within(row).getByRole("button", { name: /^Switch .+ to the newer model$/ }));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Newer model" })).toBeNull());
  expect(calls.filter((c) => c.route === "POST ai/accounts/main/switch-check").map((c) => (c.body as S["AiAccountChange"]).confirmed)).toEqual([false, true]);
});

test("Not now on a newer model puts it off for that kind of line", async () => {
  const user = userEvent.setup();
  let lines = [modelWatch()];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "GET ai/accounts": accountsWith,
    "GET ai/endpoints": () => [],
    "POST ai/model-watch/main/newer/not-now": () => {
      lines = [];
      return { ok: "main" };
    },
  });
  await user.click(await within(await screen.findByRole("region", { name: "Newer model" })).findByRole("button", { name: "Not now for the newer model for everyday work" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/model-watch/main/newer/not-now")).toBe(true));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Newer model" })).toBeNull());
});

test("a price rise on the current model says the increase and offers no switch", async () => {
  const user = userEvent.setup();
  let lines = [modelWatch({ key: "model_watch:main:price", state: "price", candidates: {}, reason: null, usd_per_day: 0.6 })];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "POST ai/model-watch/main/price/not-now": () => {
      lines = [];
      return { ok: "main" };
    },
  });
  const row = await screen.findByRole("region", { name: "Price change" });
  expect(row).toHaveTextContent("The model for everyday work costs more now");
  expect(row).toHaveTextContent("The same work now costs about $0.60 a day more.");
  expect(within(row).getAllByRole("button").map((b) => b.textContent)).toEqual(["Got it"]);
  await user.click(within(row).getByRole("button", { name: /^Got it/ }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/model-watch/main/price/not-now")).toBe(true));
});

const modelMoved = (over: Partial<S["QueueLineView"]> = {}) =>
  line("model_moved", { key: "model_moved:routine", group: "decide", account: "main", text: "main", tier: "routine", usd_per_day: -0.4, ...over });

test("a tier moved on its own says what moved and what it changes in cost, with Keep it and Switch back", async () => {
  show([modelMoved()]);
  const row = await screen.findByRole("region", { name: "Moved to a newer model" });
  expect(row).toHaveTextContent("everyday work moved to a newer model after its check passed");
  expect(row).toHaveTextContent("It costs about $0.40 a day less at your current use.");
  expect(row).not.toHaveTextContent("model-");
  expect(within(row).getAllByRole("button").map((b) => b.textContent)).toEqual(["Keep it", "Switch back"]);
});

test("Switch back restores the earlier model through the switch route, with Undo, and Keep it clears the line", async () => {
  const user = userEvent.setup();
  let lines = [modelMoved()];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "POST ai/switch/routine/back": () => {
      lines = [];
      return { changes: [{ key: "ai.tiers.routine.use", before: "main/new", after: "main/default", was_default: false, is_default: false }], fingerprint: "fp-2", needs_restart: false };
    },
    "POST settings": () => ({ changes: [], fingerprint: "fp-3", needs_restart: false }),
  });
  await user.click(within(await screen.findByRole("region", { name: "Moved to a newer model" })).getByRole("button", { name: "Switch everyday work back to its earlier model" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/switch/routine/back")?.body).toEqual({ fingerprint: "fp-1" }));
  expect(await screen.findByText("everyday work is back on its earlier model.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST settings")?.body).toEqual({ changes: { "ai.tiers.routine.use": "main/new" }, reset: [], fingerprint: "fp-2" }));
});

test("Keep it on a moved tier clears the line and nothing else changes", async () => {
  const user = userEvent.setup();
  let lines = [modelMoved({ usd_per_day: null })];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "POST ai/switch/routine/keep": () => {
      lines = [];
      return { ok: "routine" };
    },
  });
  const row = await screen.findByRole("region", { name: "Moved to a newer model" });
  expect(row).toHaveTextContent("It costs about the same at your current use.");
  await user.click(within(row).getByRole("button", { name: "Keep the newer model for everyday work" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/switch/routine/keep")).toBe(true));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Moved to a newer model" })).toBeNull());
  expect(calls.filter((c) => c.route.startsWith("POST")).map((c) => c.route)).toEqual(["POST ai/switch/routine/keep"]);
});

test("an add-on's tier the person hasn't mapped is a line that says what it uses meanwhile and offers the choice", async () => {
  const user = userEvent.setup();
  const { onOpenAiAccounts } = show([line("pack_tier", { key: "pack_tier:gadget/long", group: "decide", tier: "gadget/long", subject: "Long reading", text: "deep" })]);
  const row = await screen.findByRole("region", { name: "Add-on model" });
  expect(row).toHaveTextContent("Long reading uses your Harder work model until you choose one");
  expect(row).toHaveTextContent("Nothing is chosen for you.");
  expect(row).not.toHaveTextContent(/gadget\/long|tier/i);
  expect(within(row).getAllByRole("button")).toHaveLength(1);
  await user.click(within(row).getByRole("button", { name: "Choose a model" }));
  expect(onOpenAiAccounts).toHaveBeenCalledTimes(1);
});

// ---- the lines about folders ----------------------------------------------------------------------------------------

const sentFolder = (over: Partial<S["QueueLineView"]> = {}) =>
  line("sent_folder", { key: "sent_folder:mail", group: "decide", source: "mail", subject: "Project mail", ...over });
const folderRename = (over: Partial<S["QueueLineView"]> = {}) =>
  line("folder_rename", { key: "folder_rename:backups", group: "decide", state: "backups", subject: "Backups › PM Cockpit", text: "Backups › Thimbleby", ...over });

test("a mailbox with no sent folder is a line that starts with the verb, opens where its folders are chosen and can be dismissed for good", async () => {
  const user = userEvent.setup();
  let lines = [sentFolder()];
  const { calls, onOpenSources } = show(lines, {
    "GET today/queue": () => lines,
    "POST watch/sent-folder/dismiss": () => {
      lines = [];
      return { ok: "mail" };
    },
  });
  const row = await screen.findByRole("region", { name: "Sent folder not read" });
  expect(row).toHaveTextContent("read the mail you send from Project mail, so it can track what you promised");
  await user.click(within(row).getByRole("button", { name: "Add the Sent folder for Project mail" }));
  expect(onOpenSources).toHaveBeenCalledTimes(1);
  await user.click(within(row).getByRole("button", { name: "More actions for the Sent folder" }));
  await user.click(await screen.findByRole("menuitem", { name: /Don't ask again/ }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST watch/sent-folder/dismiss")).toBe(true));
  expect(await screen.findByText("Okay. You won't be asked about the Sent folder for Project mail again.")).toBeInTheDocument();
});

test("mailboxes with no sent folder are one line with a count and their names, and one call dismisses them all", async () => {
  const user = userEvent.setup();
  let lines = [sentFolder({ key: "sent_folder:all", count: 3, sources: ["a", "b", "c"], names: ["First mail", "Second mail", "Third mail"], subject: undefined, source: "a" })];
  const { calls, onOpenSources } = show(lines, {
    "GET today/queue": () => lines,
    "POST watch/sent-folder/dismiss": () => {
      lines = [];
      return { ok: "a,b,c" };
    },
  });
  const rows = await screen.findAllByRole("region", { name: "Sent folder not read" });
  expect(rows).toHaveLength(1);
  expect(rows[0]).toHaveTextContent("read the mail you send from 3 mailboxes, so it can track what you promised");
  // The mailboxes are named on the line itself, not only in a tooltip.
  expect(rows[0]).toHaveTextContent("First mail, Second mail, Third mail");
  await user.click(within(rows[0]).getByRole("button", { name: "Add the Sent folder for First mail" }));
  expect(onOpenSources).toHaveBeenCalledTimes(1);
  await user.click(within(rows[0]).getByRole("button", { name: "More actions for the Sent folder" }));
  await user.click(await screen.findByRole("menuitem", { name: /Don't ask again for any of them/ }));
  await waitFor(() => expect(calls.filter((c) => c.route.endsWith("sent-folder/dismiss")).length).toBe(1));
  expect(calls.find((c) => c.route.endsWith("sent-folder/dismiss"))?.body).toEqual({ sources: ["a", "b", "c"] });
});

test("the offer to rename a folder asks in the person's words, and nothing is renamed until Rename", async () => {
  const user = userEvent.setup();
  let lines = [folderRename()];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "POST folder-offers/backups/rename": () => {
      lines = [];
      return { state: "backups", renamed: 1, saved: null };
    },
  });
  const row = await screen.findByRole("region", { name: "Name changed" });
  expect(row).toHaveTextContent("Rename the folder 'Backups › PM Cockpit' to 'Backups › Thimbleby'?");
  expect(within(row).getAllByRole("button").map((b) => b.textContent)).toEqual(["Rename", "Keep the old name"]);
  expect(calls.some((c) => c.route.startsWith("POST folder-offers"))).toBe(false);
  await user.click(within(row).getByRole("button", { name: "Rename 'Backups › PM Cockpit' to 'Backups › Thimbleby'" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST folder-offers/backups/rename")?.body).toEqual({ fingerprint: "fp-1" }));
  expect(await screen.findByText("Renamed to 'Backups › Thimbleby'.")).toBeInTheDocument();
});

test("Keep the old name ends the offer for good, with Undo, and the workspace folder says it is renamed at the next start", async () => {
  const user = userEvent.setup();
  let lines = [folderRename({ key: "folder_rename:workspace", state: "workspace", subject: "Cockpit", text: "Thimbleby" })];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "POST folder-offers/workspace/keep": () => {
      lines = [];
      return { ok: "workspace" };
    },
  });
  const row = await screen.findByRole("region", { name: "Name changed" });
  expect(row).toHaveTextContent("It is renamed the next time Thimbleby starts.");
  await user.click(within(row).getByRole("button", { name: "Keep the name 'Cockpit'" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST folder-offers/workspace/keep")).toBe(true));
  expect(await screen.findByText("Okay. The folder keeps the name 'Cockpit', and you won't be asked again.")).toBeInTheDocument();
});

const PAGE = "https" + "://releases.example.com/tag/v0.2.0";
const update = (over: Partial<S["QueueLineView"]> = {}) =>
  line("update", {
    key: "update:0.2.0",
    group: "decide",
    subject: "0.2.0",
    at: "2026-11-16T10:00:00Z",
    names: ["Faster start", "Fewer prompts"],
    text: PAGE,
    ...over,
  });

test("a new version is one row with what changed and three choices, Later hides it with Undo, and the page opens in the person's browser", async () => {
  const user = userEvent.setup();
  let lines = [update()];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "POST update/0.2.0/later": () => {
      lines = [];
      return { ok: "0.2.0" };
    },
    "POST update/0.2.0/later/undo": () => ({ ok: "0.2.0" }),
  });
  const row = await screen.findByRole("region", { name: "New version" });
  expect(row).toHaveTextContent("Thimbleby 0.2.0 is ready");
  expect(row).toHaveTextContent("Faster start");
  expect(row).toHaveTextContent("Fewer prompts");
  expect(within(row).getByRole("button", { name: "Update Thimbleby to 0.2.0 and restart" })).toBeInTheDocument();
  const link = within(row).getByRole("link", { name: /Everything that changed in 0.2.0/ });
  expect(link).toHaveAttribute("href", PAGE);
  expect(link).toHaveAttribute("target", "_blank");
  expect(link).toHaveAccessibleName(/releases\.example\.com/);
  await user.click(within(row).getByRole("button", { name: "Put off 0.2.0 until a newer version" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST update/0.2.0/later")).toBe(true));
  expect(await screen.findByText(/won't be offered again/)).toBeInTheDocument();
});

test("a new version whose release has no page offers no link, and Update and restart asks the app to update", async () => {
  const user = userEvent.setup();
  const { calls } = show([update({ text: undefined })], { "POST update/0.2.0/install": () => ({ ok: "0.2.0" }) });
  const row = await screen.findByRole("region", { name: "New version" });
  expect(within(row).queryByRole("link")).toBeNull();
  await user.click(within(row).getByRole("button", { name: "Update Thimbleby to 0.2.0 and restart" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST update/0.2.0/install")).toBe(true));
});

test("a new version signed with a key added in Settings says so on its row", async () => {
  show([update({ reason: "other_key" })]);
  const row = await screen.findByRole("region", { name: "New version" });
  expect(row).toHaveTextContent("Signed with a key added in Settings, not the one built into Thimbleby. Install it only if you added that key.");
});

test("an early version says what it is on its row, and where to turn those off", async () => {
  show([update({ subject: "0.3.0b1", reason: "early" })]);
  const row = await screen.findByRole("region", { name: "New version" });
  expect(row).toHaveTextContent("An early version: it may have faults. Get early versions in Settings turns these off.");
});

test("an update the app cannot make itself offers no install, only Later and the page", async () => {
  show([update({ state: "manual" })]);
  const row = await screen.findByRole("region", { name: "New version" });
  expect(within(row).queryByRole("button", { name: /and restart/ })).toBeNull();
  expect(within(row).getByRole("button", { name: "Put off 0.2.0 until a newer version" })).toBeInTheDocument();
  expect(within(row).getByRole("link", { name: /Everything that changed in 0.2.0/ })).toHaveAttribute("href", PAGE);
});

test("a finished update is one row that says the version, what changed and links the page, and Got it removes it", async () => {
  const user = userEvent.setup();
  let lines = [line("updated", { key: "updated:0.2.0", group: "review", subject: "0.2.0", names: ["Faster start"], text: PAGE })];
  const { calls } = show(lines, {
    "GET today/queue": () => lines,
    "POST update/updated/seen": () => {
      lines = [];
      return { ok: "updated" };
    },
  });
  const row = await screen.findByRole("region", { name: "Updated" });
  expect(row).toHaveTextContent("Updated to 0.2.0");
  expect(row).toHaveTextContent("Faster start");
  expect(within(row).getByRole("link", { name: /What's new in 0.2.0/ })).toHaveAttribute("href", PAGE);
  await user.click(within(row).getByRole("button", { name: "Got it: updated to 0.2.0" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST update/updated/seen")).toBe(true));
});

test("a finished update with highlights has What's new open them in the app, not the web page, and Got it beside it", async () => {
  const user = userEvent.setup();
  const asked = vi.fn();
  const stop = onWhatsNewRequest(asked);
  show([line("updated", { key: "updated:0.2.0", group: "review", subject: "0.2.0", state: "highlights", names: ["Faster start"], text: PAGE })]);
  const row = await screen.findByRole("region", { name: "Updated" });
  expect(within(row).queryByRole("link")).toBeNull();
  await user.click(within(row).getByRole("button", { name: "What's new in 0.2.0" }));
  expect(asked).toHaveBeenCalledTimes(1);
  expect(within(row).getByRole("button", { name: "Got it: updated to 0.2.0" })).toBeInTheDocument();
  stop();
});

test("a line that says work has stopped, or is at risk, is a warning; news and an offer are not", () => {
  for (const kind of ["restart", "stuck", "paused", "offline", "failing_step", "source_unread"] as const) expect(isWarning(line(kind)), kind).toBe(true);
  for (const kind of ["update", "updated", "addon_update", "model_watch", "question"] as const) expect(isWarning(line(kind)), kind).toBe(false);
  expect(isWarning(line("backup", { group: "risk" }))).toBe(true);
  expect(isWarning(line("backup", { group: "setup" }))).toBe(false); // a folder for backups not picked yet
});

test("every held line has the icon of its kind in its leading slot, so none leaves the slot empty beside the others", async () => {
  show([line("restart"), paused(), line("stuck", { key: "stuck:1" })]);
  await screen.findByRole("region", { name: "Restart needed" });
  const rows = Array.from(document.querySelectorAll<HTMLElement>("[data-held-lines] [data-queue-line]"));
  expect(rows.length).toBeGreaterThanOrEqual(2);
  for (const row of rows) expect(row.querySelector(":scope > [data-row-lead] [data-icon]"), `the ${row.getAttribute("data-queue-line")} line's slot`).not.toBeNull();
});

const costGap = (over: Partial<S["QueueLineView"]> = {}) =>
  line("cost_gap", { key: "cost_gap:main", group: "decide", account: "main", count: 3, provider_usd: 14.5, app_usd: 9.25, ...over });

test("a gap between what a service charged and what the app worked out is one line with both figures, Open, and Not now in the menu", async () => {
  const user = userEvent.setup();
  let lines = [costGap()];
  const { calls, onOpenAiAccounts } = show(lines, {
    "GET today/queue": () => lines,
    "POST ai/costs/main/not-now": () => {
      lines = [];
      return { ok: "main" };
    },
  });
  const row = await screen.findByRole("region", { name: "Check a charge" });
  expect(row).toHaveTextContent("Check what main charged");
  expect(row).toHaveTextContent("Over 3 days it charged $14.50");
  expect(row).toHaveTextContent(`and ${sheet["app.name"]} worked out $9.25`);
  expect(row).not.toHaveTextContent(/[{}]/);
  expect(within(row).getAllByRole("button").map((b) => b.textContent)).toContain("Open");
  expect(within(row).queryByRole("button", { name: "Not now" })).toBeNull(); // one primary action; the other is in its menu
  await user.click(within(row).getByRole("button", { name: "Open what main charged" }));
  expect(onOpenAiAccounts).toHaveBeenCalledTimes(1);
  await user.click(within(row).getByRole("button", { name: "More actions for what an account charged" }));
  await user.click(await screen.findByRole("menuitem", { name: "Not now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/costs/main/not-now")).toBe(true));
});

test("one day in the gap reads in the singular", async () => {
  show([costGap({ count: 1 })]);
  expect(await screen.findByRole("region", { name: "Check a charge" })).toHaveTextContent("On 1 day it charged $14.50");
});

test.each([
  ["auth", "didn't accept the billing key"],
  ["no_key", "billing key can't be found"],
  ["provider_down", "isn't answering"],
  ["other", "can't be read for this account"],
])("a report that failed three reads in a row says why (%s) and Open goes to the account", async (state, words) => {
  const user = userEvent.setup();
  const { onOpenAiAccounts } = show([line("cost_read_failed", { key: "cost_read_failed:main", account: "main", state: state as S["QueueLineView"]["state"] })]);
  const row = await screen.findByRole("region", { name: "Check an account" });
  expect(row).toHaveTextContent("Couldn't read what main charged");
  expect(row).toHaveTextContent(words);
  await user.click(within(row).getByRole("button", { name: "Open main to fix how its charges are read" }));
  expect(onOpenAiAccounts).toHaveBeenCalledTimes(1);
});

test("work a spending limit has no room for is a Today line with the limit named, the time it lifts and a way to the accounts (H5-39)", async () => {
  const until = `${localDate(new Date())}T23:30:00+00:00`;
  const { onOpenAiAccounts } = show([line("limit", { key: "limit:day", text: "day", count: 3, until })]);
  const row = await screen.findByRole("region", { name: "Spending limit reached" });
  expect(row).toHaveTextContent("3 tasks are waiting for the budget until");
  expect(row).toHaveTextContent("Raise the limit under AI spending in Settings");
  await userEvent.setup().click(within(row).getByRole("button", { name: "Raise the limit" }));
  expect(onOpenAiAccounts).toHaveBeenCalled();
});

test("a folder that looks empty or mostly gone asks once: They were removed hands the removals in, and Wait keeps them", async () => {
  const user = userEvent.setup();
  let answered: string | null = null;
  const { calls } = show([], {
    "GET today/queue": () => (answered ? [] : [line("source_gone", { key: "source_gone:d", group: "decide", source: "d", subject: "Cloud drive", count: 6 })]),
    "POST watch/d/removals/confirm": () => {
      answered = "removed";
      return { count: 6 };
    },
    "POST watch/d/removals/wait": () => {
      answered = "wait";
      return { count: 0 };
    },
  });
  const row = await screen.findByRole("region", { name: "Files missing" });
  expect(row).toHaveTextContent("Cloud drive looks empty or mostly gone");
  expect(row).toHaveTextContent("6 files are missing. Nothing was removed");
  await user.click(within(row).getByRole("button", { name: "They were removed" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST watch/d/removals/confirm")).toHaveLength(1));
  expect(calls.filter((c) => c.route === "POST watch/d/removals/wait")).toHaveLength(0);
  await waitFor(() => expect(screen.queryByRole("region", { name: "Files missing" })).toBeNull());
});

test("a calendar that looks empty or mostly gone speaks of its events, not files", async () => {
  const user = userEvent.setup();
  const { calls } = show([line("source_gone", { key: "source_gone:c", group: "decide", source: "c", subject: "Work calendar", count: 3, file_kind: "event" })], {
    "POST watch/c/removals/wait": () => ({ count: 0 }),
  });
  const row = await screen.findByRole("region", { name: "Events missing" });
  expect(row).toHaveTextContent("Work calendar looks empty or mostly gone");
  expect(row).toHaveTextContent("3 events are missing. Nothing was called off");
  expect(row).not.toHaveTextContent(/files?\b/);
  await user.click(within(row).getByRole("button", { name: /More actions/ }));
  await user.click(await screen.findByRole("menuitem", { name: /Wait for them to come back/ }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST watch/c/removals/wait")).toHaveLength(1));
  expect(await screen.findByText("Waiting for the events of Work calendar to come back")).toBeInTheDocument();
});

test("Wait for them to come back is in the row's menu and removes nothing", async () => {
  const user = userEvent.setup();
  const { calls } = show([line("source_gone", { key: "source_gone:d", group: "decide", source: "d", subject: "Cloud drive", count: 1 })], {
    "POST watch/d/removals/wait": () => ({ count: 0 }),
  });
  const row = await screen.findByRole("region", { name: "Files missing" });
  expect(row).toHaveTextContent("1 file is missing.");
  await user.click(within(row).getByRole("button", { name: /More actions/ }));
  await user.click(await screen.findByRole("menuitem", { name: /Wait for them to come back/ }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST watch/d/removals/wait")).toHaveLength(1));
  expect(calls.filter((c) => c.route === "POST watch/d/removals/confirm")).toHaveLength(0);
});

test("outward work asked on no side asks which side, by the person's own names, and a pick drafts it on that side", async () => {
  const user = userEvent.setup();
  let said: unknown = null;
  const { calls } = show(
    [line("side_needed", { key: "side_needed:REQ-1", group: "decide", request: "REQ-1", text: "A reply to Dana about the launch", choices: ["PRJ-1", "PRJ-2"], names: ["Personal", "Day Job"] })],
    {
      "POST requests/REQ-1/pick-side": (body: unknown) => {
        said = body;
        return { changeset: "CS-1" };
      },
    },
  );
  const row = await screen.findByRole("region", { name: "Which side" });
  expect(row).toHaveTextContent("A reply to Dana about the launch: which side is this for?");
  const list = within(row).getByRole("combobox", { name: "Choose a side" });
  await user.click(list);
  expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Choose a side", "Personal", "Day Job"]);
  await user.click(screen.getByRole("option", { name: "Day Job" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST requests/REQ-1/pick-side")).toHaveLength(1));
  expect(said).toEqual({ side: "PRJ-2" });
});

test("someone on two sides whose details name no side asks which side by the person's own names, and Every side is an answer", async () => {
  const user = userEvent.setup();
  const said: unknown[] = [];
  const { calls } = show(
    [line("person_side", { key: "person_side:PER-1", group: "decide", person: "PER-1", subject: "Pat Lee", choices: ["PRJ-2", "PRJ-3"], names: ["Day Job", "Second Trade"] })],
    {
      "POST people/PER-1/facts-side": (body: unknown) => {
        said.push(body);
        return { changeset: "CS-1" };
      },
    },
  );
  const row = await screen.findByRole("region", { name: "Which side" });
  expect(row).toHaveTextContent("Pat Lee: which side are their role and details for?");
  await user.click(within(row).getByRole("combobox", { name: "Choose a side" }));
  expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Choose a side", "Day Job", "Second Trade", "Every side"]);
  await user.click(screen.getByRole("option", { name: "Every side" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST people/PER-1/facts-side")).toHaveLength(1));
  expect(said).toEqual([{ side: "all" }]);
});

test("leaving outward work with no side names no side and drafts nothing", async () => {
  const user = userEvent.setup();
  let said: unknown = null;
  show([line("side_needed", { key: "side_needed:REQ-1", group: "decide", request: "REQ-1", text: "A reply to Dana", choices: ["PRJ-1"], names: ["Personal"] })], {
    "POST requests/REQ-1/pick-side": (body: unknown) => {
      said = body;
      return { changeset: "CS-1" };
    },
  });
  const row = await screen.findByRole("region", { name: "Which side" });
  await user.click(within(row).getByRole("button", { name: /More actions/ }));
  await user.click(await screen.findByRole("menuitem", { name: /Leave it/ }));
  await waitFor(() => expect(said).toEqual({ side: null }));
});

test("a source serving an older copy says which copy and when the newer one was seen, and Use this copy from now on records it with Undo", async () => {
  const user = userEvent.setup();
  let used = false;
  const { calls } = show([], {
    "GET today/queue": () =>
      used ? [] : [line("source_older_copy", { key: "source_older_copy:s", group: "risk", source: "s", subject: "Board", at: "2026-10-12T09:00:00Z", waiting_since: "2026-10-19T09:00:00Z" })],
    "POST watch/s/accept-copy": () => {
      used = true;
      return { changeset: "CS-9" };
    },
    "POST changesets/CS-9/undo": () => {
      used = false;
      return { undone: [], refused: [] };
    },
  });
  const row = await screen.findByRole("region", { name: "Older copy" });
  expect(row).toHaveTextContent("Board is serving an older copy, made");
  expect(row).toHaveTextContent("Nothing is compared until it catches up. The newer copy was last seen");
  await user.click(within(row).getByRole("button", { name: "Use this copy from now on" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST watch/s/accept-copy")).toHaveLength(1));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST changesets/CS-9/undo")).toHaveLength(1));
});

test("a folder that expects change and got none says no new files since the day, and that syncing can't be seen from here", async () => {
  show([line("source_unread", { key: "source_unread:d", group: "risk", source: "d", subject: "Cloud drive", problem_kind: "quiet", waiting_since: "2026-10-01T09:00:00", text: "Whether the folder is still syncing can't be seen from here." })]);
  const row = await screen.findByRole("region", { name: "Connection not read" });
  expect(row).toHaveTextContent(/No new files in Cloud drive since/);
  expect(row).toHaveTextContent("still syncing can't be seen from here");
  expect(row).not.toHaveTextContent("Nothing new");
});

test("an add-on the app stopped is a line that says why, and Start again sends the person's start once", async () => {
  const user = userEvent.setup();
  const { calls } = show([line("addon_off", { key: "addon_off:journey-mail", group: "risk", subject: "journey-mail", text: "Today lines journey-mail/due failed 3 times" })], {
    "POST packs/journey-mail/start-again": () => ({ name: "journey-mail", running: true, needs_restart: false, applying: false, reason: null }),
  });
  const row = await screen.findByRole("region", { name: "Add-on stopped" });
  expect(row).toHaveTextContent("Start Journey mail again: the app stopped it after it kept failing");
  expect(row).toHaveTextContent("What happened: Today lines journey-mail/due failed 3 times");
  expect(calls.some((c) => c.route === "POST packs/journey-mail/start-again")).toBe(false);
  await user.click(within(row).getByRole("button", { name: "Start Journey mail again" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST packs/journey-mail/start-again")).toHaveLength(1));
  expect(await screen.findByText("Journey mail is running again.")).toBeInTheDocument();
});

test("an add-on's newer version is one line with Update on it, and Not now puts it off with Undo (S-2821)", async () => {
  const user = userEvent.setup();
  const ready = line("addon_update", { key: "addon_update:mail:1.1.0", group: "decide", subject: "mail", names: ["Harbor mail", "Harbor diary"], text: "1.0.0", version: "1.1.0" });
  const { calls } = show([ready], {
    "POST packs/mail/install": () => ({ name: "duo", version: "1.1.0", needs_restart: true, applying: null, libraries: [] }),
    "POST packs/mail/update/later": () => ({ ok: "mail" }),
    "POST packs/mail/update/later/undo": () => ({ ok: "mail" }),
  });
  const row = await screen.findByRole("region", { name: "Add-on update" });
  expect(row).toHaveTextContent("Update Harbor mail and Harbor diary");
  expect(row).toHaveTextContent("1.0.0 → 1.1.0");
  await user.click(within(row).getByRole("button", { name: "Leave version 1.1.0 of Harbor mail and Harbor diary for now" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST packs/mail/update/later")).toHaveLength(1));
  await user.click(await screen.findByRole("button", { name: /^Undo/ }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST packs/mail/update/later/undo")).toHaveLength(1));
  await user.click(within(row).getByRole("button", { name: "Update Harbor mail and Harbor diary to 1.1.0" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST packs/mail/install")).toHaveLength(1));
  expect(await screen.findByText("Version 1.1.0 of Harbor mail and Harbor diary is installed. It runs after a restart.")).toBeInTheDocument();
});

test("a run that wasn't closed properly offers Report a problem, never says that the app closed by itself, and Not now sets it aside", async () => {
  const opened: string[] = [];
  const ended = line("ended", { key: "ended", subject: "0.1.0 build 412 (abc123)", waiting_since: "2026-10-21T08:00:00Z" });
  const { calls } = show([ended], { "POST report/ended/seen": () => ({ ok: "seen" }) }, true, (words) => opened.push(words));
  const region = await screen.findByRole("region", { name: "Not closed properly" });
  expect(region).toHaveTextContent("the app wasn't closed properly last time");
  expect(region).toHaveTextContent("0.1.0 build 412 (abc123)");
  expect(region).not.toHaveTextContent("by itself");
  const user = userEvent.setup();
  await user.click(within(region).getByRole("button", { name: "Report a problem" }));
  expect(opened).toEqual(["The app wasn't closed properly the last time I used it."]);
  expect(calls.some((c) => c.route === "POST report/ended/seen")).toBe(false);
  await user.click(within(region).getByRole("button", { name: "More actions for the app not being closed properly" }));
  await user.click(await screen.findByRole("menuitem", { name: /Not now/ }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST report/ended/seen")).toBe(true));
});

test("background work that keeps failing names the part and offers Report a problem, never a restart, and Not now sets it aside", async () => {
  const opened: string[] = [];
  const failing = line("failing_step", { key: "failing_step", names: ["backup"], count: 1, waiting_since: "2026-10-21T08:00:00Z" });
  const { calls } = show([failing], { "POST report/failing/seen": () => ({ ok: "seen" }) }, true, (words) => opened.push(words));
  const region = await screen.findByRole("region", { name: "Keeps failing" });
  expect(region).toHaveTextContent("Report a problem: the scheduled backup keeps failing");
  expect(region).toHaveTextContent("The rest of the work goes on");
  expect(region).not.toHaveTextContent(/restart/i);
  const user = userEvent.setup();
  await user.click(within(region).getByRole("button", { name: "Report a problem" }));
  expect(opened).toEqual(["In the background, the scheduled backup keeps failing."]);
  await user.click(within(region).getByRole("button", { name: "More actions for the scheduled backup" }));
  await user.click(await screen.findByRole("menuitem", { name: /Not now/ }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST report/failing/seen")).toBe(true));
});

test.each([
  [["backup", "other", "reading"], "Report a problem: 3 parts of the background work keep failing"],
  [["a part this screen has no words for"], "Report a problem: one part of the background work keeps failing"],
])("failing parts %j are one line in plain words", async (names, title) => {
  show([line("failing_step", { key: "failing_step", names, count: names.length, waiting_since: "2026-10-21T08:00:00Z" })]);
  expect(await screen.findByRole("region", { name: "Keeps failing" })).toHaveTextContent(title);
});

test("every line about an account's models is a row with its icon, its title and its actions, as the other held lines are (S-1460)", async () => {
  show([switchFailed(), accountMove(), modelWatch(), modelWatch({ key: "model_watch:main:price", state: "price", candidates: {}, reason: null, usd_per_day: 0.6 }), modelMoved()]);
  await screen.findByRole("region", { name: "Review account change" });
  const rows = [...document.querySelectorAll("[data-queue-line]")] as HTMLElement[];
  expect(rows).toHaveLength(5);
  for (const row of rows) {
    expect(row.querySelector("[data-row-lead] svg"), row.dataset.queueLine).not.toBeNull();
    expect(row.querySelector("[data-row-title]")?.textContent, row.dataset.queueLine).not.toBe("");
    expect(within(row).getAllByRole("button").length, row.dataset.queueLine).toBeGreaterThan(0);
  }
});
