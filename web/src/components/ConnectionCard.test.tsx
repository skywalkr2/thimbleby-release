import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { announceSignIn } from "../lib/sign-in-window";
import { ConnectionProvider } from "../lib/connection";
import { Refuse, inHours, fakeApi, renderApp, wholeText } from "../test-utils";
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

/** With several accounts each card is one short row; its parts show once Details is pressed (a card that needs the person is open). */
async function showDetails(card: HTMLElement) {
  const button = within(card).queryByRole("button", { name: /^Show details for / });
  if (button) await userEvent.click(button);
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
  await showDetails(card);
  const inbox = within(card).getByRole("listitem", { name: `Inbox, ${BLAKE}` });
  expect(within(inbox).getByText("Inbox")).toBeInTheDocument();
  expect(within(inbox).getByText(/Mail sent to you/)).toBeInTheDocument();
  expect(inbox.querySelector("[data-state-mark]")).toHaveTextContent(/^Not read since /);
  const calendar = within(card).getByRole("listitem", { name: `Calendar, ${BLAKE}` });
  expect(within(calendar).getByText("Calendar")).toBeInTheDocument();
  const alex = await screen.findByRole("region", { name: ALEX });
  expect(within(alex).queryByRole("listitem")).toBeNull();
  await showDetails(alex);
  const healthy = within(alex).getByRole("listitem");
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

test("the sides it is for are chips, and the account's menu opens the boxes to pick them again, with Done to close (S-1661)", async () => {
  const user = userEvent.setup();
  open([part("a", ALEX, { sides: ["PRJ-2"] })]);
  const card = await screen.findByRole("region", { name: ALEX });
  await waitFor(() => expect(card.querySelector("[data-side-chip]")).not.toBeNull());
  expect(card.querySelector("[data-side-chip]")).toHaveTextContent("Northwind Clinic");
  const menu = within(card).getByRole("button", { name: `More actions for ${ALEX}` });
  await user.click(menu);
  await user.click(await screen.findByRole("menuitem", { name: "Change which sides it is for" }));
  const editor = card.querySelector("[data-card-sides-editor]") as HTMLElement;
  expect(within(editor).getByRole("checkbox", { name: "Northwind Clinic" })).toBeChecked();
  await user.click(within(editor).getByRole("button", { name: "Done" }));
  expect(card.querySelector("[data-card-sides-editor]")).toBeNull();
  await waitFor(() => expect(menu).toHaveFocus());
});

test("each of an account's actions is offered once: Sign out on the line saying who is signed in, the rest in its one menu (S-1661)", async () => {
  const user = userEvent.setup();
  open([part("a", ALEX, { sides: ["PRJ-2"] })]);
  const card = await screen.findByRole("region", { name: ALEX });
  await waitFor(() => expect(card.querySelector("[data-side-chip]")).not.toBeNull());
  expect(card.querySelectorAll("[data-row-menu], [aria-haspopup='menu']").length).toBeLessThanOrEqual(1);
  expect(within(card).getAllByRole("button", { name: /^Sign out/ })).toHaveLength(1);
  expect(within(card).queryByRole("button", { name: /^Change/ })).toBeNull();
  await user.click(within(card).getByRole("button", { name: `More actions for ${ALEX}` }));
  const items = (await screen.findAllByRole("menuitem")).map((i) => i.textContent);
  expect(items).toEqual(["Choose what to read", "Check reading", "Change which sides it is for"]);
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

test("signing an account out is on the card and asks first", async () => {
  const user = userEvent.setup();
  const calls = open([part("a", ALEX)], { "DELETE sign-ins/pack/account?account=k0": () => ({ ok: "signed_out" }) });
  const card = await screen.findByRole("region", { name: ALEX });
  await user.click(await within(card).findByRole("button", { name: `Sign out ${ALEX}` }));
  const dialog = await screen.findByRole("dialog");
  expect(calls.some((c) => c.route.startsWith("DELETE sign-ins"))).toBe(false);
  await user.click(within(dialog).getByRole("button", { name: "Sign out" }));
  await waitFor(() => expect(calls.some((c) => c.route.startsWith("DELETE sign-ins/pack/account"))).toBe(true));
});

/** Signs the first account out on its card, with a server that refuses, and what the sign-ins say when they are read again. */
async function refusedSignOut(after: S["SignInView"][] | Refuse) {
  const user = userEvent.setup();
  let refused = false;
  open([part("a", ALEX)], {
    "GET sign-ins": () => (refused ? after : [signIn([{ address: ALEX, status: "signed_in" }])]),
    "DELETE sign-ins/pack/account?account=k0": () => ((refused = true), new Refuse(500, "")),
  });
  const card = await screen.findByRole("region", { name: ALEX });
  await user.click(await within(card).findByRole("button", { name: `Sign out ${ALEX}` }));
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Sign out" }));
}

test("a sign-out that fails names its account, and says it is still signed in only when the server says so (S-2123)", async () => {
  await refusedSignOut([signIn([{ address: ALEX, status: "signed_in" }])]);
  expect(await screen.findByText(wholeText(`Couldn't sign out of ${ALEX}. You are still signed in.`))).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  expect(screen.queryByText(/That didn't work/)).toBeNull();
});

test("a sign-out refused for an account that is already out says that, with nothing to try again; one that can't be looked up claims nothing (S-2123)", async () => {
  await refusedSignOut([signIn([])]);
  expect(await screen.findByText(wholeText(`${ALEX} isn't signed in any more, so there was nothing to sign out of.`))).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  document.body.innerHTML = "";
  await refusedSignOut(new Refuse(500, ""));
  expect(await screen.findByText(wholeText(`Couldn't sign out of ${ALEX}.`))).toBeInTheDocument();
});

test("a side that couldn't be saved on an account's card names the account (S-2123)", async () => {
  const user = userEvent.setup();
  open([part("a", ALEX)], { "POST settings": () => new Refuse(500, "") });
  const card = await screen.findByRole("region", { name: ALEX });
  await user.click(within(card).getByRole("button", { name: `More actions for ${ALEX}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Change which sides it is for" }));
  await user.click(await screen.findByRole("checkbox", { name: "Northwind Clinic" }));
  expect(await screen.findByText(`${ALEX}: couldn't save Northwind Clinic.`)).toBeInTheDocument();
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
  expect(await screen.findByRole("menuitem", { name: "Choose what to read" })).toBeInTheDocument();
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
  await showDetails(card);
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
  expect(await within(card).findByLabelText(/^Read in full from:/)).toBeInTheDocument();
  const old = await screen.findByRole("region", { name: /old@example\.com/ });
  expect(within(old).queryByLabelText(/^Read in full from:/)).toBeNull();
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
  await showDetails(card);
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

test("the card's picker shows what is set, 4 hours or a value of its own, from the same list the connection's form has (S-1476)", async () => {
  const user = userEvent.setup();
  open([part("a", ALEX, { every_minutes: 240 }), part("b", BLAKE, { every_minutes: 45 })]);
  const said: Record<string, [string, string[]]> = { [ALEX]: ["Read every 4 hours", []], [BLAKE]: ["Read every 45 minutes", ["Read every 45 minutes"]] };
  for (const name of [ALEX, BLAKE]) {
    const card = await screen.findByRole("region", { name });
    await showDetails(card);
    const line = card.querySelector("[data-card-read-every]") as HTMLElement;
    expect(line).toHaveTextContent(said[name][0]);
    await user.click(within(line).getByRole("button", { name: `Change how often ${name} is read` }));
    const list = within(line).getByRole("combobox", { name: `How often ${name} is read` });
    expect(list).toHaveTextContent(said[name][0]);
    await user.click(list);
    const options = (await screen.findAllByRole("option")).map((o) => o.textContent);
    expect(options).toEqual(["Read every 5 minutes", "Read every 10 minutes", "Read every 15 minutes", "Read every 30 minutes", ...said[name][1], "Read every hour", "Read every 4 hours"]);
    await user.keyboard("{Escape}");
  }
});

test("a change of how often an account is read says so, with Undo that puts it back (S-1476)", async () => {
  const user = userEvent.setup();
  const before = [{ id: "a1", every_minutes: 15 }];
  const calls = open([part("a1", ALEX)], { "POST settings": () => ({ changes: [{ key: "watch.sources", before, after: [{ id: "a1", every_minutes: 30 }], was_default: false, is_default: false }], fingerprint: "fp-2", needs_restart: false }) });
  const card = await screen.findByRole("region", { name: ALEX });
  await showDetails(card);
  const line = card.querySelector("[data-card-read-every]") as HTMLElement;
  await user.click(within(line).getByRole("button", { name: `Change how often ${ALEX} is read` }));
  await user.click(within(line).getByRole("combobox", { name: `How often ${ALEX} is read` }));
  await user.click(await screen.findByRole("option", { name: "Read every 30 minutes" }));
  expect(await screen.findByText(wholeText(`${ALEX} is now read every 30 minutes.`))).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST settings")).toHaveLength(2));
  expect(calls.filter((c) => c.route === "POST settings")[1].body).toMatchObject({ changes: { "watch.sources": before } });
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

// ---- S-1341: with several accounts each is one short row that opens ---------------------------------------------------------

test("with several accounts each is one short row that opens with Details, one that needs the person is open, and one account alone is open (S-1341)", async () => {
  const user = userEvent.setup();
  const calls = open(failing);
  const alex = await screen.findByRole("region", { name: ALEX });
  // Closed: the name, the state in words, the sides line and the button; no part rows, no "Read every" line.
  expect(within(alex).queryByRole("listitem")).toBeNull();
  expect(alex.querySelector("[data-card-read-every]")).not.toBeVisible();
  const details = within(alex).getByRole("button", { name: `Show details for ${ALEX}` });
  expect(details).toHaveAttribute("aria-expanded", "false");
  // The account that needs the person is open, with no button to close what is wrong.
  const blake = await screen.findByRole("region", { name: BLAKE });
  expect(within(blake).getAllByRole("listitem")).toHaveLength(2);
  expect(within(blake).queryByRole("button", { name: /^(Show|Hide) details/ })).toBeNull();
  await user.click(details);
  expect(within(alex).getByRole("listitem")).toBeInTheDocument();
  expect(within(alex).getByRole("button", { name: `Hide details for ${ALEX}` })).toHaveAttribute("aria-expanded", "true");
  expect(alex.querySelector("[data-card-read-every]")).toBeVisible();
  expect(calls.length).toBeGreaterThan(0);
});

test("one account alone shows its parts at once, and the privacy is said in a sentence, not one unexplained word (S-1341)", async () => {
  open([part("a", ALEX), part("b", ALEX, { reads: ["calendar"], label: `Calendar, ${ALEX}` })], { "GET sign-ins": () => [signIn([{ address: ALEX, status: "signed_in" }])] });
  const card = await screen.findByRole("region", { name: ALEX });
  expect(within(card).getAllByRole("listitem")).toHaveLength(2);
  expect(within(card).queryByRole("button", { name: /details/i })).toBeNull();
  expect(card.querySelector("[data-privacy]")).toHaveTextContent(/^Privacy: /);
});

test("an account that can be acted on has the switch in its own card, set as that account is, and nothing is saved by looking", async () => {
  const calls = open([part("a", ALEX)], {
    "GET acts/accounts": () => ({ accounts: [{ id: ALEX, label: ALEX, acting: true, can_act: true, sign_in: "pack/account" }, { id: BLAKE, label: BLAKE, acting: false, can_act: true, sign_in: "pack/account" }] }),
  });
  const card = await screen.findByRole("region", { name: new RegExp(ALEX.replace(".", "\\.")) });
  const box = await within(card).findByRole("checkbox", { name: /^Let .+ send mail and change calendar entries here/, hidden: true });
  expect(box).toBeChecked();
  expect(calls.some((c) => c.route.startsWith("POST settings"))).toBe(false);
});

test("a restart that holds several accounts' older mail is said once above the cards with one Restart now, and no card repeats it (S-1661)", async () => {
  const held = { phase: "held", why: "restart" } as unknown as Source["reading"];
  open([part("a", ALEX, { reading: held }), part("b1", BLAKE, { reading: held })], {
    "GET sign-ins": () => [signIn([{ address: ALEX, status: "signed_in" }, { address: BLAKE, status: "signed_in" }])],
    "GET status": () => ({ restart_needed: "settings", can_restart: true, restart_for: [] }),
  });
  const once = await waitFor(() => {
    const line = document.querySelector("[data-restart-once]") as HTMLElement | null;
    expect(line).not.toBeNull();
    return line as HTMLElement;
  });
  expect(once).toHaveTextContent("One restart carries on every account below.");
  expect(await within(once).findByRole("button", { name: "Restart now" })).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Restart now" })).toHaveLength(1);
  for (const card of document.querySelectorAll<HTMLElement>("[data-card-notes]")) expect(card.textContent).not.toMatch(/restart/i);
});

test("a card's open view gives each part's counts: what it reads, how many items, and how often (S-1661)", async () => {
  open([part("a", ALEX, { items: 42 }), part("c", ALEX, { reads: ["calendar"], label: `Calendar, ${ALEX}`, items: 7 }), part("b1", BLAKE)], {
    "GET sign-ins": () => [signIn([{ address: ALEX, status: "signed_in" }, { address: BLAKE, status: "signed_in" }])],
  });
  const card = await screen.findByRole("region", { name: ALEX });
  await showDetails(card);
  const mail = await within(card).findByRole("listitem", { name: `Inbox, ${ALEX}` });
  expect(mail).toHaveTextContent("42 items");
  expect(mail).toHaveTextContent(/every 15 minutes/i);
  expect(within(card).getByRole("listitem", { name: `Calendar, ${ALEX}` })).toHaveTextContent("7 items");
});
