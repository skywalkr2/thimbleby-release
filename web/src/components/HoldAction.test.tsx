import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import en from "../wording/en.json";
import type { S } from "../lib/api";
import { holdActionKind, holdWords } from "../lib/olderRead";
import { RestartProvider } from "../lib/restart";
import { inHours, fakeApi, renderApp, statusFixture } from "../test-utils";
import { AssistantLine } from "../shell/AssistantLine";
import { StatusMenu } from "../shell/StatusMenu";
import { GoAskHost, HoldAction } from "./HoldAction";
import { LearningNotice } from "./LearningNotice";
import { Sources } from "./Sources";
import { WalkthroughReading } from "./WalkthroughReading";

type Line = S["QueueLineView"];
type Source = S["WatchSourceView"];

const WORDS = en as Record<string, string>;
const say = (key: string, vars: Record<string, string | number> = {}) => (WORDS[key] ?? key).replace(/\{(\w+)\}/g, (_, k) => String(vars[k] ?? ""));
const BY_ITSELF = "It tries again by itself";
const SOURCE = { id: "src-a", label: "Your inbox" };
const queueLine = (kind: string, over: Partial<Line> = {}): Line => ({ key: `${kind}:x`, group: "decide", kind, count: 1, unpriced: 0, ...over }) as unknown as Line;
const goLine = (over: Partial<Line> = {}) => queueLine("intake_go", { key: `intake_go:${SOURCE.id}`, source: SOURCE.id, subject: SOURCE.label, count: 12, days: 30, estimate_usd: 0.42, ...over });

afterEach(() => {
  window.location.hash = "";
});

// ---- the shared rule over every reason -------------------------------------------------------------------------------

const PERSON = ["go", "limit", "pause", "restart", "blocked"];
const AUTOMATIC = ["throttled", "outage", "offline", "check_throttled", "check_offline", "carry_on", "retry"];

test.each(PERSON)("a %s wait needs the person: it has its sentence and one action, and never says it tries again by itself", (why) => {
  expect(holdActionKind(why)).toBe(why);
  const words = holdWords(why, null, say);
  expect(words).not.toBe("");
  expect(words).not.toContain(BY_ITSELF);
});

test("a reason nobody knows says something needs a look and offers the same action", () => {
  expect(holdActionKind("something_new")).toBe("blocked");
  expect(holdWords("something_new", null, say)).toContain("something you need to look at");
});

test.each(AUTOMATIC)("a %s wait is the app's to resume: no action", (why) => {
  expect(holdActionKind(why)).toBeNull();
});

test("'It tries again by itself' is said only by waits the app resumes, and by all of them that name no time", () => {
  for (const why of [...PERSON, ...AUTOMATIC, "gave_up"]) {
    const says = holdWords(why, null, say).includes(BY_ITSELF);
    if (says) expect(AUTOMATIC).toContain(why);
    if (holdActionKind(why) !== null) expect(says).toBe(false);
  }
  expect(holdActionKind("gave_up")).toBeNull();
});

// ---- each action opens its exact target, through the existing flow -----------------------------------------------------

function show(ui: React.ReactElement, lines: Line[], routes: Record<string, (body: unknown) => unknown> = {}, canRestart = true) {
  const calls = fakeApi({ "GET today/queue": () => lines, "GET status": () => statusFixture({ can_restart: canRestart }), "GET runtime-config": () => ({ instance: null }), ...routes });
  renderApp(
    <RestartProvider hellos={1}>
      {ui}
      <GoAskHost />
    </RestartProvider>,
  );
  return calls;
}

test("Start says that it covers the older mail still being looked up too (S-3161)", async () => {
  const user = userEvent.setup();
  show(<HoldAction why="go" source={SOURCE} />, [goLine({ more_coming: true })]);
  await user.click(await screen.findByRole("button", { name: "Give the go: Your inbox" }));
  expect(await screen.findByRole("dialog")).toHaveTextContent(
    "About $0.42 in all. More older mail is still being looked up. Start covers that too, so it can cost more. Nothing is spent until you press Start.",
  );
});

test("Give the go shows what it would read and what it would cost, and starts nothing until Start is pressed, and then exactly that source starts", async () => {
  const user = userEvent.setup();
  const calls = show(<HoldAction why="go" source={SOURCE} />, [goLine(), goLine({ key: "intake_go:other", source: "src-b", subject: "Other inbox" })], { "POST watch/src-a/intake/go": () => ({ started: 12 }) });
  await user.click(await screen.findByRole("button", { name: "Give the go: Your inbox" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("Take in Your inbox: 12 items from the last 30 days");
  expect(dialog).toHaveTextContent("About $0.42 in all. Nothing is spent until you press Start.");
  expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
  await user.click(within(dialog).getByRole("button", { name: "Start" }));
  await waitFor(() => expect(calls.filter((c) => c.route.startsWith("POST")).map((c) => c.route)).toEqual(["POST watch/src-a/intake/go"]));
});

test("Give the go says 'Price unknown' when no price is known, and Not now starts nothing", async () => {
  const user = userEvent.setup();
  const calls = show(<HoldAction why="go" source={SOURCE} />, [goLine({ estimate_usd: null, days: null })]);
  await user.click(await screen.findByRole("button", { name: /Give the go/ }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("Price unknown. Nothing is spent until you press Start.");
  expect(dialog).toHaveTextContent("Take in Your inbox: 12 items");
  await user.click(within(dialog).getByRole("button", { name: "Not now" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
});

test("a batch with some prices unknown says the subtotal is for the priced work and the rest's price is unknown, in Today's words", async () => {
  const user = userEvent.setup();
  show(<HoldAction why="go" source={SOURCE} />, [goLine({ estimate_usd: 0.2, unpriced: 3 })]);
  await user.click(await screen.findByRole("button", { name: /Give the go/ }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("About $0.20 for the priced work. Price unknown for the rest. Nothing is spent until you press Start.");
  expect(dialog).not.toHaveTextContent("in all");
  expect(dialog).not.toHaveTextContent("allowance");
});

test("a source's own go hold offers nothing when the only go waiting is the workspace's first go", async () => {
  const other = { id: "src-b", label: "Other inbox" };
  show(
    <>
      <HoldAction why="go" source={SOURCE} />
      <HoldAction why="go" source={other} />
    </>,
    [queueLine("first_go", { count: 5, estimate_usd: 0.1 }), goLine({ key: "intake_go:other", source: other.id, subject: other.label })],
  );
  // The other source's own go is offered, so Today's lines are in; the first source has no go of its own and gets none.
  await screen.findByRole("button", { name: "Give the go: Other inbox" });
  expect(screen.getAllByRole("button", { name: /Give the/ })).toHaveLength(1);
});

test("a source's go is offered on the line of its account, which Start sets off as a whole", async () => {
  show(<HoldAction why="go" source={SOURCE} />, [goLine({ key: "intake_go:sent", source: "sent", sources: ["sent", SOURCE.id], subject: "person@example.com" })]);
  expect(await screen.findByRole("button", { name: /Give the go/ })).toBeInTheDocument();
});

test("a hold on the workspace's first go is named as the first go, shows everything it starts, and starts the first go only on Start", async () => {
  const user = userEvent.setup();
  const calls = show(<HoldAction why="go" source={{ ...SOURCE, item: "first_go" }} />, [goLine(), queueLine("first_go", { count: 5, estimate_usd: 0.1 })], { "POST runs/first-go": () => ({ started: 5 }) });
  await user.click(await screen.findByRole("button", { name: "Give the first go" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("Start the assistant on everything waiting");
  expect(dialog).toHaveTextContent("Start the assistant: 5 items. About $0.10 in all.");
  expect(dialog).toHaveTextContent("everything waiting for the assistant's first go, from all your sources, not only Your inbox");
  expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
  await user.click(within(dialog).getByRole("button", { name: "Start" }));
  await waitFor(() => expect(calls.filter((c) => c.route.startsWith("POST")).map((c) => c.route)).toEqual(["POST runs/first-go"]));
});

test("the limit action opens Settings' AI section and puts the cursor on the limit that holds the work (the month's, or the day's)", async () => {
  const user = userEvent.setup();
  show(
    <>
      <HoldAction why="limit" source={SOURCE} />
      <input aria-label="Most to spend in a month" id="setting-ai.budgets.per_month_usd" />
      <input aria-label="Most to spend in a day" id="setting-ai.budgets.per_day_usd" />
    </>,
    [queueLine("limit", { text: "month" })],
  );
  const link = await screen.findByRole("link", { name: "Change the month's limit" });
  expect(link).toHaveAttribute("href", expect.stringMatching(/#settings\/ai$/));
  await user.click(link);
  expect(screen.getByLabelText("Most to spend in a month")).toHaveFocus();
});

test("the pause action opens that paused account's own row", async () => {
  const user = userEvent.setup();
  show(
    <>
      <HoldAction why="pause" source={SOURCE} />
      <span id="ai-account-second-account-title">second-account</span>
      <span id="ai-account-main-account-title">main-account</span>
    </>,
    [queueLine("paused", { account: "second account", until: inHours(2) })],
  );
  const link = await screen.findByRole("link", { name: "Open second account" });
  expect(link).toHaveAttribute("href", expect.stringMatching(/#settings\/ai$/));
  await user.click(link);
  expect(document.getElementById("ai-account-second-account-title")).toHaveFocus();
});

test("with several accounts paused, the pause action opens the account this source's read waits for", async () => {
  const user = userEvent.setup();
  show(
    <>
      <HoldAction why="pause" source={{ ...SOURCE, item: "second account" }} />
      <span id="ai-account-first-account-title">first-account</span>
      <span id="ai-account-second-account-title">second-account</span>
    </>,
    [
      queueLine("paused", { key: "paused:first account", account: "first account", until: inHours(2) }),
      queueLine("paused", { key: "paused:second account", account: "second account", until: inHours(2) }),
    ],
  );
  await user.click(await screen.findByRole("link", { name: "Open second account" }));
  expect(document.getElementById("ai-account-second-account-title")).toHaveFocus();
  expect(screen.queryByRole("link", { name: "Open first account" })).toBeNull();
});

test("Restart now is the usual restart, and only the click calls it", async () => {
  const user = userEvent.setup();
  const calls = show(<HoldAction why="restart" />, [], { "POST restart": () => ({ restarting: true }) });
  const button = await screen.findByRole("button", { name: "Restart now" });
  expect(calls.some((c) => c.route === "POST restart")).toBe(false);
  await user.click(button);
  await waitFor(() => expect(calls.filter((c) => c.route === "POST restart")).toHaveLength(1));
});

test("with an app that cannot restart itself there is no Restart now", async () => {
  const calls = show(<HoldAction why="restart" />, [], {}, false);
  await waitFor(() => expect(calls.some((c) => c.route === "GET status")).toBe(true));
  expect(screen.queryByRole("button", { name: "Restart now" })).toBeNull();
});

test("a blocked read opens the exact line on Today that blocks it", async () => {
  const user = userEvent.setup();
  show(
    <>
      <HoldAction why="blocked" source={{ ...SOURCE, item: "REQ-7" }} />
      <div data-line-key="question:other">Another line</div>
      <div data-line-key="question:REQ-7">The blocking line</div>
    </>,
    [queueLine("question", { key: "question:other", request: "REQ-0" }), queueLine("question", { key: "question:REQ-7", request: "REQ-7" })],
  );
  const link = await screen.findByRole("link", { name: "Look at it: Your inbox" });
  expect(link).toHaveAttribute("href", expect.stringMatching(/#today$/));
  await user.click(link);
  expect(document.querySelector('[data-line-key="question:REQ-7"]')).toHaveFocus();
});

test.each(AUTOMATIC)("a %s wait draws no action at all", async (why) => {
  const calls = show(<HoldAction why={why} source={SOURCE} />, [goLine(), queueLine("limit"), queueLine("paused", { account: "a" })]);
  await new Promise((r) => setTimeout(r, 20));
  expect(calls.filter((c) => c.route === "GET today/queue")).toHaveLength(0);
  expect(document.querySelector("[data-hold-action]")).toBeNull();
});

// ---- every surface that shows a hold offers the same action ------------------------------------------------------------

const heldSource = (over: Partial<Source> = {}): Source =>
  ({ id: SOURCE.id, label: SOURCE.label, connector: "pack/inbox", connector_label: "Example mail", enabled: true, every_minutes: 15, items: 2, failures: 0, problem: null, account: "alex@example.com", account_state: "signed_in", last: { outcome: "ok", at: new Date().toISOString() }, read_at: new Date().toISOString(), reads: ["mail"], sides: [], data_level: "restricted", reading: { phase: "held", why: "go", taken: 0, check: "ok", window: "partial" }, ...over }) as unknown as Source;

test("the account card says what holds the read and offers the action, and an automatic wait on the same card has none", async () => {
  const user = userEvent.setup();
  const sources = [heldSource(), heldSource({ id: "src-b", label: "Your sent mail", reading: { phase: "held", why: "throttled", until: inHours(2), taken: 0, check: "ok", window: "partial" } as Source["reading"] })];
  fakeApi({
    "GET watch": () => sources,
    "GET watch/kinds": () => [],
    "GET settings": () => ({ fingerprint: "fp", items: [] }),
    "GET projects": () => [],
    "GET watch/authors": () => [],
    "GET sign-ins": () => [],
    "GET today/queue": () => [goLine()],
    "GET status": () => statusFixture(),
  });
  renderApp(
    <>
      <Sources onAsk={vi.fn()} />
      <GoAskHost />
    </>,
  );
  const held = await screen.findByText(/waiting for your go/);
  expect(held).toBeInTheDocument();
  const action = await screen.findByRole("button", { name: "Give the go: Your inbox" });
  await user.click(action);
  expect(await screen.findByRole("dialog")).toHaveTextContent("Take in Your inbox");
  expect(document.querySelectorAll("[data-hold-action]")).toHaveLength(1);
});

test("setup's reading step says what holds the older mail and offers the action, and the step stays finishable", async () => {
  const reading = { state: "done", sources: 1, read: 1, found: 3, waiting: 0, restart_waits: 0, standing: { phase: "held", held: [{ source: SOURCE.id, label: SOURCE.label, why: "go" }], queued: [], partial: [] } };
  fakeApi({ "GET setup": () => ({ reading }), "GET today/queue": () => [goLine()], "GET status": () => statusFixture() });
  const done = vi.fn();
  renderApp(
    <>
      <WalkthroughReading onDone={done} autoAdvance />
      <GoAskHost />
    </>,
  );
  expect(await screen.findByText(/waiting for your go/)).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: "Give the go: Your inbox" })).toBeInTheDocument();
  // The hold never holds the step: a finished first reading moves on by itself.
  await waitFor(() => expect(done).toHaveBeenCalledTimes(1));
});

const standing = { phase: "held", held: [{ source: SOURCE.id, label: SOURCE.label, why: "pause" }], queued: [], partial: [] };

test("the header's reading section offers the action", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET status": () => statusFixture({}, { assistant: { reading: standing } as Partial<S["AssistantStatus"]> }),
    "GET runtime-config": () => ({ instance: null }),
    "GET today/queue": () => [queueLine("paused", { account: "main-account" })],
  });
  renderApp(
    <RestartProvider hellos={1}>
      <AssistantLine onOpenGuide={() => undefined} />
    </RestartProvider>,
  );
  await user.click(await screen.findByRole("button", { name: /^Helper/ }));
  const dialog = screen.getByRole("dialog", { name: "Helper" });
  const section = dialog.querySelector("[data-section='reading']") as HTMLElement;
  expect(section).toHaveTextContent("waiting for an AI account");
  expect(await within(section).findByRole("link", { name: "Open main-account" })).toBeInTheDocument();
});

test("the status popover's reading section offers the same action", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET status": () => statusFixture({}, { assistant: { reading: standing } as Partial<S["AssistantStatus"]> }),
    "GET runtime-config": () => ({ instance: null }),
    "GET today/queue": () => [queueLine("paused", { account: "main-account" })],
  });
  renderApp(
    <RestartProvider hellos={1}>
      <StatusMenu live={{ state: "live", lastUpdate: new Date(), refresh: () => undefined }} demo={false} onOpenGuide={() => undefined} />
    </RestartProvider>,
  );
  await user.click(await screen.findByRole("button", { name: /^App status: /, hidden: true }));
  const section = document.querySelector("[data-state='reading']") as HTMLElement;
  expect(section).toHaveTextContent("waiting for an AI account");
  expect(await within(section).findByRole("link", { name: "Open main-account" })).toBeInTheDocument();
});

test("Today's notice says what holds the read and does not repeat the button Today's own line carries", async () => {
  fakeApi({
    "GET today/learning": () => ({ active: true, state: "held", read: 2, of: 5, reason: "limit" }),
    "GET today/queue": () => [queueLine("limit", { text: "day" })],
  });
  renderApp(<LearningNotice />);
  expect(await screen.findByRole("status")).toHaveTextContent("spending limit is reached");
  await new Promise((r) => setTimeout(r, 20));
  expect(document.querySelector("[data-hold-action]")).toBeNull();
});
