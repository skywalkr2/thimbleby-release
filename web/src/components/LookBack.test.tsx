import "@testing-library/jest-dom/vitest";
import { cleanup, renderHook, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { day } from "../lib/dates";
import { fakeApi, renderApp, snapshotOf } from "../test-utils";
import { useEstimate, useMoney } from "../lib/money";
import { WordingProvider, useWords } from "../lib/wording";
import { CoverageLine } from "./Coverage";
import { costWords } from "./LookBack";
import { Sources } from "./Sources";

// Mid-morning on a made-up Monday; only the date is faked so waiting still works.
const NOW = new Date(2026, 9, 19, 9, 0);

function mail(extra: Partial<S["WatchSourceView"]> = {}): S["WatchSourceView"] {
  const read = new Date(2026, 9, 19, 7, 40).toISOString();
  return {
    id: "m",
    label: "Work mail",
    connector: "kind-a",
    connector_label: "A kind",
    enabled: true,
    every_minutes: 15,
    items: 9,
    last: { outcome: "baseline", started_at: read, new: 0, changed: 0, removed: 0 },
    read_at: read,
    failures: 0,
    problem: null,
    looked_back_to: "2026-10-05",
    look_back_choices: [30, 90, 365],
    ...extra,
  };
}

const view = (over: Partial<S["LookBackView"]> = {}): S["LookBackView"] => ({
  days: 90,
  from_date: "2026-07-07",
  count: 5,
  estimate_usd: 0.4,
  unpriced: 0,
  reaches: true,
  capped: false,
  estimate: false,
  unknown: false,
  expected: 0,
  expected_estimate: false,
  gave: 0,
  short: false,
  gave_up: false,
  available_from: null,
  taken: 0,
  started: false,
  ...over,
});

function routes(sources: S["WatchSourceView"][], more: Parameters<typeof fakeApi>[0] = {}) {
  return fakeApi({
    "GET watch": () => sources,
    "GET auto-closed": () => [],
    "GET silent-closes": () => ({ count: 0, closes: [], measure: { days: 28, since: "2026-09-21T09:00:00+00:00", until: "2026-10-19T09:00:00+00:00", total: 0, silent: 0, by_person: {}, approved: 0, rate: 0, kinds: [] } }),
    "GET watch/kinds": () => [],
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "GET projects": () => [],
    "GET watch/authors": () => [],
    ...more,
  });
}

/** Today's header, which only says how far back the source looked. */
function header(sources: S["WatchSourceView"][]) {
  const calls = routes(sources);
  renderApp(<CoverageLine />);
  return calls;
}

/** The source's own page, where looking further back is offered, in the row's menu. */
function open(sources: S["WatchSourceView"][], more: Parameters<typeof fakeApi>[0] = {}) {
  const calls = routes(sources, more);
  renderApp(<Sources onAsk={() => {}} />);
  return calls;
}

async function lookFurtherBack(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "More actions for Work mail" }));
  await user.click(await screen.findByRole("menuitem", { name: "Look further back" }));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});
afterEach(() => vi.useRealTimers());

test("a mail source taken in quietly says the day before which it was not looked at", async () => {
  header([mail()]);
  const note = await screen.findByText(`Mail from before ${day("2026-10-05")} has not been read yet`);
  expect(note.getAttribute("data-coverage")).toBe("looked");
  expect(note.closest("[data-coverage-line]")).not.toBeNull();
  // Beside it stands the way to read it (S-3237), which goes to the source's own look further back.
  expect(screen.getByRole("link", { name: "Read older mail" })).toHaveAttribute("href", expect.stringContaining("connections"));
});

test("Read older mail opens that source's look further back on Connections, with the cursor on its list, and reads nothing by itself (S-3237)", async () => {
  const user = userEvent.setup();
  const sources = [mail({ id: "a", label: "Inbox", account: "ana@example.com" }), mail({ id: "b", label: "Sent mail", account: "gideon@example.com", looked_back_to: "2026-10-12" })];
  const calls = routes(sources);
  renderApp(
    <>
      <CoverageLine />
      <Sources onAsk={() => {}} />
    </>,
  );
  expect(await screen.findAllByRole("link", { name: /^Read older mail of/ })).toHaveLength(2);
  await waitFor(() => expect(document.querySelectorAll("[data-source-row]")).toHaveLength(2));
  await user.click(screen.getByRole("link", { name: "Read older mail of gideon@example.com" }));
  const form = await screen.findByRole("group", { name: "Look further back in Sent mail" });
  await waitFor(() => expect(within(form).getByLabelText("How much further")).toHaveFocus());
  expect(form.closest("[hidden]")).toBeNull();
  expect(screen.queryByRole("group", { name: "Look further back in Inbox" })).toBeNull();
  expect(calls.filter((c) => c.route.startsWith("POST"))).toEqual([]);
});

test("older mail that is being read, or can't be, says so and has no button; one that is held has only its words (S-3237)", async () => {
  const from = day("2026-10-05");
  header([mail({ older_read: { kind: "reading", at: null, gave_up: false, taken: 40, tries: 0, about: null } })]);
  expect(await screen.findByText(`Mail from before ${from} is being read now`)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /Read older mail/ })).toBeNull();
  cleanup();
  header([mail({ look_back_choices: [] })]);
  expect(await screen.findByText(`Mail is read from ${from} on; this connection has no way to ask for older mail`)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /Read older mail/ })).toBeNull();
  cleanup();
  header([mail({ reading: { phase: "held", why: "limit" } as never })]);
  expect(await screen.findByText(`Mail from before ${from} has not been read yet`)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /Read older mail/ })).toBeNull();
  cleanup();
  // A read that ran out of tries is not being read: it can be asked for again.
  header([mail({ older_read: { kind: "outage", at: null, gave_up: true, taken: 40, tries: 9, about: null } })]);
  expect(await screen.findByRole("link", { name: "Read older mail" })).toBeInTheDocument();
});

test("two mailboxes that were not looked at before the same day say it once, and ones with different days say each day once", async () => {
  header([mail({ id: "a", label: "Work mail" }), mail({ id: "b", label: "Home mail" })]);
  await screen.findByText(`Mail from before ${day("2026-10-05")} has not been read yet`);
  expect(screen.getAllByText(/Mail from before .* has not been read yet/)).toHaveLength(1);
  cleanup();
  header([mail({ id: "a" }), mail({ id: "b", label: "Home mail", looked_back_to: "2026-10-12" })]);
  await screen.findByText(`Mail from before ${day("2026-10-12")} has not been read yet`);
  expect(screen.getAllByText(/Mail from before .* has not been read yet/)).toHaveLength(2);
});

test("an account set to From now on says mail before the day was left out by the person's choice, naming the account, never that it is not read yet", async () => {
  const account = "person@example.com";
  // Two sources of one account whose choice began on different days say it once, with the earliest day; another account keeps its own
  // look-back line, since its older mail really is still to be read.
  header([
    mail({ id: "a", label: "Inbox", account, from_now_on: "2026-10-19", looked_back_to: "2026-10-19" }),
    mail({ id: "b", label: "Sent mail", account, from_now_on: "2026-10-18", looked_back_to: "2026-10-12" }),
    mail({ id: "c", label: "Other mail", account: "other@example.com" }),
  ]);
  const left = await screen.findByText(`${account}: mail from before ${day("2026-10-18")} was left out, as you chose`);
  expect(left.getAttribute("data-coverage")).toBe("looked");
  expect(screen.getAllByText(/was left out, as you chose/)).toHaveLength(1);
  expect(screen.getAllByText(/has not been read yet/)).toHaveLength(1);
  expect(screen.getByText(`other@example.com: mail from before ${day("2026-10-05")} has not been read yet`)).toBeInTheDocument();
  expect(screen.queryByText(`Mail from before ${day("2026-10-12")} has not been read yet`)).toBeNull();
  expect(screen.queryByText(`Mail from before ${day("2026-10-19")} has not been read yet`)).toBeNull();
});

test("older mail that waits for the person's answer says so, naming the account, and is never said to be not read yet", async () => {
  const account = "person@example.com";
  header([mail({ id: "a", label: "Inbox", account, older_waits: true }), mail({ id: "b", label: "Sent mail", account, older_waits: true })]);
  const note = await screen.findByText(`${account}: older mail waits for your choice of how far back to read`);
  expect(note.getAttribute("data-coverage")).toBe("looked");
  expect(screen.getAllByText(/waits for your choice/)).toHaveLength(1);
  expect(screen.queryByText(/has not been read yet/)).toBeNull();
});

test("a source with no look-back date says nothing about it and offers no way to look further back", async () => {
  header([mail({ looked_back_to: null, look_back_choices: [] })]);
  await screen.findByText(/Checked 1 connection/);
  expect(screen.queryByText(/Mail from before .* has not been read yet/)).toBeNull();
  expect(screen.queryByRole("button", { name: /Look further back/ })).toBeNull();
});

test("a source that can't be asked for older mail (no days to pick from) has no look further back in its menu", async () => {
  const user = userEvent.setup();
  open([mail({ look_back_choices: [] })]);
  await user.click(await screen.findByRole("button", { name: "More actions for Work mail" }));
  await screen.findByRole("menuitem", { name: "Read now" });
  expect(screen.queryByRole("menuitem", { name: "Look further back" })).toBeNull();
});

test("looking further back is a list to pick from, with the cursor in it, never a box to type in", async () => {
  const user = userEvent.setup();
  open([mail()]);
  await lookFurtherBack(user);
  const list = await screen.findByRole("combobox", { name: "How much further" });
  expect(list).toHaveFocus();
  expect(within(await snapshotOf(list)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Choose how far", "30 more days", "90 more days", "365 more days"]);
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.getByRole("button", { name: "Look back" })).toBeDisabled();
});

test("picking how far shows the count and the cost before anything is read, and Look back does it", async () => {
  const user = userEvent.setup();
  let requested = 0;
  const calls = open([mail()], {
    "GET watch/m/look-back?days=90": () => {
      requested += 1;
      return view();
    },
    "POST watch/m/look-back": () => view({ taken: 5, started: true }),
  });
  await lookFurtherBack(user);
  await user.selectOptions(await screen.findByRole("combobox", { name: "How much further" }), "90");
  expect(await screen.findByText(`5 items from ${day("2026-07-07")} on. About $0.40 in all.`)).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST watch/m/look-back")).toBe(false);
  expect(requested).toBe(1);
  await user.click(screen.getByRole("button", { name: "Look back" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST watch/m/look-back")?.body).toEqual({ days: 90 }));
  expect(await screen.findByText("Taking in 5 older items from Work mail.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("combobox", { name: "How much further" })).toBeNull());
});

test("mail with no price on a flat plan says it uses the plan's allowance, and a held look says it waits for the go", async () => {
  const user = userEvent.setup();
  open([mail()], {
    "GET watch/m/look-back?days=30": () => view({ count: 1, estimate_usd: null, unpriced: 1 }),
    "POST watch/m/look-back": () => view({ count: 1, taken: 1, started: false }),
    "GET ai/accounts": () => [{ name: "plan", subscription: true } as unknown as S["AiAccountView"]],
  });
  await lookFurtherBack(user);
  await user.selectOptions(await screen.findByRole("combobox", { name: "How much further" }), "30");
  expect(await screen.findByText(`1 item from ${day("2026-07-07")} on. It uses your plan's allowance.`)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Look back" }));
  expect(await screen.findByText("1 older item from Work mail is taken in. It waits for your go on Today before the assistant reads it.")).toBeInTheDocument();
});

test("mail with no price on an account that isn't a flat plan says the price isn't known, never covered", async () => {
  const user = userEvent.setup();
  open([mail()], {
    "GET watch/m/look-back?days=30": () => view({ count: 1, estimate_usd: null, unpriced: 1 }),
    "GET ai/accounts": () => [{ name: "paid", subscription: null } as unknown as S["AiAccountView"]],
  });
  await lookFurtherBack(user);
  await user.selectOptions(await screen.findByRole("combobox", { name: "How much further" }), "30");
  const found = await screen.findByText(`1 item from ${day("2026-07-07")} on. The price isn't known.`);
  expect(found).not.toHaveTextContent(/allowance|free|covered/i);
});

test("when the source doesn't reach that far back the answer says where its mail starts, before and after", async () => {
  const user = userEvent.setup();
  open([mail()], {
    "GET watch/m/look-back?days=365": () => view({ reaches: false, available_from: "2026-09-29", count: 2 }),
    "POST watch/m/look-back": () => view({ reaches: false, available_from: "2026-09-29", count: 2, taken: 2, started: true }),
  });
  await lookFurtherBack(user);
  await user.selectOptions(await screen.findByRole("combobox", { name: "How much further" }), "365");
  expect(await screen.findByText(new RegExp(`Only mail from ${day("2026-09-29")} is available to read\\.`))).toBeInTheDocument();
  // The items start on the oldest day there is, never on a day that has no mail (S-3122).
  expect(screen.getByText(new RegExp(`items from ${day("2026-09-29")} on`))).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Look back" }));
  expect(await screen.findByText(new RegExp(`Taking in 2 older items from Work mail\\. Only mail from ${day("2026-09-29")} is available to read\\.`))).toBeInTheDocument();
});

test("nothing to take in says so and leaves the button off", async () => {
  const user = userEvent.setup();
  open([mail()], { "GET watch/m/look-back?days=30": () => view({ count: 0, estimate_usd: null }) });
  await lookFurtherBack(user);
  await user.selectOptions(await screen.findByRole("combobox", { name: "How much further" }), "30");
  expect(await screen.findByText("There is no mail in those days to take in.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Look back" })).toBeDisabled();
});

test("a cost is written 'about X, at most Y', and 'at most' is left out when the two are the same or the count is only 'at least'", () => {
  const { result } = renderHook(() => ({ t: useWords().t, estimate: useEstimate(), money: useMoney() }), {
    wrapper: ({ children }: { children: ReactNode }) => <WordingProvider>{children}</WordingProvider>,
  });
  const { t, estimate, money } = result.current;
  expect(costWords({ estimate_usd: 1.4, estimate_max_usd: 5.2, unpriced: 0 }, estimate, t, money)).toBe("About $1.40 in all, at most $5.20.");
  expect(costWords({ estimate_usd: 1.4, estimate_max_usd: 5.2, unpriced: 3 }, estimate, t, money, undefined, true)).toBe("About $1.40 for the priced work, at most $5.20 for that work. The rest uses your plan's allowance.");
  expect(costWords({ estimate_usd: 5.2, estimate_max_usd: 5.2, unpriced: 0 }, estimate, t, money)).toBe("About $5.20 in all.");
  expect(costWords({ estimate_usd: 5.201, estimate_max_usd: 5.204, unpriced: 0 }, estimate, t, money)).toBe("About $5.20 in all.");
  expect(costWords({ estimate_usd: 1.4, estimate_max_usd: 5.2, unpriced: 0, capped: true }, estimate, t, money)).toBe("At least $1.40 in all.");
});

test("a most above the day's stop names the stop, and a most under it does not", () => {
  const { result } = renderHook(() => ({ t: useWords().t, estimate: useEstimate(), money: useMoney() }), {
    wrapper: ({ children }: { children: ReactNode }) => <WordingProvider>{children}</WordingProvider>,
  });
  const { t, estimate, money } = result.current;
  expect(costWords({ estimate_usd: 0.72, estimate_max_usd: 5.94, unpriced: 0 }, estimate, t, money, 2)).toBe(
    "About $0.72 in all, at most $5.94. The app starts no more than $2.00 of work a day, by its own estimates.",
  );
  expect(costWords({ estimate_usd: 0.72, estimate_max_usd: 1.5, unpriced: 0 }, estimate, t, money, 2)).toBe("About $0.72 in all, at most $1.50.");
});

test("work with no known price says the price isn't known unless the account is on a flat plan, and never free, zero or covered", () => {
  const { result } = renderHook(() => ({ t: useWords().t, estimate: useEstimate(), money: useMoney() }), {
    wrapper: ({ children }: { children: ReactNode }) => <WordingProvider>{children}</WordingProvider>,
  });
  const { t, estimate, money } = result.current;
  // No price at all: a flat plan uses its allowance; any other account's price is not known.
  expect(costWords({ estimate_usd: null, unpriced: 4 }, estimate, t, money, undefined, true)).toBe("It uses your plan's allowance.");
  const unknown = costWords({ estimate_usd: null, unpriced: 4 }, estimate, t, money);
  expect(unknown).toBe("The price isn't known.");
  // A total with an unknown part is the known part and that some work has no known price.
  const partly = costWords({ estimate_usd: 1.4, estimate_max_usd: 5.2, unpriced: 3 }, estimate, t, money, 2);
  expect(partly).toBe("About $1.40 for the part with a known price, at most $5.20 for that part; some of the work has no known price. The app starts no more than $2.00 of work a day, by its own estimates.");
  expect(costWords({ estimate_usd: 1.4, unpriced: 3, capped: true }, estimate, t, money)).toContain("some of the work has no known price");
  for (const words of [unknown, partly]) expect(words).not.toMatch(/\$0(?!\.\d*[1-9])|free|covered|allowance/i);
  // The daily limit is the app's own limit on what it starts, never one on the bill.
  expect(partly).not.toMatch(/spent|billed|charged/i);
});
