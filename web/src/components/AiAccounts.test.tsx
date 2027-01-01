import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { resetAccountChecks, setAccountCheck } from "../lib/account-checks";
import { setClockZone } from "../lib/dates";
import { RestartNotice, RestartProvider } from "../lib/restart";
import { Refuse, fakeApi, renderApp, setupView } from "../test-utils";
import { AiAccounts } from "./AiAccounts";

// The times in these made-up answers are UTC's, and are read here on a person's clock that is UTC's too, whatever zone the computer
// running the tests is in.
beforeEach(() => setClockZone("UTC"));
afterEach(() => setClockZone(null));

/** The amount the person asked to be asked above. */
const LIMIT = { key: "ai.budgets.confirm_above_usd", value: 0.1 };

// Names are made up here: the service shown comes from the catalog entry the account says it was made from.
const KINDS = [
  { id: "service-a", name: "Service A", adapter: "adapter-one", base_url: "", needs_key: true, note: "" },
  { id: "app-a", name: "App A", adapter: "adapter-two", base_url: "", needs_key: false, note: "", program: "app-a-cli", model_examples: ["alpha", "beta"] },
] as S["EndpointView"][];

const hoursAgo = (n: number) => new Date(Date.now() - n * 3_600_000).toISOString();

const account = (name: string, extra: Partial<S["AiAccountView"]> = {}): S["AiAccountView"] => ({
  name,
  label: "",
  kind: "service-a",
  adapter: "adapter-one",
  base_url: null,
  models: { everyday: "model-a" },
  used_for: [],
  backup_for: [],
  has_key: true,
  key_state: extra.has_key === false ? "none" : "saved",
  key_where: null,
  key_ending: false,
  wait_seconds: 90,
  answered_at: null,
  spent_today_usd: 0, equivalent_today_usd: 0,
  checked_for: [],
  check_failed_for: [],
  checked_at: null,
  paused_until: null,
  check_usd: null,
  accepted_unchecked: false,
  ...extra,
});

// The settings' ids are never shown: the rows carry the names the person gave.
const LIST = [
  account("main", { label: "Main account", used_for: ["routine", "deep"], answered_at: hoursAgo(2), spent_today_usd: 1.2 }),
  account("second", { label: "Second account", kind: "app-a", has_key: false, key_state: "none", backup_for: ["routine", "deep"], checked_for: ["routine", "deep"], checked_at: "2026-10-14T09:00:00+00:00", models: { default: "default" } }),
  account("trial", { label: "Trial account", key_state: "missing", has_key: true }),
];

const SAVED = { changes: [], fingerprint: "fp-2", needs_restart: false };

/** What the service lists for any saved account in these tests. */
const LISTED = { models: ["model-a", "model-b", "model-y", "model-z"].map((id) => ({ id })), problem: null };
const EVERYDAY = "AI model for everyday work";
const HARDER = "AI model for harder work";
const HARDER_OPTIONAL = "AI model for harder work (optional)";

function api(extra: Record<string, (body: unknown) => unknown> = {}) {
  return fakeApi({
    "GET ai/accounts": () => LIST,
    "GET ai/endpoints": () => KINDS,
    "GET settings": () => ({ fingerprint: "fp-1", items: [LIMIT] }),
    "GET setup": () => ({ steps: [], finished: false, local: true }),
    "GET ai/skills": () => ({ min_score: 0.8, stale_days: 60, accounts: [] }),
    "POST ai/models": () => LISTED,
    ...extra,
  });
}

const open = (local = true) => renderApp(<AiAccounts local={local} />);
const row = async (name: string) => (await screen.findByText(name, { selector: "li[data-row] span[id$='-title']" })).closest("li") as HTMLElement;
const menu = async (user: ReturnType<typeof userEvent.setup>, name: string, item: string) => {
  await user.click(within(await row(name)).getByRole("button", { name: `More actions for ${name}` }));
  await user.click(await screen.findByRole("menuitem", { name: item }));
};
/** The list of a models field, once the service's answer has come. */
const modelList = async (label: string) => {
  const field = await screen.findByRole("combobox", { name: label });
  await waitFor(() => expect(field).toBeEnabled());
  return field;
};
const pick = async (user: ReturnType<typeof userEvent.setup>, label: string, model: string) => {
  await user.click(await modelList(label));
  await user.click(await screen.findByRole("option", { name: model }));
};
const answered = (name: string) => () => [{ tier: "account", account: name, main: false, ok: true, detail: "answered" }];

test("a heading with the count, the account that does the work, the one that stands in, and every kind of work backed up", async () => {
  api();
  open();
  expect(await screen.findByRole("heading", { name: /AI accounts/ })).toHaveTextContent("AI accounts3");
  const summary = screen.getByRole("group", { name: "Who does the work" });
  expect(summary).toHaveTextContent("Main account does Helper's work if it can't answer, Second account takes over.");
  expect(summary.querySelector("[data-icon='arrow-right']")).not.toBeNull();
  expect(summary).toHaveTextContent("Every kind of work has a backup");
  expect(within(summary).getByText("Main account", { selector: "strong" })).toBeInTheDocument();
});

test("a backup that is set to take over but cannot see the work is not called a complete backup", async () => {
  api({
    "GET ai/accounts": () => [
      account("main", { label: "Main account", used_for: ["routine", "deep"] }),
      account("second", {
        label: "Second account",
        backup_for: ["routine", "deep"],
        backup_limits: [
          { tier: "routine", why: "data" },
          { tier: "deep", why: "data" },
        ],
      }),
    ],
  });
  open();
  const summary = await screen.findByRole("group", { name: "Who does the work" });
  expect(summary).not.toHaveTextContent("Every kind of work has a backup");
  expect(summary).toHaveTextContent("isn't allowed to read your work mail and notes");
  expect(summary).toHaveTextContent("Settings");
  expect(summary).not.toHaveTextContent("takes over");
  expect(within(summary).queryByRole("button", { name: "Add one" })).not.toBeInTheDocument();
});

test("a backup that cannot read a picture or a voice note says so before anything fails", async () => {
  api({
    "GET ai/accounts": () => [
      account("main", { label: "Main account", used_for: ["routine", "deep"] }),
      account("second", {
        label: "Second account",
        backup_for: ["routine", "deep"],
        backup_limits: [
          { tier: "routine", why: "pictures" },
          { tier: "routine", why: "voice" },
        ],
      }),
    ],
  });
  open();
  const summary = await screen.findByRole("group", { name: "Who does the work" });
  expect(summary).toHaveTextContent("can't read a picture or turn a voice note into text");
  expect(summary).toHaveTextContent("everyday work");
  expect(summary).not.toHaveTextContent("Every kind of work has a backup");
  expect(summary).toHaveTextContent("takes over");
});

test("harder work with no backup says so and offers Add one", async () => {
  const user = userEvent.setup();
  const onAdd = vi.fn();
  api({
    "GET ai/accounts": () => [
      account("main", { label: "Main account", used_for: ["routine", "deep"] }),
      account("second", { label: "Second account", backup_for: ["routine"] }),
    ],
  });
  renderApp(<AiAccounts local onAdd={onAdd} />);
  const summary = await screen.findByRole("group", { name: "Who does the work" });
  expect(summary).toHaveTextContent("Harder work has no backup");
  await user.click(within(summary).getByRole("button", { name: "Add one" }));
  expect(onAdd).toHaveBeenCalledTimes(1);
});

test("with no backup account at all, the summary says none is set and that work waits", async () => {
  api({ "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"] })] });
  open();
  const summary = await screen.findByRole("group", { name: "Who does the work" });
  expect(summary).toHaveTextContent("No backup account is set. If the main account can't answer, work waits");
  expect(summary).not.toHaveTextContent("stands in");
});

test("an account whose harder work is on a stronger model says so in its summary, without naming either model", async () => {
  api({ "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"], splits_work: true, models: { everyday: "model-a", harder: "model-b" } })] });
  open();
  const main = await row("Main account");
  expect(main).toHaveTextContent("Does all of your assistant's work: the quick jobs on a lighter model, the harder jobs and learning from your corrections on a stronger one");
  expect(main).not.toHaveTextContent("model-b");
});

test("every row says where what it reads goes, from its address: only a local one says it stays on this computer", async () => {
  api({
    "GET ai/accounts": () => [
      account("here", { label: "Here account", data_path: "local", data_path_detail: null, data_path_host: "localhost" }),
      account("lan", { label: "Network account", data_path: "remote", data_path_detail: "network", data_path_host: "192.168.1.20" }),
      account("far", { label: "Far account", data_path: "remote", data_path_detail: "service", data_path_host: "api.service-a.example.com" }),
      account("prog", { label: "Program account", kind: "app-a", data_path: "unknown", data_path_detail: "program", data_path_host: "" }),
    ],
  });
  open();
  expect(await row("Here account")).toHaveTextContent("Stays on this computer");
  expect(await row("Network account")).toHaveTextContent("Goes to another computer on your network");
  expect(await row("Network account")).not.toHaveTextContent("Stays on this computer");
  expect(await row("Far account")).toHaveTextContent("Goes to api.service-a.example.com");
  expect(await row("Program account")).toHaveTextContent("Where its model runs isn't known");
  expect(await row("Program account")).not.toHaveTextContent("Stays on this computer");
});

test("every row says its role in words, its own name, what it covers, its state in words, and shows no id", async () => {
  api();
  open();
  const main = await row("Main account");
  expect(main).toHaveTextContent("In use");
  expect(main).toHaveTextContent("Does all of your assistant's work, the quick jobs and the harder ones · Service A · Pay as you go");
  expect(main).toHaveTextContent("Ready · answered 2 hours ago · $1.20 today");
  const second = await row("Second account");
  expect(second).toHaveTextContent("Backup");
  expect(second).toHaveTextContent("Takes over if the account doing the work can't answer · App A · Signed-in app");
  expect(second).toHaveTextContent("Works · checked Oct 14");
  const trial = await row("Trial account");
  expect(trial).toHaveTextContent("Not in use");
  expect(trial).toHaveTextContent("Not doing any of your assistant's work yet");
  expect(trial).toHaveTextContent("Access key not found on this computer");
  // A state that needs attention has an icon as well as words, and no id of the settings is on screen.
  expect(trial.querySelector('[data-icon="alert"]')).not.toBeNull();
  expect(document.body).not.toHaveTextContent(/\b(main|second|trial)\b(?! account)/);
});

test("an account the person didn't name is called by its service, and one with no service by a plain name", async () => {
  api({ "GET ai/accounts": () => [account("a1", { used_for: ["routine"] }), account("a2", { kind: "gone-kind" }), account("a3", { kind: null })] });
  open();
  expect(await row("Service A account")).toBeInTheDocument();
  expect((await screen.findAllByText("AI account", { selector: "span[id$=title]" })).length).toBe(2);
});

test("accounts that do the work come first, then backups, then the rest; a broken one is last in its group", async () => {
  api({
    "GET ai/accounts": () => [
      account("idle", { label: "Idle" }),
      account("lost", { label: "Lost", key_state: "missing", used_for: ["routine"] }),
      account("busy", { label: "Busy", used_for: ["routine"] }),
      account("spare", { label: "Spare", backup_for: ["routine"], check_failed_for: ["routine"] }),
      account("stand", { label: "Stand", backup_for: ["deep"] }),
    ],
  });
  open();
  await row("Busy");
  const names = Array.from(document.querySelectorAll("li[data-row] span[id$=title]")).map((n) => n.textContent);
  expect(names).toEqual(["Busy", "Lost", "Stand", "Spare", "Idle"]);
});

test("the one next step follows the state: add its key or see why; every other row has no Test button, since an account is tested when added", async () => {
  api({
    "GET ai/accounts": () => [
      account("main", { label: "Main", used_for: ["routine", "deep"], answered_at: hoursAgo(1) }),
      account("keyless", { label: "Keyless", key_state: "missing" }),
      account("fresh", { label: "Fresh" }),
      account("broke", { label: "Broke", backup_for: ["deep"], check_failed_for: ["deep"] }),
      account("paused", { label: "Paused", backup_for: ["routine"], paused_until: "2026-10-16T14:20:00+00:00" }),
    ],
  });
  open();
  const buttons = async (name: string) => within(await row(name)).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent);
  expect(await buttons("Keyless")).toEqual(["Add the access key for Keyless", "More actions for Keyless"]);
  expect(await buttons("Fresh")).toEqual(["More actions for Fresh"]);
  expect(await buttons("Broke")).toEqual(["See why Broke's check failed", "More actions for Broke"]);
  expect(await buttons("Paused")).toEqual(["More actions for Paused"]);
  expect(await buttons("Main")).toEqual(["More actions for Main"]);
  expect(await row("Fresh")).toHaveTextContent("Not tested yet");
  expect(await row("Broke")).toHaveTextContent("Check failed for harder work");
  expect(await row("Paused")).toHaveTextContent(/Paused until .*2:20.* \(usage limit\)/);
});

test("an account being checked reads Checking, never Not tested yet (S-0918)", async () => {
  api({ "GET ai/accounts": () => [account("fresh", { label: "Fresh" })] });
  setAccountCheck("fresh", { running: "routine", failed: null });
  open();
  const shown = await row("Fresh");
  expect(shown).toHaveTextContent("Checking it with the saved settings");
  expect(shown).not.toHaveTextContent("Not tested yet");
  resetAccountChecks();
});

test("a row says what the account may see and whether its price is known (S-0918)", async () => {
  api({
    "GET ai/accounts": () => [
      account("every", { label: "Every", content_levels: null, price: { kind: "priced", uses: [{ tiers: ["routine"], input_per_million: 1, output_per_million: 5 }], varies: false } }),
      account("some", { label: "Some", content_levels: ["private", "open"], price: { kind: "unknown", uses: [], varies: false } }),
    ],
  });
  open();
  const every = await row("Every");
  expect(every).toHaveTextContent("Takes every kind of item, and an area only when you tick it there");
  expect(every).toHaveTextContent("Price: $1.00 to read and $5.00 to write, per million text units");
  const some = await row("Some");
  expect(some).toHaveTextContent("Takes only private, open items");
  expect(some).toHaveTextContent("Price unknown");
});

test("the account that will do the work is called in use only once the assistant is on (S-3108)", async () => {
  api({ "GET setup": () => setupView([], { first_go_given: false }) });
  const before = open();
  const main = await row("Main account");
  await waitFor(() => expect(main).toHaveTextContent("Not on yet"));
  expect(screen.queryByText("In use")).toBeNull();
  before.unmount();
  api({ "GET setup": () => setupView([], { first_go_given: true }) });
  open();
  const on = await row("Main account");
  expect(on).toHaveTextContent("In use");
  expect(screen.queryByText("Not on yet")).toBeNull();
});

test("rates that differ by kind of work say so and open in place, naming no model; an included account says Included (S-0918)", async () => {
  const onCompare = vi.fn();
  api({
    "GET ai/accounts": () => [
      account("varied", { label: "Varied", models: { everyday: "model-secret-a", harder: "model-secret-b" }, price: { kind: "priced", varies: true, uses: [{ tiers: ["routine"], input_per_million: 1, output_per_million: 5 }, { tiers: ["deep"], input_per_million: 3, output_per_million: 15 }] } }),
      account("flat", { label: "Flat", price: { kind: "included", uses: [], varies: false } }),
    ],
  });
  renderApp(<AiAccounts local onCompare={onCompare} />);
  const varied = await row("Varied");
  expect(varied).toHaveTextContent("Price differs by kind of work");
  const open = within(varied).getByRole("button", { name: "See the rate for each kind of work" });
  expect(open).toHaveAttribute("aria-expanded", "false");
  await userEvent.setup().click(open);
  expect(open).toHaveAttribute("aria-expanded", "true");
  expect(varied).toHaveTextContent("everyday work: $1.00 to read and $5.00 to write, per million text units");
  expect(varied).toHaveTextContent("harder work: $3.00 to read and $15.00 to write, per million text units");
  expect(varied.textContent).not.toMatch(/model-secret/);
  expect(onCompare).not.toHaveBeenCalled();
  expect(await row("Flat")).toHaveTextContent("Included: no charge for each use on this account");
});

test("a subscription's cost today is said as an estimate of what it would cost on a key, never as an amount spent", async () => {
  api({
    "GET ai/accounts": () => [
      account("plan", { label: "Plan", subscription: true, answered_at: hoursAgo(1), spent_today_usd: 0, equivalent_today_usd: 0.26 }),
      account("metered", { label: "Metered", answered_at: hoursAgo(1), spent_today_usd: 0.4 }),
    ],
  });
  open();
  expect(await row("Plan")).toHaveTextContent("about $0.26 today if it were on a key (an estimate, not charged)");
  expect((await row("Plan")).textContent).not.toMatch(/\$0\.26 today(?! if)/);
  expect(await row("Metered")).toHaveTextContent("$0.40 today");
  expect((await row("Metered")).textContent).not.toMatch(/estimate/);
});

test("an account with nothing left and no reset reads out of credit when pay-per-use and plan allowance used up when a subscription", async () => {
  api({
    "GET ai/accounts": () => [
      account("metered", { label: "Metered", paused_until: "9999-01-01T00:00:00+00:00" }),
      account("plan", { label: "Plan", paused_until: "9999-01-01T00:00:00+00:00", subscription: true }),
    ],
  });
  open();
  expect(await row("Metered")).toHaveTextContent("Out of credit.");
  expect(await row("Plan")).toHaveTextContent("Plan allowance used up.");
  expect((await row("Plan")).textContent).not.toMatch(/credit|9999/);
});

test("an account held for a refused key reads so in its row, never out of credit (S-1739)", async () => {
  api({
    "GET ai/accounts": () => [account("metered", { label: "Metered", paused_until: "9999-01-01T00:00:00+00:00", hold_cause: "auth" })],
  });
  open();
  expect(await row("Metered")).toHaveTextContent("Metered refused its key. Pending work is saved.");
  expect((await row("Metered")).textContent).not.toMatch(/credit|9999/);
});

test("an account its lock-down check holds reads so in its row, never out of credit (S-1791)", async () => {
  api({
    "GET ai/accounts": () => [account("agent", { label: "Agent", paused_until: "9999-01-01T00:00:00+00:00", hold_cause: "unsafe" })],
  });
  open();
  expect(await row("Agent")).toHaveTextContent("Agent can't be used safely yet. No check has shown that it can't read your files or open web pages.");
  expect((await row("Agent")).textContent).not.toMatch(/credit|allowance|9999/);
});

test("an account whose model holds too little for a message reads so in its row, never out of credit (S-2538)", async () => {
  api({
    "GET ai/accounts": () => [account("local", { label: "Local", paused_until: "9999-01-01T00:00:00+00:00", hold_cause: "too_long" })],
  });
  open();
  expect(await row("Local")).toHaveTextContent("Local's model can't hold a whole message. Pending work is saved. Give the model a longer context length");
  expect((await row("Local")).textContent).not.toMatch(/credit|allowance|9999/);
});

test("a key that ends soon says so in the state line; a far end date is a quiet part of the line above", async () => {
  api({
    "GET ai/accounts": () => [
      account("soon", { label: "Soon", key_ending: true, credential_expires: "2026-11-30" }),
      account("far", { label: "Far", credential_expires: "2027-01-31", answered_at: hoursAgo(1) }),
    ],
  });
  open();
  expect(await row("Soon")).toHaveTextContent("Access key stops working on Nov 30");
  expect(await row("Far")).toHaveTextContent("Ready · answered 1 hour ago");
  expect(await row("Far")).toHaveTextContent("access key ends Jan 31");
});

test("the menu holds the rest: test, make main, use as backup or stop, models, key, end date, rename, remove", async () => {
  const user = userEvent.setup();
  api();
  open();
  const items = async (name: string) => {
    await user.click(within(await row(name)).getByRole("button", { name: `More actions for ${name}` }));
    const found = (await screen.findAllByRole("menuitem")).map((i) => i.textContent);
    await user.keyboard("{Escape}");
    return found;
  };
  expect(await items("Main account")).toEqual(["Test", "Change AI models", "Replace access key", "Set the access key's expiry date", "Set how long it has to answer", "Rename", "Remove"]);
  expect(await items("Second account")).toEqual(["Test", "Make this the main account", "Stop using as backup", "Change AI models", "Replace access key", "Set the access key's expiry date", "Set how long it has to answer", "Rename", "Remove"]);
  // Its key is missing, so it can't be made the main account or a backup until one is added.
  expect(await items("Trial account")).toEqual(["Test", "Change AI models", "Replace access key", "Set the access key's expiry date", "Set how long it has to answer", "Rename", "Remove"]);
});

test("a check that costs less than a cent says so, never a fraction of one (S-3108)", async () => {
  const user = userEvent.setup();
  api({
    "GET ai/accounts": () => [
      account("main", { label: "Main account", used_for: ["routine", "deep"], answered_at: hoursAgo(1) }),
      account("trial", { label: "Trial account", answered_at: hoursAgo(5) }),
    ],
    "POST ai/accounts/trial/switch-estimate": () => ({ offered: true, usd: 0.0021, cases: 1, runs: 1 }),
  });
  open();
  await user.click(within(await row("Trial account")).getByRole("button", { name: "More actions for Trial account" }));
  const make = await screen.findByRole("menuitem", { name: /Make this the main account/ });
  await waitFor(() => expect(make).toHaveTextContent("Switch and check (less than a cent)"));
  expect(make).not.toHaveTextContent(/\$/);
});

test("Make this the main account shows its check and cost under it, switches, and keeps the one it replaces as the backup when that passes its check", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [
      account("main", { label: "Main account", used_for: ["routine", "deep"], answered_at: hoursAgo(1) }),
      account("trial", { label: "Trial account", answered_at: hoursAgo(5) }),
    ],
    "POST ai/accounts/trial/switch-estimate": () => ({ offered: true, usd: 0.8, needs_go: true, confirm_above_usd: 0.1, left_today_usd: 5, cases: 4, runs: 1 }),
    "POST ai/accounts/trial/switch-check": () => ({ saved: SAVED, checking: true }),
    "POST ai/accounts/main/test?tier=routine&model=everyday": answered("main"),
    "POST ai/accounts/main/test?tier=deep&model=everyday": answered("main"),
    "POST ai/accounts/main": () => SAVED,
  });
  open();
  await user.click(within(await row("Trial account")).getByRole("button", { name: "More actions for Trial account" }));
  const make = await screen.findByRole("menuitem", { name: /Make this the main account/ });
  expect(make).toHaveTextContent("Switch and check (about $0.80)");
  await user.click(make);
  // $0.80 is more than the $0.10 the person asked to be asked about, so it waits for their go.
  expect(await within(await row("Trial account")).findByRole("alert")).toHaveTextContent("This would cost about $0.80, more than the $0.10 you set for asking first.");
  expect(calls.some((c) => c.route === "POST ai/accounts/trial/switch-check")).toBe(false);
  await user.click(screen.getByRole("button", { name: "Go ahead" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST ai/accounts/trial/switch-check")?.body).toEqual({ fingerprint: "fp-1", use: { routine: "everyday", deep: "everyday" }, confirmed: true }),
  );
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST ai/accounts/main")?.body).toEqual({ fingerprint: "fp-1", backup: { routine: "everyday", deep: "everyday" } }),
  );
  expect(await screen.findByText("Helper now works with Trial account. Main account is the backup if it can't answer.")).toBeInTheDocument();
});

test("a switch whose check nobody can price, or that costs more than is left today, says so and waits for the go", async () => {
  const user = userEvent.setup();
  let offer: Record<string, unknown> = { offered: true, usd: null, needs_go: true, confirm_above_usd: 0.1, left_today_usd: 2, cases: 4, runs: 1 };
  const calls = api({ "POST ai/accounts/main/switch-estimate": () => offer, "POST ai/accounts/main/switch-check": () => ({ saved: SAVED, checking: true }) });
  open();
  await menu(user, "Main account", "Change AI models");
  await pick(user, EVERYDAY, "model-z");
  await user.click(await screen.findByRole("button", { name: "Switch and check" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("What the check would cost isn't known: this account doesn't say what it costs.");
  offer = { ...offer, usd: 3 };
  await pick(user, EVERYDAY, "model-y");
  await user.click(await screen.findByRole("button", { name: "Switch and check (about $3.00)" }));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("This would cost about $3.00, more than the $2.00 left of your daily limit."));
  expect(calls.some((c) => c.route === "POST ai/accounts/main/switch-check")).toBe(false);
  await user.click(screen.getByRole("button", { name: "Go ahead" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/main/switch-check")?.body).toMatchObject({ confirmed: true }));
});

test("the check of a switch says how far it is and what it cost, and Stop stops it; one that stopped says why", async () => {
  const user = userEvent.setup();
  let checks: S["AiSwitchProgress"][] = [{ tier: "routine", account: "main", model: "everyday", checking: true, why: null, done: 6, total: 15, spent_usd: 0.18, cost_unknown: false }];
  const calls = api({
    "GET ai/switches": () => checks,
    "POST ai/switch/routine/stop": () => {
      checks = [{ ...checks[0], checking: false, why: "You stopped it." }];
      return { ok: true };
    },
  });
  open();
  expect(await screen.findByText("Checking everyday work on Main account. 6 of 15 done. $0.18 spent.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Stop checking everyday work on Main account" }));
  expect(await screen.findByText("The check of everyday work on Main account didn't finish. You stopped it. 6 of 15 done. $0.18 spent.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Stop checking/ })).toBeNull();
  expect(calls.filter((c) => c.route === "POST ai/switch/routine/stop")).toHaveLength(1);
});

test("the check of a switch to a model with no known price says the cost isn't known, never that nothing was spent", async () => {
  api({
    "GET ai/switches": () => [
      { tier: "routine", account: "main", model: "everyday", checking: true, why: null, done: 6, total: 15, spent_usd: 0, cost_unknown: true },
      { tier: "deep", account: "main", model: "harder", checking: false, why: "You stopped it.", done: 2, total: 15, spent_usd: 0, cost_unknown: true },
    ],
  });
  open();
  expect(await screen.findByText("Checking everyday work on Main account. 6 of 15 done. The cost isn't known.")).toBeInTheDocument();
  expect(screen.getByText(/You stopped it\. 2 of 15 done\. The cost isn't known\./)).toBeInTheDocument();
  expect(screen.queryByText(/\$0\.00/)).toBeNull();
});

test("when the account it replaces fails its check it is not made a backup, and the switch still happens", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"] }), account("trial", { label: "Trial account" })],
    "POST ai/accounts/trial/switch-estimate": () => ({ offered: false }),
    "POST ai/accounts/main/test?tier=routine&model=everyday": () => [{ tier: "account", account: "main", main: true, ok: false, detail: "refused" }],
    "POST ai/accounts/trial": () => SAVED,
  });
  open();
  await menu(user, "Trial account", "Make this the main account");
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/trial")?.body).toEqual({ fingerprint: "fp-1", use: { routine: "everyday", deep: "everyday" } }));
  expect(await screen.findByText("Helper now uses Trial account. Main account failed its test and isn't a backup.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST ai/accounts/main")).toBe(false);
});

test("when removing deletes the saved key at once, Remove asks first and says the key is lost even if Undo restores the account", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"] }), account("trial", { label: "Trial account", removal_deletes_sign_in: true })],
    "POST ai/accounts/trial/remove": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }),
  });
  open();
  await menu(user, "Trial account", "Remove");
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText(/Its saved key is deleted from this computer now\. Undo brings the account back, but not the key/)).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
  expect(calls.some((c) => c.route === "POST ai/accounts/trial/remove")).toBe(false);
  await user.click(within(dialog).getByRole("button", { name: "Remove it and delete the key" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/accounts/trial/remove")).toBe(true));
});

test("a screen that was out of date: the server refuses, the question opens with the cursor on Cancel, its button sends the yes, and Cancel sends nothing more", async () => {
  const user = userEvent.setup();
  const calls = api({
    "POST ai/accounts/trial/remove": (sent) =>
      (sent as { delete_sign_in?: boolean }).delete_sign_in
        ? { changes: [], fingerprint: "fp-2", needs_restart: false }
        : new Refuse(428, "Removing this deletes its saved sign-in from this computer now."),
  });
  open();
  await menu(user, "Trial account", "Remove");
  let dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText(/Its saved key is deleted from this computer now\. Undo brings the account back, but not the key/)).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(calls.filter((c) => c.route === "POST ai/accounts/trial/remove")).toHaveLength(1);
  await menu(user, "Trial account", "Remove");
  dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: "Remove it and delete the key" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST ai/accounts/trial/remove").at(-1)?.body).toEqual({ fingerprint: "fp-1", delete_sign_in: true }));
});

test("with no key saved to lose, even with no grace period, Remove acts at once with Undo and asks nothing", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET settings": () => ({ fingerprint: "fp-1", items: [LIMIT], kept_secrets_undo_minutes: 0 }),
    "POST ai/accounts/trial/remove": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }),
  });
  open();
  await menu(user, "Trial account", "Remove");
  expect(screen.queryByRole("dialog")).toBeNull();
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/accounts/trial/remove")).toBe(true));
});

test("Remove acts at once, reads back with Undo, and Undo posts the change back to the settings", async () => {
  const user = userEvent.setup();
  const before = { adapter: "adapter-one", models: { everyday: "model-a" } };
  const calls = api({
    "POST ai/accounts/trial/remove": () => ({
      changes: [{ key: "ai.providers.trial", before, after: null, was_default: false, is_default: true }],
      fingerprint: "fp-2",
      needs_restart: false,
    }),
    "POST settings": () => ({ changes: [], fingerprint: "fp-3", needs_restart: false }),
  });
  open();
  await menu(user, "Trial account", "Remove");
  expect(screen.queryByRole("dialog")).toBeNull();
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/trial/remove")?.body).toEqual({ fingerprint: "fp-1" }));
  expect(await screen.findByText("Removed Trial account.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST settings")?.body).toEqual({ changes: { "ai.providers.trial": before }, reset: [], fingerprint: "fp-2" }));
});

test("removing the main account when a backup exists hands the work to it and says so in the toast", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/accounts/main/remove": () => ({ ...SAVED, changes: [{ key: "ai.providers.main", before: {}, after: null, was_default: false, is_default: true }] }) });
  open();
  await user.click(within(await row("Main account")).getByRole("button", { name: "More actions for Main account" }));
  // With a backup the menu says nothing more than Remove.
  await user.click(await screen.findByRole("menuitem", { name: "Remove" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/main/remove")?.body).toEqual({ fingerprint: "fp-1", take_over: "second" }));
  expect(await screen.findByText("Removed Main account. Second account now does Helper's work.")).toBeInTheDocument();
});

test("removing the main account with no backup says so in the menu before the click and in the toast after", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"] })],
    "POST ai/accounts/main/remove": () => ({ ...SAVED, changes: [{ key: "ai.providers.main", before: {}, after: null, was_default: false, is_default: true }] }),
  });
  open();
  await user.click(within(await row("Main account")).getByRole("button", { name: "More actions for Main account" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove · Helper will have no account for its work" }));
  // Taking away the account its work runs on stops that work, so it asks first (sweep X76).
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByRole("heading", { name: "Remove Main account?" })).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST ai/accounts/main/remove")).toBe(false);
  await user.click(within(dialog).getByRole("button", { name: "Remove it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/main/remove")?.body).toEqual({ fingerprint: "fp-1" }));
  expect(await screen.findByText("Removed Main account. Helper has no account for its work.")).toBeInTheDocument();
});

test("cancelling the question about removing the account the work runs on removes nothing", async () => {
  const user = userEvent.setup();
  const calls = api({ "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"] })] });
  open();
  await user.click(within(await row("Main account")).getByRole("button", { name: "More actions for Main account" }));
  await user.click(await screen.findByRole("menuitem", { name: "Remove · Helper will have no account for its work" }));
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls.some((c) => c.route === "POST ai/accounts/main/remove")).toBe(false);
});

test("a change that needs a restart asks first and never restarts by itself", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/accounts/trial/remove": () => ({ ...SAVED, needs_restart: true }) });
  renderApp(
    <RestartProvider hellos={1}>
      <RestartNotice />
      <AiAccounts local />
    </RestartProvider>,
  );
  await menu(user, "Trial account", "Remove");
  await waitFor(() => expect(document.querySelector(".restart-slot")).toHaveTextContent("Restart to finish this change?"));
  expect(calls.some((c) => c.route === "POST restart")).toBe(false);
});

test("a refused removal shows the server's words in the row", async () => {
  const user = userEvent.setup();
  api({ "POST ai/accounts/trial/remove": () => new Refuse(404, "There is no account called trial.") });
  open();
  await menu(user, "Trial account", "Remove");
  expect(await within(await row("Trial account")).findByRole("alert")).toHaveTextContent("There is no account called trial.");
});

test("Test calls the account's own test and shows its one result line", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/accounts/main/test": answered("main") });
  open();
  await menu(user, "Main account", "Test");
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/accounts/main/test")).toBe(true));
  expect(calls.some((c) => c.route === "POST ai/test")).toBe(false);
  expect(await within(await row("Main account")).findByText("Answered")).toBeInTheDocument();
  expect(await row("Main account")).toHaveTextContent("Answered");
});

test("Test of an account on an older program passes and shows the advice line", async () => {
  const user = userEvent.setup();
  const note = "Some Agent 1.0.1 is older than the tested 1.0.5: update it with its own update.";
  api({ "POST ai/accounts/main/test": () => [{ tier: "account", account: "main", main: true, ok: true, detail: "answered", program_note: note }] });
  open();
  await menu(user, "Main account", "Test");
  const shown = await row("Main account");
  expect(await within(shown).findByText("Answered")).toBeInTheDocument();
  expect(shown.querySelector("[data-program-note]")).toHaveTextContent(note);
});

test("See why runs the check again and shows what went wrong", async () => {
  const user = userEvent.setup();
  api({
    "GET ai/accounts": () => [account("broke", { label: "Broke", backup_for: ["deep"], check_failed_for: ["deep"] })],
    "POST ai/accounts/broke/test": () => [{ tier: "account", account: "broke", main: false, ok: false, detail: "The key was refused." }],
  });
  open();
  await user.click(within(await row("Broke")).getByRole("button", { name: "See why Broke's check failed" }));
  expect(await within(await row("Broke")).findByText(/Didn't answer: The key was refused\./)).toBeInTheDocument();
  expect((await row("Broke")).querySelector("[data-icon='close']")).not.toBeNull();
});

test("Add its key opens the key form with the cursor in it, and the new key is sent once and not kept on screen", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/accounts/trial": () => SAVED });
  open();
  await user.click(within(await row("Trial account")).getByRole("button", { name: "Add the access key for Trial account" }));
  const field = await screen.findByLabelText("New access key");
  expect(field).toHaveAttribute("type", "password");
  await waitFor(() => expect(field).toHaveFocus());
  const save = screen.getByRole("button", { name: "Save" });
  expect(save).toBeDisabled();
  await user.type(field, "fresh-secret");
  await user.click(save);
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/trial")?.body).toEqual({ fingerprint: "fp-1", key: "fresh-secret" }));
  expect(await screen.findByText("Replaced the access key for Trial account.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByLabelText("New access key")).toBeNull());
});

test("on a hosted app Replace key asks where the key is and sends a reference", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/accounts/trial": () => SAVED });
  open(false);
  await menu(user, "Trial account", "Replace access key");
  await user.type(await screen.findByLabelText("Where the access key is kept"), "env:MODEL_KEY");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/trial")?.body).toEqual({ fingerprint: "fp-1", key_ref: "env:MODEL_KEY" }));
});

test("Set the access key's expiry date sends the day, and clearing it sends the clearing", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [account("spare", { label: "Spare" }), account("dated", { label: "Dated", credential_expires: "2027-01-31" })],
    "POST ai/accounts/spare": () => SAVED,
    "POST ai/accounts/dated": () => SAVED,
  });
  open();
  await menu(user, "Spare", "Set the access key's expiry date");
  const field = await screen.findByRole("textbox", { name: /Expiry date, if known/ });
  expect(field).toHaveAttribute("data-kind", "date");
  await user.type(field, "2027-02-15");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/spare")?.body).toEqual({ fingerprint: "fp-1", credential_expires: "2027-02-15" }));
  await menu(user, "Dated", "Set the access key's expiry date");
  await user.clear(await screen.findByRole("textbox", { name: /Expiry date, if known/ }));
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/dated")?.body).toEqual({ fingerprint: "fp-1", clear_credential_expires: true }));
});

test("Set how long it has to answer starts on the wait it has, takes only a number in range, and sends it (S-1866)", async () => {
  const user = userEvent.setup();
  const calls = api({ "GET ai/accounts": () => [account("slow", { label: "Slow" }), account("agent", { label: "Program", adapter: "cli-agent" })], "POST ai/accounts/slow": () => SAVED });
  open();
  await menu(user, "Slow", "Set how long it has to answer");
  const field = await screen.findByRole("spinbutton", { name: "Seconds to wait for it" });
  await waitFor(() => expect(field).toHaveFocus());
  expect(field).toHaveValue(90);
  const saves = screen.getByRole("button", { name: "Save" });
  expect(saves).toBeDisabled();
  for (const wrong of ["4", "3601", "1.5"]) {
    await user.clear(field);
    await user.type(field, wrong);
    expect(saves).toBeDisabled();
  }
  await user.clear(field);
  await user.type(field, "600{Enter}");
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/slow")?.body).toEqual({ fingerprint: "fp-1", wait_seconds: 600 }));
  expect(await screen.findByText("Slow now has 600 seconds to answer.")).toBeInTheDocument();
  await menu(user, "Program", "Set how long it has to answer");
  expect(await screen.findByText(/Its whole answer has to be ready in this time/)).toBeInTheDocument();
});

test("replacing the key takes the date typed with it, and drops the old key's date when none is typed", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [account("spare", { label: "Spare" }), account("dated", { label: "Dated", credential_expires: "2027-01-31" })],
    "POST ai/accounts/spare": () => SAVED,
    "POST ai/accounts/dated": () => SAVED,
  });
  open();
  await menu(user, "Spare", "Replace access key");
  await user.type(await screen.findByLabelText("New access key"), "fresh");
  await user.type(screen.getByRole("textbox", { name: /Expiry date, if known/ }), "2027-03-01");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/spare")?.body).toEqual({ fingerprint: "fp-1", key: "fresh", credential_expires: "2027-03-01" }));
  await menu(user, "Dated", "Replace access key");
  await user.type(await screen.findByLabelText("New access key"), "newer");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/dated")?.body).toEqual({ fingerprint: "fp-1", key: "newer", clear_credential_expires: true }));
});

test("a replaced key that doesn't work is said on its row, with what was typed kept, until one that works is saved (S-1435)", async () => {
  const user = userEvent.setup();
  let refuse = true;
  const calls = api({
    "POST ai/accounts/main": () => {
      if (refuse) return new Refuse(400, "That key wasn't recognized. The account keeps the key it had.");
      return SAVED;
    },
  });
  open();
  await menu(user, "Main account", "Replace access key");
  const field = await screen.findByLabelText("New access key");
  await user.type(field, "mistyped");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await within(await row("Main account")).findByRole("alert")).toHaveTextContent("The account keeps the key it had.");
  expect(field).toHaveValue("mistyped");
  expect(screen.queryByText(/Replaced the access key/)).toBeNull();
  refuse = false;
  await user.clear(field);
  await user.type(field, "right");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("Replaced the access key for Main account.")).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST ai/accounts/main").map((c) => (c.body as { key: string }).key)).toEqual(["mistyped", "right"]);
  // The row reads its account again, so its state is the new key's.
  await waitFor(() => expect(calls.filter((c) => c.route === "GET ai/accounts").length).toBeGreaterThan(1));
});

test("an account whose address isn't protected says what to change, and one on the person's own network can be accepted (S-1489)", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [account("far", { label: "Far", unprotected: "service" }), account("near", { label: "Near", unprotected: "network" }), account("safe", { label: "Safe" })],
    "POST settings": () => SAVED,
  });
  open();
  const far = await row("Far");
  expect(far).toHaveTextContent("It still works. Add the account again with its https:// address, then remove this one.");
  expect(within(far).queryByRole("button", { name: /^Accept/ })).toBeNull();
  expect((await row("Safe")).querySelector("[data-unprotected]")).toBeNull();
  await user.click(within(await row("Near")).getByRole("button", { name: "Accept that Near is reached without protection on your network" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST settings")?.body).toMatchObject({ changes: { "ai.providers.near.accepted_unencrypted": true } }));
});

test("Rename changes the name the person sees and nothing else", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/accounts/trial": () => SAVED });
  open();
  await menu(user, "Trial account", "Rename");
  const field = await screen.findByLabelText("Name");
  expect(field).toHaveValue("Trial account");
  await user.clear(field);
  await user.type(field, "Spare key");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/trial")?.body).toEqual({ fingerprint: "fp-1", label: "Spare key" }));
  expect(await screen.findByText("Renamed to Spare key.")).toBeInTheDocument();
});

test("Change AI models opens on a list with the current model chosen, can add one for harder work, and Cancel changes nothing", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/accounts/trial": () => SAVED });
  open();
  await menu(user, "Trial account", "Change AI models");
  expect(await modelList(EVERYDAY)).toHaveTextContent("model-a");
  expect(screen.queryByRole("textbox", { name: EVERYDAY })).toBeNull();
  expect(calls.find((c) => c.route === "POST ai/models")?.body).toEqual({ endpoint: "service-a", account: "trial" });
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByText(EVERYDAY)).toBeNull();
  expect(calls.some((c) => c.route === "POST ai/accounts/trial")).toBe(false);
  await menu(user, "Trial account", "Change AI models");
  await pick(user, EVERYDAY, "model-z");
  await pick(user, HARDER_OPTIONAL, "model-y");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/trial")?.body).toEqual({ fingerprint: "fp-1", models: { everyday: "model-z", harder: "model-y" } }));
  expect(await screen.findByText("Changed the models for Trial account.")).toBeInTheDocument();
});

test("a model the account uses that the list no longer holds stays chosen and in the list", async () => {
  const user = userEvent.setup();
  api({ "GET ai/accounts": () => [account("trial", { label: "Trial account", models: { everyday: "model-gone" } })] });
  open();
  await menu(user, "Trial account", "Change AI models");
  const field = await modelList(EVERYDAY);
  expect(field).toHaveTextContent("model-gone");
  await user.click(field);
  expect(await screen.findByRole("option", { name: "model-gone" })).toBeInTheDocument();
  expect(screen.getByRole("option", { name: "model-z" })).toBeInTheDocument();
});

test("a list that can't be read says why and falls back to typing the model's name, keeping the current one", async () => {
  const user = userEvent.setup();
  const calls = api({
    "POST ai/models": () => ({ models: [], problem: "The service didn't accept the key. Check that it was copied whole and is still active." }),
    "POST ai/accounts/trial": () => SAVED,
  });
  open();
  await menu(user, "Trial account", "Change AI models");
  const field = await screen.findByRole("textbox", { name: EVERYDAY });
  expect(field).toHaveValue("model-a");
  expect(screen.getByText(/didn't accept the key/)).toBeInTheDocument();
  expect(screen.getByText("You can type the name of a model instead.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Try the list again" })).toBeInTheDocument();
  await user.clear(field);
  await user.type(field, "model-typed");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/trial")?.body).toEqual({ fingerprint: "fp-1", models: { everyday: "model-typed" } }));
});

test("an account whose list is refused by the server still opens with typing as the fallback", async () => {
  const user = userEvent.setup();
  api({ "POST ai/models": () => new Refuse(500, "boom") });
  open();
  await menu(user, "Trial account", "Change AI models");
  expect(await screen.findByRole("textbox", { name: EVERYDAY })).toHaveValue("model-a");
  expect(screen.getByText("The list of models couldn't be read just now.")).toBeInTheDocument();
  expect(screen.queryByText(/boom/)).toBeNull();
});

test("Change AI models saves with the fingerprint it opened with: a change made since is refused, the typed ids stay, and saving again is the person's own choice", async () => {
  const user = userEvent.setup();
  let fingerprint = "fp-1";
  const calls = api({
    "GET settings": () => ({ fingerprint, items: [LIMIT] }),
    "POST ai/accounts/trial": (sent) => ((sent as { fingerprint: string }).fingerprint === fingerprint ? SAVED : new Refuse(409, "The settings changed since you opened them. Look again, then save.")),
  });
  open();
  await screen.findByText("Trial account");
  await waitFor(() => expect(calls.some((c) => c.route === "GET settings")).toBe(true));
  const before = calls.filter((c) => c.route === "GET settings").length;
  await menu(user, "Trial account", "Change AI models");
  await modelList(EVERYDAY);
  // Something else changed the settings after the form opened and read them.
  await waitFor(() => expect(calls.filter((c) => c.route === "GET settings").length).toBeGreaterThan(before));
  fingerprint = "fp-2";
  await pick(user, EVERYDAY, "model-z");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("This was changed since you opened it. What you typed is still here; check it against what is saved now, then save again.")).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST ai/accounts/trial").map((c) => (c.body as { fingerprint: string }).fingerprint)).toEqual(["fp-1"]);
  expect(screen.getByRole("combobox", { name: EVERYDAY })).toHaveTextContent("model-z");
  await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("Changed the models for Trial account.")).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST ai/accounts/trial").map((c) => (c.body as { fingerprint: string }).fingerprint)).toEqual(["fp-1", "fp-2"]);
});

test("after a refusal the models nobody typed in are refreshed from what is saved now and listed, and the ones typed are kept", async () => {
  const user = userEvent.setup();
  let moved = false;
  const calls = api({
    "GET ai/accounts": () => [
      account("trial", { label: "Trial account", models: moved ? { everyday: "model-elsewhere", harder: "model-new" } : { everyday: "model-a", harder: "model-b" } }),
    ],
    "GET settings": () => ({ fingerprint: moved ? "fp-2" : "fp-1", changed_at: "2026-10-20T09:14:00Z", items: [LIMIT] }),
    "POST ai/accounts/trial": (sent) => {
      if ((sent as { fingerprint: string }).fingerprint === "fp-1") {
        moved = true;
        return new Refuse(409, "The settings changed since you opened them. Look again, then save.");
      }
      return SAVED;
    },
  });
  open();
  await screen.findByText("Trial account");
  await menu(user, "Trial account", "Change AI models");
  await pick(user, EVERYDAY, "model-z");
  await user.click(screen.getByRole("button", { name: "Save" }));
  const lines = await screen.findByRole("status", { name: "Refreshed from what is saved now" });
  expect(lines).toHaveTextContent(/refreshed: AI model for harder work is now model-new, changed elsewhere at .*\d/);
  expect(lines).not.toHaveTextContent("everyday");
  expect(screen.getByRole("combobox", { name: EVERYDAY })).toHaveTextContent("model-z");
  await waitFor(() => expect(screen.getByRole("combobox", { name: HARDER })).toHaveTextContent("model-new"));
  await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST ai/accounts/trial")).toHaveLength(2));
  expect(calls.filter((c) => c.route === "POST ai/accounts/trial")[1].body).toEqual({ fingerprint: "fp-2", models: { everyday: "model-z", harder: "model-new" } });
});

test("a backup that gains a harder model offers to move its harder work there, checked first, in one click", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"] }), account("stand", { label: "Stand", backup_for: ["routine", "deep"] })],
    "POST ai/accounts/stand": () => SAVED,
    "POST ai/accounts/stand/test?tier=deep&model=harder": answered("stand"),
  });
  open();
  await menu(user, "Stand", "Change AI models");
  expect(screen.queryByRole("checkbox")).toBeNull();
  await pick(user, HARDER_OPTIONAL, "model-y");
  const move = await screen.findByRole("checkbox", { name: /harder-work model for backup too/ });
  expect(move).toBeChecked();
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/accounts/stand/test?tier=deep&model=harder")).toBe(true));
  const posts = calls.filter((c) => c.route === "POST ai/accounts/stand").map((c) => c.body);
  expect(posts).toEqual([
    { fingerprint: "fp-1", models: { everyday: "model-a", harder: "model-y" } },
    { fingerprint: "fp-1", backup: { deep: "harder" } },
  ]);
  expect(await screen.findByText("Stand is now the backup for harder work, with its harder model.")).toBeInTheDocument();
});

test("when the harder model fails its check the models are still saved and harder work stays where it was", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"] }), account("stand", { label: "Stand", backup_for: ["deep"] })],
    "POST ai/accounts/stand": () => SAVED,
    "POST ai/accounts/stand/test?tier=deep&model=harder": () => [{ tier: "account", account: "stand", main: false, ok: false, detail: "no such model" }],
  });
  open();
  await menu(user, "Stand", "Change AI models");
  await pick(user, HARDER_OPTIONAL, "model-y");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText(/The harder-work model failed its test.*no such model/)).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST ai/accounts/stand").length).toBe(1);
});

test("a refused change shows the server's words and keeps the form open", async () => {
  const user = userEvent.setup();
  api({ "POST ai/accounts/trial": () => new Refuse(400, "Name at least one model the account uses.") });
  open();
  await menu(user, "Trial account", "Change AI models");
  await pick(user, HARDER_OPTIONAL, "model-y");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Name at least one model the account uses.");
  expect(screen.getByRole("combobox", { name: HARDER_OPTIONAL })).toHaveTextContent("model-y");
});

const OFFER = { offered: true, usd: 0.8, cases: 40, runs: 3 };

test("changing the model of an account that does the work is a switch: the cost is on the primary button", async () => {
  const user = userEvent.setup();
  const calls = api({
    "POST ai/accounts/main/switch-estimate": () => OFFER,
    "POST ai/accounts/main/switch-check": () => ({ saved: SAVED, checking: true }),
  });
  open();
  await menu(user, "Main account", "Change AI models");
  await pick(user, EVERYDAY, "model-z");
  const go = await screen.findByRole("button", { name: "Switch and check (about $0.80)" });
  expect(screen.getByRole("button", { name: "Switch without checking" })).toBeInTheDocument();
  await user.click(go);
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/main/switch-check")?.body).toEqual({ fingerprint: "fp-1", models: { everyday: "model-z" }, confirmed: true }));
  expect(await screen.findByText("Checking Main account. Today will show anything that needs attention.")).toBeInTheDocument();
});

test("Use as backup checks the account for each kind of work first, with its cost under it, then adds it with Undo", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"] }), account("second", { label: "Second", models: { everyday: "model-b", harder: "model-c" }, check_usd: 0.02 })],
    "POST ai/accounts/second/switch-estimate": () => ({ offered: false }),
    "POST ai/accounts/second/test?tier=routine&model=everyday": answered("second"),
    "POST ai/accounts/second/test?tier=deep&model=harder": answered("second"),
    "POST ai/accounts/second": () => ({
      changes: [{ key: "ai.tiers.routine.fallback", before: [], after: ["second/everyday"], was_default: true, is_default: false }],
      fingerprint: "fp-2",
      needs_restart: false,
    }),
  });
  open();
  await user.click(within(await row("Second")).getByRole("button", { name: "More actions for Second" }));
  expect(await screen.findByRole("menuitem", { name: /Use as backup/ })).toHaveTextContent("Checked first (about $0.02)");
  await user.click(screen.getByRole("menuitem", { name: /Use as backup/ }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/second")?.body).toEqual({ fingerprint: "fp-1", backup: { routine: "everyday", deep: "harder" } }));
  const tests = calls.filter((c) => c.route.startsWith("POST ai/accounts/second/test")).map((c) => c.route);
  expect(tests).toEqual(["POST ai/accounts/second/test?tier=routine&model=everyday", "POST ai/accounts/second/test?tier=deep&model=harder"]);
  expect(await screen.findByText("Second is now the backup account. It takes over when the main account can't answer")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Undo" })).toBeInTheDocument();
});

test("a failed check adds nothing and shows why", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"] }), account("second", { label: "Second" })],
    "POST ai/accounts/second/switch-estimate": () => ({ offered: false }),
    "POST ai/accounts/second/test?tier=routine&model=everyday": () => [{ tier: "account", account: "second", main: false, ok: false, detail: "The key was refused." }],
  });
  open();
  await menu(user, "Second", "Use as backup");
  expect(await within(await row("Second")).findByText(/Didn't answer: The key was refused\./)).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST ai/accounts/second")).toBe(false);
});

test("Stop using as backup takes the account out of every backup with Undo", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/accounts/second": () => ({ ...SAVED, changes: [{ key: "ai.tiers.routine.fallback", before: ["second/default"], after: [], was_default: false, is_default: true }] }) });
  open();
  await menu(user, "Second account", "Stop using as backup");
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/second")?.body).toEqual({ fingerprint: "fp-1", stop_backup: true }));
  expect(await screen.findByText("Second account is no longer a backup for any work.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
});

test("with no account doing the work there is no backup to be, and the summary says so", async () => {
  const user = userEvent.setup();
  api({ "GET ai/accounts": () => [account("third", { label: "Third" })] });
  open();
  expect(await screen.findByRole("group", { name: "Who does the work" })).toHaveTextContent("No account does Helper's work yet.");
  await user.click(within(await row("Third")).getByRole("button", { name: "More actions for Third" }));
  expect((await screen.findAllByRole("menuitem")).map((i) => i.textContent)).not.toContain("Use as backup");
});

test("Add an account and Compare what they can do show only where the screen gives a way", async () => {
  const user = userEvent.setup();
  api();
  const onAdd = vi.fn();
  const onCompare = vi.fn();
  const view = renderApp(<AiAccounts local onAdd={onAdd} onCompare={onCompare} />);
  await user.click(await screen.findByRole("button", { name: "Add an account" }));
  await user.click(screen.getByRole("button", { name: "Compare what they can do" }));
  expect(onAdd).toHaveBeenCalledTimes(1);
  expect(onCompare).toHaveBeenCalledTimes(1);
  view.unmount();
  open();
  await screen.findByRole("heading", { name: /AI accounts/ });
  expect(screen.queryByRole("button", { name: "Add an account" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Compare what they can do" })).toBeNull();
});

test("no accounts says so, and a list that didn't load says so quietly", async () => {
  api({ "GET ai/accounts": () => [] });
  const view = open();
  expect(await screen.findByText("No AI account is set up yet.")).toBeInTheDocument();
  view.unmount();
  api({ "GET ai/accounts": () => new Refuse(500, "") });
  open();
  expect(await screen.findByText("The list of AI accounts couldn't be loaded.")).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: /AI accounts/ })).toBeNull();
});

const skill = (id: string, label: string, over: Partial<S["AiSkillView"]> = {}): S["AiSkillView"] => ({
  id,
  label,
  description: "",
  measured: false,
  runs: 0,
  passes: 0,
  pass_rate: null,
  age_days: null,
  cost_per_pass_usd: null,
  stale: null,
  below_min: false,
  ...over,
});

const SKILLS: S["AiSkillsView"] = {
  min_score: 0.8,
  stale_days: 60,
  accounts: [
    {
      name: "main",
      models: [
        {
          model: "everyday",
          measure_done: 0,
          measure_total: 0,
          measure_cost_unknown: false,
          skills: [
            skill("dates", "Dates", { measured: true, runs: 10, passes: 9, pass_rate: 0.9, age_days: 3, cost_per_pass_usd: 0.04 }),
            skill("use-term", "Using a term", { measured: true, runs: 4, passes: 1, pass_rate: 0.25, age_days: 0, below_min: true }),
            skill("owners", "Owners", { measured: true, runs: 5, passes: 5, pass_rate: 1, age_days: 90, stale: "age" }),
            skill("evidence", "Quoting its evidence"),
          ],
        },
        { model: "harder", measure_done: 0, measure_total: 0, measure_cost_unknown: false, skills: [skill("dates", "Dates", { measured: true, runs: 2, passes: 2, pass_rate: 1, age_days: 1 })] },
      ],
    },
  ],
};

test("each row ends with one line of what it can do and See all opens the grid", async () => {
  const user = userEvent.setup();
  api({ "GET ai/skills": () => SKILLS });
  const onCompare = vi.fn();
  renderApp(<AiAccounts local onCompare={onCompare} />);
  const main = await row("Main account");
  // Dates passes (on either model), Using a term is below the minimum, Owners is old and Quoting has no measurement.
  await waitFor(() => expect(main).toHaveTextContent("Good at 1 of 4 kinds of work · 1 below the minimum · 2 not checked yet · See all"));
  // The model's own id is never shown.
  expect(main).not.toHaveTextContent("model-a");
  expect(main).not.toHaveTextContent("What it can do");
  await user.click(within(main).getByRole("button", { name: "See everything Main account can do" }));
  expect(onCompare).toHaveBeenCalledTimes(1);
});

const ALL_PASS: S["AiSkillsView"] = {
  min_score: 0.8,
  stale_days: 60,
  accounts: [{ name: "main", models: [{ model: "everyday", measure_done: 0, measure_total: 0, measure_cost_unknown: false, skills: [skill("dates", "Dates", { measured: true, runs: 10, passes: 9, pass_rate: 0.9, age_days: 3 }), skill("owners", "Owners", { measured: true, runs: 5, passes: 5, pass_rate: 1, age_days: 1 })] }] }],
};

test("an account that passed every test says so in one plain line (S-1346)", async () => {
  api({ "GET ai/skills": () => ALL_PASS });
  renderApp(<AiAccounts local onCompare={vi.fn()} />);
  const main = await row("Main account");
  await waitFor(() => expect(main).toHaveTextContent("Tested on all 2 kinds of work: all passed"));
  expect(main).not.toHaveTextContent("Good at");
});

const NONE_YET: S["AiSkillsView"] = {
  min_score: 0.8,
  stale_days: 60,
  accounts: [{ name: "main", models: [{ model: "everyday", measure_done: 0, measure_total: 0, measure_cost_unknown: false, skills: [skill("dates", "Dates"), skill("owners", "Owners")] }] }],
};

test("an account with no result yet says what hasn't been tested, with a Test button, never Good at 0 of 2", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/skills": () => NONE_YET,
    "POST ai/skills/main/estimate": () => ({ models: ["everyday"], level: "internal", cases: 4, skipped: 0, runs: 3, usd: 0.04, confirm_above_usd: 0.1, needs_go: false }),
    "POST ai/skills/main/measure": () => ({ started: ["everyday"], already: [], estimate: { models: ["everyday"], level: "internal", cases: 4, skipped: 0, runs: 3, usd: 0.04, confirm_above_usd: 0.1, needs_go: false } }),
  });
  renderApp(<AiAccounts local onCompare={vi.fn()} />);
  const main = await row("Main account");
  await waitFor(() => expect(main).toHaveTextContent("How well it does each kind of work hasn't been tested yet."));
  expect(main).not.toHaveTextContent("Not checked yet");
  expect(main).not.toHaveTextContent("Good at");
  expect(main).not.toHaveTextContent("not checked yet ·");
  await user.click(within(main).getByRole("button", { name: "Test the skills of Main account" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/skills/main/measure")).toBe(true));
});

test("Measure on a row goes to the compare page to ask first when the cost is over the amount the person set", async () => {
  const user = userEvent.setup();
  const onCompare = vi.fn();
  const calls = api({
    "GET ai/skills": () => NONE_YET,
    "POST ai/skills/main/estimate": () => ({ models: ["everyday"], level: "internal", cases: 4, skipped: 0, runs: 3, usd: 0.9, confirm_above_usd: 0.1, needs_go: true }),
  });
  renderApp(<AiAccounts local onCompare={onCompare} />);
  await user.click(await within(await row("Main account")).findByRole("button", { name: "Test the skills of Main account" }));
  await waitFor(() => expect(onCompare).toHaveBeenCalledTimes(1));
  expect(calls.some((c) => c.route === "POST ai/skills/main/measure")).toBe(false);
});

test("an account the measurements don't know, and a list that didn't load, show no line of what it can do", async () => {
  api({ "GET ai/skills": () => ({ ...SKILLS, accounts: [] }) });
  const view = open();
  expect(await row("Main account")).not.toHaveTextContent("kinds of work");
  view.unmount();
  api({ "GET ai/skills": () => new Refuse(500, "") });
  open();
  expect(await row("Main account")).not.toHaveTextContent("kinds of work");
});

test("a check that would cost more than the amount the person set asks first, with its cost, and runs only after the go", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"] }), account("second", { label: "Second", check_usd: 0.5 })],
    "POST ai/accounts/second/switch-estimate": () => ({ offered: false }),
    "POST ai/accounts/second/test?tier=routine&model=everyday": answered("second"),
    "POST ai/accounts/second/test?tier=deep&model=everyday": answered("second"),
    "POST ai/accounts/second": () => SAVED,
  });
  open();
  await menu(user, "Second", "Use as backup");
  const asked = await within(await row("Second")).findByRole("alert");
  expect(asked).toHaveTextContent("This would cost about $0.50, more than the $0.10 you set for asking first.");
  expect(calls.some((c) => c.route.startsWith("POST ai/accounts/second/test"))).toBe(false);
  await user.click(within(asked).getByRole("button", { name: "Cancel" }));
  expect(calls.some((c) => c.route.startsWith("POST ai/accounts/second/test"))).toBe(false);
  await menu(user, "Second", "Use as backup");
  await user.click(await screen.findByRole("button", { name: "Go ahead" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST ai/accounts/second")?.body).toEqual({ fingerprint: "fp-1", backup: { routine: "everyday", deep: "everyday" } }));
});

test("an agent account says which sign-in it runs as, or that it can't tell and why, and an account that isn't an agent says nothing", async () => {
  api({
    "GET ai/accounts": () => [
      account("main", { label: "Main account", used_for: ["routine", "deep"] }),
      account("second", { label: "Second account", kind: "app-a", runs_as: "alex@example.com", runs_as_how: "asked the program" }),
      account("third", { label: "Third account", kind: "app-a", identity_unknown: "this program has no way to say" }),
      account("fourth", { label: "Fourth account", kind: "app-a", runs_as: "alex@example.com", identity_changed_to: "sam@example.com" }),
    ],
  });
  open();
  expect(await within(await row("Second account")).findByText("Runs as alex@example.com")).toBeInTheDocument();
  expect(within(await row("Third account")).getByText(/^It works, but it doesn't say which account it's signed in to \(this program has no way to say\)\. Open the program/)).toBeInTheDocument();
  expect(within(await row("Fourth account")).getByText("Now runs as sam@example.com; answer on Today")).toBeInTheDocument();
  expect(within(await row("Main account")).queryByText(/Runs as|Can't tell/)).toBeNull();
});

test("in a step of the setup guide each account is one card: no summary of who does the work, no skills line, no expert menu items", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<AiAccounts local level={4} compact />);
  const card = await row("Main account");
  expect(screen.queryByRole("group", { name: "Who does the work" })).toBeNull();
  expect(screen.queryByText(/hasn't been tested yet|Not checked yet|Check skills/)).toBeNull();
  expect(screen.getAllByRole("listitem", { name: "Main account" })).toHaveLength(1);
  await user.click(within(card).getByRole("button", { name: "More actions for Main account" }));
  const found = (await screen.findAllByRole("menuitem")).map((i) => i.textContent);
  expect(found).toEqual(expect.arrayContaining(["Replace access key", "Rename", "Remove"]));
  expect(found).not.toContain("Change AI models");
  expect(found).not.toContain("Set the access key's expiry date");
});

test("with no account Settings shows a warning row with the dot, the words and the one button beside them", async () => {
  api({ "GET ai/accounts": () => [] });
  renderApp(<AiAccounts level={2} onAdd={() => undefined} onCompare={() => undefined} />);
  const row = (await screen.findByText("No AI account is set up yet.")).closest("li") as HTMLElement;
  expect(row).toHaveTextContent("nothing is read, drafted or checked");
  // The one Add an account is in that row; the heading carries no second one.
  expect(screen.getAllByRole("button", { name: "Add an account" })).toHaveLength(1);
  expect(within(row).getByRole("button", { name: "Add an account" })).toBeInTheDocument();
});

test("a command-line agent's row asks whether it is on a subscription or a key, saves the answer with Undo, and the other rows don't ask", async () => {
  const user = userEvent.setup();
  const agent = account("helper", { label: "Helper agent", kind: "app-a", adapter: "cli-agent", has_key: false, key_state: "none", models: { default: "default" } });
  const calls = api({
    "GET ai/accounts": () => [account("main", { label: "Main account", used_for: ["routine", "deep"] }), agent],
    "POST settings": () => ({ changes: [{ key: "ai.providers.helper.flat_rate", before: null, after: true, was_default: true, is_default: false }], fingerprint: "fp-2", needs_restart: false }),
  });
  open();
  const asks = await screen.findAllByRole("combobox", { name: /subscription or a pay-per-use key/ });
  expect(asks).toHaveLength(1);
  await user.click(asks[0]);
  await user.click(await screen.findByRole("option", { name: /^A subscription/ }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST settings")?.body).toEqual({ changes: { "ai.providers.helper.flat_rate": true }, reset: [], fingerprint: "fp-1" }));
  expect(await screen.findByText(/Helper agent is on a subscription/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
});
