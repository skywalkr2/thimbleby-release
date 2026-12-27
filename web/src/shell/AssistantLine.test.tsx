import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { setClockZone } from "../lib/dates";
import { RestartProvider } from "../lib/restart";
import { fakeApi, renderApp, statusFixture } from "../test-utils";
import { AssistantLine } from "./AssistantLine";

// The times in these made-up answers are UTC's, and are read here on a person's clock that is UTC's too, whatever zone the computer
// running the tests is in.
beforeEach(() => setClockZone("UTC"));
afterEach(() => setClockZone(null));

const TODAY = new Date().toISOString().slice(0, 10);

function show(status: S["Status"], onOpenGuide: (step?: string) => void = () => undefined) {
  fakeApi({ "GET status": () => status, "GET runtime-config": () => ({ instance: null }) });
  renderApp(
    <RestartProvider hellos={1}>
      <AssistantLine onOpenGuide={onOpenGuide} />
    </RestartProvider>,
  );
}

const line = () => screen.findByRole("button", { name: /^Helper/ });
const lineNow = () => document.querySelector("[data-alive]") as HTMLElement;
const open = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(await line());
  return screen.getByRole("dialog", { name: "Helper" });
};

const ran = { last_run_at: `${TODAY}T09:42:00Z` };

test("fine: the line is a dot and the name, and the last task is in the popover", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { assistant: ran }));
  const button = await line();
  expect(button).toHaveTextContent(/^Helper$/);
  expect(button).toHaveAccessibleName("Helper: Working");
  expect(button).toHaveAttribute("data-tone", "ok");
  expect(button.querySelector("[data-indicator]")).not.toBeNull();
  expect(button.querySelector("svg")).toBeNull();
  const dialog = await open(user);
  expect(within(dialog.querySelector("[data-section='last']") as HTMLElement).getByText(/9:42/)).toBeInTheDocument();
  expect(within(dialog).queryByText(/Needs a look/)).toBeNull();
});

test("before the first run the popover says there are no tasks yet, and the line still reads as fine", async () => {
  const user = userEvent.setup();
  show(statusFixture());
  const button = await line();
  expect(button).toHaveAttribute("data-tone", "ok");
  const dialog = await open(user);
  expect(within(dialog.querySelector("[data-section='last']") as HTMLElement).getByText("No tasks yet.")).toBeInTheDocument();
});

test("amber: work waiting for an internet connection has its own icon, and the popover says it in words", async () => {
  const user = userEvent.setup();
  show(statusFixture({ network_wait: { count: 2, since: `${TODAY}T09:00:00+00:00` } }, { assistant: ran }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "network"));
  expect(lineNow()).toHaveAttribute("data-tone", "warn");
  expect(lineNow()).toHaveTextContent(/^Helper$/);
  expect(lineNow()).toHaveAccessibleName("Helper: Needs a look");
  expect(lineNow().querySelector("[data-icon='alert']")).not.toBeNull();
  const dialog = await open(user);
  expect(within(dialog.querySelector("[data-section='problem']") as HTMLElement).getByText(/Waiting for an internet connection/)).toBeInTheDocument();
});

test("amber: a paused account names itself and when its limit resets, in the popover", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { assistant: { ...ran, paused: [{ account: "main-account", until: `${TODAY}T11:30:00Z` }] } }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "paused"));
  expect(lineNow()).toHaveAttribute("data-tone", "warn");
  const dialog = await open(user);
  expect(within(dialog.querySelector("[data-section='problem']") as HTMLElement).getByText(/main-account paused until 11:30/)).toBeInTheDocument();
});

test("amber: an account out of credit says so, with no reset time, in the line and the popover", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { assistant: { ...ran, paused: [{ account: "main-account", until: "9999-01-01T00:00:00+00:00" }] } }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "paused"));
  const dialog = await open(user);
  expect(dialog.textContent).toMatch(/main-account is out of credit/);
  expect(dialog.textContent).toMatch(
    /Pending work is saved\. Helper will continue when credit is restored and the account is checked, or when another eligible account is available\./,
  );
  expect(dialog.textContent).not.toMatch(/9999/);
});

test("amber: a subscription with its allowance used up says so in the line and the popover, never out of credit", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { assistant: { ...ran, paused: [{ account: "main-account", until: "9999-01-01T00:00:00+00:00", subscription: true }] } }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "paused"));
  const dialog = await open(user);
  expect(dialog.textContent).toMatch(/main-account's plan allowance is used up/);
  expect(dialog.textContent).not.toMatch(/out of credit|9999/);
});

test("amber: an account its lock-down check holds says so in the line and the popover, never out of credit (S-1791)", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { assistant: { ...ran, paused: [{ account: "main-account", until: "9999-01-01T00:00:00+00:00", hold_cause: "unsafe" }] } }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "paused"));
  const dialog = await open(user);
  expect(dialog.textContent).toMatch(/Change its command so its tools are off, or choose another account/);
  expect(dialog.textContent).not.toMatch(/out of credit|allowance|9999/);
});

test("amber: an account held for a refused key says so in the line and the popover, never out of credit (S-1739)", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { assistant: { ...ran, paused: [{ account: "main-account", until: "9999-01-01T00:00:00+00:00", hold_cause: "auth" }] } }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "paused"));
  const dialog = await open(user);
  expect(dialog.textContent).toMatch(/main-account refused its key\. Pending work is saved\. Give it a new key under AI accounts/);
  expect(dialog.textContent).not.toMatch(/out of credit|allowance|9999/);
});

test("amber: a restart waiting to be done shows as waiting for a restart, in the popover", async () => {
  const user = userEvent.setup();
  show(statusFixture({ restart_needed: "A change needs the app to restart." }, { assistant: ran }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "restart"));
  const dialog = await open(user);
  expect(within(dialog.querySelector("[data-section='problem']") as HTMLElement).getByText("Waiting for a restart")).toBeInTheDocument();
});

test("red: a failed last run has a different icon, and the popover says so with its time", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { assistant: { ...ran, last_run_failed: true } }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "run_failed"));
  expect(lineNow()).toHaveAttribute("data-tone", "bad");
  expect(lineNow()).toHaveAccessibleName("Helper: Not working");
  expect(lineNow().querySelector("[data-icon='close']")).not.toBeNull();
  const dialog = await open(user);
  const problem = dialog.querySelector("[data-section='problem']") as HTMLElement;
  expect(within(problem).getByText(/Last task failed 9:42/)).toBeInTheDocument();
  // What to do about it, with its link (S-1480).
  expect(within(problem).getByText(/The next task tries again\./)).toBeInTheDocument();
  expect(within(problem).getByRole("link", { name: "Open AI accounts" })).toBeInTheDocument();
});

test("red: an account that can't be used beats the amber states, and the popover offers the AI step", async () => {
  const user = userEvent.setup();
  const onOpenGuide = vi.fn();
  show(
    statusFixture({ network_wait: { count: 1, since: `${TODAY}T09:00:00+00:00` } }, { ai: { state: "failing", detail: "The account said no." }, assistant: ran }),
    onOpenGuide,
  );
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "failing"));
  const dialog = await open(user);
  expect(within(dialog.querySelector("[data-section='problem']") as HTMLElement).getByText("Can't use its AI account")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Open AI account setup" }));
  await waitFor(() => expect(onOpenGuide).toHaveBeenCalledWith("ai"));
});

test("the popover shows today's runs by account with failures, what waits and since when, and each tier's fallback order", async () => {
  const user = userEvent.setup();
  show(
    statusFixture(
      {},
      {
        assistant: {
          ...ran,
          runs_today: [
            { account: "main-account", count: 5, failed: 1 },
            { account: "backup-account", count: 1, failed: 0 },
          ],
          queued: 3,
          oldest_queued_since: `${TODAY}T08:15:00Z`,
          chains: [
            { tier: "routine", accounts: ["main-account", "backup-account"] },
            { tier: "custom-tier", accounts: ["backup-account"] },
          ],
        },
      },
    ),
  );
  const dialog = await open(user);
  const runs = within(dialog).getByText("AI tasks today").closest("li")!;
  expect(runs).toHaveTextContent("main-account: 5 tasks, 1 failed");
  expect(runs).toHaveTextContent("backup-account: 1 task");
  expect(runs).not.toHaveTextContent("backup-account: 1 task, ");
  const queue = within(dialog).getByText(/^Waiting for (the assistant|your assistant|\w+)$/).closest("li")!;
  expect(queue).toHaveTextContent(/3 requests, the oldest waiting since 8:15/);
  const chains = within(dialog).getByText(/^If an account can't respond/).closest("li")!;
  expect(chains).toHaveTextContent("Everyday work: main-account then backup-account");
  // A tier whose chain holds only the account already in use has no backup, and says so rather than naming it twice.
  expect(chains).toHaveTextContent("custom-tier: No backup account set up");
  expect(chains).not.toHaveTextContent("custom-tier: backup-account");
});

// S-1274
test("with one account every tier says there is no backup, and Add a backup opens the accounts settings", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { assistant: { ...ran, chains: [{ tier: "routine", accounts: ["main-account"] }, { tier: "hard", accounts: ["main-account"] }] } }));
  const dialog = await open(user);
  const chains = within(dialog).getByText(/^If an account can't respond/).closest("li")!;
  expect(chains).toHaveTextContent("Everyday work: No backup account set up");
  expect(chains).not.toHaveTextContent("main-account");
  expect(within(chains).getByRole("link", { name: "Add a backup" })).toHaveAttribute("href", expect.stringContaining("settings"));
});

test("with a real backup the chain lists it and offers no Add a backup", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { assistant: { ...ran, chains: [{ tier: "routine", accounts: ["main-account", "backup-account"] }] } }));
  const dialog = await open(user);
  const chains = within(dialog).getByText(/^If an account can't respond/).closest("li")!;
  expect(chains).toHaveTextContent("Everyday work: main-account then backup-account");
  expect(within(chains).queryByRole("link", { name: "Add a backup" })).toBeNull();
});

test("the popover with nothing to show says so in words, and has no problem row when all is fine", async () => {
  const user = userEvent.setup();
  show(statusFixture());
  const dialog = await open(user);
  expect(within(dialog).getByText("No AI tasks today.")).toBeInTheDocument();
  expect(within(dialog).getByText("Nothing is waiting.")).toBeInTheDocument();
  expect(within(dialog).getByText("No account is set up yet.")).toBeInTheDocument();
  expect(dialog.querySelector("[data-section='problem']")).toBeNull();
});

test("accounts are called by the names the person gave them, in the details, never by their ids", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET status": () =>
      statusFixture(
        {},
        {
          assistant: {
            ...ran,
            runs_today: [{ account: "acct-1", count: 3, failed: 0 }],
            chains: [{ tier: "routine", accounts: ["acct-1", "acct-2"] }],
            paused: [{ account: "acct-1", until: `${TODAY}T14:20:00Z` }],
          },
        },
      ),
    "GET runtime-config": () => ({ instance: null }),
    "GET ai/accounts": () => [
      { name: "acct-1", label: "Main account", kind: null, adapter: "x", models: {}, used_for: ["routine"], backup_for: [], has_key: true, key_state: "saved", key_ending: false, spent_today_usd: 0, equivalent_today_usd: 0 },
      { name: "acct-2", label: "", kind: "svc", adapter: "x", models: {}, used_for: [], backup_for: ["routine"], has_key: true, key_state: "saved", key_ending: false, spent_today_usd: 0, equivalent_today_usd: 0 },
    ],
    "GET ai/endpoints": () => [{ id: "svc", name: "Service A", adapter: "x", base_url: "", needs_key: true }],
  });
  renderApp(
    <RestartProvider hellos={1}>
      <AssistantLine onOpenGuide={() => undefined} />
    </RestartProvider>,
  );
  const button = await line();
  await user.click(button);
  const dialog = screen.getByRole("dialog", { name: "Helper" });
  await waitFor(() => expect(dialog).toHaveTextContent("Main account"));
  expect(dialog).toHaveTextContent("paused until 2:20");
  expect(dialog).toHaveTextContent("Service A account");
  expect(dialog).not.toHaveTextContent(/acct-/);
});

test("an account with no runs today is not listed as \"0 tasks\"", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { assistant: { ...ran, runs_today: [{ account: "acct-1", count: 0, failed: 0 }, { account: "acct-2", count: 2, failed: 0 }] } }));
  const dialog = await open(user);
  expect(dialog).toHaveTextContent("acct-2: 2 tasks");
  expect(dialog).not.toHaveTextContent(/\b0 tasks?\b/);
});

test("amber: background work that stopped and was started again says so and when", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { assistant: { ...ran, loop_restarted_at: `${TODAY}T10:05:00Z` } }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "loop_restarted"));
  expect(lineNow()).toHaveAttribute("data-tone", "warn");
  expect(await open(user)).toHaveTextContent(/Background work stopped and was started again 10:05/);
});

test("red: stuck background work says since when and the card offers Restart now", async () => {
  const user = userEvent.setup();
  show(statusFixture({ can_restart: true }, { assistant: { ...ran, loop_stuck_since: `${TODAY}T10:05:00Z` } }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "stuck"));
  expect(lineNow()).toHaveAttribute("data-tone", "bad");
  const card = await open(user);
  expect(card).toHaveTextContent(/Background work stalled since 10:05/);
  expect(within(card).getByRole("button", { name: "Restart now" })).toBeInTheDocument();
});

test("the words after the icon start with a capital and no stray space, so no AI account reads as a sentence", async () => {
  const user = userEvent.setup();
  show(statusFixture({ ai: { state: "not_set_up", detail: null } }, { assistant: ran }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "not_set_up"));
  const dialog = await open(user);
  const text = within(dialog.querySelector("[data-section='problem']") as HTMLElement).getByText("No AI account yet");
  expect(text.textContent).toBe("No AI account yet");
});

test("busy with older mail: the line names it older mail and counts its own waiting messages, never new items", async () => {
  fakeApi({
    "GET status": () => statusFixture({}, { assistant: { ...ran, working_on: "older", working_count: 2, queued: 9, older_waiting: 4, new_waiting: 5 } }),
    "GET runtime-config": () => ({ instance: null }),
    "GET today/held": () => ({ count: 0, until: null }),
  });
  renderApp(
    <RestartProvider hellos={1}>
      <AssistantLine onOpenGuide={() => undefined} />
    </RestartProvider>,
  );
  const button = await screen.findByRole("button", { name: /^Helper/ });
  await waitFor(() => expect(button.querySelector("[data-doing]")).toHaveTextContent("Reading 2 older messages, 4 waiting"));
  expect(button.querySelector("[data-doing]")).not.toHaveTextContent(/new/);
});

test("busy: while work runs the line shows a moving ring and says what is being done with how many wait, and it rests when done (S-0526)", async () => {
  const user = userEvent.setup();
  let status = statusFixture({}, { assistant: { ...ran, working_on: "reading", working_count: 12, queued: 3, oldest_queued_since: `${TODAY}T09:50:00Z` } });
  fakeApi({ "GET status": () => status, "GET runtime-config": () => ({ instance: null }), "GET today/held": () => ({ count: 0, until: null }) });
  const { client } = renderApp(
    <RestartProvider hellos={1}>
      <AssistantLine onOpenGuide={() => undefined} />
    </RestartProvider>,
  );
  const button = await screen.findByRole("button", { name: /^Helper/ });
  await waitFor(() => expect(button).toHaveAttribute("data-busy"));
  // The state is in words for a screen reader, the mark is a ring and never the resting dot, and the words are on the line.
  expect(button).toHaveAccessibleName("Helper: Reading 12 new items, 3 waiting");
  expect(button.querySelector("[data-working]")).not.toBeNull();
  expect(button.querySelector("[data-indicator]")).toBeNull();
  expect(button.querySelector("[data-doing]")).toHaveTextContent("Reading 12 new items, 3 waiting");
  const dialog = await open(user);
  expect(within(dialog.querySelector("[data-section='working']") as HTMLElement).getByText("Reading 12 new items, 3 waiting")).toBeInTheDocument();
  await user.keyboard("{Escape}");
  // The server says the work is done (the live stream refreshes the status): the line goes back to rest.
  status = statusFixture({}, { assistant: { ...ran } });
  await client.invalidateQueries({ queryKey: ["status"] });
  await waitFor(() => expect(lineNow()).not.toHaveAttribute("data-busy"));
  expect(lineNow().querySelector("[data-working]")).toBeNull();
  expect(lineNow().querySelector("[data-indicator]")).not.toBeNull();
  expect(lineNow()).toHaveAccessibleName("Helper: Working");
});

test("busy words come from the wording sheet for each kind of work, never a task's id (S-0526)", async () => {
  show(statusFixture({}, { assistant: { ...ran, working_on: "sorting", working_count: 1 } }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-busy"));
  expect(lineNow()).toHaveAccessibleName("Helper: Sorting new mail");
  expect(lineNow().textContent).not.toMatch(/sort-mail|notes|action-work/);
});

test("a problem keeps its own mark while work runs: busy never hides a failing account (S-0526)", async () => {
  show(statusFixture({}, { assistant: { ...ran, last_run_failed: true, working_on: "reading", working_count: 1 } }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "run_failed"));
  expect(lineNow()).not.toHaveAttribute("data-busy");
  expect(lineNow()).toHaveAccessibleName("Helper: Not working");
});

test("held work is listed in the popover as waiting until the working day's start, and the section is absent when nothing is held (S-0527)", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET status": () => statusFixture({}, { assistant: ran }), "GET runtime-config": () => ({ instance: null }), "GET today/held": () => ({ count: 3, until: `${TODAY}T23:30:00Z` }) });
  renderApp(
    <RestartProvider hellos={1}>
      <AssistantLine onOpenGuide={() => undefined} />
    </RestartProvider>,
  );
  const dialog = await open(user);
  const held = await waitFor(() => {
    const found = dialog.querySelector<HTMLElement>("[data-section='held']");
    expect(found).not.toBeNull();
    return found as HTMLElement;
  });
  expect(held).toHaveTextContent("Waiting for your working hours");
  expect(held).toHaveTextContent(/3 things, waiting until 11:30 PM/);
});

test("held work names each side with its own count and arrival time (S-1119)", async () => {
  const user = userEvent.setup();
  const until = `${TODAY}T23:30:00Z`;
  fakeApi({
    "GET status": () => statusFixture({}, { assistant: ran }),
    "GET runtime-config": () => ({ instance: null }),
    "GET today/held": () => ({ count: 3, until, sides: [{ side: "PRJ-1", name: "Side business", count: 2, until }, { side: null, name: null, count: 1, until }] }),
  });
  renderApp(
    <RestartProvider hellos={1}>
      <AssistantLine onOpenGuide={() => undefined} />
    </RestartProvider>,
  );
  const dialog = await open(user);
  const held = await waitFor(() => {
    const found = dialog.querySelector<HTMLElement>("[data-section='held']");
    expect(found).not.toBeNull();
    return found as HTMLElement;
  });
  expect(held).toHaveTextContent(/Side business: 2 things, until 11:30 PM/);
  expect(held).toHaveTextContent(/1 thing, waiting until 11:30 PM/);
});

test("nothing held: the popover has no held section (S-0527)", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET status": () => statusFixture({}, { assistant: ran }), "GET runtime-config": () => ({ instance: null }), "GET today/held": () => ({ count: 0, until: null }) });
  renderApp(
    <RestartProvider hellos={1}>
      <AssistantLine onOpenGuide={() => undefined} />
    </RestartProvider>,
  );
  const dialog = await open(user);
  await waitFor(() => expect(dialog.querySelector("[data-section='queue']")).not.toBeNull());
  expect(dialog.querySelector("[data-section='held']")).toBeNull();
});

test("a practice assistant is the amber mark on the assistant's line, never a green dot beside the popover's 'needs a look' (S-0736)", async () => {
  show(statusFixture({ ai: { state: "stand_in", detail: null } }, { assistant: ran }));
  await waitFor(() => expect(lineNow()).toHaveAttribute("data-alive", "stand_in"));
  expect(lineNow()).toHaveAttribute("data-tone", "warn");
});

test("a hold on reading and a source waiting its turn are in the popover with the hold's time and the last good check, and not in the counts", async () => {
  const user = userEvent.setup();
  const until = new Date(Date.now() + 40_000).toISOString();
  const reading = { phase: "held" as const, held: [{ source: "a", label: "Inbox", why: "throttled", until }], queued: ["Sent mail"], partial: [], last_read_at: new Date().toISOString() };
  show(statusFixture({}, { assistant: { ...ran, reading } }));
  const dialog = await open(user);
  const section = dialog.querySelector("[data-section='reading']") as HTMLElement;
  expect(within(section).getByText(/asked to slow down.*Next try in about a minute/)).toBeInTheDocument();
  expect(within(section).getByText("Waiting its turn: Sent mail.")).toBeInTheDocument();
  expect(within(section).getByText(/^Last successful check /)).toBeInTheDocument();
  expect(within(dialog).getByText("Nothing is waiting.")).toBeInTheDocument();
});
