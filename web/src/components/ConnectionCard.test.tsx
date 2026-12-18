import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { announceSignIn } from "../lib/sign-in-window";
import { ConnectionProvider } from "../lib/connection";
import { Refuse, inHours, fakeApi, renderApp } from "../test-utils";
import { Sources } from "./Sources";

// One account's card on Connections (design 7.9): who it is, how it stands, the sides it is for with Change, its one button when
// it needs the person, a sign-in that came back as another account refused in words, and its connections as rows.

type Source = S["WatchSourceView"];
const ALEX = "alex@example.com";
const BLAKE = "blake@example.com";
const run = (outcome: "ok" | "failed", extra: Record<string, unknown> = {}) => ({ outcome, started_at: "2026-11-03T10:00:00Z", new: 0, changed: 0, removed: 0, ...extra });
const part = (id: string, account: string, over: Partial<Source> = {}): Source =>
  ({ id, label: `Inbox, ${account}`, connector: "pack/inbox", connector_label: "Example mail", enabled: true, every_minutes: 15, items: 2, failures: 0, problem: null, account, account_state: "signed_in", last: run("ok"), read_at: new Date(Date.now() - 120_000).toISOString(), reads: ["mail"], sides: [], data_level: "restricted", ...over }) as Source;
const signIn = (accounts: Array<{ address: string; status: "signed_in" | "expired" }>): S["SignInView"] =>
  ({
    name: "pack/account",
    label: "Example mail",
    status: "signed_in",
    ready: true,
    several: true,
    accounts: accounts.map((a, n) => ({ key: `k${n}`, address: a.address, status: a.status, missing: [], acting: false })),
    callback: "http://127.0.0.1/api/sign-ins/callback",
    allows: [],
  }) as unknown as S["SignInView"];
const SIDES = [{ project: "PRJ-2", kind: "business", name: "Northwind Clinic", removable: false, filed: 0 }];

const failing = [
  part("a", ALEX),
  part("b1", BLAKE, { last: run("failed", { error_kind: "auth" }), account_state: "expired", read_at: "2026-11-03T08:00:00Z" }),
  part("b2", BLAKE, { label: `Calendar, ${BLAKE}`, reads: ["calendar"], last: run("failed", { error_kind: "auth" }), account_state: "expired", read_at: "2026-11-03T08:00:00Z" }),
];

function open(sources: Source[], extra: Record<string, (b: unknown) => unknown> = {}) {
  const calls = fakeApi({
    "GET watch": () => sources,
    "GET watch/kinds": () => [],
    "GET settings": () => ({ fingerprint: "fp-1", items: [{ key: "watch.sources", file: "watch", group: "", description: "", type: "other", options: [], value: sources.map((s) => ({ id: s.id, settings: {}, sides: s.sides ?? [] })), default: [], source: "default", locked: false, basic: false, editable: false }] }),
    "GET projects": () => [],
    "GET watch/authors": () => [],
    "GET sign-ins": () => [signIn([{ address: ALEX, status: "signed_in" }, { address: BLAKE, status: "expired" }])],
    "GET setup/business": () => ({ business: true, name: "Northwind", personal: "PRJ-1", sides: SIDES, chosen: null }),
    "POST sign-ins/pack/account/start": () => ({ url: "http://localhost:9090/login" }),
    ...extra,
  });
  renderApp(<Sources onAsk={vi.fn()} />);
  return calls;
}

beforeEach(() => {
  vi.stubGlobal("open", () => ({ closed: false, close: () => undefined, location: { set href(_: string) {} } }));
});
afterEach(() => vi.unstubAllGlobals());

test("an account that needs the person is a card with its edge, its state in words and the one button, and it comes first", async () => {
  open(failing);
  const cards = await screen.findAllByRole("region", { name: new RegExp(`${ALEX}|${BLAKE}`) });
  expect(cards.map((c) => c.getAttribute("data-connection-card"))).toEqual([BLAKE, ALEX]);
  const card = cards[0];
  expect(card).toHaveAttribute("data-need", "again");
  expect(within(card).getByText(/Needs sign-in since/)).toBeInTheDocument();
  expect(within(card).getByRole("button", { name: `Sign in again as ${BLAKE}` })).toBeInTheDocument();
  // The healthy one has no button of that name, and says Connected.
  expect(within(cards[1]).queryByRole("button", { name: /^Sign in again as/ })).toBeNull();
  expect(within(cards[1]).getByText("Connected")).toBeInTheDocument();
});

test("a connection is a row of its card named by what it is, with a status in words", async () => {
  open(failing);
  const card = await screen.findByRole("region", { name: BLAKE });
  const inbox = within(card).getByRole("listitem", { name: `Inbox, ${BLAKE}` });
  expect(within(inbox).getByText("Inbox")).toBeInTheDocument();
  expect(within(inbox).getByText(/Mail sent to you/)).toBeInTheDocument();
  expect(inbox.querySelector("[data-state-mark]")).toHaveTextContent(/^Not read since /);
  const calendar = within(card).getByRole("listitem", { name: `Calendar, ${BLAKE}` });
  expect(within(calendar).getByText("Calendar")).toBeInTheDocument();
  const healthy = within(await screen.findByRole("region", { name: ALEX })).getByRole("listitem");
  expect(healthy.querySelector("[data-state-mark]")).toHaveTextContent("Read 2 min ago");
});

test("the privacy is said once in the header when the account's connections share it", async () => {
  open([part("a", ALEX), part("b", ALEX, { reads: ["calendar"], label: `Calendar, ${ALEX}` })]);
  const card = await screen.findByRole("region", { name: ALEX });
  expect(card.querySelectorAll("[data-privacy]")).toHaveLength(1);
  expect(card.querySelectorAll("[data-pill]")).toHaveLength(0);
});

test("connections that differ in privacy each say their own", async () => {
  open([part("c", BLAKE), part("d", BLAKE, { reads: ["calendar"], label: `Calendar, ${BLAKE}`, data_level: "open" })]);
  const card = await screen.findByRole("region", { name: BLAKE });
  expect(card.querySelectorAll("[data-privacy]")).toHaveLength(2);
  expect(card.querySelectorAll("[data-pill]")).toHaveLength(0);
});

test("the sides it is for are chips, and Change opens the boxes to pick them again, with Done to close", async () => {
  const user = userEvent.setup();
  open([part("a", ALEX, { sides: ["PRJ-2"] })]);
  const card = await screen.findByRole("region", { name: ALEX });
  await waitFor(() => expect(card.querySelector("[data-side-chip]")).not.toBeNull());
  expect(card.querySelector("[data-side-chip]")).toHaveTextContent("Northwind Clinic");
  const change = within(card).getByRole("button", { name: `Change the sides ${ALEX} is for` });
  expect(change).toHaveAttribute("aria-expanded", "false");
  await user.click(change);
  const editor = card.querySelector("[data-card-sides-editor]") as HTMLElement;
  expect(within(editor).getByRole("checkbox", { name: "Northwind Clinic" })).toBeChecked();
  await user.click(within(editor).getByRole("button", { name: "Done" }));
  expect(card.querySelector("[data-card-sides-editor]")).toBeNull();
});

test("Sign in again opens the service's window for that account's address, and waits with a way to cancel", async () => {
  const user = userEvent.setup();
  const calls = open(failing);
  const card = await screen.findByRole("region", { name: BLAKE });
  await user.click(within(card).getByRole("button", { name: `Sign in again as ${BLAKE}` }));
  await waitFor(() => expect(calls.some((c) => c.route.startsWith("POST sign-ins/pack/account/start"))).toBe(true));
  expect(calls.find((c) => c.route.startsWith("POST sign-ins/pack/account/start"))?.route).toBe(`POST sign-ins/pack/account/start?account=${encodeURIComponent(BLAKE)}`);
  expect(await within(card).findByText("Waiting for you to sign in, in the window that opened.")).toBeInTheDocument();
  await user.click(within(card).getByRole("button", { name: `Cancel signing in as ${BLAKE}` }));
  await waitFor(() => expect(within(card).queryByText(/Waiting for you to sign in/)).toBeNull());
});

test("a sign-in that came back as another account is refused in words naming both, with Try again, and nothing is added", async () => {
  const user = userEvent.setup();
  open(failing);
  const card = await screen.findByRole("region", { name: BLAKE });
  await user.click(within(card).getByRole("button", { name: `Sign in again as ${BLAKE}` }));
  await within(card).findByText(/Waiting for you to sign in/);
  announceSignIn({ outcome: "different", name: "pack/account", error: "", detail: "", address: ALEX, expected: BLAKE });
  const refused = await within(card).findByRole("alert");
  expect(refused).toHaveTextContent(`That was a different account: ${ALEX}. Sign in as ${BLAKE}.`);
  expect(refused).toHaveAttribute("data-sign-in-refused");
  expect(within(refused).getByRole("button", { name: "Try again" })).toBeInTheDocument();
  // One filled button in the card: Try again, not also Sign in again.
  const filled = Array.from(card.querySelectorAll("button")).filter((b) => /primary/.test(b.className));
  expect(filled.map((b) => b.textContent)).toEqual(["Try again"]);
  expect(screen.getAllByRole("region", { name: new RegExp(`${ALEX}|${BLAKE}`) })).toHaveLength(2);
});

test("signing an account out is in its menu and asks first", async () => {
  const user = userEvent.setup();
  const calls = open([part("a", ALEX)], { "DELETE sign-ins/pack/account?account=k0": () => ({ ok: "signed_out" }) });
  const card = await screen.findByRole("region", { name: ALEX });
  await user.click(within(card).getByRole("button", { name: `More actions for ${ALEX}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Sign out" }));
  const dialog = await screen.findByRole("dialog");
  expect(calls.some((c) => c.route.startsWith("DELETE sign-ins"))).toBe(false);
  await user.click(within(dialog).getByRole("button", { name: "Sign out" }));
  await waitFor(() => expect(calls.some((c) => c.route.startsWith("DELETE sign-ins/pack/account"))).toBe(true));
});

const CHECK: S["ReadingCheckView"] = {
  account: ALEX,
  asked: 20,
  read: 0,
  ended: "throttled",
  requests: 2,
  held: 1,
  refusals: [{ status: 429, reason: "throttled", wait_seconds: 10, at: "2026-11-19T19:42:00Z", until: "2026-11-19T19:42:10Z" }],
  waiting_until: "2026-11-19T19:42:10Z",
  pace_per_second: 1,
  declared_per_second: 2,
  paced_seconds: 0.5,
  log_line: "check-reading requests=2 held=1 refusals=1 read=0/20 ended=throttled",
};

test("Check reading is in the account's menu and shows what was sent, refused and waited, the pace, and a line to copy (S-0668)", async () => {
  const user = userEvent.setup();
  const calls = open([part("a", ALEX)], { "POST watch/a/check-reading": () => CHECK });
  const card = await screen.findByRole("region", { name: ALEX });
  await user.click(within(card).getByRole("button", { name: `More actions for ${ALEX}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Check reading" }));
  const drawer = await screen.findByRole("dialog", { name: `Check reading: ${ALEX}` });
  const lines = (await within(drawer).findByRole("list")).textContent ?? "";
  // The counts, the refusal with its status and reason code, the wait with its length and end, what was held, and the pace.
  expect(lines).toContain("2 requests sent");
  expect(lines).toContain("1 request refused");
  expect(lines).toMatch(/status 429, throttled/);
  expect(lines).toMatch(/Asked to wait 10 seconds, until /);
  expect(lines).toContain("1 request was stopped before it was sent.");
  expect(lines).toMatch(/Nothing more is sent until /);
  expect(lines).toContain("Pace settled on: 1 a second, from 2 a second to start with.");
  // Never the service's own words, only codes.
  expect(drawer.textContent).not.toMatch(/Rate limit exceeded|TooManyRequests|HTTP 429/);
  expect(calls.filter((c) => c.route === "POST watch/a/check-reading")).toHaveLength(1);
  expect(drawer.querySelector("[data-reading-check-line]")).toHaveTextContent(CHECK.log_line);
  await user.click(within(drawer).getByRole("button", { name: "Copy as a log line" }));
  expect(await within(drawer).findByRole("status")).toHaveTextContent(/Copied the line|Select the line above/);
});

test("an account that reads no mail has no Check reading", async () => {
  const user = userEvent.setup();
  open([part("c", ALEX, { reads: ["calendar"], label: `Calendar, ${ALEX}` })]);
  const card = await screen.findByRole("region", { name: ALEX });
  await user.click(within(card).getByRole("button", { name: `More actions for ${ALEX}` }));
  expect(await screen.findByRole("menuitem", { name: "Sign out" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Check reading" })).toBeNull();
});

test("a check that cannot run says so and that nothing was changed, and Check again asks once more", async () => {
  const user = userEvent.setup();
  let asked = 0;
  open([part("a", ALEX)], { "POST watch/a/check-reading": () => (++asked === 1 ? new Refuse(409, "no") : CHECK) });
  const card = await screen.findByRole("region", { name: ALEX });
  await user.click(within(card).getByRole("button", { name: `More actions for ${ALEX}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Check reading" }));
  const drawer = await screen.findByRole("dialog", { name: `Check reading: ${ALEX}` });
  expect(await within(drawer).findByRole("alert")).toHaveTextContent("The check could not run. Nothing was changed.");
  await user.click(within(drawer).getByRole("button", { name: "Check again" }));
  expect(await within(drawer).findByText("2 requests sent")).toBeInTheDocument();
});

const unread = (id: string, account: string, over: Partial<Source> = {}) => part(id, account, { last: null, read_at: null, ...over });

test("an account whose connections have none been read says so once, with Read now, and its rows do not repeat it", async () => {
  const user = userEvent.setup();
  const calls = open([unread("a1", ALEX), unread("a2", ALEX, { label: `Calendar, ${ALEX}`, reads: ["calendar"] })], {
    "POST watch/a1/read": () => part("a1", ALEX),
    "POST watch/a2/read": () => part("a2", ALEX, { label: `Calendar, ${ALEX}`, reads: ["calendar"] }),
  });
  const card = await screen.findByRole("region", { name: ALEX });
  expect(within(card).getByText("Nothing is read yet. The first read starts within a few minutes.")).toBeInTheDocument();
  // The header says it once; no row says "Not read yet" again.
  const rows = within(card).getAllByRole("listitem");
  for (const row of rows) expect(row.querySelector("[data-state-mark]")).toBeNull();
  await user.click(within(card).getByRole("button", { name: "Read now" }));
  await waitFor(() => expect(calls.filter((c) => /^POST watch\/a\d\/read$/.test(c.route))).toHaveLength(2));
});

test("while the app is offline Add and the menus of an account's connections are held", async () => {
  fakeApi({
    "GET watch": () => [part("a", ALEX)],
    "GET watch/kinds": () => [],
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "GET projects": () => [],
    "GET watch/authors": () => [],
    "GET sign-ins": () => [],
    "GET setup/business": () => ({ business: false, name: "", personal: "PRJ-1", sides: [], chosen: null }),
  });
  renderApp(
    <ConnectionProvider live={{ state: "offline", lastUpdate: null, refresh: () => undefined, reconnect: () => undefined }}>
      <Sources onAsk={vi.fn()} />
    </ConnectionProvider>,
  );
  expect(await screen.findByRole("button", { name: "Add mail, calendar or folder" })).toBeDisabled();
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: /^More actions for Inbox/ }));
  expect(await screen.findByRole("menuitem", { name: "Read now" })).toHaveAttribute("aria-disabled", "true");
  expect(screen.getByRole("menuitem", { name: "Turn off" })).toHaveAttribute("aria-disabled", "true");
});

test("when the connections cannot be loaded there is one failed card with one Try again, not one for the accounts too", async () => {
  fakeApi({
    "GET watch": () => { throw new Error("down"); },
    "GET watch/kinds": () => [],
    "GET sign-ins": () => { throw new Error("down"); },
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
  });
  renderApp(<Sources onAsk={vi.fn()} />);
  expect(await screen.findByText("The connections couldn't be loaded.")).toBeInTheDocument();
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(screen.getAllByRole("button", { name: "Try again" })).toHaveLength(1);
});

test("while the connections load the page shows account cards and the accounts block as a skeleton at their height", async () => {
  fakeApi({ "GET watch": () => new Promise(() => undefined), "GET watch/kinds": () => [], "GET sign-ins": () => [], "GET settings": () => ({ fingerprint: "fp-1", items: [] }) });
  renderApp(<Sources onAsk={vi.fn()} />);
  const region = await screen.findByRole("status", { name: "Loading…" });
  expect(region).toHaveAttribute("data-skeleton", "connections");
  expect(region.children).toHaveLength(3);
});

test("an account added later is asked how far back to read it in full, in the same line as in setup, and one connected before the question is not (S-0598)", async () => {
  const asked = part("n", "new@example.com", { full_read_open: true, looked_back_to: "2026-11-01" });
  const before = part("o", "old@example.com");
  open([asked, before], {
    "GET watch/n/full-read": () => ({ answered: null, options: [{ days: 14, count: 3, estimate_usd: 0.1, unpriced: 0, reaches: true }] }),
  });
  const card = await screen.findByRole("region", { name: /new@example\.com/ });
  expect(await within(card).findByText("Read in full from:")).toBeInTheDocument();
  const old = await screen.findByRole("region", { name: /old@example\.com/ });
  expect(within(old).queryByText("Read in full from:")).toBeNull();
});

test("an account's card says what its latest reads skipped in plain words, and says nothing about skipping when none did", async () => {
  open([part("a", ALEX, { skipped: { too_large: 3 } }), part("b", BLAKE, { skipped: {} })]);
  const alex = await screen.findByRole("region", { name: ALEX });
  expect(within(alex).getByText("Skipped 3 messages that were too large.")).toBeInTheDocument();
  const blake = await screen.findByRole("region", { name: BLAKE });
  expect(blake.querySelector("[data-skipped]")).toBeNull();
  expect(within(blake).queryByText(/skipped/i)).toBeNull();
});

test("an account's card says what a stopped read of older mail took in and when the rest continues, and says nothing when none waits", async () => {
  const at = inHours(2);
  open([part("a", ALEX, { label: "Your inbox", older_read: { kind: "throttled", at, gave_up: false, taken: 412, tries: 1 }, reading: { phase: "held", why: "throttled", until: at, taken: 412, check: "ok", window: "partial" } }), part("b", BLAKE, {})]);
  const alex = await screen.findByRole("region", { name: ALEX });
  const said = alex.querySelector("[data-older-read]");
  expect(said?.textContent).toMatch(/^Taking in 412 older items from Your inbox\. The mail service asked to slow down, so the older mail isn't fully read\. Next try around \d{1,2}:42/);
  const blake = await screen.findByRole("region", { name: BLAKE });
  expect(blake.querySelector("[data-older-read]")).toBeNull();
});

// S-0538: how often an account is read is on its card, "Read every 15 minutes · Change", and a pick is saved at once as the interval of
// each of the account's connections (the default for new ones is under Settings, Advanced, Mail).
test("an account's card says how often it is read, and Change picks another from a list and saves it on its connections", async () => {
  const user = userEvent.setup();
  const calls = open([part("a1", ALEX), part("a2", ALEX, { label: `Calendar, ${ALEX}`, reads: ["calendar"] }), part("b", BLAKE)], { "POST settings": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }) });
  const card = await screen.findByRole("region", { name: ALEX });
  const line = card.querySelector("[data-card-read-every]") as HTMLElement;
  expect(line).toHaveTextContent("Read every 15 minutes");
  await user.click(within(line).getByRole("button", { name: `Change how often ${ALEX} is read` }));
  await user.click(within(line).getByRole("combobox", { name: `How often ${ALEX} is read` }));
  await user.click(await screen.findByRole("option", { name: "Read every 30 minutes" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST settings")).toBe(true));
  const sent = calls.find((c) => c.route === "POST settings")!.body as { changes: Record<string, Array<{ id: string; every_minutes?: number }>> };
  // Only this account's connections change; the other account's keeps what it had.
  expect(sent.changes["watch.sources"].map((s) => [s.id, s.every_minutes])).toEqual([["a1", 30], ["a2", 30], ["b", undefined]]);
});

test.each([
  ["seconds", 40_000, "in about a minute"],
  ["minutes", 150_000, "in a few minutes"],
  ["longer", 2 * 3_600_000, "around"],
])("an account's card says a wait of %s as %s (H5-07)", async (_name, ms, words) => {
  const at = new Date(Date.now() + ms).toISOString();
  open([part("a", ALEX, { label: "Your inbox", older_read: { kind: "throttled", at, gave_up: false, taken: 412, tries: 1 }, reading: { phase: "held", why: "throttled", until: at, taken: 412, check: "ok", window: "partial" } })]);
  const alex = await screen.findByRole("region", { name: ALEX });
  expect(alex.querySelector("[data-older-read]")?.textContent).toContain(`Next try ${words}`);
});
