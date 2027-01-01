import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, test } from "vitest";
import type { S } from "../lib/api";
import { clockTime } from "../lib/dates";
import { inHours, fakeApi, Refuse, renderApp } from "../test-utils";
import { FullReadChoice } from "./FullReadChoice";

function source(over: Partial<S["WatchSourceView"]> = {}): S["WatchSourceView"] {
  return {
    id: "m",
    label: "Inbox",
    connector: "kind-a",
    connector_label: "A kind",
    enabled: true,
    every_minutes: 10,
    items: 9,
    last: null,
    failures: 0,
    problem: null,
    account: "person@example.com",
    looked_back_to: "2026-10-05",
    full_read_open: true,
    ...over,
  };
}

const offered: S["FullReadView"] = {
  answered: null,
  options: [
    { days: 14, count: 0, estimate_usd: null, unpriced: 0, held: 0, reaches: true, capped: false, estimate: false, unknown: false, most_items: 0 },
    { days: 30, count: 12, estimate_usd: 0.4, unpriced: 0, held: 0, reaches: true, capped: false, estimate: false, unknown: false, most_items: 0 },
    { days: 90, count: 40, estimate_usd: 1.2, unpriced: 0, held: 0, reaches: true, capped: false, estimate: false, unknown: false, most_items: 0 },
  ],
};
const done = (taken: number): S["LookBackView"] => ({ days: 30, from_date: "2026-09-19", count: taken, unpriced: 0, reaches: true, capped: false, estimate: false, unknown: false, expected: 0, expected_estimate: false, gave: 0, short: false, gave_up: false, taken, started: false });

const pickerOf = () => screen.findByRole("combobox", { name: "Read in full from: person@example.com" });

test("a first sign-in is one line: a list of four choices with an estimate each, none chosen, and Read it off", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET watch/m/full-read": () => offered });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  const pick = await pickerOf();
  expect(pick).toHaveTextContent("Choose how far back…");
  expect(screen.getByText("Older mail: read how far back?")).toBeInTheDocument();
  // What is being read meanwhile is said beside the choice (S-3111).
  expect(screen.getByText("New mail is read from now on. Older mail waits for this choice.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Read it" })).toBeDisabled();
  await user.click(pick);
  const options = await screen.findAllByRole("option");
  expect(options.map((o) => o.textContent)).toEqual([
    "Choose how far back…",
    expect.stringContaining("2 weeks: Read already."),
    expect.stringContaining("1 month: 12 messages."),
    expect.stringContaining("3 months: 40 messages."),
    "Not now",
  ]);
});

test("choosing a reach sends it and says the work waits for the go", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET watch/m/full-read": () => offered, "POST watch/m/full-read": () => done(12), "GET watch": () => [] });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: /1 month/ }));
  await user.click(screen.getByRole("button", { name: "Read it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST watch/m/full-read")?.body).toEqual({ days: 30 }));
  expect(await screen.findByText("12 older items from Inbox are taken in. They wait for your go on Today before the assistant reads them.")).toBeInTheDocument();
});

test("a count the mail service can't give shows the most it can take in and cost, and Read it is still there", async () => {
  const user = userEvent.setup();
  const blind = { options: offered.options.map((o) => (o.days > 14 ? { ...o, count: 0, unknown: true, most_items: 509, most_usd: 1.75 } : o)), answered: null };
  const queued = { ...done(0), stopped: "queued", continues_at: "2026-09-19T09:00:00Z" };
  const calls = fakeApi({ "GET watch/m/full-read": () => blind, "POST watch/m/full-read": () => queued, "GET watch": () => [] });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  expect((await screen.findAllByRole("option")).map((o) => o.textContent)).toEqual([
    "Choose how far back…",
    expect.stringContaining("2 weeks: Read already."),
    "1 month: Not counted yet: 509 messages at most. It costs no more than $1.75 in all; past that you are asked again.",
    "3 months: Not counted yet: 509 messages at most. It costs no more than $1.75 in all; past that you are asked again.",
    "Not now",
  ]);
  await user.click(screen.getByRole("option", { name: /1 month/ }));
  await user.click(screen.getByRole("button", { name: "Read it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST watch/m/full-read")?.body).toEqual({ days: 30 }));
  expect(await screen.findByText("Reading the older mail in the background.")).toBeInTheDocument();
});

test("Not now sends 0 and reads nothing", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET watch/m/full-read": () => offered, "POST watch/m/full-read": () => done(0), "GET watch": () => [] });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: "Not now" }));
  await user.click(screen.getByRole("button", { name: "Skip for now" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST watch/m/full-read")?.body).toEqual({ days: 0 }));
});

test("an account whose question is answered shows nothing", () => {
  fakeApi({});
  renderApp(<FullReadChoice sources={[source({ full_read_open: false })]} account="person@example.com" />);
  expect(screen.queryByRole("combobox")).toBeNull();
  expect(screen.queryByText("Older mail: read how far back?")).toBeNull();
});

test("a reach whose count stopped at the cap says at least, with its cost, and a reach under it says the exact count", async () => {
  const user = userEvent.setup();
  const capped: S["FullReadView"] = {
    answered: null,
    options: [
      { days: 30, count: 40, estimate_usd: 0.12, unpriced: 0, held: 0, reaches: true, capped: false, estimate: false, unknown: false, most_items: 0 },
      { days: 90, count: 100, estimate_usd: 0.31, unpriced: 0, held: 0, reaches: false, capped: true, estimate: false, unknown: false, most_items: 0 },
    ],
  };
  fakeApi({ "GET watch/m/full-read": () => capped });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  const options = (await screen.findAllByRole("option")).map((o) => o.textContent ?? "");
  expect(options[1]).toMatch(/^1 month: 40 messages\./);
  expect(options[2]).toMatch(/^3 months: At least 100 messages; only the newest are imported, up to your limit\. At least .*0\.31/);
});

test("after Read it, the result line says what was skipped and nothing about skipping when none was", async () => {
  const user = userEvent.setup();
  const skipped = { ...done(412), started: true, skipped: { too_large: 3 } };
  fakeApi({ "GET watch/m/full-read": () => offered, "POST watch/m/full-read": () => skipped, "GET watch": () => [] });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: /1 month/ }));
  await user.click(screen.getByRole("button", { name: "Read it" }));
  expect(await screen.findByText("Taking in 412 older items from Inbox. Skipped 3 messages that were too large.")).toBeInTheDocument();
});

test("a read that skipped nothing says nothing about skipping", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET watch/m/full-read": () => offered, "POST watch/m/full-read": () => ({ ...done(12), started: true, skipped: {} }), "GET watch": () => [] });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: /1 month/ }));
  await user.click(screen.getByRole("button", { name: "Read it" }));
  const line = await screen.findByText("Taking in 12 older items from Inbox.");
  expect(line.textContent).not.toMatch(/skipped/i);
});

test("a count the service only estimated says about, in the list of reaches", async () => {
  const user = userEvent.setup();
  const guessed: S["FullReadView"] = { answered: null, options: [{ days: 30, count: 201, estimate_usd: 0.62, unpriced: 0, held: 0, reaches: true, capped: false, estimate: true, unknown: false, most_items: 0 }] };
  fakeApi({ "GET watch/m/full-read": () => guessed });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  const options = (await screen.findAllByRole("option")).map((o) => o.textContent ?? "");
  expect(options[1]).toMatch(/^1 month: About 201 messages\./);
});

test("Read it answers every source of the account that is open and one line names each with its own count", async () => {
  const user = userEvent.setup();
  const sent = source({ id: "s", label: "Your sent mail" });
  const inbox = source({ id: "m", label: "Your inbox" });
  const calls = fakeApi({
    "GET watch/m/full-read": () => offered,
    "GET watch/s/full-read": () => offered,
    "POST watch/m/full-read": () => ({ ...done(412), started: true }),
    "POST watch/s/full-read": () => ({ ...done(30), started: true }),
    "GET watch": () => [],
  });
  renderApp(<FullReadChoice sources={[inbox, sent]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: /1 month/ }));
  await user.click(screen.getByRole("button", { name: "Read it" }));
  expect(await screen.findByText("Taking in 412 older items from Your inbox. Taking in 30 older items from Your sent mail.")).toBeInTheDocument();
  expect(calls.filter((c) => c.route.startsWith("POST watch/") && c.route.endsWith("/full-read")).map((c) => c.route).sort()).toEqual(["POST watch/m/full-read", "POST watch/s/full-read"]);
});

test("a look that took in far fewer than its count says how many of how many, with about for an estimate", async () => {
  const user = userEvent.setup();
  const few = { ...done(2), started: true, short: true, expected: 201, expected_estimate: true, gave: 2 };
  fakeApi({ "GET watch/m/full-read": () => offered, "POST watch/m/full-read": () => few, "GET watch": () => [] });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: /1 month/ }));
  await user.click(screen.getByRole("button", { name: "Read it" }));
  expect(await screen.findByText("Taking in 2 older items from Inbox. Took in 2 of about 201: the service gave no more.")).toBeInTheDocument();
});

const AT = inHours(2);

async function readWith(answer: S["LookBackView"]) {
  const user = userEvent.setup();
  fakeApi({ "GET watch/m/full-read": () => offered, "POST watch/m/full-read": () => answer, "GET watch": () => [] });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: /1 month/ }));
  await user.click(screen.getByRole("button", { name: "Read it" }));
}

test("a read the service slowed down says what it took in and when the rest continues, on the person's clock, never the service's words", async () => {
  await readWith({ ...done(412), started: true, stopped: "throttled", continues_at: AT });
  const line = await screen.findByText(/^Taking in 412 older items from Inbox\./);
  expect(line.textContent).toBe(`Taking in 412 older items from Inbox. The mail service asked to slow down. Next try around ${clockTime(AT)}.`);
  expect(line.textContent).not.toMatch(/HTTP|429|busy/i);
});

test("a read that failed partway says when it carries on, and one that gave up says it waits for the person on Today", async () => {
  await readWith({ ...done(7), started: true, stopped: "outage", continues_at: AT });
  expect(await screen.findByText(`Taking in 7 older items from Inbox. The mail service didn't answer. Next try around ${clockTime(AT)}.`)).toBeInTheDocument();
});

test("a read that stopped for a sign-in problem says what to do and does not promise it continues", async () => {
  await readWith({ ...done(7), started: true, stopped: "auth", continues_at: null });
  const line = await screen.findByText(/^Taking in 7 older items from Inbox\./);
  expect(line.textContent).toMatch(/sign in again/i);
  expect(line.textContent).not.toMatch(/continues/);
});

test("a read that gave up says the rest waits for the person", async () => {
  await readWith({ ...done(7), started: true, stopped: "outage", continues_at: null, gave_up: true });
  expect(await screen.findByText("Taking in 7 older items from Inbox. The rest of the older mail is waiting for you to read it from Today.")).toBeInTheDocument();
});

test("one source failing does not stop the account's other source being read, and what the others did is said", async () => {
  const user = userEvent.setup();
  const sent = source({ id: "s", label: "Sent mail" });
  const calls = fakeApi({
    "GET watch/m/full-read": () => offered,
    "GET watch/s/full-read": () => offered,
    "POST watch/m/full-read": () => new Refuse(409, "this source can't be asked for older mail"),
    "POST watch/s/full-read": () => done(5),
    "GET watch": () => [],
  });
  renderApp(<FullReadChoice sources={[source(), sent]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: /1 month/ }));
  await user.click(screen.getByRole("button", { name: "Read it" }));
  expect(await screen.findByText(/5 older items from Sent mail are taken in\./)).toBeInTheDocument();
  expect(calls.filter((c) => c.route.startsWith("POST watch/")).map((c) => c.route)).toEqual(["POST watch/m/full-read", "POST watch/s/full-read"]);
});

test("two sources of one account that did the same are said once in the message (H5-35)", async () => {
  const user = userEvent.setup();
  const queued = { ...done(0), stopped: "queued", continues_at: "2026-09-19T09:00:00Z" };
  fakeApi({
    "GET watch/m/full-read": () => offered,
    "GET watch/s/full-read": () => offered,
    "POST watch/m/full-read": () => queued,
    "POST watch/s/full-read": () => queued,
    "GET watch": () => [],
  });
  renderApp(<FullReadChoice sources={[source({ id: "m", label: "Your inbox" }), source({ id: "s", label: "Your sent mail" })]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: /1 month/ }));
  await user.click(screen.getByRole("button", { name: "Read it" }));
  // The whole message is the one line, never the same line twice.
  expect(await screen.findByText("Reading the older mail in the background.")).toBeInTheDocument();
  expect(screen.queryByText(/Reading the older mail in the background\. Reading the older mail/)).not.toBeInTheDocument();
});

test("a choice offered before the first read shows the most it can cost and says the older mail follows the first look (H5-34)", async () => {
  const user = userEvent.setup();
  const ahead = { answered: null, options: offered.options.map((o) => ({ ...o, count: 0, estimate_usd: null, unknown: true, most_items: 1000, most_usd: 3.4 })), day_stop_usd: 2 };
  const kept = { ...done(0), stopped: "first_look" };
  const calls = fakeApi({ "GET watch/m/full-read": () => ahead, "POST watch/m/full-read": () => kept, "GET watch": () => [] });
  renderApp(<FullReadChoice sources={[source({ looked_back_to: null })]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: "1 month: Not counted yet: 1000 messages at most. It costs no more than $3.40 in all; past that you are asked again. The app starts no more than $2.00 of work a day, by its own estimates." }));
  await user.click(screen.getByRole("button", { name: "Read it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST watch/m/full-read")?.body).toEqual({ days: 30 }));
  expect(await screen.findByText("The older mail is read after the first look at this account.")).toBeInTheDocument();
});

test("the list keeps its choices as elements while a source joins and counts arrive, and a pick made meanwhile is kept", async () => {
  const user = userEvent.setup();
  let release: () => void = () => {};
  const later = new Promise<void>((resolve) => (release = resolve));
  fakeApi({
    "GET watch/m/full-read": () => offered,
    "GET watch/n/full-read": async () => {
      await later;
      return { ...offered, options: offered.options.map((o) => ({ ...o, count: o.count + 5 })) };
    },
  });
  let setSources: (s: S["WatchSourceView"][]) => void = () => {};
  function Harness() {
    const [sources, set] = useState([source()]);
    setSources = set;
    return <FullReadChoice sources={sources} account="person@example.com" />;
  }
  renderApp(<Harness />);
  const pick = await pickerOf();
  await user.click(pick);
  const month = await screen.findByRole("option", { name: /1 month: 12 messages/ });
  // A second source of the account opens, and its counts are still being asked.
  act(() => setSources([source(), source({ id: "n", label: "Sent" })]));
  expect(screen.getByRole("combobox", { name: "Read in full from: person@example.com", hidden: true })).toBe(pick);
  // While the new source is still being counted the total says at least, never a plain 12.
  expect(screen.getByRole("option", { name: /1 month: At least 12 messages/ })).toBe(month);
  release();
  // The counts arrive into the same elements.
  await waitFor(() => expect(screen.getByRole("option", { name: /1 month: 29 messages/ })).toBe(month));
  await user.click(month);
  expect(pick).toHaveTextContent("1 month");
  expect(screen.getByRole("button", { name: "Read it" })).toBeEnabled();
});

const reach = (days: number, over: Partial<S["FullReadOptionView"]> = {}): S["FullReadOptionView"] => ({ days, count: 0, estimate_usd: null, unpriced: 0, held: 0, reaches: true, capped: false, estimate: false, unknown: false, most_items: 0, ...over });

test("reaches are matched by their days, whatever order or length each source lists them in", async () => {
  const user = userEvent.setup();
  const inbox: S["FullReadView"] = { answered: null, options: [reach(30, { count: 10, estimate_usd: 0.1 }), reach(90, { count: 40, estimate_usd: 0.4 })] };
  const sent: S["FullReadView"] = { answered: null, options: [reach(90, { count: 5, estimate_usd: 0.05 })] };
  fakeApi({ "GET watch/m/full-read": () => inbox, "GET watch/s/full-read": () => sent });
  renderApp(<FullReadChoice sources={[source(), source({ id: "s", label: "Sent" })]} account="person@example.com" />);
  await user.click(await pickerOf());
  const options = (await screen.findAllByRole("option")).map((o) => o.textContent ?? "");
  expect(options[1]).toMatch(/^1 month: 10 messages\./);
  expect(options[2]).toMatch(/^3 months: 45 messages\. About \$0\.45 in all/);
});

test("a reach where one source can't count and another can says at least, never a plain total", async () => {
  const user = userEvent.setup();
  const counted: S["FullReadView"] = { answered: null, options: [reach(30, { count: 5, estimate_usd: 0.1 })] };
  const blind: S["FullReadView"] = { answered: null, options: [reach(30, { unknown: true, most_items: 500, most_usd: 2 })] };
  fakeApi({ "GET watch/m/full-read": () => counted, "GET watch/s/full-read": () => blind });
  renderApp(<FullReadChoice sources={[source(), source({ id: "s", label: "Sent" })]} account="person@example.com" />);
  await user.click(await pickerOf());
  const options = (await screen.findAllByRole("option")).map((o) => o.textContent ?? "");
  expect(options[1]).toMatch(/^1 month: At least 5 messages; not every source is counted yet\./);
  expect(options[1]).not.toMatch(/: 5 messages/);
  // The most both could cost together: the counted one's own cost and the other's ceiling.
  expect(options[1]).toContain("It costs no more than $2.10 in all;");
});

test("with no known price the choice says so beside the most messages, never a zero or nothing", async () => {
  const user = userEvent.setup();
  const blind: S["FullReadView"] = { answered: null, options: [reach(30, { unknown: true, most_items: 1000, most_usd: null })] };
  fakeApi({ "GET watch/m/full-read": () => blind });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  expect((await screen.findAllByRole("option"))[1]).toHaveTextContent("1 month: Not counted yet: 1000 messages at most. The price isn't known.");
});

test("a reach can't be read while a source of the account has shown neither its count nor its most, and one that failed to load keeps its question", async () => {
  const user = userEvent.setup();
  let fail: () => void = () => {};
  const failed = new Promise<void>((resolve) => (fail = resolve));
  const calls = fakeApi({
    "GET watch/m/full-read": () => offered,
    "GET watch/s/full-read": async () => {
      await failed;
      return new Refuse(409, "not now");
    },
    "POST watch/m/full-read": () => done(12),
    "GET watch": () => [],
  });
  renderApp(<FullReadChoice sources={[source(), source({ id: "s", label: "Sent" })]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: /1 month/ }));
  expect(screen.getByRole("button", { name: "Read it" })).toBeDisabled();
  fail();
  await waitFor(() => expect(screen.getByRole("button", { name: "Read it" })).toBeEnabled());
  await user.click(screen.getByRole("button", { name: "Read it" }));
  await waitFor(() => expect(calls.filter((c) => c.route.startsWith("POST watch/")).map((c) => c.route)).toEqual(["POST watch/m/full-read"]));
});

test("a source whose count is still being asked makes the others' total an at least", async () => {
  const user = userEvent.setup();
  const counted: S["FullReadView"] = { answered: null, options: [reach(30, { count: 5, estimate_usd: 0.1 })] };
  fakeApi({ "GET watch/m/full-read": () => counted, "GET watch/s/full-read": () => new Promise<S["FullReadView"]>(() => {}) });
  renderApp(<FullReadChoice sources={[source(), source({ id: "s", label: "Sent" })]} account="person@example.com" />);
  await user.click(await pickerOf());
  const options = (await screen.findAllByRole("option")).map((o) => o.textContent ?? "");
  expect(options[1]).toMatch(/^1 month: At least 5 messages; not every source is counted yet\./);
});

test("a reach whose price is unknown for every source never reads as free, zero or a plain total", async () => {
  const user = userEvent.setup();
  const unpriced: S["FullReadView"] = { answered: null, day_stop_usd: 2, options: [reach(30, { count: 12, unpriced: 12 })] };
  fakeApi({ "GET watch/m/full-read": () => unpriced, "GET watch/s/full-read": () => unpriced });
  renderApp(<FullReadChoice sources={[source(), source({ id: "s", label: "Sent" })]} account="person@example.com" />);
  await user.click(await pickerOf());
  const text = (await screen.findAllByRole("option")).map((o) => o.textContent ?? "")[1];
  expect(text).toContain("The price isn't known.");
  expect(text).not.toMatch(/\$|free|zero|covered|plan's allowance|included/i);
});

test("a total with an unknown part says the known part plus that some work has no known price", async () => {
  const user = userEvent.setup();
  const priced: S["FullReadView"] = { answered: null, options: [reach(30, { count: 10, estimate_usd: 0.1 })] };
  const none: S["FullReadView"] = { answered: null, options: [reach(30, { count: 4, unpriced: 4 })] };
  fakeApi({ "GET watch/m/full-read": () => priced, "GET watch/s/full-read": () => none });
  renderApp(<FullReadChoice sources={[source(), source({ id: "s", label: "Sent" })]} account="person@example.com" />);
  await user.click(await pickerOf());
  const text = (await screen.findAllByRole("option")).map((o) => o.textContent ?? "")[1];
  expect(text).toContain("14 messages.");
  expect(text).toMatch(/\$0\.10 for the part with a known price; some of the work has no known price\./);
});

test("a cost above the day's limit says the app starts no more than that a day, by its own estimates, and promises nothing about the bill", async () => {
  const user = userEvent.setup();
  const big: S["FullReadView"] = { answered: null, day_stop_usd: 1, options: [reach(30, { count: 400, estimate_usd: 2, estimate_max_usd: 6 })] };
  fakeApi({ "GET watch/m/full-read": () => big });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  const text = (await screen.findAllByRole("option")).map((o) => o.textContent ?? "")[1];
  expect(text).toContain("The app starts no more than $1.00 of work a day, by its own estimates.");
  expect(text).not.toMatch(/charged|billed|spent in a day/i);
});

test("From now on is offered only before the first read, and sends it with no number of days", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET watch/m/full-read": () => ({ ...offered, can_start_from_now: true }), "POST watch/m/full-read": () => done(0), "GET watch": () => [] });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: "From now on: nothing older" }));
  await user.click(screen.getByRole("button", { name: "Start from now on" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST watch/m/full-read")?.body).toEqual({ days: 0, from_now: true }));
});

test("once the source has been read there is no From now on", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET watch/m/full-read": () => ({ ...offered, can_start_from_now: false }) });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  expect((await screen.findAllByRole("option")).map((o) => o.textContent)).not.toContain("From now on: nothing older");
});

test("the most a picked reach can cost stays in view under the closed list, and goes when nothing older is picked (S-1939)", async () => {
  const user = userEvent.setup();
  const blind = { options: offered.options.map((o) => ({ ...o, count: 0, unknown: true, most_items: 2000, most_usd: 1.75 })), answered: null };
  fakeApi({ "GET watch/m/full-read": () => blind });
  renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: /1 month/ }));
  await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
  const said = "Not counted yet: 2000 messages at most. It costs no more than $1.75 in all; past that you are asked again.";
  expect(screen.getByText(said)).toBeInTheDocument();
  expect(await pickerOf()).toHaveAccessibleDescription(said);
  await user.click(await pickerOf());
  await user.click(await screen.findByRole("option", { name: "Not now" }));
  await waitFor(() => expect(screen.queryByText(said)).toBeNull());
});

test("a span the first read already found shows what waits in it and its cost, and Not now says what it means and where to change it (S-3118)", async () => {
  const user = userEvent.setup();
  const week = { ...offered, options: offered.options.map((o) => ({ ...o, held: 34, estimate_usd: (o.estimate_usd ?? 0) + 0.3 })) };
  fakeApi({ "GET watch/m/full-read": () => week });
  renderApp(<FullReadChoice sources={[source({ full_read_open: false, full_read_later: true })]} account="person@example.com" later />);
  await user.click(await pickerOf());
  const options = (await screen.findAllByRole("option")).map((o) => o.textContent ?? "");
  expect(options[1]).toMatch(/^2 weeks: 34 messages\. .*\$0\.30/);
  expect(options[2]).toMatch(/^1 month: 46 messages\./);
  expect(options.join(" ")).not.toContain("No more mail");
  await user.click(screen.getByRole("option", { name: "Not now" }));
  expect(screen.getByText("Nothing from before you signed in is read. You can choose later in Settings, under Connections.")).toBeInTheDocument();
});

test("in setup a choice answered Not now isn't asked again", () => {
  fakeApi({});
  renderApp(<FullReadChoice sources={[source({ full_read_open: false, full_read_later: true })]} account="person@example.com" />);
  expect(screen.queryByRole("combobox")).toBeNull();
});

test("the choice stands in Settings for any source whose older mail waits, says sent mail only when nothing else waits, and never for one left at From now on (S-3200)", async () => {
  fakeApi({ "GET watch/m/full-read": () => offered, "GET watch/s/full-read": () => offered });
  const sent = source({ id: "s", label: "Sent", reads: ["mail"], role: "sent", full_read_open: false, older_waits: true });
  const inbox = source({ reads: ["mail"], full_read_open: false });
  const { unmount } = renderApp(<FullReadChoice sources={[inbox, sent]} account="person@example.com" later />);
  await pickerOf();
  expect(screen.getByText("Older sent mail: read how far back?")).toBeInTheDocument();
  unmount();
  const both = renderApp(<FullReadChoice sources={[{ ...inbox, older_waits: true }, sent]} account="person@example.com" later />);
  await pickerOf();
  expect(screen.getByText("Older mail: read how far back?")).toBeInTheDocument();
  both.unmount();
  renderApp(<FullReadChoice sources={[{ ...sent, from_now_on: "2026-10-05" }]} account="person@example.com" later />);
  expect(screen.queryByRole("combobox")).toBeNull();
});
