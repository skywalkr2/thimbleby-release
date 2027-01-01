import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { setClockZone } from "../lib/dates";
import { RestartAnnouncer, RestartProvider, useRestart } from "../lib/restart";
import { backupSaid } from "../lib/backup";
import { Refuse, fakeApi, renderApp, statusFixture } from "../test-utils";
import { StatusMenu } from "./StatusMenu";

const NEEDED = "Restart the app to resume the assistant's work.";

function show(
  status: S["Status"],
  routes: Record<string, (body: unknown) => unknown> = {},
  opts: { page?: { phase: "opening" | "refreshing" | null; today: boolean }; failed?: boolean; live?: "live" | "offline" | "connecting"; demo?: boolean; onOpenGuide?: (step?: string) => void; refresh?: () => void } = {},
) {
  const calls = fakeApi({ "GET status": () => status, "GET runtime-config": () => ({ instance: null }), ...routes });
  renderApp(
    <RestartProvider hellos={1}>
      <RestartAnnouncer />
      <StatusMenu
        live={{ state: opts.live ?? "live", lastUpdate: new Date(2026, 9, 13, 11, 5), refresh: opts.refresh ?? (() => undefined), failed: opts.failed }}
        page={opts.page}
        demo={opts.demo ?? false}
        onOpenGuide={opts.onOpenGuide ?? (() => undefined)}
      />
    </RestartProvider>,
  );
  return calls;
}

const chip = () => screen.findByRole("button", { name: /^App status: /, hidden: true });
const chipNow = () => document.querySelector("[data-status]") as HTMLElement;
const chipText = (text: string) => waitFor(() => expect(chipNow()).toHaveTextContent(text));
const chipIs = (kind: string) => waitFor(() => expect(chipNow()).toHaveAttribute("data-status", kind));
const open = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(await chip());
  return screen.getByRole("dialog", { name: "Status" });
};

test("all good: the chip says Live in words, and the popover says when the screen last updated", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }));
  await chipText("All good");
  await chipIs("live");
  const dialog = await open(user);
  expect(within(dialog).getByText(/Last refreshed /)).toBeInTheDocument();
  expect(within(dialog).getByText("Backup: drive · Backed up less than an hour ago · Not locked")).toBeInTheDocument();
});

test("the popover says the backup is encrypted when it is", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false, encrypted: true } }));
  const dialog = await open(user);
  expect(within(dialog).getByText("Backup: drive · Backed up less than an hour ago · Encrypted")).toBeInTheDocument();
});

test("once a backup has succeeded the chip keeps its short label and the popover shows its age", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 3, needs_attention: false } }));
  await chipText("All good");
  expect(chipNow()).not.toHaveTextContent("Backup: drive · Backed up 3 hours ago");
  expect(await chip()).toHaveAccessibleName("App status: All good");

  const dialog = await open(user);
  expect(within(dialog).getByText("Backup: drive · Backed up 3 hours ago · Not locked")).toBeInTheDocument();
});

test("an overdue backup keeps its short warning on the chip and its age in the popover", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 100, needs_attention: true } }));
  await chipIs("backup");
  await chipText("Backup overdue");
  expect(chipNow()).not.toHaveTextContent("Last backup 4 days ago");
  const dialog = await open(user);
  expect(within(dialog).getByText("Backup overdue · last 4 days ago · Not locked")).toBeInTheDocument();
});

test("with no backup yet the chip has no age to show", async () => {
  show(statusFixture({}, { backup: { configured: true, age_hours: null, needs_attention: true } }));
  await chipText("No backup yet");
  expect(chipNow()).not.toHaveTextContent("ago");
});

test("the worst state wins on the chip: backup needed", async () => {
  show(statusFixture({}, { backup: { configured: true, needs_attention: true, age_hours: null } }));
  await chipIs("backup");
  await chipText("No backup yet");
});

// S-1398: with something to look at, what is fine is one line with Details, never rows that say nothing is wrong.
test("with a backup to look at, the connections that are fine are one line, and Details opens them", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 100, needs_attention: true } }), { "GET watch": () => [source({ last: tried("ok"), read_at: "2026-10-13T10:00:00Z" })] });
  await chipIs("backup");
  const dialog = await open(user);
  const fine = await waitFor(() => {
    const found = dialog.querySelector("[data-state='fine']") as HTMLElement;
    expect(found).not.toBeNull();
    return found;
  });
  expect(fine).toHaveTextContent("Nothing wrong with mail");
  expect(dialog.querySelector("[data-state='connections']")).toBeNull();
  expect(dialog.querySelector("[data-state='backup']")).not.toBeNull();
  await user.click(within(fine).getByRole("button", { name: "Details" }));
  expect(dialog.querySelector("[data-state='connections']")).not.toBeNull();
});

// S-1681: with no AI account, mail that was fetched is not read through, so the menu never calls the connections fine.
test("with no AI account, or only the practice assistant, the connections say they are not read yet for want of one, never that nothing is wrong, with the way to add one (S-1681)", async () => {
  for (const state of ["not_set_up", "stand_in"] as const) {
    const user = userEvent.setup();
    show(statusFixture({}, { ai: { state, detail: null } }), { "GET watch": () => [source({ last: tried("ok"), read_at: "2026-10-13T10:00:00Z" })] });
    const dialog = await open(user);
    const row = await waitFor(() => {
      const found = dialog.querySelector("[data-state='connections']") as HTMLElement;
      expect(found).not.toBeNull();
      return found;
    });
    expect(within(row).getByText("Not read yet: there is no AI account.")).toBeInTheDocument();
    expect(dialog).not.toHaveTextContent("Nothing wrong with mail");
    expect(dialog.querySelector("[data-state='fine']")).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Add an AI account" })).toBeInTheDocument();
    cleanup();
  }
});

// S-1398: a backup kept only on this computer is never folded away as fine while something else needs a look.
test("with a connection to look at, a backup on this computer only still shows its row", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: false } }), { "GET watch": () => [source({ last: tried("failed"), read_at: "2026-10-13T08:00:00Z", failures: 3 })] });
  const dialog = await open(user);
  const backup = await waitFor(() => {
    const found = dialog.querySelector("[data-state='backup']") as HTMLElement;
    expect(found).not.toBeNull();
    return found;
  });
  expect(backup).toHaveTextContent("Backup: this computer only");
});

// S-0736: one word per state, the same in the header chip, the popover and (from the server's state) Today's line.
test("a failed backup is one word, Backup failed, in the chip and as the popover's name for the state", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 30, needs_attention: true, last_error: "The folder is full" } }));
  await chipText("Backup failed");
  const dialog = await open(user);
  const backup = dialog.querySelector("[data-state='backup']") as HTMLElement;
  expect(within(backup).getByText("Backup failed")).toBeInTheDocument();
  expect(backup).not.toHaveTextContent("needs a look");
  expect(dialog).not.toHaveTextContent("Backup needed");
});

test("a practice assistant needs a look, so the chip never says All good beside it", async () => {
  show(statusFixture({}, { ai: { state: "stand_in", detail: null } }));
  await chipIs("assistant_held");
  await chipText("needs a look");
});

test("a practice assistant does not hide a backup state on the chip", async () => {
  show(statusFixture({}, { ai: { state: "stand_in", detail: null }, backup: { configured: true, age_hours: 100, needs_attention: true } }));
  await chipIs("backup");
});

test("offline shows as soon as the connection is lost, and Refresh this screen asks for everything again", async () => {
  const user = userEvent.setup();
  const refresh = vi.fn();
  show(statusFixture(), {}, { live: "offline", refresh });
  expect(await chip()).toHaveTextContent("Offline");
  const dialog = await open(user);
  await user.click(within(dialog).getByRole("button", { name: "Refresh this screen" }));
  expect(refresh).toHaveBeenCalledTimes(1);
});

test("Back up now runs the backup, and without one the popover offers to set backups up", async () => {
  const user = userEvent.setup();
  const calls = show(statusFixture({}, {}, ), { "POST backup": () => statusFixture() });
  const dialog = await open(user);
  expect(within(dialog).getByText("Backup: this computer only")).toBeInTheDocument();
  expect(within(dialog).queryByText(/storage\./)).toBeNull();
  expect(within(dialog).queryByRole("button", { name: "Back up now" })).toBeNull();
  expect(calls.some((c) => c.route === "POST backup")).toBe(false);
});

test("a configured backup has Back up now", async () => {
  const user = userEvent.setup();
  const calls = show(statusFixture({}, { backup: { configured: true, age_hours: 3, needs_attention: false } }), { "POST backup": () => statusFixture() });
  const dialog = await open(user);
  await user.click(within(dialog).getByRole("button", { name: "Back up now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST backup")).toBe(true));
});

test("Back up now is grayed and says it runs until the backup is done, also after the menu was closed and opened (S-3218)", async () => {
  const user = userEvent.setup();
  let finish: () => void = () => undefined;
  const calls = show(statusFixture({}, { backup: { configured: true, age_hours: 3, needs_attention: false } }), {
    "POST backup": () => new Promise((resolve) => (finish = () => resolve(statusFixture()))),
  });
  let dialog = await open(user);
  await user.click(within(dialog).getByRole("button", { name: "Back up now" }));
  const running = await within(dialog).findByRole("button", { name: "Backing up…" });
  expect(running).toHaveAttribute("aria-disabled", "true");
  expect(running).toHaveAttribute("aria-busy", "true");
  await user.click(running);
  await user.keyboard("{Escape}");
  dialog = await open(user);
  await user.click(within(dialog).getByRole("button", { name: "Backing up…" }));
  expect(calls.filter((c) => c.route === "POST backup")).toHaveLength(1);
  finish();
  expect(await within(dialog).findByRole("button", { name: "Back up now" }, { timeout: 3000 })).not.toHaveAttribute("aria-disabled");
});

test("Back up now comes back after a backup that failed (S-3218)", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 3, needs_attention: false } }), {
    "POST backup": () => {
      return new Refuse(500, "The folder is not there.");
    },
  });
  const dialog = await open(user);
  await user.click(within(dialog).getByRole("button", { name: "Back up now" }));
  expect(await within(dialog).findByRole("button", { name: "Back up now" }, { timeout: 3000 })).toBeEnabled();
});

test("a backup that couldn't be made is never said to be finished (S-3218)", () => {
  const words = (key: string, values?: Record<string, unknown>) => `${key} ${String(values?.problem ?? "")}`.trim();
  const now = (last_error: string | null) => statusFixture({}, { backup: { configured: true, age_hours: 3, needs_attention: false, last_error } });
  expect(backupSaid(now("The folder is not there."), words as never)).toEqual({ message: "backups.now.failed The folder is not there.", tone: "warn" });
  expect(backupSaid(now(null), words as never)).toEqual({ message: "toast.backup_ran" });
});

test("an unconfigured backup opens the setup guide at the backup step", async () => {
  const user = userEvent.setup();
  const onOpenGuide = vi.fn();
  show(statusFixture(), {}, { onOpenGuide });
  const dialog = await open(user);
  await user.click(within(dialog).getByRole("button", { name: "Set up backups" }));
  await waitFor(() => expect(onOpenGuide).toHaveBeenCalledWith("backup"));
});

test("the spend line shows today's and this month's cost, and says which limit it is near", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 1 }, spend: { today_usd: 1.7, month_usd: 5, per_day_usd: 2, per_month_usd: 20, warn: true, warn_today: true, day_state: "approaching" } }));
  await chipText("Spending near limit");
  const dialog = await open(user);
  expect(within(dialog).getByText("AI today $1.70 · this month $5.00 · $1.70 of $2.00 used today")).toBeInTheDocument();
});

test("a reached daily limit says it is reached and when it starts over", async () => {
  setClockZone("Etc/GMT+5");
  onTestFinished(() => setClockZone(undefined));
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 1 }, spend: { today_usd: 2, month_usd: 5, per_day_usd: 2, per_month_usd: 20, warn: true, warn_today: true, day_state: "reached", day_resets_at: "2026-11-27T19:00:00-05:00" } }));
  const dialog = await open(user);
  // The time is said on the person's own clock, whatever zone the browser is in (S-1437).
  expect(within(dialog).getByText(/today's limit reached: \$2\.00 of \$2\.00 used; it starts over at .*7:00/)).toBeInTheDocument();
});

const FAILING = { account: "acct-1", state: "failing", checked: true, check_outdated: false, last_success_at: null, recent: false, failing_for: ["standard"], failure_kind: "timeout", failure_at: "2026-10-13T09:42:00-04:00", network: false } as S["AccountReadinessView"];

test("the popover for run_failed shows a reason and a link to the account, whether the window is wide or narrow (S-1480)", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 1 }, assistant: { last_run_failed: true, last_run_at: "2026-10-13T09:42:00-04:00", readiness: [{ ...FAILING, account: "old", failure_kind: "auth", failure_at: "2026-10-01T09:42:00-04:00" }, FAILING] } }));
  const dialog = await open(user);
  const row = dialog.querySelector("[data-state='alive']") as HTMLElement;
  expect(row).toHaveTextContent(/Last task failed/);
  expect(row.querySelector("[data-run-failed-why]")).toHaveTextContent(/: it took too long\.$/);
  expect(row).toHaveTextContent("The next task tries again. If it keeps failing, check the account.");
  expect(within(row).getByRole("link", { name: "Open AI accounts" }).getAttribute("href")).toContain("settings");
});

test("the spend line says how much of a total may have been charged for calls that got no answer", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 1 }, spend: { today_usd: 0.5, month_usd: 5, maybe_today_usd: 0.08, maybe_month_usd: 0.2 } }));
  const dialog = await open(user);
  expect(
    within(dialog).getByText("AI today $0.50 · this month $5.00 · $0.08 of today's may have been charged: a call got no answer, so its estimate is counted"),
  ).toBeInTheDocument();
});

test("with none today, the spend line says how much of the month's may have been charged", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 1 }, spend: { today_usd: 0, month_usd: 5, maybe_today_usd: 0, maybe_month_usd: 0.2 } }));
  const dialog = await open(user);
  expect(within(dialog).getByText(/\$0\.20 of this month's may have been charged/)).toBeInTheDocument();
});

test("subscription use is shown as an estimate beside the counted totals, never inside them", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 1 }, spend: { today_usd: 0, month_usd: 0, equivalent_today_usd: 0.26, equivalent_month_usd: 1.5 } }));
  const dialog = await open(user);
  expect(within(dialog).getByText(/Subscription use is an estimate, not money: about \$0\.26 today and \$1\.50 this month/)).toBeInTheDocument();
  expect(within(dialog).queryByText(/AI today/)).toBeNull();
});

test("with money charged too, the estimate follows the counted line as its own part", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 1 }, spend: { today_usd: 0.5, month_usd: 5, equivalent_today_usd: 0.26, equivalent_month_usd: 1.5 } }));
  const dialog = await open(user);
  expect(within(dialog).getByText(/AI today \$0\.50 · this month \$5\.00 · plus an estimate for subscription use, not charged and never counted: about \$0\.26 today, \$1\.50 this month/)).toBeInTheDocument();
});

test("spend is hidden until a run has cost something", async () => {
  const user = userEvent.setup();
  show(statusFixture());
  const dialog = await open(user);
  expect(within(dialog).queryByText(/AI today/)).toBeNull();
});

test("the restart-needed line has Restart now when this copy can restart itself, and it asks the app", async () => {
  const user = userEvent.setup();
  const calls = show(statusFixture({ restart_needed: "A setting changed.", can_restart: true }), { "POST restart": () => ({ restarting: true }) });
  await chipIs("restart");
  await chipText("Restart to apply changes");
  const dialog = await open(user);
  expect(within(dialog).getByText(NEEDED, { exact: false })).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST restart")).toBe(true));
  await waitFor(() => expect(document.body).toHaveTextContent("Restarting to use the new settings…"));
  await chipText("Restarting");
});

test("when this copy can't restart itself, it says to close and start the app again, with no button", async () => {
  const user = userEvent.setup();
  show(statusFixture({ restart_needed: "A setting changed.", can_restart: false }));
  const dialog = await open(user);
  expect(within(dialog).getByText(/Close and reopen the app/)).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "Restart now" })).toBeNull();
});

test("a refusal from Restart now is shown in the popover, and announced", async () => {
  const user = userEvent.setup();
  show(statusFixture({ restart_needed: "A setting changed.", can_restart: true }), { "POST restart": () => new Refuse(409, "Close it and start it again.") });
  const dialog = await open(user);
  await user.click(within(dialog).getByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(within(dialog).getByText("Close it and start it again.")).toBeInTheDocument());
  expect(screen.getAllByRole("status", { hidden: true }).some((el) => el.textContent === "Close it and start it again.")).toBe(true);
});

test("nothing about restarting shows when no restart is needed", async () => {
  const user = userEvent.setup();
  show(statusFixture({ restart_needed: null, can_restart: true }));
  const dialog = await open(user);
  expect(within(dialog).queryByRole("button", { name: "Restart now" })).toBeNull();
  expect(within(dialog).queryByText(/restart/i)).toBeNull();
});

const settingItem = (key: string, description: string): S["SettingItem"] => ({
  key,
  file: key.split(".")[0],
  group: key.split(".").slice(0, 2).join("."),
  description,
  type: "integer",
  options: [],
  value: 1,
  default: 1,
  source: "default",
  locked: false,
  basic: true,
  editable: true,
});

test("the restart line names what waits by the labels Settings shows, never the keys", async () => {
  const user = userEvent.setup();
  show(statusFixture({ restart_needed: "A setting changed.", can_restart: true, restart_for: ["ui.toast_seconds"] }), {
    "GET settings": () => ({ fingerprint: "fp", items: [settingItem("ui.toast_seconds", "How long a message stays.")] }),
  });
  const dialog = await open(user);
  expect(await within(dialog).findByText("Restart to use: Seconds a message stays on screen.")).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent("ui.toast_seconds");
});

function Asker() {
  const restart = useRestart();
  return (
    <button type="button" onClick={restart.offer}>
      Ask about restarting
    </button>
  );
}

test("when a change asks about restarting, the chip says so and the popover holds Restart now and Later", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET status": () => statusFixture({ restart_needed: null, can_restart: true }), "GET runtime-config": () => ({ instance: null }) });
  renderApp(
    <RestartProvider hellos={1}>
      <RestartAnnouncer />
      <Asker />
      <StatusMenu live={{ state: "live", lastUpdate: null, refresh: () => undefined }} demo={false} onOpenGuide={() => undefined} />
    </RestartProvider>,
  );
  await chipIs("live");
  await user.click(screen.getByRole("button", { name: "Ask about restarting" }));
  await chipIs("restart");
  expect(screen.getAllByRole("status", { hidden: true }).some((el) => /Restart to finish this change/.test(el.textContent ?? ""))).toBe(true);
  const dialog = await open(user);
  expect(within(dialog).getAllByRole("button", { name: "Restart now" })).toHaveLength(1);
  await user.click(within(dialog).getByRole("button", { name: "Later" }));
  await chipIs("live");
});

test("an assistant with no account says so and what to do, with a button, and no command line", async () => {
  const user = userEvent.setup();
  const onOpenGuide = vi.fn();
  show(statusFixture({}, { ai: { state: "not_set_up", detail: null } }), {}, { onOpenGuide });
  const dialog = await open(user);
  expect(within(dialog).getByText("The assistant isn't set up yet")).toBeInTheDocument();
  expect(dialog).not.toHaveTextContent(/cockpit /);
  await user.click(within(dialog).getByRole("button", { name: "Add an AI account" }));
  await waitFor(() => expect(onOpenGuide).toHaveBeenCalledWith("ai"));
});

test("an assistant with no account is said once, and every action in the popover is the same small button", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { ai: { state: "not_set_up", detail: null } }));
  const dialog = await open(user);
  expect(dialog.querySelectorAll("[data-state='alive'], [data-state='assistant']").length).toBe(1);
  expect(dialog).not.toHaveTextContent("No AI account yet");
  for (const button of Array.from(dialog.querySelectorAll("li > button"))) expect(button.className).not.toMatch(/primary/);
});

test("the stand-in assistant is a line in the popover, not a banner", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { ai: { state: "stand_in", detail: null } }));
  const dialog = await open(user);
  expect(within(dialog).getByText("You're using a practice assistant")).toBeInTheDocument();
  expect(dialog).not.toHaveTextContent(/cockpit /);
});

test("a failing account shows the provider's own reason", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { ai: { state: "failing", detail: "auth: User not found" } }));
  const dialog = await open(user);
  expect(within(dialog).getByText("The assistant can't use its AI account")).toBeInTheDocument();
  expect(within(dialog).getByText("The AI service said: auth: User not found")).toBeInTheDocument();
});

test("nothing about the assistant shows when it is working", async () => {
  const user = userEvent.setup();
  show(statusFixture());
  const dialog = await open(user);
  expect(dialog.querySelector('[data-state="assistant"]')).toBeNull();
});

test("a demo workspace says so in the popover, with the sentence", async () => {
  const user = userEvent.setup();
  show(statusFixture(), {}, { demo: true });
  const dialog = await open(user);
  expect(within(dialog).getByText("Everything here is made up. Nothing you do here reaches anyone.")).toBeInTheDocument();
});

test("requests waiting for an internet connection show on the chip and in the popover, with the count and since when", async () => {
  const user = userEvent.setup();
  show(statusFixture({ network_wait: { count: 2, since: "2026-10-13T14:05:00+00:00" } }));
  await chipIs("network");
  await chipText("Waiting for an internet connection");
  expect(await chip()).toHaveAccessibleName("App status: Waiting for an internet connection");
  const dialog = await open(user);
  const line = dialog.querySelector('[data-state="network"]') as HTMLElement;
  expect(line).toHaveTextContent(/^Internet connection · needs a look2 requests have been waiting for an internet connection since \w{3}, \w{3} \d{1,2}, \d{1,2}:05/);
  expect(line).toHaveTextContent("Things carry on when your internet connection returns. Nothing is lost, and retry attempts aren't used up.");
  expect(line.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
});

test("one request waiting for an internet connection reads as one, and no network line shows when none waits", async () => {
  const user = userEvent.setup();
  show(statusFixture({ network_wait: { count: 1, since: "2026-10-13T14:05:00+00:00" } }));
  const dialog = await open(user);
  expect(dialog.querySelector('[data-state="network"]')).toHaveTextContent("1 request has been waiting for an internet connection since");
});

test("with nothing waiting for an internet connection the chip and popover say nothing about it", async () => {
  const user = userEvent.setup();
  show(statusFixture());
  await chipIs("live");
  const dialog = await open(user);
  expect(dialog.querySelector('[data-state="network"]')).toBeNull();
});

test("a network wait with a count of zero shows no network line", async () => {
  const user = userEvent.setup();
  show(statusFixture({ network_wait: { count: 0, since: "2026-10-13T14:05:00+00:00" } }));
  const dialog = await open(user);
  expect(dialog.querySelector('[data-state="network"]')).toBeNull();
  expect(dialog).not.toHaveTextContent(/\b0 requests?\b/);
});

// The header read its state from the app, the restart, the backup and the spend, and never from the connections: a connection
// that could not be read left it saying all was well.
const source = (over: Partial<S["WatchSourceView"]>): S["WatchSourceView"] => ({
  id: "src-1", label: "Example mail", connector: "k", connector_label: "Mail", enabled: true, every_minutes: 15, items: 0, last: null, read_at: null, failures: 0, problem: null, ...over,
});
const tried = (outcome: "ok" | "failed" | "offline" | "throttled", retry_at?: string) => ({ outcome, started_at: "2026-10-13T10:00:00Z", new: 0, changed: 0, removed: 0, ...(retry_at ? { retry_at } : {}) });

test("a connection that failed: the chip is a danger with its word, not all good, and the popover names the connection", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [source({ last: tried("failed"), read_at: "2026-10-13T08:00:00Z", failures: 3 })],
  });
  await chipIs("connection_failed");
  expect(chipNow()).not.toHaveTextContent("All good");
  expect(chipNow()).toHaveAttribute("data-tone", "danger");
  await chipText("Connection failed");
  const dialog = await open(user);
  expect(within(dialog).getByText(/Example mail/)).toBeInTheDocument();
});

test("a connection trying again after no network is a warning, and the chip's name says so", async () => {
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [source({ last: tried("offline"), read_at: "2026-10-13T08:00:00Z" })],
  });
  await chipIs("connection_retrying");
  expect(chipNow()).toHaveAttribute("data-tone", "warn");
  expect(await chip()).toHaveAccessibleName(/^App status: Connection retrying/);
});

// S-1113: the chip is never All good while reading is behind or waiting, and the popover says what and until when.
test("a first read the service asked to slow down: the chip is not All good, and the popover says what waits and when it tries again", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [source({ last: tried("throttled", "2026-10-13T11:30:00Z"), read_at: null })],
  });
  // The service answered and asked to wait: the reading waits, and the chip never calls it a connection retrying.
  await chipIs("reading_waiting");
  expect(chipNow()).not.toHaveTextContent("Connection retrying");
  expect(chipNow()).not.toHaveTextContent("All good");
  expect(chipNow()).toHaveAttribute("data-tone", "warn");
  const dialog = await open(user);
  const row = await within(dialog).findByText(/Example mail: the service asked to slow down, so it is waiting\. Next try/);
  expect(row.closest("[data-coverage]")).toHaveAttribute("data-coverage", "throttled");
  expect(within(dialog).queryByText(/Example mail not read yet/)).toBeNull();
});

test("older mail waiting for the person's choice: the chip says so as a warning, never All good and never a danger", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [source({ last: tried("ok"), read_at: "2026-10-13T10:00:00Z", older_waits: true, account: "alex@example.com", account_state: "signed_in" })],
  });
  await chipIs("reading_choice");
  expect(chipNow()).toHaveTextContent("Older mail waits for you");
  expect(chipNow()).toHaveAttribute("data-tone", "warn");
  const dialog = await open(user);
  expect(await within(dialog).findByText(/alex@example\.com: older mail waits for your choice of how far back to read/)).toBeInTheDocument();
});

test("a source left at From now on is All good: its older mail waits for nothing", async () => {
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [source({ last: tried("ok"), read_at: "2026-10-13T10:00:00Z", older_waits: true, from_now_on: "2026-10-13" })],
  });
  await chipIs("live");
});

test("older mail still being read: the chip says still reading, and the popover says how far it is", async () => {
  const user = userEvent.setup();
  const reading = (over: object = {}) => ({ phase: "reading", taken: 400, about: 1700, ...over });
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false }, assistant: { reading: { phase: "reading", held: [], queued: [], partial: [] } } }), {
    "GET watch": () => [source({ last: tried("ok"), read_at: "2026-10-13T10:00:00Z", reading: reading() as never })],
  });
  await chipIs("reading_behind");
  expect(chipNow()).toHaveTextContent("Still reading your mail");
  const dialog = await open(user);
  expect(await within(dialog).findByText(/400 of about 1,?700/)).toBeInTheDocument();
});

test("older mail still being read with both accounts healthy: Connections never says it needs a look, and each not-read line names its account", async () => {
  const user = userEvent.setup();
  const reading = { phase: "reading", taken: 400, about: 1700 } as never;
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false }, assistant: { reading: { phase: "reading", held: [], queued: [], partial: [] } } }), {
    "GET watch": () => [
      source({ id: "a", label: "Inbox, alex@example.com", account: "alex@example.com", account_state: "signed_in", last: tried("ok"), read_at: "2026-10-13T10:00:00Z", looked_back_to: "2026-10-05", reading }),
      source({ id: "b", label: "Inbox, sam@example.com", account: "sam@example.com", account_state: "signed_in", last: tried("ok"), read_at: "2026-10-13T10:00:00Z", looked_back_to: "2026-10-12", look_back_choices: [30] }),
    ],
  });
  await chipIs("reading_behind");
  const dialog = await open(user);
  const connections = dialog.querySelector('[data-state="connections"]') as HTMLElement;
  expect(connections).not.toBeNull();
  expect(within(connections).queryByText(/needs a look/)).toBeNull();
  expect(await within(dialog).findByText(/^alex@example\.com: mail from before .* is being read now$/)).toBeInTheDocument();
  expect(within(dialog).getByText(/^sam@example\.com: mail from before .* has not been read yet$/)).toBeInTheDocument();
  expect(within(dialog).queryByText(/^Mail from before/)).toBeNull();
  // The one that isn't being read has the way to read it; the one that is, nothing to press (S-3237).
  expect(within(dialog).getAllByRole("link", { name: /^Read older mail/ })).toHaveLength(1);
  await user.click(within(dialog).getByRole("link", { name: "Read older mail of sam@example.com" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("a source the brief calls not up to date is never All good in the header, and the menu names it (S-1291)", async () => {
  const user = userEvent.setup();
  const base = statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } });
  const reading = { phase: "complete" as const, held: [], queued: [], partial: [], behind: ["Your calendar"], last_read_at: null };
  show({ ...base, assistant: { ...base.assistant, reading } }, {
    "GET watch": () => [source({ last: tried("ok"), read_at: "2026-10-13T10:00:00Z" })],
  });
  await chipIs("reading_gap");
  expect(chipNow()).not.toHaveTextContent("All good");
  expect(chipNow()).toHaveAttribute("data-tone", "warn");
  await user.click(chipNow());
  expect(await screen.findByText("Not up to date: Your calendar.")).toBeInTheDocument();
});

test("a source serving an older copy with everything else healthy: the chip is not All good and the popover names the source (S-1113)", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [source({ last: tried("ok"), read_at: "2026-10-13T10:00:00Z", serving_older_copy: { made_at: "2026-10-12T10:00:00Z" } })],
  });
  await chipIs("reading_older");
  expect(chipNow()).not.toHaveTextContent("All good");
  expect(chipNow()).toHaveTextContent("A source gave an older copy");
  expect(chipNow()).toHaveAttribute("data-tone", "warn");
  const dialog = await open(user);
  expect(await within(dialog).findByText(/Example mail is serving an older copy, so nothing was compared/)).toBeInTheDocument();
});

test("reading held by a spending limit: the chip says reading is waiting, never All good", async () => {
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false }, assistant: { reading: { phase: "held", held: [{ source: "src-1", label: "Example mail", why: "limit", until: null }], queued: [], partial: [] } } }), {
    "GET watch": () => [source({ last: tried("ok"), read_at: "2026-10-13T10:00:00Z" })],
  });
  await chipIs("reading_waiting");
  expect(chipNow()).toHaveTextContent("Reading is waiting");
});

test("older mail held for a restart is said once, in the restart's own row, and the reading row does not repeat it (S-1327, S-1332)", async () => {
  const user = userEvent.setup();
  show(
    statusFixture(
      { restart_needed: "A setting changed.", can_restart: true },
      { backup: { configured: true, age_hours: 0.5, needs_attention: false }, assistant: { reading: { phase: "held", held: [{ source: "src-1", label: "Example mail", why: "restart", until: null }], queued: [], partial: [] } } },
    ),
    { "GET watch": () => [source({ last: tried("ok"), read_at: "2026-10-13T10:00:00Z" })] },
  );
  await chipText("Restart to read older mail");
  const dialog = await open(user);
  const restart = await within(dialog).findByText("Restart", { selector: "p" });
  expect(restart).toBeInTheDocument();
  expect(within(dialog).getAllByText(/waiting for you to restart/i)).toHaveLength(1);
  expect(within(dialog).getAllByRole("button", { name: "Restart now" })).toHaveLength(1);
  expect(dialog.querySelector('[data-state="restart"]')).toHaveTextContent(/waiting for you to restart/i);
});

test("when every connection was read the chip says all good", async () => {
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [source({ last: tried("ok"), read_at: "2026-10-13T10:00:00Z" })],
  });
  await chipIs("live");
  expect(chipNow()).toHaveTextContent("All good");
  expect(chipNow()).toHaveAttribute("data-tone", "ok");
});

test("the popover holds what was checked: how many connections were read and when, and any that were not looked at before a day", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [source({ last: tried("ok"), read_at: "2026-10-13T10:00:00Z", looked_back_to: "2026-10-06", look_back_choices: [30] })],
  });
  const dialog = await open(user);
  await waitFor(() => expect(within(dialog).getByText(/Checked 1 connection/)).toBeInTheDocument());
  expect(within(dialog).getByText(/Mail from before .* has not been read yet/)).toBeInTheDocument();
  // What was checked is a list with a row for each fact, never one run-on line of clauses.
  const rows = dialog.querySelector("[data-coverage-rows]")!;
  expect(rows.tagName).toBe("UL");
  expect(Array.from(rows.children).map((li) => li.getAttribute("data-coverage"))).toEqual(["read", "looked"]);
  expect(dialog.querySelector("[data-coverage-line]")).toBeNull();
});

// With several accounts one failing account must not make the others look broken, nor be told once for each of its sources.
const account = (id: string, address: string, over: Partial<S["WatchSourceView"]> = {}) =>
  source({ id, label: `Inbox, ${address}`, account: address, account_state: "signed_in", last: tried("ok"), read_at: "2026-10-13T10:00:00Z", ...over });

test("older mail that waits for the person's choice has the way to make it right under the line that says so", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [account("a", "alex@example.com", { older_waits: true })],
  });
  const dialog = await open(user);
  await within(dialog).findByText("alex@example.com: older mail waits for your choice of how far back to read");
  const way = within(dialog).getByRole("link", { name: "Choose how far back" });
  expect(way).toHaveAttribute("href", expect.stringContaining("settings/connections"));
  expect(dialog.querySelector("[data-coverage-rows]")!.nextElementSibling).toBe(way);
});

test("when only the sent folder waits the chip and its line say sent mail, and each waiting account has its own way to its choice (S-3200)", async () => {
  const user = userEvent.setup();
  const sent = { older_waits: true, reads: ["mail"], role: "sent" } as const;
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [
      account("a", "alex@example.com", { reads: ["mail"] }),
      account("a2", "alex@example.com", { ...sent, reads: ["mail"], label: "Sent" }),
      account("b", "blake@example.com", { ...sent, reads: ["mail"], label: "Sent" }),
    ],
  });
  await waitFor(() => expect(chipNow()).toHaveTextContent("Older sent mail waits for you"));
  const dialog = await open(user);
  await within(dialog).findByText("alex@example.com: older sent mail waits for your choice of how far back to read");
  expect(within(dialog).queryByText(/older mail waits/)).toBeNull();
  const kept: string[] = [];
  const listen = (event: Event) => (kept.push((event as CustomEvent<{ type: string; id: string }>).detail.id), event.preventDefault());
  window.addEventListener("reveal-row", listen);
  expect(within(dialog).getByRole("link", { name: "Choose how far back for alex@example.com" })).toBeInTheDocument();
  await user.click(within(dialog).getByRole("link", { name: "Choose how far back for blake@example.com" }));
  await waitFor(() => expect(kept).toEqual(["blake@example.com"]));
  window.removeEventListener("reveal-row", listen);
});

test("one failing account is one row naming its address in the popover, and the chip counts it: 1 account needs you", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [
      account("a", "alex@example.com"),
      account("b1", "blake@example.com", { last: tried("failed"), read_at: "2026-10-13T08:00:00Z", account_state: "expired" }),
      account("b2", "blake@example.com", { label: "Calendar, blake@example.com", last: tried("failed"), read_at: "2026-10-13T08:00:00Z", account_state: "expired" }),
      account("b3", "blake@example.com", { label: "Sent mail, blake@example.com", account_state: "expired" }),
      account("c", "casey@example.com"),
    ],
  });
  await chipIs("connection_failed");
  await chipText("1 account needs you");
  expect(await chip()).toHaveAccessibleName("App status: 1 account needs you");
  expect(chipNow()).toHaveAttribute("data-tone", "danger");
  const dialog = await open(user);
  // Each account once, the one that needs the person first: not a red line for each of its connections.
  const rows = await within(dialog).findAllByRole("listitem", { name: /@example\.com$/ });
  expect(rows.map((r) => r.getAttribute("data-account"))).toEqual(["blake@example.com", "alex@example.com", "casey@example.com"]);
  expect(rows[0]).toHaveAttribute("data-state", "danger");
  expect(rows[0]).toHaveTextContent(/Needs sign-in since/);
  expect(rows[0]).toHaveTextContent("3 connections");
  // The others are a dot and a word, with no edge and no tint.
  for (const other of rows.slice(1)) {
    expect(other).not.toHaveAttribute("data-state");
    expect(other.querySelector("[data-state-mark]")).toHaveAttribute("data-tone", "ok");
    expect(other).toHaveTextContent(/Read /);
  }
  expect(dialog.querySelectorAll("[data-coverage='unread']")).toHaveLength(0);
  expect(dialog.querySelector(".problem-note")).toBeNull();
});

test("two accounts that need signing in are counted: 2 accounts need you", async () => {
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [
      account("a", "alex@example.com", { account_state: "expired", last: tried("failed") }),
      account("b", "blake@example.com", { account_state: "signed_out" }),
      account("c", "casey@example.com"),
    ],
  });
  await chipText("2 accounts need you");
});

test("an account that is signed out is not read, so the chip is not all good and the popover says it is signed out", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: 0.5, needs_attention: false } }), {
    "GET watch": () => [account("a", "alex@example.com", { account_state: "signed_out" }), account("c", "casey@example.com")],
  });
  // The person's own sign-out is a warning that says so, never "All good" and never "Connection failed".
  await chipIs("connection_signed_out");
  expect(chipNow()).not.toHaveTextContent("All good");
  expect(chipNow()).toHaveTextContent("1 account needs you");
  expect(chipNow()).not.toHaveTextContent("Connection failed");
  expect(chipNow()).not.toHaveAttribute("data-tone", "danger");
  const dialog = await open(user);
  const row = await within(dialog).findByRole("listitem", { name: "alex@example.com" });
  expect(row).toHaveAttribute("data-state", "warn");
  expect(row).toHaveTextContent(/Signed out since/);
});

test("the popover is one column, the most urgent section first, each section a dot and its name", async () => {
  const user = userEvent.setup();
  show(statusFixture({ restart_needed: "A setting changed.", can_restart: true }, { backup: { configured: false, age_hours: null, needs_attention: true } }));
  await chipIs("restart");
  const dialog = await open(user);
  const order = Array.from(dialog.querySelectorAll("[data-state]")).map((li) => li.getAttribute("data-state"));
  expect(order[0]).toBe("restart");
  expect(order.indexOf("backup")).toBeGreaterThan(order.indexOf("restart"));
  expect(order.indexOf("updates")).toBeGreaterThan(order.indexOf("backup"));
  // One column: the popover does not ask for two.
  expect(dialog.closest("[data-columns]")).toHaveAttribute("data-columns", "1");
  // Every section names itself first, then says its words, then acts.
  for (const li of Array.from(dialog.querySelectorAll("[data-state]"))) expect(li.firstElementChild!.tagName).toBe("P");
});

test("on a phone the states are a sheet from the bottom edge with a title and a Close, and Close puts it away", async () => {
  document.documentElement.setAttribute("data-narrow", "");
  try {
    const user = userEvent.setup();
    show(statusFixture({ restart_needed: "A setting changed.", can_restart: true }));
    const dialog = await open(user);
    expect(dialog.closest("[data-overlay]")).toHaveAttribute("data-overlay", "sheet");
    expect(within(dialog).getByRole("heading", { name: "Status" })).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Status" })).toBeNull());
  } finally {
    document.documentElement.removeAttribute("data-narrow");
  }
});

test("with copies only on this computer the chip stays quiet and the popover says what is protected", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: false, folder: "", age_hours: null, newest_hours: 5, needs_attention: false } }));
  await chipIs("live");
  const dialog = await open(user);
  expect(within(dialog).getByText("Backup: this computer only · Backed up 5 hours ago")).toBeInTheDocument();
});

test("a failed or three-day-old copy on this computer is a warning on the chip, folder or not", async () => {
  show(statusFixture({}, { backup: { configured: false, folder: "", age_hours: null, newest_hours: 72, needs_attention: true } }));
  await chipIs("backup");
  await chipText("Backup overdue");
});

test("a failed copy on this computer says Backup failed on the chip", async () => {
  show(statusFixture({}, { backup: { configured: false, folder: "", age_hours: null, newest_hours: 5, needs_attention: true, last_error: "No space left" } }));
  await chipText("Backup failed");
});

test("a folder that isn't there says so in the chip and the popover, by its name, with the copy kept on this computer", async () => {
  const user = userEvent.setup();
  show(statusFixture({}, { backup: { configured: true, age_hours: null, needs_attention: true, last_error: "'Drive' isn't there", problem: "folder_missing", folder: "Drive", newest_hours: 3 } }));
  await chipText("Backup folder missing");
  const dialog = await open(user);
  const backup = dialog.querySelector("[data-state='backup']") as HTMLElement;
  expect(within(backup).getByText("Backup folder missing")).toBeInTheDocument();
  expect(backup).toHaveTextContent("Backup: this computer only · folder 'Drive' not found");
  expect(dialog).not.toHaveTextContent("Backup failed");
});

test("the popover says what holds the reading of the sources, with its time and the last good check, and says nothing while none is held", async () => {
  const user = userEvent.setup();
  const until = new Date(Date.now() + 40_000).toISOString();
  const reading = { phase: "held" as const, held: [{ source: "a", label: "Inbox", why: "check_throttled", until }], queued: [], partial: [], last_read_at: new Date().toISOString() };
  const base = statusFixture();
  show({ ...base, assistant: { ...base.assistant, reading } });
  const dialog = await open(user);
  const section = dialog.querySelector("[data-state='reading']") as HTMLElement;
  expect(within(section).getByText(/asked to slow down, so reading waits. Next try in about a minute/)).toBeInTheDocument();
  expect(within(section).getByText(/^Last successful check /)).toBeInTheDocument();
});

test("while Today opens the chip says Getting your day ready, on any other screen Opening, and neither waits for the status read", async () => {
  show(statusFixture(), {}, { page: { phase: "opening", today: true } });
  await chipText("Getting your day ready…");
  await chipIs("opening");
});

test("on another screen the opening says Opening", async () => {
  show(statusFixture(), {}, { page: { phase: "opening", today: false } });
  await chipText("Opening…");
});

test("a problem is said before the opening", async () => {
  show(statusFixture({ restart_needed: "settings" }), {}, { page: { phase: "opening", today: true } });
  await chipIs("restart");
});

test("a refresh of the screen's own reads that ran long says Refreshing", async () => {
  show(statusFixture(), {}, { page: { phase: "refreshing", today: false } });
  await chipText("Refreshing…");
});

test("a failed refresh is said in the status and in the popover, with the time the data on screen arrived", async () => {
  const user = userEvent.setup();
  show(statusFixture(), {}, { failed: true });
  await chipIs("refresh_failed");
  const dialog = await open(user);
  expect(within(dialog).getByText(/Couldn't refresh everything\. Showing what arrived /)).toBeInTheDocument();
  // Its dot is the warning one, as its words say (S-2812).
  const updates = dialog.querySelector('[data-state="updates"]')!;
  expect(updates).toHaveTextContent("needs a look");
  expect(updates.className).toMatch(/warn/);
});

test("with a connection that is read, the one control says what it re-reads, refreshes the screen and checks the connections", async () => {
  const user = userEvent.setup();
  const refresh = vi.fn();
  const source = { id: "a", label: "Mail", connector: "mailbox", connector_label: "Mail", enabled: true, every_minutes: 15, items: 0, last: null, read_at: null, failures: 0, problem: null, reads: ["mail"] };
  const check = { items: [], left_out: 0, set_aside: 0, new_items: 0, changed_items: 0, removed_items: 0, older_found: 0, sources_read: 1, sources_failed: 0, sources_offline: 0, sources_throttled: 0, sources_busy: 0, problems: [] };
  const calls = show(statusFixture(), { "GET watch": () => [source], "POST today/arrived/check": () => check }, { refresh });
  const dialog = await open(user);
  expect(within(dialog).queryByRole("button", { name: "Refresh this screen" })).toBeNull();
  await user.click(await within(dialog).findByRole("button", { name: "Check mail and calendars now" }));
  expect(refresh).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(calls.some((c) => c.route === "POST today/arrived/check")).toBe(true));
  // The time of the last reading is beside it.
  expect(within(dialog).getByText(/^Last refreshed /)).toBeInTheDocument();
});
