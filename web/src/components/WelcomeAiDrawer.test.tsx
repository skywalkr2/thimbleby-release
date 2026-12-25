import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, Refuse, renderApp, snapshotOf } from "../test-utils";
import { WelcomeAi } from "./WelcomeAi";

/** The amount the person asked to be asked above. */
const LIMIT = { key: "ai.budgets.confirm_above_usd", value: 0.1 };

/** Made-up addresses are built from this, so no address is written out whole. */
const WEB = "https" + "://";

const KINDS = [
  {
    id: "service-a",
    name: "Service A",
    adapter: "adapter-one",
    base_url: `${WEB}api.service-a.example.com/v1`,
    key_url: `${WEB}console.service-a.example.com/keys`,
    needs_key: true,
    local: false,
    note: "",
    allowed_data: ["open"],
    program: "",
    model_optional: false,
    model_examples: [],
    installed: null,
  },
] as S["EndpointView"][];

const MODELS: S["AiModelView"][] = [
  { id: "model-a", input_per_million: 3, output_per_million: 15 },
  { id: "model-b", input_per_million: 6, output_per_million: 30 },
];

const view = (name: string, label: string, extra: Partial<S["AiAccountView"]> = {}): S["AiAccountView"] => ({
  name,
  label,
  kind: "service-a",
  adapter: "adapter-one",
  base_url: null,
  models: { everyday: "model-a" },
  used_for: [],
  backup_for: [],
  has_key: true,
  key_state: "saved",
  key_where: null,
  key_ending: false,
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

const MAIN = view("main", "Main account", { used_for: ["routine", "deep"] });
const SAVED = { changes: [], fingerprint: "fp-2", needs_restart: false };
const answered = (name: string) => () => [{ tier: "account", account: name, main: false, ok: true, detail: "answered" }];

function api(accounts: S["AiAccountView"][], extra: Record<string, (body: unknown) => unknown> = {}) {
  return fakeApi({
    "GET ai/endpoints": () => KINDS,
    "GET ai/accounts": () => accounts,
    "GET ai/local": () => [],
    "GET ai/check-size": () => ({ calls: 10, input_tokens: 1000, output_tokens: 200 }),
    "GET settings": () => ({ fingerprint: "fp-1", items: [LIMIT] }),
    "POST ai/models": () => ({ models: MODELS, suggested: MODELS[0].id }),
    "POST ai/accounts": () => SAVED,
    "POST ai/accounts/service-a-account": () => SAVED,
    "POST ai/accounts/main": () => SAVED,
    ...extra,
  });
}

const open = (drawer: Partial<NonNullable<React.ComponentProps<typeof WelcomeAi>["drawer"]>> = {}) => {
  const handlers = { onAdded: vi.fn(), onCancel: vi.fn(), onDirty: vi.fn(), ...drawer };
  renderApp(<WelcomeAi local done drawer={handlers} />);
  return handlers;
};

/** Choose the service, type its key and press Enter, which checks it by listing its models. */
async function keyed(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("radio", { name: /Service A/ }));
  await user.type(screen.getByLabelText("Access key"), "secret-value{Enter}");
  await screen.findByLabelText("AI model for everyday work");
}
const body = (calls: ReturnType<typeof fakeApi>) => calls.find((c) => c.route === "POST ai/accounts")?.body as S["AiAccountAdd"];

test("the cursor starts in the first main field, and the account list and the guide's test are not in the drawer", async () => {
  api([MAIN]);
  open();
  await waitFor(() => expect(screen.getByRole("radio", { name: /Service A/ })).toHaveFocus());
  expect(screen.queryByRole("heading", { name: /AI accounts/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "Test AI" })).toBeNull();
});

test("it asks What is it for? with the three choices and what each does, and the button carries the cost of the check", async () => {
  const user = userEvent.setup();
  api([MAIN]);
  open();
  await keyed(user);
  expect(screen.getByLabelText("Name it")).toHaveValue("Service A account");
  const group = screen.getByRole("group", { name: "What is it for?" });
  const choices = within(group).getAllByRole("radio");
  expect(choices.map((c) => c.closest("label")?.querySelector("strong")?.textContent)).toEqual(["Helper's work", "A backup", "Nothing yet"]);
  expect(group).toHaveTextContent("Use it as the main account and Main account as backup.");
  expect(group).toHaveTextContent("Backs up Main account. Tests each kind of work first, for about $0.006.");
  expect(group).toHaveTextContent("Kept here to test or compare.");
  // With something already doing the work, a backup is the likely answer.
  expect(within(group).getByRole("radio", { name: /A backup/ })).toBeChecked();
  expect(screen.getByRole("button", { name: "Add and check (about $0.006)" })).toBeEnabled();
  await user.click(within(group).getByRole("radio", { name: /Nothing yet/ }));
  expect(screen.getByRole("button", { name: "Add account" })).toBeEnabled();
});

test("with nothing doing the work there is no backup to be: the account is for the work by default", async () => {
  const user = userEvent.setup();
  api([]);
  open();
  await keyed(user);
  const group = screen.getByRole("group", { name: "What is it for?" });
  expect(within(group).queryByRole("radio", { name: /A backup/ })).toBeNull();
  expect(within(group).getByRole("radio", { name: /Helper's work/ })).toBeChecked();
  expect(group).toHaveTextContent("Use it as the main account.");
  expect(group).not.toHaveTextContent("becomes its backup");
});

test("Nothing yet adds the account with its own name, closes the drawer, and checks it at once for each kind of work", async () => {
  const user = userEvent.setup();
  const ok = [{ tier: "account", account: "service-a-account", main: false, ok: true, detail: "answered" }];
  const calls = api([MAIN], { "POST ai/accounts/service-a-account/test?tier=routine&model=everyday": () => ok, "POST ai/accounts/service-a-account/test?tier=deep&model=everyday": () => ok });
  const handlers = open();
  await keyed(user);
  await user.click(screen.getByRole("radio", { name: /Nothing yet/ }));
  await user.click(screen.getByRole("button", { name: "Add account" }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(body(calls)).toMatchObject({ name: "service-a-account", label: "Service A account" });
  expect(body(calls).use).toBeUndefined();
  await waitFor(() => expect(calls.filter((c) => c.route.includes("/test")).length).toBe(2));
  expect(await screen.findByText("Added Service A account.")).toBeInTheDocument();
});

test("a name the person types is theirs: it is sent as the label, and the id in the settings is made from it", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN]);
  open();
  await keyed(user);
  await user.clear(screen.getByLabelText("Name it"));
  await user.type(screen.getByLabelText("Name it"), "Spare key #2");
  await user.click(screen.getByRole("radio", { name: /Nothing yet/ }));
  await user.click(screen.getByRole("button", { name: "Add account" }));
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls)).toMatchObject({ name: "spare-key-2", label: "Spare key #2" });
});

test("a second account of the same service gets the next free name", async () => {
  const user = userEvent.setup();
  api([view("service-a", "Service A account")]);
  open();
  await keyed(user);
  expect(screen.getByLabelText("Name it")).toHaveValue("Service A account 2");
});

test("a backup is added, then checked for each kind of work with its exact settings, then made the backup", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN], {
    "POST ai/accounts/service-a-account/test?tier=routine&model=everyday": answered("service-a-account"),
    "POST ai/accounts/service-a-account/test?tier=deep&model=everyday": answered("service-a-account"),
  });
  const handlers = open();
  await keyed(user);
  await user.click(screen.getByRole("button", { name: /Add and check/ }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(body(calls).use).toBeUndefined();
  // The form closes once the account is saved; the checks go on after it, in this order, and the last step makes the backup.
  const order = () => calls.map((c) => c.route).filter((r) => r.startsWith("POST ai/accounts"));
  await waitFor(() =>
    expect(order()).toEqual([
      "POST ai/accounts",
      "POST ai/accounts/service-a-account/test?tier=routine&model=everyday",
      "POST ai/accounts/service-a-account/test?tier=deep&model=everyday",
      "POST ai/accounts/service-a-account",
    ]),
  );
  expect(calls.find((c) => c.route === "POST ai/accounts/service-a-account")?.body).toEqual({ fingerprint: "fp-1", backup: { routine: "everyday", deep: "everyday" } });
});

test("a backup that fails its check stays added but is not a backup, and the person is told why", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN], {
    "POST ai/accounts/service-a-account/test?tier=routine&model=everyday": () => [{ tier: "account", account: "service-a-account", main: false, ok: false, detail: "The key was refused." }],
  });
  const handlers = open();
  await keyed(user);
  await user.click(screen.getByRole("button", { name: /Add and check/ }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(await screen.findByText("Added Service A account, but its check didn't pass: The key was refused.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST ai/accounts/service-a-account")).toBe(false);
});

test("for the work it replaces the main account, which stays as its backup when it passes its own check", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN], {
    "POST ai/accounts/service-a-account/test?tier=routine&model=everyday": answered("service-a-account"),
    "POST ai/accounts/service-a-account/test?tier=deep&model=everyday": answered("service-a-account"),
    "POST ai/accounts/main/test?tier=routine&model=everyday": answered("main"),
    "POST ai/accounts/main/test?tier=deep&model=everyday": answered("main"),
  });
  const handlers = open();
  await keyed(user);
  await user.click(screen.getByRole("radio", { name: /Helper's work/ }));
  await user.click(screen.getByRole("button", { name: /Add and check/ }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(body(calls).use).toEqual({ routine: "everyday", deep: "everyday" });
  expect(await screen.findByText("Helper now works with Service A account. Main account is the backup if it can't answer.")).toBeInTheDocument();
  expect(calls.find((c) => c.route === "POST ai/accounts/main")?.body).toEqual({ fingerprint: "fp-1", backup: { routine: "everyday", deep: "everyday" } });
});

test("when the account it replaces fails its check it is not kept as a backup", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN], {
    "POST ai/accounts/service-a-account/test?tier=routine&model=everyday": answered("service-a-account"),
    "POST ai/accounts/service-a-account/test?tier=deep&model=everyday": answered("service-a-account"),
    "POST ai/accounts/main/test?tier=routine&model=everyday": () => [{ tier: "account", account: "main", main: true, ok: false, detail: "refused" }],
  });
  const handlers = open();
  await keyed(user);
  await user.click(screen.getByRole("radio", { name: /Helper's work/ }));
  await user.click(screen.getByRole("button", { name: /Add and check/ }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(await screen.findByText("Helper now uses Service A account. Main account failed its test and isn't a backup.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST ai/accounts/main")).toBe(false);
});

test("a typed key is unsaved text the drawer asks about, and Cancel closes it", async () => {
  const user = userEvent.setup();
  api([MAIN]);
  const handlers = open();
  await user.click(await screen.findByRole("radio", { name: /Service A/ }));
  expect(handlers.onDirty).toHaveBeenLastCalledWith(false);
  await user.type(screen.getByLabelText("Access key"), "secret-value");
  expect(handlers.onDirty).toHaveBeenLastCalledWith(true);
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(handlers.onCancel).toHaveBeenCalledTimes(1);
});

test("a check that would cost more than the amount the person set asks for a second press, with its cost on screen", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN], {
    "GET ai/check-size": () => ({ calls: 10, input_tokens: 1_000_000, output_tokens: 200_000 }),
    "POST ai/accounts/service-a-account/test?tier=routine&model=everyday": answered("service-a-account"),
    "POST ai/accounts/service-a-account/test?tier=deep&model=everyday": answered("service-a-account"),
  });
  const handlers = open();
  await keyed(user);
  // model-a is $3 and $15 per million: 1M read and 0.2M written is $6.
  await user.click(screen.getByRole("button", { name: "Add and check (about $6.00)" }));
  expect(calls.some((c) => c.route === "POST ai/accounts")).toBe(false);
  expect(screen.getByRole("alert")).toHaveTextContent("This check costs about $6.00, above your $0.10 approval limit.");
  await user.click(screen.getByRole("button", { name: "Go ahead and check (about $6.00)" }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(calls.some((c) => c.route === "POST ai/accounts")).toBe(true);
});

test("the drawer asks to close as soon as the account is saved, before any check has answered, and the button never stays on Adding…", async () => {
  const user = userEvent.setup();
  let release: () => void = () => undefined;
  const slow = new Promise<void>((resolve) => (release = resolve));
  api([MAIN], {
    "POST ai/accounts/service-a-account/test?tier=routine&model=everyday": async () => {
      await slow;
      return answered("service-a-account")();
    },
    "POST ai/accounts/service-a-account/test?tier=deep&model=everyday": answered("service-a-account"),
  });
  const handlers = open();
  await keyed(user);
  await user.click(screen.getByRole("button", { name: /Add and check/ }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(screen.queryByText("Adding…")).toBeNull();
  expect(screen.queryByRole("button", { name: /Adding/ })).toBeNull();
  await act(async () => release());
});

test("an account added while an earlier one's checks have saved their own change is added once, on the settings as they are now, with no refusal (S-0586)", async () => {
  const user = userEvent.setup();
  // The settings moved on after the form loaded them (the earlier account's check kept a backup): the server holds fp-2 now.
  let held = "fp-1";
  const calls = api([MAIN], {
    "GET settings": () => ({ fingerprint: held, items: [LIMIT] }),
    "POST ai/accounts": (sent) => ((sent as S["AiAccountAdd"]).fingerprint === held ? SAVED : new Refuse(409, "The settings changed since you opened them. Look again, then save.")),
    "POST ai/accounts/service-a-account/test?tier=routine&model=everyday": answered("service-a-account"),
    "POST ai/accounts/service-a-account/test?tier=deep&model=everyday": answered("service-a-account"),
  });
  const handlers = open();
  await keyed(user);
  held = "fp-2";
  await user.click(screen.getByRole("button", { name: /Add and check/ }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  const adds = calls.filter((c) => c.route === "POST ai/accounts");
  expect(adds).toHaveLength(1);
  expect(body(calls).fingerprint).toBe("fp-2");
  expect(screen.queryByText(/settings changed since/)).toBeNull();
  expect(screen.queryByRole("button", { name: /Adding/ })).toBeNull();
});

test("the line that opens the model choice names no model, and a closed choice shows none", async () => {
  const user = userEvent.setup();
  api([MAIN]);
  open();
  await keyed(user);
  const summary = screen.getByText(/The models are chosen for you/);
  const details = summary.closest("details") as HTMLDetailsElement;
  expect(details.open).toBe(false);
  expect(summary.textContent).toBe("The models are chosen for you. Choose them yourself");
  // The names are in the choice only; the screen outside it holds none.
  const outside = (document.body.textContent ?? "").replace(details.textContent ?? "", "");
  expect(outside).not.toMatch(/model-[ab]/);
});

test("the button that adds says why it can't be pressed yet, and the reason follows what is missing", async () => {
  const user = userEvent.setup();
  api([MAIN]);
  open();
  await user.click(await screen.findByRole("radio", { name: /Service A/ }));
  const add = screen.getByRole("button", { name: /^Add and check/ });
  expect(add).toBeDisabled();
  expect(screen.getByText("Paste your key to go on.")).toBeInTheDocument();
  expect(add).toHaveAccessibleDescription(/Paste your key to go on\./);
  await user.type(screen.getByLabelText("Access key"), "secret-value");
  // With a key typed the button can be pressed: it checks the key itself, so nothing asks for another button first.
  await waitFor(() => expect(screen.getByRole("button", { name: /^Add and check/ })).toBeEnabled());
  expect(screen.queryByText("Paste your key to go on.")).toBeNull();
  expect(screen.queryByText(/Press Check/)).toBeNull();
});

test("the levels use the app's words, Open, Confidential and Private, and ticking more than Open says what that lets the account read", async () => {
  const user = userEvent.setup();
  api([MAIN]);
  open();
  await keyed(user);
  const levels = screen.getByRole("group", { name: "What it may see" });
  expect(within(levels).getAllByRole("checkbox").map((c) => c.closest("label")?.textContent)).toEqual(["Open", "Confidential", "Private"]);
  // It starts at Open and Confidential, so the line says what that lets the account read; with Open alone it is gone.
  expect(within(levels).getByRole("status")).toHaveTextContent("An account ticked for Confidential or Private can read that material.");
  await user.click(within(levels).getByLabelText("Confidential"));
  expect(document.querySelector("[data-level-warning]")).toBeNull();
  await user.click(within(levels).getByLabelText("Private"));
  expect(within(levels).getByRole("status")).toHaveTextContent("An account ticked for Confidential or Private can read that material.");
});

test("with setup's question not answered Allow, the form starts at Open and Confidential, with Private left to the person, and adds the account with them (S-1692)", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN]);
  const handlers = open();
  await keyed(user);
  const levels = screen.getByRole("group", { name: "What it may see" });
  expect(within(levels).getByLabelText("Open")).toBeChecked();
  expect(within(levels).getByLabelText("Confidential")).toBeChecked();
  expect(within(levels).getByLabelText("Private")).not.toBeChecked();
  await user.click(screen.getByRole("radio", { name: /Nothing yet/ }));
  await user.click(screen.getByRole("button", { name: "Add account" }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(body(calls).allowed_data).toEqual(["open", "internal"]);
});

test("with setup answered Allow, the form starts with what setup allowed, Private too, and adds the account with all three (S-1692)", async () => {
  const user = userEvent.setup();
  const items = [LIMIT, { key: "ai.providers.main.allowed_data", value: ["open", "internal", "restricted"] }];
  const calls = api([MAIN], { "GET settings": () => ({ fingerprint: "fp-1", items }) });
  const handlers = open();
  await keyed(user);
  const levels = screen.getByRole("group", { name: "What it may see" });
  expect(within(levels).getByLabelText("Open")).toBeChecked();
  expect(within(levels).getByLabelText("Confidential")).toBeChecked();
  expect(within(levels).getByLabelText("Private")).toBeChecked();
  await user.click(screen.getByRole("radio", { name: /Nothing yet/ }));
  await user.click(screen.getByRole("button", { name: "Add account" }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(body(calls).allowed_data).toEqual(["open", "internal", "restricted"]);
});

test("with setup answered Not now, the form leaves Private unticked (S-1692)", async () => {
  const user = userEvent.setup();
  const items = [LIMIT, { key: "ai.providers.main.allowed_data", value: ["open"] }, { key: "ai.providers.main.work_data", value: "not_now" }];
  api([MAIN], { "GET settings": () => ({ fingerprint: "fp-1", items }) });
  open();
  await keyed(user);
  const levels = screen.getByRole("group", { name: "What it may see" });
  expect(within(levels).getByLabelText("Confidential")).toBeChecked();
  expect(within(levels).getByLabelText("Private")).not.toBeChecked();
});

test("one main button at the drawer's foot checks a typed key and adds the account with the models the app suggests; there is no separate Check (S-1692)", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN]);
  const handlers = open();
  await user.click(await screen.findByRole("radio", { name: /Service A/ }));
  await user.type(screen.getByLabelText("Access key"), "secret-value");
  expect(screen.queryByRole("button", { name: "Check" })).toBeNull();
  // The button is the last thing in the form, in the footer that stays in view at the drawer's foot, after the choices.
  const foot = document.querySelector("[data-add-foot]") as HTMLElement;
  expect(within(foot).getByRole("button", { name: /^Add and check/ })).toBeEnabled();
  const choices = screen.getByRole("group", { name: "What is it for?" });
  expect(choices.compareDocumentPosition(foot) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await user.click(screen.getByRole("radio", { name: /Nothing yet/ }));
  await user.click(within(foot).getByRole("button", { name: "Add account" }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(calls.filter((c) => c.route === "POST ai/models")).toHaveLength(1);
  expect(calls.filter((c) => c.route === "POST ai/accounts")).toHaveLength(1);
  expect(body(calls).models).toEqual({ everyday: MODELS[0].id });
});

test("a key the service refuses stops at the one button's check: it says why under the key and adds nothing (S-1692)", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN], { "POST ai/models": () => ({ models: [], suggested: null, problem: "The service didn't accept that key.", problem_kind: "auth" }) });
  const handlers = open();
  await user.click(await screen.findByRole("radio", { name: /Service A/ }));
  await user.type(screen.getByLabelText("Access key"), "wrong-value");
  await user.click(screen.getByRole("button", { name: /^Add and check/ }));
  expect(await screen.findByText("The service didn't accept that key.")).toBeInTheDocument();
  expect(screen.getByLabelText("Access key")).toHaveAttribute("aria-invalid", "true");
  expect(calls.some((c) => c.route === "POST ai/accounts")).toBe(false);
  expect(handlers.onAdded).not.toHaveBeenCalled();
  // The button stays, to check again once the key is fixed.
  expect(screen.getByRole("button", { name: /^Add and check/ })).toBeEnabled();
});

test("a check above the person's limit, found by the one button, waits for a second press with its cost on screen (S-1692)", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN], {
    "GET ai/check-size": () => ({ calls: 10, input_tokens: 1_000_000, output_tokens: 200_000 }),
    "POST ai/accounts/service-a-account/test?tier=routine&model=everyday": answered("service-a-account"),
    "POST ai/accounts/service-a-account/test?tier=deep&model=everyday": answered("service-a-account"),
  });
  const handlers = open();
  await user.click(await screen.findByRole("radio", { name: /Service A/ }));
  await user.type(screen.getByLabelText("Access key"), "secret-value");
  await user.click(screen.getByRole("button", { name: /^Add and check/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("This check costs about $6.00, above your $0.10 approval limit.");
  expect(calls.some((c) => c.route === "POST ai/accounts")).toBe(false);
  await user.click(screen.getByRole("button", { name: "Go ahead and check (about $6.00)" }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
});

test("the list of services says in one plain line how to choose, naming no service; setup's step does not (S-1692)", async () => {
  api([MAIN]);
  open();
  const group = await screen.findByRole("group", { name: /^Which AI should/ });
  expect(group).toHaveTextContent("Not sure? Pick the company whose AI you already pay for.");
  document.body.innerHTML = "";
  api([]);
  renderApp(<WelcomeAi local done={false} />);
  await screen.findByRole("group", { name: /^Which AI should/ });
  expect(screen.queryByText(/Not sure\? Pick the company/)).toBeNull();
});

/** The line that opens the choice of models, opened. */
async function openModels(user: ReturnType<typeof userEvent.setup>) {
  const details = screen.getByText(/The models are chosen for you/).closest("details") as HTMLDetailsElement;
  await user.click(screen.getByText(/The models are chosen for you/));
  return details;
}

test("the pickers list the models with what each costs", async () => {
  const user = userEvent.setup();
  api([MAIN], { "POST ai/models": () => ({ models: [{ id: "model-a", context_tokens: 200000, input_per_million: 3, output_per_million: 15 }, { id: "model-b" }], suggested: "model-a" }) });
  open();
  await keyed(user);
  const details = await openModels(user);
  const everyday = within(details).getByLabelText("AI model for everyday work");
  expect(within(await snapshotOf(everyday)).getAllByRole("option").map((o) => o.textContent)).toEqual(["model-a", "model-b"]);
  expect(within(details).getByText(/Reads up to about 200,000 text units at once\. Per million text units: \$3\.00 to read, \$15\.00 to write\./)).toBeInTheDocument();
  const harder = within(details).getByLabelText("AI model for harder work (optional)");
  expect(within(await snapshotOf(harder)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Same as the everyday model", "model-a", "model-b"]);
});

test("a long list of models can be narrowed by typing, and when nothing matches the button says so", async () => {
  const user = userEvent.setup();
  const many = Array.from({ length: 20 }, (_, i) => ({ id: `model-${String(i).padStart(2, "0")}` }));
  api([MAIN], { "POST ai/models": () => ({ models: many, suggested: "model-00" }) });
  open();
  await keyed(user);
  const details = await openModels(user);
  const everyday = within(details).getByLabelText("AI model for everyday work");
  expect(everyday).toHaveValue("model-00");
  await user.type(within(details).getByLabelText("Find a model"), "model-1");
  expect(within(await snapshotOf(everyday)).getAllByRole("option").map((o) => o.textContent)).toEqual([...Array.from({ length: 10 }, (_, i) => `model-${10 + i}`), "model-00"]);
  // The search only narrows the list: the model already chosen stays chosen, and stays listed (S-2401).
  expect(everyday).toHaveValue("model-00");
  await user.clear(within(details).getByLabelText("Find a model"));
  await user.type(within(details).getByLabelText("Find a model"), "zzz");
  expect(screen.getAllByText("No model matches.").length).toBeGreaterThan(0);
  expect(screen.getByRole("button", { name: /^Add and check/ })).toBeDisabled();
  await user.clear(within(details).getByLabelText("Find a model"));
  expect(screen.getByRole("button", { name: /^Add and check/ })).toBeEnabled();
});

// ---- a model nothing lists a price for -----------------------------------------------------------------------------------

const NO_PRICE: S["AiModelView"][] = [{ id: "model-x" }, { id: "model-y", input_per_million: 1, output_per_million: 2 }];

test("a model with no price anywhere asks for it, with why, and the account can't be added until both amounts are given", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN], {
    "POST ai/models": () => ({ models: NO_PRICE, suggested: "model-x" }),
    "POST ai/prices/missing": () => ({ unpriced: ["model-x"] }),
  });
  const handlers = open();
  await keyed(user);
  const fields = await screen.findByRole("group", { name: "What model-x costs" });
  expect(fields).toHaveTextContent("Without a price, Thimbleby can't keep to your spending limits.");
  await user.click(screen.getByRole("radio", { name: /Nothing yet/ }));
  expect(screen.getByRole("button", { name: "Add account" })).toBeDisabled();
  await user.type(within(fields).getByLabelText("Cost to read, per million text units (US dollars)"), "0.25");
  expect(screen.getByRole("button", { name: "Add account" })).toBeDisabled();
  await user.type(within(fields).getByLabelText("Cost to write, per million text units (US dollars)"), "1.25");
  expect(screen.getByRole("button", { name: "Add account" })).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "Add account" }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(body(calls).prices).toEqual({ everyday: { input_per_million: 0.25, output_per_million: 1.25 } });
  expect(calls.find((c) => c.route === "POST ai/prices/missing")?.body).toEqual({ endpoint: "service-a", models: ["model-x"] });
});

test("saying the account has a flat price drops the price fields, and the account is added as flat", async () => {
  const user = userEvent.setup();
  const calls = api([MAIN], {
    "POST ai/models": () => ({ models: NO_PRICE, suggested: "model-x" }),
    "POST ai/prices/missing": () => ({ unpriced: ["model-x"] }),
  });
  const handlers = open();
  await keyed(user);
  await screen.findByRole("group", { name: "What model-x costs" });
  expect(screen.getByText(/asks for your go before each run on this account/)).toBeInTheDocument();
  await user.click(screen.getByRole("radio", { name: /Nothing yet/ }));
  expect(screen.getByRole("button", { name: "Add account" })).toBeDisabled();
  await user.click(screen.getByRole("checkbox", { name: /flat price/ }));
  expect(screen.queryByRole("group", { name: "What model-x costs" })).toBeNull();
  expect(screen.getByRole("button", { name: "Add account" })).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "Add account" }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(body(calls).flat_rate).toBe(true);
  expect(body(calls).prices).toBeUndefined();
});

test("a model with a listed price, or one the app's own table prices, doesn't ask", async () => {
  const user = userEvent.setup();
  let calls = api([MAIN]);
  open();
  await keyed(user);
  expect(screen.queryByRole("group", { name: /costs$/ })).toBeNull();
  // Listed without a price, but the app's table has one: nothing is asked of the person.
  calls = api([MAIN], {
    "POST ai/models": () => ({ models: NO_PRICE, suggested: "model-x" }),
    "POST ai/prices/missing": () => ({ unpriced: [] }),
  });
  await user.type(screen.getByLabelText("Access key"), "{Enter}");
  await waitFor(() => expect(calls.some((c) => c.route === "POST ai/prices/missing")).toBe(true));
  expect(screen.queryByRole("group", { name: /costs$/ })).toBeNull();
  await user.click(screen.getByRole("radio", { name: /Nothing yet/ }));
  expect(screen.getByRole("button", { name: "Add account" })).toBeEnabled();
});

test("adding a command-line agent asks once whether it is on a subscription or a pay-per-use key, and keeps the answer", async () => {
  const user = userEvent.setup();
  const agentKind = { ...KINDS[0], id: "agent-a", name: "Agent A", adapter: "cli-agent", base_url: "", key_url: "", needs_key: false, program: "agent-a-program", model_optional: true, installed: true } as S["EndpointView"];
  const calls = api([MAIN], { "GET ai/endpoints": () => [...KINDS, agentKind] });
  const handlers = open();
  await user.click(await screen.findByRole("radio", { name: /Agent A/ }));
  const question = await screen.findByRole("combobox", { name: /subscription or a pay-per-use key/ });
  expect(screen.getByText(/counts this agent's runs as money/)).toBeInTheDocument();
  await user.click(question);
  await user.click(screen.getByRole("option", { name: /pay-per-use key: each run is charged/ }));
  await user.click(screen.getByRole("radio", { name: /Nothing yet/ }));
  await user.click(screen.getByRole("button", { name: "Add account" }));
  await waitFor(() => expect(handlers.onAdded).toHaveBeenCalledTimes(1));
  expect(body(calls).flat_rate).toBe(false);
});
