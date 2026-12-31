import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { whenText } from "../lib/dates";
import { inHours, Refuse, fakeApi, renderApp, snapshotOf } from "../test-utils";
import { revealOrKeep } from "../lib/reveal";
import { Sources, signedOutOf } from "./Sources";

type Source = S["WatchSourceView"];
type Run = NonNullable<Source["last"]>;

const LATER = inHours(2);
const run = (extra: Partial<Run> = {}): Run => ({
  outcome: "ok",
  started_at: "2026-03-04T10:30:00+00:00",
  new: 0,
  changed: 0,
  removed: 0,
  ...extra,
});

const source = (id: string, extra: Partial<Source> = {}): Source => ({
  id,
  label: `Source ${id}`,
  connector: "kind-a",
  connector_label: "A folder",
  enabled: true,
  every_minutes: 15,
  every_minutes_set: true,
  items: 3,
  last: run(),
  read_at: run().started_at,
  failures: 0,
  problem: null,
  ...extra,
});

type Item = S["SettingItem"];
const field = (key: string, type: Item["type"], extra: Partial<Item> = {}): Item => ({
  key,
  file: "source",
  group: "",
  description: `About ${key}`,
  type,
  options: [],
  value: null,
  default: null,
  source: "default",
  locked: false,
  basic: false,
  editable: true,
  ...extra,
});
const kind = (
  name: string,
  label: string,
  plugin: string | null,
  items: Item[],
  first_run: S["WatchKindView"]["first_run"] = "baseline",
): S["WatchKindView"] => ({ name, label, plugin, items, first_run });

const KINDS: S["WatchKindView"][] = [
  kind("folder", "A folder", null, [field("path", "text"), field("patterns", "list", { value: [], default: [] })]),
  {
    ...kind("demo/calendar", "A calendar", "demo", [
      field("address", "text"),
      field("days_ahead", "integer", { value: 30, default: 30 }),
      field("options.depth", "integer", { value: 1, default: 1 }),
    ]),
    reads: ["calendar"],
  },
  { ...kind("demo/mailbox", "A mailbox", "demo", [field("folder", "text")], "recent"), reads: ["mail"] },
  kind("other/feed", "A feed", "other", [field("url", "text")]),
];

const SAVED = (before: unknown[], after: unknown[]) => ({
  changes: [{ key: "watch.sources", before, after, was_default: before.length === 0, is_default: false }],
  fingerprint: "fp-2",
  needs_restart: false,
});

/** The saved settings as they hold the sources: each with the settings it was made with. */
const stored = (list: Array<{ id: string; settings: Record<string, unknown> }>) => ({
  fingerprint: "fp-1",
  items: [field("watch.sources", "other", { value: list, editable: false, default: [] })],
});

function open(
  sources: Source[],
  extra: Record<string, (b: unknown) => unknown> = {},
  props: Partial<Parameters<typeof Sources>[0]> = {},
) {
  const calls = fakeApi({
    "GET watch": () => sources,
    "GET watch/kinds": () => KINDS,
    "GET sign-ins": () => [],
    "GET settings": () => stored(sources.map((s) => ({ id: s.id, settings: { path: `${s.id}-folder` } }))),
    "GET projects": () => [],
    "GET watch/authors": () => [],
    ...extra,
  });
  const onAsk = vi.fn();
  renderApp(<Sources onAsk={onAsk} {...props} />);
  return { calls, onAsk };
}

/** A connection's row. With several accounts each card is one short row that opens, so Details is pressed on the cards first. */
const row = async (label: string) =>
  await waitFor(async () => {
    for (const button of screen.queryAllByRole("button", { name: /^Show details for / })) await userEvent.click(button);
    const found = screen.queryByRole("listitem", { name: label });
    expect(found).not.toBeNull();
    return found as HTMLElement;
  });

async function continueAdd(user: ReturnType<typeof userEvent.setup>, form = screen.getByRole("form", { name: "Add mail, calendar or folder" })) {
  // The kinds have loaded when a card or the second step shows.
  await waitFor(() => expect(within(form).queryAllByRole("radio").length + within(form).queryAllByText("Step 2 of 2").length).toBeGreaterThan(0));
  const next = within(form).queryByRole("button", { name: "Continue" });
  if (next) await user.click(next);
  // Choosing a card is the step: wait for the details to take its place.
  await waitFor(() => expect(within(form).queryByText("Step 1 of 2")).toBeNull());
}

async function backToKinds(user: ReturnType<typeof userEvent.setup>, form = screen.getByRole("form", { name: "Add mail, calendar or folder" })) {
  const back = within(form).queryByRole("button", { name: "Back" });
  if (back) await user.click(back);
}

/** Opens a row's menu and chooses an item from it. */
async function choose(user: ReturnType<typeof userEvent.setup>, label: string, item: string) {
  await user.click(within(await row(label)).getByRole("button", { name: `More actions for ${label}` }));
  await user.click(await screen.findByRole("menuitem", { name: item }));
}

test("a source shows its kind, how often it is read and its last read in words", async () => {
  open([source("a", { last: run({ new: 2, changed: 1, removed: 0 }) })]);
  const item = await row("Source a");
  expect(item).toHaveTextContent("A folder · 3 items");
  expect(item).toHaveTextContent(/Read every 15 minutes · last read /);
  expect(item).toHaveTextContent("2 new, 1 changed");
});

test("connections are cards: a folder or feed is a row in the shared card, with its privacy as words and a readable status", async () => {
  open([source("a", { data_level: "internal", last: run({ new: 2 }) })]);
  const list = await screen.findByRole("list", { name: "Connections" });
  expect(within(list).queryByRole("table")).toBeNull();
  const card = within(list).getByRole("region", { name: "Folders and feeds" });
  const item = within(card).getByRole("listitem", { name: "Source a" });
  // The privacy is plain words in the row's meta line, never a bordered tag.
  expect(within(item).getByText("Privacy: Confidential")).toBeInTheDocument();
  expect(item.querySelector("[data-privacy]")).not.toBeNull();
  expect(item.querySelector("[data-pill]")).toBeNull();
  expect(item.querySelector("[data-state-mark]")).toBeInTheDocument();
  expect(within(item).getByText(/2 new/)).toBeInTheDocument();
  expect(item.querySelector("[data-state-mark]")).toHaveTextContent(/^Read /);
});

test("adding a connection is a two-step drawer", async () => {
  const user = userEvent.setup();
  open([]);
  await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
  const drawer = await screen.findByRole("dialog");
  // One title for the drawer, a step counter under it and one question: no second heading that says the same.
  expect(within(drawer).getByRole("heading", { name: "Add mail, calendar or folder" })).toBeInTheDocument();
  expect(within(drawer).queryByRole("heading", { name: "Choose what to read" })).toBeNull();
  expect(within(drawer).getByText("Step 1 of 2")).toBeInTheDocument();
  // The first step is only the choice: there is no Continue to wait for, and choosing a card is the step.
  expect(within(drawer).queryByRole("button", { name: "Continue" })).toBeNull();
  await user.click(within(drawer).getByRole("radio", { name: /A folder/ }));
  expect(within(drawer).queryByRole("button", { name: "Continue" })).toBeNull();
  expect(within(drawer).getByText("Step 2 of 2")).toBeInTheDocument();
  expect(within(drawer).getByLabelText("Name")).toBeInTheDocument();
});

test("every kind is a card with a title and a line, the groups are labels, and none is chosen at first", async () => {
  const user = userEvent.setup();
  const kinds = [
    kind("folder", "A folder", null, [field("path", "text")]),
    { ...kind("demo/mail", "Example mail", "demo", [field("folder", "text")]), reads: ["mail"] },
    { ...kind("demo/cal", "Example calendar", "demo", [field("address", "text")]), reads: ["calendar"] },
  ];
  open([], { "GET watch/kinds": () => kinds });
  await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
  const drawer = await screen.findByRole("dialog");
  for (const radio of await within(drawer).findAllByRole("radio")) expect(radio).not.toBeChecked();
  // An add-on's kind with no line of its own says what it reads.
  expect(within(drawer).getByRole("radio", { name: /Example mail/ }).closest("label")).toHaveTextContent("Your mail, only read, never changed or sent.");
  expect(within(drawer).getByRole("radio", { name: /Example calendar/ }).closest("label")).toHaveTextContent("Your calendar events, only read.");
  // One group label for each group, drawn as the shared label.
  expect(drawer.querySelectorAll("[data-group-label]")).toHaveLength(3);
  expect([...drawer.querySelectorAll("[data-group-label]")].map((g) => g.textContent)).toEqual(["Mail", "Calendars", "Folders"]);
});

test("on the second step Escape and the close button close the drawer at once, with nothing typed to lose; typed text asks first", async () => {
  const user = userEvent.setup();
  open([]);
  for (const how of ["Escape", "Close"]) {
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    const drawer = await screen.findByRole("dialog");
    await user.click(within(drawer).getByRole("radio", { name: /A folder/ }));
    // The cursor moved to the new step's first field, not left on the page behind.
    const name = within(drawer).getByLabelText("Name");
    await waitFor(() => expect(name).toHaveFocus());
    if (how === "Escape") await user.keyboard("{Escape}");
    else await user.click(within(drawer).getByRole("button", { name: /^Close/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  }
  // Text typed in it is worth keeping: Escape asks first.
  await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
  const drawer = await screen.findByRole("dialog");
  await user.click(within(drawer).getByRole("radio", { name: /A folder/ }));
  await user.type(within(drawer).getByLabelText("Name"), "My notes");
  await user.keyboard("{Escape}");
  expect((await screen.findAllByText(/Keep editing|Discard/)).length).toBeGreaterThan(0);
});

test("each kind's fields have a short label of their own, never a sentence", async () => {
  const user = userEvent.setup();
  open([], {}, {});
  await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
  const drawer = await screen.findByRole("dialog");
  await user.click(within(drawer).getByRole("radio", { name: /A folder/ }));
  expect(within(drawer).getByLabelText("Folder")).toBeInTheDocument();
  expect(within(drawer).getByLabelText("Files to read")).toBeInTheDocument();
});

test("a source whose mail the assistant couldn't sort says so on its row, with why, and says nothing when all of it was sorted", async () => {
  open([
    source("a", { last: run({ new: 2, unsorted: "2 messages weren't sorted by the assistant (it is paused until 3:00), so they were handed in as work." }) }),
    source("b", { last: run({ new: 2 }) }),
  ]);
  const item = await row("Source a");
  expect(within(item).getByText("Some of its mail wasn't sorted")).toBeInTheDocument();
  expect(item).toHaveTextContent("2 messages weren't sorted by the assistant (it is paused until 3:00), so they were handed in as work.");
  expect(within(await row("Source b")).queryByText("Some of its mail wasn't sorted")).toBeNull();
});

test("a read of old data says how old it is and never says nothing is new", async () => {
  open([source("stale", { last: run(), old_data_days: 49 })]);
  const stale = await row("Source stale");
  expect(stale).toHaveTextContent("Its data is 49 days old");
  expect(stale).not.toHaveTextContent("Nothing new");
});

test("a read that found an older copy says nothing was compared and never says nothing is new", async () => {
  open([source("older", { last: run({ older_copy: true }) })]);
  const older = await row("Source older");
  expect(older).toHaveTextContent("The source served an older copy; nothing compared");
  expect(older).not.toHaveTextContent("Nothing new");
});

test.each([
  ["seconds", 40_000, /Not read yet: the service asked to wait\. It is tried again in about a minute/],
  ["minutes", 150_000, /Not read yet: the service asked to wait\. It is tried again in a few minutes/],
])("a source the service asked to wait on for %s says so in words, not by a time of day (H5-07)", async (_name, ms, said) => {
  open([source("slowed", { last: run({ outcome: "throttled", retry_at: new Date(Date.now() + ms).toISOString() }) })]);
  expect((await row("Source slowed")).textContent).toMatch(said);
});

test("every outcome has its own words", async () => {
  open([
    source("quiet", { last: run() }),
    source("first", { last: run({ outcome: "baseline" }) }),
    source("away", { last: run({ outcome: "offline" }) }),
    source("broken", {
      last: run({ outcome: "failed", error: "refused" }),
      failures: 3,
      problem: "It can't be read: refused. Sign in again.",
    }),
    source("fresh", { last: null, read_at: null }),
    source("slowed", { last: run({ outcome: "throttled", retry_at: LATER }) }),
    source("slowed-plain", { last: run({ outcome: "throttled" }) }),
  ]);
  expect(await row("Source quiet")).toHaveTextContent("Nothing new");
  expect(await row("Source first")).toHaveTextContent("First check complete; existing items noted");
  expect(await row("Source away")).toHaveTextContent("Not checked: no internet connection");
  const broken = await row("Source broken");
  expect(broken).toHaveTextContent("Couldn't be read");
  expect(broken).toHaveTextContent("Failed 3 times in a row");
  expect(within(broken).getByText("It can't be read: refused. Sign in again.")).toBeInTheDocument();
  expect(await row("Source fresh")).toHaveTextContent("Not read yet");
  // A throttled read says why it waits and until when, never that it couldn't be read.
  const slowed = await row("Source slowed");
  expect(slowed).toHaveTextContent(`Not read yet: the service asked to wait until ${whenText(LATER)}. It is tried again then`);
  expect(slowed).not.toHaveTextContent("Couldn't be read");
  expect(await row("Source slowed-plain")).toHaveTextContent("Not read yet: the service asked to wait. It is tried again by itself");
});

test("a source that found no network shows when it was last really read, not the try", async () => {
  open([source("away", { last: run({ outcome: "offline", started_at: "2026-03-05T08:00:00+00:00" }), read_at: "2026-03-04T10:30:00+00:00" })]);
  const item = await row("Source away");
  expect(item).toHaveTextContent("Not checked: no internet connection");
  expect(item).toHaveTextContent(`last read ${whenText("2026-03-04T10:30:00+00:00")}`);
  expect(item).not.toHaveTextContent(whenText("2026-03-05T08:00:00+00:00"));
});

test("a source without a kind says so, and a source that is off says Off and can't be read now", async () => {
  const user = userEvent.setup();
  open([source("a", { connector_label: "", enabled: false })]);
  const item = await row("Source a");
  expect(item).toHaveTextContent("Not available · 3 items");
  expect(item).toHaveTextContent("Off");
  expect(item).toHaveTextContent(/last read /);
  expect(item).not.toHaveTextContent("Read every");
  await user.click(within(item).getByRole("button", { name: "More actions for Source a" }));
  expect(await screen.findByRole("menuitem", { name: "Read now" })).toHaveAttribute("aria-disabled", "true");
  expect(screen.getByRole("menuitem", { name: "Turn on" })).toBeInTheDocument();
});

test("a source that has never been read says how often it will be", async () => {
  open([source("a", { last: null, read_at: null, every_minutes: 1 })]);
  const item = await row("Source a");
  expect(item).toHaveTextContent("Read every minute");
  expect(item).toHaveTextContent("Not read yet");
});

test("a source whose reads have all failed gives no item count, since 0 items would say it was read and found nothing", async () => {
  open([
    source("broken", {
      items: 0,
      last: run({ outcome: "failed", error: "refused" }),
      read_at: null,
      failures: 1,
      problem: "It can't be read: refused. Sign in again.",
    }),
  ]);
  const item = await row("Source broken");
  expect(item).toHaveTextContent("A folder");
  expect(item).not.toHaveTextContent(/\d+ items?/);
  expect(item).toHaveTextContent("Couldn't be read");
  expect(within(item).getByText("It can't be read: refused. Sign in again.")).toBeInTheDocument();
});

test("a failing source's problem is announced when the screen opens, and not again on a refresh", async () => {
  let sources = [source("a", { last: run({ outcome: "failed" }), failures: 1, problem: "Can't reach it." })];
  fakeApi({
    "GET watch": () => sources,
    "GET sign-ins": () => [],
    // Reading a also finds that a second source has started failing.
    "POST watch/a/read": () => {
      sources = [...sources, source("b", { last: run({ outcome: "failed" }), failures: 1, problem: "Gone missing." })];
      return sources[0];
    },
  });
  renderApp(<Sources onAsk={() => {}} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Can't reach it.");
  const user = userEvent.setup();
  await choose(user, "Source a", "Read now");
  // The newly failing source is shown in words but not announced as an alert.
  expect(await screen.findByText("Gone missing.")).not.toHaveAttribute("role");
  expect(screen.getAllByRole("alert")).toHaveLength(1);
});

test("a source that isn't failing has no alert", async () => {
  open([source("a")]);
  await row("Source a");
  expect(screen.queryByRole("alert")).toBeNull();
});

test("Read now reads that source and shows what the read returned", async () => {
  let a = source("a");
  const calls = fakeApi({
    "GET watch": () => [a, source("b")],
    "POST watch/a/read": () => (a = source("a", { last: run({ new: 4 }), items: 7 })),
  });
  renderApp(<Sources onAsk={() => {}} />);
  const user = userEvent.setup();
  await choose(user, "Source a", "Read now");
  await waitFor(() => expect(screen.getByRole("listitem", { name: "Source a" })).toHaveTextContent("4 new"));
  expect(screen.getByRole("listitem", { name: "Source a" })).toHaveTextContent("7 items");
  expect(calls.some((c) => c.route === "POST watch/a/read")).toBe(true);
  expect(await screen.findByText("Source a: 4 new")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST watch/b/read")).toBe(false);
});

test("Read now while that source is already being read says so, then says what that read found when the list shows it ended", async () => {
  let a = source("a", { items: 3 });
  const calls = fakeApi({
    "GET watch": () => [a],
    "POST watch/a/read": () => ({ ...a, reading_now: true }),
  });
  const { client } = renderApp(<Sources onAsk={() => {}} />);
  const user = userEvent.setup();
  await choose(user, "Source a", "Read now");
  expect(await screen.findByText("Source a is already being read. What that read finds will show here when it ends.")).toBeInTheDocument();
  // The previous read's result is not given as this press's.
  expect(screen.queryByText(/^Source a: /)).toBeNull();
  expect(calls.filter((c) => c.route === "POST watch/a/read")).toHaveLength(1);
  // The other read ends: the list now shows a later read, and its result is said.
  a = source("a", { last: run({ new: 2, started_at: "2026-03-04T10:35:00+00:00" }), items: 5 });
  await client.invalidateQueries({ queryKey: ["watch"] });
  expect(await screen.findByText("Source a: 2 new")).toBeInTheDocument();
});

test("a read that fails says why in the message", async () => {
  open([source("a")], {
    "POST watch/a/read": () =>
      source("a", { last: run({ outcome: "failed" }), failures: 1, problem: "Can't reach it. Try later." }),
  });
  const user = userEvent.setup();
  await choose(user, "Source a", "Read now");
  expect(await screen.findByText("Source a: Can't reach it. Try later.")).toBeInTheDocument();
});

test("with no connections, the screen says what to add and offers to ask how", async () => {
  const { onAsk } = open([]);
  expect(await screen.findByText(/No connections yet/)).toBeInTheDocument();
  expect(screen.getByText("Connect your mail and calendar")).toBeInTheDocument();
  // The card's own button is the one filled button; asking how stays beside it.
  expect(screen.getByRole("button", { name: "Add a connection" }).className).toMatch(/primary/);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Ask how to add one" }));
  expect(onAsk).toHaveBeenCalledWith("How do I connect something for Helper to read?");
});

test("with no connections and no AI account yet, the screen offers choosing one, not a question that can't be answered", async () => {
  const { onAsk } = open([], { "GET ai/accounts": () => [] });
  expect(await screen.findByText(/Choose an AI account first/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Choose an AI account" })).toHaveAttribute("href", expect.stringMatching(/#settings\/ai$/));
  expect(screen.queryByRole("button", { name: "Ask how to add one" })).toBeNull();
  expect(onAsk).not.toHaveBeenCalled();
});

test("Connections holds only accounts and sources: nothing closed or set aside is listed or asked for there", async () => {
  const { calls } = open([source("a")]);
  await screen.findByRole("listitem", { name: "Source a" });
  expect(screen.queryByText("Set aside by rules")).not.toBeInTheDocument();
  expect(screen.queryByText("Closed without you seeing")).not.toBeInTheDocument();
  expect(screen.queryByText("Nothing has been set aside yet. Newsletters, sales and automated notices are listed here once a mailbox is connected and mail arrives.")).not.toBeInTheDocument();
  expect(calls.some((c) => c.route === "GET auto-closed" || c.route === "GET silent-closes")).toBe(false);
});

describe("adding a source", () => {
  const post = (calls: ReturnType<typeof fakeApi>, route: string) => calls.find((c) => c.route === route)?.body;

  test("Add mail, calendar or folder offers the kinds by label, add-on kinds under their add-on, then that kind's form", async () => {
    const user = userEvent.setup();
    open([source("a")]);
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    // The kinds are grouped by what they read, in this order, whoever provides them.
    expect([...form.querySelectorAll("[data-group-label]")].map((g) => g.textContent)).toEqual(["Mail", "Calendars", "Folders", "Other"]);
    expect(within(form).getByRole("group", { name: "Mail" })).toHaveTextContent("A mailbox");
    expect(within(form).getByRole("group", { name: "Calendars" })).toHaveTextContent("A calendar");
    expect(within(form).getByRole("group", { name: "Folders" })).toHaveTextContent("A folder");
    expect(within(form).getByRole("group", { name: "Other" })).toHaveTextContent("A feed");
    // No form for a kind until one is chosen.
    expect(within(form).queryByLabelText("Name")).toBeNull();
    await user.click(within(form).getByRole("radio", { name: /^A calendar/ }));
    await continueAdd(user, form);
    expect(within(form).getByLabelText("About address")).toBeInTheDocument();
    expect(within(form).getByLabelText("About days_ahead")).toHaveValue("30");
    expect(within(form).getByLabelText("Name")).toBeInTheDocument();
    expect(within(form).getByLabelText("How often to read")).toHaveValue("");
    // Switching kind shows that kind's form.
    await backToKinds(user, form);
    await user.click(within(form).getByRole("radio", { name: /^A mailbox/ }));
    expect(within(form).queryByLabelText("About address")).toBeNull();
    expect(within(form).getByLabelText("About folder")).toBeInTheDocument();
  });

  test("a folder to read and a capture folder are one card, A folder, and whose words are in it is asked on the next step (S-1348)", async () => {
    const user = userEvent.setup();
    const capture = kind("capture", "A capture folder", null, [field("path", "text")]);
    const { calls } = open([], {
      "GET watch/kinds": () => [KINDS[0], capture],
      "POST watch/sources": () => SAVED([], [{ id: "own" }]),
    });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    const cards = await within(form).findAllByRole("radio");
    expect(cards).toHaveLength(1);
    expect(cards[0].closest("label")).toHaveTextContent(/^A folder/);
    expect(form).not.toHaveTextContent("A capture folder");
    await user.click(cards[0]);
    const own = await within(form).findByRole("group", { name: "Whose words are in this folder?" });
    expect(within(own).getByRole("radio", { name: "Documents and notes from anywhere" })).toBeChecked();
    await user.type(within(form).getByLabelText("Folder"), "notes");
    await user.click(within(own).getByRole("radio", { name: /^My own notes/ }));
    // The folder typed stays when the choice changes.
    expect(within(form).getByLabelText("Folder")).toHaveValue("notes");
    await user.click(within(form).getByRole("button", { name: "Add connection" }));
    await waitFor(() => expect(post(calls, "POST watch/sources")).toMatchObject({ connector: "capture" }));
  });

  test("the plain mailbox offers the mail services by name: one picked shows its steps and two fields with the cursor in the address; Another mailbox shows the full form", async () => {
    const user = userEvent.setup();
    const mailbox = kind("mailbox", "Plain mailbox", null, [field("host", "text"), field("user", "text"), field("password", "text", { secret: true })]);
    const { calls } = open([], {
      "GET watch/kinds": () => [...KINDS, mailbox],
      "GET watch/mail-services": () => [
        { id: "svc-a", name: "Example Mail", user_hint: "Your full address.", app_password_steps: ["Make one."], app_password_page: "", calendar_steps: [] },
      ],
      "GET setup": () => ({ local: true }),
    });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    // Other kinds show no mail services.
    await user.click(within(form).getByRole("radio", { name: /^A folder/ }));
    await continueAdd(user, form);
    expect(within(form).queryByLabelText("Mail service")).toBeNull();
    await backToKinds(user, form);
    await user.click(within(form).getByRole("radio", { name: /^A mailbox\s*Mail from/ }));
    await continueAdd(user, form);
    await user.selectOptions(await within(form).findByLabelText("Mail service"), "svc-a");
    expect(within(form).getByText("Make one.")).toBeInTheDocument();
    expect(within(form).getByLabelText("Your address")).toHaveFocus();
    expect(within(form).getByLabelText("App password")).toBeInTheDocument();
    expect(within(form).queryByLabelText("Mail server")).toBeNull();
    expect(within(form).queryByRole("button", { name: "Add" })).toBeNull();
    await user.selectOptions(within(form).getByLabelText("Mail service"), "other");
    expect(within(form).getByLabelText("Mail server")).toBeInTheDocument();
    expect(within(form).queryByLabelText("Your address")).toBeNull();
    expect(calls.some((c) => c.route === "POST watch/sources")).toBe(false);
  });

  test("Another mailbox fills the server from the address as it is typed, and stops once the person types a server of their own", async () => {
    const user = userEvent.setup();
    const mailbox = kind("mailbox", "Plain mailbox", null, [field("host", "text"), field("user", "text"), field("password", "text", { secret: true })]);
    open([], {
      "GET watch/kinds": () => [...KINDS, mailbox],
      "GET watch/mail-services": () => [
        { id: "svc-a", name: "Example Mail", user_hint: "", app_password_steps: ["Make one."], app_password_page: "", calendar_steps: [] },
      ],
      "GET setup": () => ({ local: true }),
    });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    await user.click(within(form).getByRole("radio", { name: /^A mailbox\s*Mail from/ }));
    await continueAdd(user, form);
    await user.selectOptions(await within(form).findByLabelText("Mail service"), "other");
    const server = within(form).getByLabelText("Mail server");
    const address = within(form).getByLabelText(/address|user/i, { selector: "input" });
    expect(server).toHaveValue("");
    await user.type(address, "me@work.example.net");
    expect(server).toHaveValue("imap.work.example.net");
    await user.clear(address);
    await user.type(address, "me@svc-a.example.com");
    expect(server).toHaveValue("imap.svc-a.example.com");
    // A server typed by hand is kept when the address changes.
    await user.clear(server);
    await user.type(server, "mail.mine.example.org");
    await user.clear(address);
    await user.type(address, "me@other.example.net");
    expect(server).toHaveValue("mail.mine.example.org");
  });

  test("the add drawer focuses its first choice and returns focus to its opener", async () => {
    const user = userEvent.setup();
    open([source("a")]);
    const opener = await screen.findByRole("button", { name: "Add mail, calendar or folder" });
    await user.click(opener);
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    await waitFor(() => expect(within(form).getAllByRole("radio")[0]).toHaveFocus());
    await user.click(within(form).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(opener).toHaveFocus());
    await user.click(opener);
    const reopened = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    await waitFor(() => expect(within(reopened).getAllByRole("radio")[0]).toHaveFocus());
  });

  test("nothing is shown of the form until the button is pressed", async () => {
    const user = userEvent.setup();
    open([source("a")]);
    await screen.findByRole("listitem", { name: "Source a" });
    expect(screen.queryByRole("form", { name: "Add mail, calendar or folder" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Add mail, calendar or folder" }));
    expect(await screen.findByRole("form", { name: "Add mail, calendar or folder" })).toBeInTheDocument();
  });

  test("a kind whose first read only notes what is there says so, read from how the kind starts, not its name", async () => {
    const user = userEvent.setup();
    open([]);
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    expect(form.querySelector("[data-first-read]")).toBeNull();
    await user.click(within(form).getByRole("radio", { name: /^A folder/ }));
    await continueAdd(user, form);
    expect(within(form).getByText("Existing items aren't sent to the assistant. New items are. Choose Look at the last day to include recent arrivals and changes.")).toBeInTheDocument();
    // A kind that also hands in the recent past has nothing to explain.
    await backToKinds(user, form);
    await user.click(within(form).getByRole("radio", { name: /^A mailbox/ }));
    await continueAdd(user, form);
    expect(form.querySelector("[data-first-read]")).toBeNull();
  });

  test("a kind that is taken in quietly says what the first read does, and only a kind that reads mail says anything about mail", async () => {
    const user = userEvent.setup();
    const mail = { ...kind("mailbox", "Your mailbox", null, [field("host", "text")], "intake"), reads: ["mail"] };
    open([], { "GET watch/kinds": () => [kind("folder", "A folder", null, [field("path", "text")], "intake"), mail] });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    await user.click(within(form).getByRole("radio", { name: /^A folder/ }));
    await continueAdd(user, form);
    expect(within(form).getByText(/What is already there is read once\. What is new or changes is read from then on/)).toBeInTheDocument();
    expect(within(form).queryByText(/Older mail/)).toBeNull();
    await backToKinds(user, form);
    await user.click(within(form).getByRole("radio", { name: /^A mailbox\s*Mail from/ }));
    await continueAdd(user, form);
    expect(within(form).getByText(/read once and shown as one list for you to look over, not a line for each item/)).toBeInTheDocument();
    expect(within(form).getByText(/Older mail isn't read, and Today says how far back it looked/)).toBeInTheDocument();
  });

  test("a form for adding keeps how often and the like under More options, and shows no Changed or Default marks beside what was typed", async () => {
    const user = userEvent.setup();
    open([], { "GET watch/kinds": () => [kind("folder", "A folder", null, [field("path", "text", { default: "" , value: ""}), field("max_kb", "integer", { advanced: true, value: 512, default: 512 })])] });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    await user.click(within(form).getByRole("radio", { name: /^A folder/ }));
    await continueAdd(user, form);
    await user.type(within(form).getByLabelText("Folder"), "docs");
    await user.clear(within(form).getByLabelText("Largest file, in KB"));
    await user.type(within(form).getByLabelText("Largest file, in KB"), "100");
    expect(within(form).queryByText("Changed")).toBeNull();
    expect(within(form).queryByText(/^Default:/)).toBeNull();
    expect(within(form).queryByRole("button", { name: /^Reset/ })).toBeNull();
    const more = within(form).getByText("More options").closest("details") as HTMLElement;
    expect(within(more).getByLabelText("How often to read")).toBeInTheDocument();
    expect(within(form).getByText("About the folder")).toBeInTheDocument();
    // The name's hint says what an empty name becomes.
    expect(within(form).getByText("Leave empty to name it after what it reads.")).toBeInTheDocument();
  });

  test("how often is as set in Settings or 5, 10, 15, 30, 60 or 240 minutes, and a new source starts at the setting", async () => {
    const user = userEvent.setup();
    open([]);
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: "A feed" }));
    await continueAdd(user);
    const every = screen.getByLabelText("How often to read");
    expect(every).toHaveValue("");
    expect(within(await snapshotOf(every)).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "As set in Settings",
      "every 5 minutes",
      "every 10 minutes",
      "every 15 minutes",
      "every 30 minutes",
      "every hour",
      "every 4 hours",
    ]);
  });

  test("a new source sends no interval unless the person picks one, so it follows the setting (S-0536)", async () => {
    const user = userEvent.setup();
    const { calls } = open([], { "POST watch/sources": () => SAVED([], [{ id: "work-calendar" }]) });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /^A calendar/ }));
    await continueAdd(user);
    await user.type(screen.getByLabelText("Name"), "Work calendar");
    await user.type(screen.getByLabelText("About address"), "env:WORK_ADDRESS");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    await waitFor(() => expect(post(calls, "POST watch/sources")).toBeDefined());
    expect(post(calls, "POST watch/sources")).not.toHaveProperty("every_minutes");
    expect(await screen.findByText("Added Work calendar. It is read within a minute, then as often as Settings says.")).toBeInTheDocument();
  });

  test("saving sends the kind, name, schedule, project and the settings as nested values with the fresh fingerprint, then reads back with Undo", async () => {
    const user = userEvent.setup();
    const { calls } = open([], {
      "GET projects": () => [{ id: "p1", name: "Harbor", parent: null }],
      "POST watch/sources": () => SAVED([], [{ id: "work-calendar" }]),
      "POST settings": () => ({ changes: [], fingerprint: "fp-3", needs_restart: false }),
    });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /^A calendar/ }));
    await continueAdd(user);
    await user.type(screen.getByLabelText("Name"), "Work calendar");
    await user.type(screen.getByLabelText("About address"), "env:WORK_ADDRESS");
    await user.clear(screen.getByLabelText("About options.depth"));
    await user.type(screen.getByLabelText("About options.depth"), "3");
    await user.selectOptions(screen.getByLabelText("How often to read"), "15");
    await user.selectOptions(await screen.findByLabelText("Where does it belong? (optional)"), "p1");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    await waitFor(() => expect(post(calls, "POST watch/sources")).toBeDefined());
    expect(post(calls, "POST watch/sources")).toEqual({
      connector: "demo/calendar",
      label: "Work calendar",
      every_minutes: 15,
      project: "p1",
      author: null,
      // Only what differs from the defaults is sent, and dotted keys become nested values.
      settings: { address: "env:WORK_ADDRESS", options: { depth: 3 } },
      fingerprint: "fp-1",
    });
    expect(await screen.findByText("Added Work calendar. It is read within a minute, then every 15 minutes.")).toBeInTheDocument();
    // The form closes and focus goes back to the button that opened it.
    await waitFor(() => expect(screen.queryByRole("form", { name: "Add mail, calendar or folder" })).toBeNull());
    await user.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(post(calls, "POST settings")).toEqual({ changes: {}, reset: ["watch.sources"], fingerprint: "fp-2" }));
  });

  test("adding a page or feed asks whether new entries become to-dos with No, just keep them chosen, and a calendar is not asked", async () => {
    const user = userEvent.setup();
    const feed = { ...kind("other/feed", "A feed", "other", [field("url", "text")]), default_stance: "understand" as const };
    const calendar = { ...kind("demo/calendar", "A calendar", "demo", [field("address", "text")]), default_stance: "follow" as const };
    const { calls } = open([], {
      "GET watch/kinds": () => [feed, calendar],
      "POST watch/sources": () => SAVED([], [{ id: "news" }]),
    });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /^A calendar/ }));
    await continueAdd(user);
    expect(screen.queryByRole("group", { name: "Should new entries become to-dos for you?" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Back" }));
    await user.click(await screen.findByRole("radio", { name: "A feed" }));
    await continueAdd(user);
    const whose = await screen.findByRole("group", { name: "Should new entries become to-dos for you?" });
    expect(within(whose).getByRole("radio", { name: "No, just keep them" })).toBeChecked();
    await user.type(screen.getByLabelText("About url"), "env:NEWS_ADDRESS");
    await user.click(within(whose).getByRole("radio", { name: "Yes" }));
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    await waitFor(() => expect(post(calls, "POST watch/sources")).toBeDefined());
    expect(post(calls, "POST watch/sources")).toMatchObject({ connector: "other/feed", stance: "follow" });
  });

  test("a calendar says what it holds: Meetings as it comes, or Who is away, which is sent", async () => {
    const user = userEvent.setup();
    const calendar = { ...kind("demo/calendar", "A calendar", "demo", [field("address", "text")]), reads: ["calendar" as const], default_stance: "follow" as const };
    const { calls } = open([], { "GET watch/kinds": () => [calendar], "POST watch/sources": () => SAVED([], [{ id: "away" }]) });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /A calendar/ }));
    await continueAdd(user);
    await user.click(await screen.findByText("More options"));
    const holds = screen.getByLabelText("What is in this calendar?");
    expect(holds).toHaveValue("meetings");
    await user.type(screen.getByLabelText("About address"), "env:AWAY_ADDRESS");
    await user.selectOptions(holds, "absence");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    await waitFor(() => expect(post(calls, "POST watch/sources")).toBeDefined());
    expect(post(calls, "POST watch/sources")).toMatchObject({ connector: "demo/calendar", holds: "absence" });
  });

  test("a calendar of who is away counts the names nobody has, each with Add as a person, which adds them and reads it again", async () => {
    const user = userEvent.setup();
    const away = source("away", { connector_label: "A calendar", reads: ["calendar"], holds: "absence", unmatched_names: ["Quentin Zabriskie", "Dana R."] });
    // Once the calendar is read again, the server no longer lists the name that was added.
    let now: Source = away;
    const { calls } = open([away], {
      "GET watch": () => [now],
      "POST people": () => ({ id: "PER-9" }),
      "POST watch/away/read": () => (now = { ...away, unmatched_names: ["Dana R."] }),
    });
    const row = await screen.findByRole("listitem", { name: "Source away" });
    expect(within(row).getByText(/Who is away · 3 items/)).toBeInTheDocument();
    expect(within(row).getByText("2 names in this calendar are nobody you know.")).toBeInTheDocument();
    await user.click(within(row).getByRole("button", { name: "Add Quentin Zabriskie as a person" }));
    await waitFor(() => expect(post(calls, "POST people")).toEqual({ full_name: "Quentin Zabriskie", aliases: [] }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST watch/away/read")).toBe(true));
    expect(await within(row).findByText("1 name in this calendar is nobody you know.")).toBeInTheDocument();
  });

  test("left as it comes, a new feed is sent as only to understand", async () => {
    const user = userEvent.setup();
    const feed = { ...kind("other/feed", "A feed", "other", [field("url", "text")]), default_stance: "understand" as const };
    const { calls } = open([], { "GET watch/kinds": () => [feed], "POST watch/sources": () => SAVED([], [{ id: "news" }]) });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: "A feed" }));
    await continueAdd(user);
    await user.type(await screen.findByLabelText("About url"), "env:NEWS_ADDRESS");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    await waitFor(() => expect(post(calls, "POST watch/sources")).toBeDefined());
    expect(post(calls, "POST watch/sources")).toMatchObject({ stance: "understand" });
  });

  test("a calendar file on this computer is picked from a list, not typed, and sent as the file's path", async () => {
    const user = userEvent.setup();
    const enc = encodeURIComponent;
    const calendar = kind("calendar", "A calendar file", null, [
      field("file", "text", { picker: "file", file_types: [".ics"] }),
      field("expand_days", "integer", { value: 60, default: 60 }),
    ]);
    const { calls } = open([], {
      "GET watch/kinds": () => [...KINDS, calendar],
      "GET setup/folders": () => ({ path: "/home/me", parent: "/home", folders: ["Calendars"], files: [] }),
      [`GET setup/folders?files=${enc(".ics")}`]: () => ({ path: "/home/me", parent: "/home", folders: ["Calendars"], files: ["notes.ics"] }),
      [`GET setup/folders?path=${enc("/home/me/Calendars")}&files=${enc(".ics")}`]: () => ({
        path: "/home/me/Calendars",
        parent: "/home/me",
        folders: [],
        files: ["work.ics", "home.ics"],
      }),
      "POST watch/sources": () => SAVED([], [{ id: "work-file" }]),
    });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /^A calendar\s*Your events/ }));
    await continueAdd(user);
    await user.type(screen.getByLabelText("Name"), "Work file");
    await user.click(await screen.findByRole("button", { name: /Choose a file…/ }));
    const dialog = await screen.findByRole("dialog", { name: "Choose a file" });
    // Folders to open and files to choose are in one list; a file is chosen, not typed, and no folder is "used".
    expect(await within(dialog).findByRole("button", { name: "Calendars" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Use notes.ics" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Use this folder" })).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Calendars" }));
    await user.click(await within(dialog).findByRole("button", { name: "Use work.ics" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Choose a file" })).toBeNull());
    expect(screen.getByLabelText("Calendar file")).toHaveValue("/home/me/Calendars/work.ics");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    await waitFor(() => expect(post(calls, "POST watch/sources")).toBeDefined());
    expect(post(calls, "POST watch/sources")).toMatchObject({
      connector: "calendar",
      label: "Work file",
      settings: { file: "/home/me/Calendars/work.ics" },
    });
  });

  test("where the app can't list folders (hosted), a file is not offered from a list", async () => {
    const user = userEvent.setup();
    const calendar = kind("calendar", "A calendar file", null, [field("file", "text", { picker: "file", file_types: [".ics"] })]);
    open([], {
      "GET watch/kinds": () => [...KINDS, calendar],
      "GET setup/folders": () => new Refuse(403, "Folders on the server can't be browsed; type the path."),
    });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /^A calendar\s*Your events/ }));
    await continueAdd(user);
    expect(await screen.findByLabelText("Calendar file")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("button", { name: /Choose a file/ })).toBeNull());
  });

  test("a refusal that names a setting is said beside that setting, in the server's words, and goes when it is changed", async () => {
    const user = userEvent.setup();
    open([], {
      "POST watch/sources": () =>
        new Refuse(400, "Nothing is at that address. Check the link, or make a new one in the service's own settings.", {
          "X-Cockpit-Field": "address",
        }),
    });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /^A calendar/ }));
    await continueAdd(user);
    await user.type(screen.getByLabelText("About address"), "https-ish");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    const note = await screen.findByText(/Nothing is at that address/);
    expect(screen.getByLabelText("About address")).toHaveAccessibleDescription(/Nothing is at that address/);
    expect(note.closest("[data-key]")).toHaveAttribute("data-key", "address");
    // It is not also said at the foot of the form, and it goes once the setting is changed.
    expect(screen.getAllByText(/Nothing is at that address/)).toHaveLength(1);
    await user.type(screen.getByLabelText("About address"), "x");
    await waitFor(() => expect(screen.queryByText(/Nothing is at that address/)).toBeNull());
  });

  test("a refusal that names a field is shown on the form, which stays open with what was typed", async () => {
    const user = userEvent.setup();
    open([], { "POST watch/sources": () => new Refuse(400, "address: Field required") });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /^A calendar/ }));
    await continueAdd(user);
    await user.type(screen.getByLabelText("Name"), "Mine");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("address: Field required");
    expect(screen.getByLabelText("Name")).toHaveValue("Mine");
    expect(screen.getByRole("button", { name: "Add connection" })).toBeEnabled();
  });

  test("a number field that isn't a number is said so and can't be saved", async () => {
    const user = userEvent.setup();
    open([]);
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /^A calendar/ }));
    await continueAdd(user);
    await user.clear(screen.getByLabelText("About days_ahead"));
    await user.type(screen.getByLabelText("About days_ahead"), "soon");
    expect(await screen.findByText("Enter a whole number.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add connection" })).toBeDisabled();
  });

  test("from a sign-in, only the kinds of that add-on are offered, and a lone kind is already chosen", async () => {
    const user = userEvent.setup();
    open([source("a")], {}, { add: { plugin: "other", n: 1 } });
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    expect(await within(form).findAllByRole("radio")).toHaveLength(1);
    expect(within(form).getByRole("radio", { name: "A feed" })).toBeChecked();
    await continueAdd(user, form);
    expect(within(form).getByLabelText("About url")).toBeInTheDocument();
    // With one add-on there is no heading to tell groups apart.
    expect(within(form).queryByRole("group", { name: "Other" })).toBeNull();

    await user.click(within(form).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("form", { name: "Add mail, calendar or folder" })).toBeNull();
  });

  test("adding another calendar from a signed-in service shows the add form and no sign-in return address anywhere", async () => {
    const user = userEvent.setup();
    const signedIn: S["SignInView"] = {
      name: "demo/account",
      label: "Demo service",
      status: "signed_in",
      ready: true,
      callback: "http://localhost:8080/api/sign-ins/callback",
      app: "add-on",
      can_paste: true,
      needs_secret: false,
      set_aside: false,
      several: false,
      default_unusable: false,
      can_act: false,
      own_app_steps: [],
      not_reading: [],
    };
    open([source("a")], { "GET sign-ins": () => [{ ...signedIn, account: "ann@example.com" }] });
    await user.click(await screen.findByRole("button", { name: "Choose what to read from Demo service" }));
    // The drawer opens at that account's sources, and names the account.
    const drawer = await screen.findByRole("dialog", { name: "Choose what to read from ann@example.com" });
    const form = within(drawer).getByRole("form", { name: "Choose what to read from ann@example.com" });
    expect(form).toBeInTheDocument();
    // Nothing on the screen is the registration's return address: it is only for someone making their own registration.
    expect(screen.queryByLabelText("Address to allow")).toBeNull();
    expect(document.body.textContent).not.toMatch(/sign-ins\/callback|\/callback/);
  });

  test("an add-on with several kinds offers just those", async () => {
    open([], {}, { add: { plugin: "demo", n: 1 } });
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    expect((await within(form).findAllByRole("radio")).map((r) => r.closest("label")?.querySelector("strong")?.textContent)).toEqual(["A mailbox", "A calendar"]);
  });

  test("asking to add one tells the app the request was taken up, so it isn't repeated", async () => {
    const onAddOpened = vi.fn();
    open([], {}, { add: { plugin: null, n: 5 }, onAddOpened });
    await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    expect(onAddOpened).toHaveBeenCalled();
  });

  test("with no kinds running, the form says what to turn on", async () => {
    const user = userEvent.setup();
    open([], { "GET watch/kinds": () => [] });
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    expect(await screen.findByText(/Turn on a mail or calendar add-on, then sign in to add a connection/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
  });
});

describe("a mailbox's folders", () => {
  const body = (calls: ReturnType<typeof fakeApi>, route: string) => calls.find((c) => c.route === route)?.body;
  const mailboxKind = kind("mailbox", "A mailbox", null, [
    field("sent_folder", "text", { advanced: true }),
    field("archive_folder", "text", { advanced: true }),
    field("folder", "text"),
  ]);
  const mailbox = () => [{ id: "a", settings: { sent_folder: "Sent", archive_folder: "", folder: "INBOX" } }];
  const FOLDERS = { folders: ["Archive", "Inbox", "Sent", "Receipts"], sent: "Sent", taken: ["Inbox"] };

  test("the sent and archive folders are pick lists of the mailbox's own folders, and a pick is saved", async () => {
    const user = userEvent.setup();
    const { calls } = open([source("a", { connector: "mailbox" })], {
      "GET watch/kinds": () => [mailboxKind],
      "GET settings": () => stored(mailbox()),
      "GET watch/a/folders": () => FOLDERS,
      "POST watch/sources/a": () => SAVED([{ id: "a" }], [{ id: "a" }]),
    });
    await choose(user, "Source a", "Change");
    const form = await screen.findByRole("form", { name: "Change Source a" });
    const sent = await within(form).findByRole("combobox", { name: "Sent folder" });
    const archive = within(form).getByRole("combobox", { name: "Archive folder" });
    await waitFor(async () => expect(within(await snapshotOf(archive)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Not chosen", "Archive", "Inbox", "Sent", "Receipts"]));
    expect(sent).toHaveValue("Sent");
    expect(archive).toHaveValue("");
    // the folder it reads stays as it was: a text box, not part of this
    expect(within(form).getByRole("textbox", { name: "Folder to read" })).toHaveValue("INBOX");
    await user.selectOptions(archive, "Archive");
    await user.click(within(form).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(body(calls, "POST watch/sources/a")).toBeDefined());
    expect(body(calls, "POST watch/sources/a")).toMatchObject({ settings: { sent_folder: "Sent", archive_folder: "Archive", folder: "INBOX" } });
  });

  test("a folder the mailbox no longer lists stays in the list so the setting isn't lost", async () => {
    const user = userEvent.setup();
    open([source("a", { connector: "mailbox" })], {
      "GET watch/kinds": () => [mailboxKind],
      "GET settings": () => stored([{ id: "a", settings: { sent_folder: "Old sent", archive_folder: "", folder: "INBOX" } }]),
      "GET watch/a/folders": () => FOLDERS,
    });
    await choose(user, "Source a", "Change");
    const form = await screen.findByRole("form", { name: "Change Source a" });
    const sent = await within(form).findByRole("combobox", { name: "Sent folder" });
    expect(within(await snapshotOf(sent)).getAllByRole("option").map((o) => o.textContent)).toContain("Old sent");
    expect(sent).toHaveValue("Old sent");
  });

  test("a folder saved in the encoded form is shown, and saved again, as it is spelled", async () => {
    const user = userEvent.setup();
    const { calls } = open([source("a", { connector: "mailbox" })], {
      "GET watch/kinds": () => [mailboxKind],
      "GET settings": () => stored([{ id: "a", settings: { sent_folder: "Sent", archive_folder: "&MLQw33ux-", folder: "Entw&APw-rfe" } }]),
      "GET watch/a/folders": () => ({ folders: ["Inbox", "Sent", "Entwürfe", "ゴミ箱"], sent: "Sent", taken: ["Entwürfe"], spelled: { "Entw&APw-rfe": "Entwürfe", "&MLQw33ux-": "ゴミ箱" } }),
      "POST watch/sources/a": () => SAVED([{ id: "a" }], [{ id: "a" }]),
    });
    await choose(user, "Source a", "Change");
    const form = await screen.findByRole("form", { name: "Change Source a" });
    const archive = await within(form).findByRole("combobox", { name: "Archive folder" });
    expect(archive).toHaveValue("ゴミ箱");
    expect(within(await snapshotOf(archive)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Not chosen", "Inbox", "Sent", "Entwürfe", "ゴミ箱"]);
    expect(within(form).getByRole("textbox", { name: "Folder to read" })).toHaveValue("Entwürfe");
    await user.selectOptions(within(form).getByRole("combobox", { name: "Sent folder" }), "Entwürfe");
    await user.click(within(form).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(body(calls, "POST watch/sources/a")).toBeDefined());
    expect(body(calls, "POST watch/sources/a")).toMatchObject({ settings: { sent_folder: "Entwürfe", archive_folder: "ゴミ箱", folder: "Entwürfe" } });
  });

  test("when the folders can't be read the two settings stay text boxes", async () => {
    const user = userEvent.setup();
    open([source("a", { connector: "mailbox" })], {
      "GET watch/kinds": () => [mailboxKind],
      "GET settings": () => stored(mailbox()),
      "GET watch/a/folders": () => new Refuse(409, "The mailbox can't be reached."),
    });
    await choose(user, "Source a", "Change");
    const form = await screen.findByRole("form", { name: "Change Source a" });
    expect(await within(form).findByRole("textbox", { name: "Sent folder" })).toHaveValue("Sent");
    expect(within(form).queryByRole("combobox", { name: "Sent folder" })).toBeNull();
  });
});

describe("a source's menu", () => {
  const body = (calls: ReturnType<typeof fakeApi>, route: string) => calls.find((c) => c.route === route)?.body;
  const items = (kind: string) => [{ id: "a", connector: kind, settings: { path: "inbox", patterns: ["*.md"] } }];

  test("has Read now, Look at the last day, Change, Turn off and Remove", async () => {
    const user = userEvent.setup();
    open([source("a")]);
    const item = await row("Source a");
    // Read now isn't a button on the row any more.
    expect(within(item).queryByRole("button", { name: /Read Source a now/ })).toBeNull();
    await user.click(within(item).getByRole("button", { name: "More actions for Source a" }));
    expect(screen.getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Read now", "Look at the last day", "Change", "Turn off", "Remove"]);
  });

  test("Change opens the same form filled from the source, and saves the name, schedule and settings", async () => {
    const user = userEvent.setup();
    const { calls } = open([source("a", { connector: "folder", every_minutes: 30 })], {
      "GET settings": () => stored(items("folder")),
      "POST watch/sources/a": () => SAVED([{ id: "a" }], [{ id: "a" }]),
    });
    await choose(user, "Source a", "Change");
    const form = await screen.findByRole("form", { name: "Change Source a" });
    expect(within(form).queryByRole("radio")).toBeNull();
    expect(within(form).getByLabelText("Name")).toHaveValue("Source a");
    expect(within(form).getByLabelText("How often to read")).toHaveValue("30");
    await waitFor(() => expect(within(form).getByLabelText("Folder")).toHaveValue("inbox"));
    // A list of words is chips with a box for the next one.
    expect(within(form).getByLabelText("Files to read")).toHaveValue("");
    expect(within(form).getByRole("list", { name: "Words in Files to read" })).toHaveTextContent("*.md");
    await user.clear(within(form).getByLabelText("Name"));
    await user.type(within(form).getByLabelText("Name"), "Renamed");
    await user.selectOptions(within(form).getByLabelText("How often to read"), "240");
    await user.clear(within(form).getByLabelText("Folder"));
    await user.type(within(form).getByLabelText("Folder"), "docs");
    await user.click(within(form).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(body(calls, "POST watch/sources/a")).toBeDefined());
    expect(body(calls, "POST watch/sources/a")).toEqual({
      label: "Renamed",
      every_minutes: 240,
      author: null,
      settings: { path: "docs", patterns: ["*.md"] },
      fingerprint: "fp-1",
    });
    expect(await screen.findByText("Saved Renamed.")).toBeInTheDocument();
  });

  test("a save made from a form opened before the settings changed sends the fingerprint it opened with, is refused, and keeps what was typed", async () => {
    const user = userEvent.setup();
    let fingerprint = "fp-1";
    const { calls } = open([source("a", { connector: "folder", every_minutes: 60 })], {
      "GET settings": () => ({ ...stored(items("folder")), fingerprint }),
      "POST watch/sources/a": (sent) =>
        (sent as { fingerprint: string }).fingerprint === fingerprint
          ? SAVED([{ id: "a" }], [{ id: "a" }])
          : new Refuse(409, "The settings changed since you opened them. Look again, then save."),
    });
    await choose(user, "Source a", "Change");
    const form = await screen.findByRole("form", { name: "Change Source a" });
    await waitFor(() => expect(within(form).getByLabelText("Folder")).toHaveValue("inbox"));
    await waitFor(() => expect(within(form).getByRole("button", { name: "Save changes" })).toBeEnabled());
    // Another form saved a new schedule after this one opened.
    fingerprint = "fp-2";
    await user.clear(within(form).getByLabelText("Name"));
    await user.type(within(form).getByLabelText("Name"), "Renamed");
    await user.click(within(form).getByRole("button", { name: "Save changes" }));
    expect(await within(form).findByRole("alert")).toHaveTextContent(
      "This was changed since you opened it. What you typed is still here; check it against what is saved now, then save again.",
    );
    const sent = calls.filter((c) => c.route === "POST watch/sources/a");
    expect(sent).toHaveLength(1);
    expect((sent[0].body as { fingerprint: string }).fingerprint).toBe("fp-1");
    expect(within(form).getByLabelText("Name")).toHaveValue("Renamed");
    expect(within(form).getByLabelText("Folder")).toHaveValue("inbox");
    // Nothing was saved behind the person's back, and the form is still open.
    expect(screen.queryByText("Saved Renamed.")).toBeNull();
    // Saving again is the person's own choice, made after the message, and then goes through on what is saved now.
    await waitFor(() => expect(within(form).getByRole("button", { name: "Save changes" })).toBeEnabled());
    await user.click(within(form).getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Saved Renamed.")).toBeInTheDocument();
    expect(calls.filter((c) => c.route === "POST watch/sources/a").map((c) => (c.body as { fingerprint: string }).fingerprint)).toEqual(["fp-1", "fp-2"]);
  });

  test("after the refusal what the person did not touch is refreshed and listed, and what they typed is kept", async () => {
    const user = userEvent.setup();
    let moved = false;
    const { calls } = open([source("a", { connector: "folder", every_minutes: 60 })], {
      "GET watch": () => [source("a", { connector: "folder", every_minutes: moved ? 240 : 60, every_minutes_set: true })],
      "GET settings": () => ({
        ...stored([{ id: "a", settings: { path: moved ? "elsewhere" : "inbox", patterns: ["*.md"] } }].map((x) => x)),
        fingerprint: moved ? "fp-2" : "fp-1",
        changed_at: "2026-10-20T09:14:00Z",
      }),
      "POST watch/sources/a": (sent) => {
        if ((sent as { fingerprint: string }).fingerprint === "fp-1") {
          moved = true;
          return new Refuse(409, "The settings changed since you opened them. Look again, then save.");
        }
        return SAVED([{ id: "a" }], [{ id: "a" }]);
      },
    });
    await choose(user, "Source a", "Change");
    const form = await screen.findByRole("form", { name: "Change Source a" });
    await waitFor(() => expect(within(form).getByLabelText("Folder")).toHaveValue("inbox"));
    await waitFor(() => expect(within(form).getByRole("button", { name: "Save changes" })).toBeEnabled());
    await user.clear(within(form).getByLabelText("Name"));
    await user.type(within(form).getByLabelText("Name"), "Renamed");
    await user.click(within(form).getByRole("button", { name: "Save changes" }));
    const lines = await within(form).findByRole("status", { name: "Refreshed from what is saved now" });
    expect(lines).toHaveTextContent(/refreshed: How often to read is now every 4 hours, changed elsewhere at .*\d/);
    expect(lines).toHaveTextContent(/refreshed: Folder is now elsewhere, changed elsewhere at/);
    expect(lines).not.toHaveTextContent("Name");
    await waitFor(() => expect(within(form).getByLabelText("Folder")).toHaveValue("elsewhere"));
    expect(within(form).getByLabelText("How often to read")).toHaveValue("240");
    expect(within(form).getByLabelText("Name")).toHaveValue("Renamed");
    await waitFor(() => expect(within(form).getByRole("button", { name: "Save changes" })).toBeEnabled());
    await user.click(within(form).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls.filter((c) => c.route === "POST watch/sources/a")).toHaveLength(2));
    expect(calls.filter((c) => c.route === "POST watch/sources/a")[1].body).toMatchObject({ label: "Renamed", every_minutes: 240, settings: { path: "elsewhere" }, fingerprint: "fp-2" });
  });

  test("the form for a new source opens with the cursor in its first field, and the form for changing one in its name", async () => {
    const user = userEvent.setup();
    open([source("a", { connector: "folder" })]);
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    const adding = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    await waitFor(() => expect(adding.contains(document.activeElement) && ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement!.tagName)).toBe(true));
    expect(within(adding).getAllByRole("radio")[0]).toHaveFocus();
    await user.click(within(adding).getByRole("button", { name: "Cancel" }));
    await choose(user, "Source a", "Change");
    const changing = await screen.findByRole("form", { name: "Change Source a" });
    await waitFor(() => expect(within(changing).getByLabelText("Name")).toHaveFocus());
  });

  test("a source's author is picked from a list of the person, colleagues and teams, and saved with the source", async () => {
    const user = userEvent.setup();
    const authors: S["WatchAuthorOption"][] = [
      { id: "p1", name: "Casey Example", kind: "you" },
      { id: "p2", name: "Robin Example", kind: "person" },
      { id: "t1", name: "Design team", kind: "team" },
    ];
    const { calls } = open([source("a", { connector: "folder", author: "p2", author_name: "Robin Example" })], {
      "GET watch/authors": () => authors,
      "GET settings": () => stored(items("folder")),
      "POST watch/sources/a": () => SAVED([{ id: "a" }], [{ id: "a" }]),
    });
    expect(within(await row("Source a")).getByText(/Written by Robin Example/)).toBeInTheDocument();
    await choose(user, "Source a", "Change");
    const form = await screen.findByRole("form", { name: "Change Source a" });
    const pick = await within(form).findByLabelText("Whose writing this is");
    expect(pick).toHaveValue("p2");
    expect(within(await snapshotOf(pick)).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Several people",
      "Casey Example (you)",
      "Robin Example",
      "Design team",
    ]);
    await user.selectOptions(pick, "p1");
    await waitFor(() => expect(within(form).getByLabelText("Folder")).toHaveValue("inbox"));
    await user.click(within(form).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(body(calls, "POST watch/sources/a")).toBeDefined());
    expect(body(calls, "POST watch/sources/a")).toMatchObject({ author: "p1" });
  });

  describe("which account a source reads", () => {
    const withAccounts = (accounts: string[]): S["WatchKindView"][] => [
      { ...kind("demo/mailbox", "A mailbox", "demo", [field("folder", "text")], "recent"), accounts },
    ];

    test("with several signed in, adding a source asks which account, and saves it", async () => {
      const user = userEvent.setup();
      const { calls } = open([], {
        "GET watch/kinds": () => withAccounts(["pat@example.com", "sam@example.com"]),
        "POST watch/sources": () => SAVED([], [{ id: "a" }]),
      }, { add: { plugin: "demo", n: 1 } });
      const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
      await continueAdd(user, form);
      const pick = await within(form).findByLabelText("Account to read");
      // The panel is settled once its fields are drawn and the cursor has landed inside it; the list is opened only after that.
      await waitFor(() => expect(within(form).getByLabelText("About folder")).toBeInTheDocument());
      await waitFor(() => expect(form).toContainElement(document.activeElement as HTMLElement));
      expect(within(await snapshotOf(pick)).getAllByRole("option").map((o) => o.textContent)).toEqual([
        "Choose an account",
        "pat@example.com",
        "sam@example.com",
      ]);
      const save = within(form).getByRole("button", { name: "Add connection" });
      expect(save).toBeDisabled(); // several accounts: one must be chosen
      await user.type(within(form).getByLabelText("About folder"), "INBOX");
      await user.selectOptions(pick, "sam@example.com");
      expect(save).toBeEnabled();
      await user.click(save);
      await waitFor(() => expect(body(calls, "POST watch/sources")).toBeDefined());
      expect(body(calls, "POST watch/sources")).toMatchObject({ connector: "demo/mailbox", account: "sam@example.com" });
    });

    test("with one signed in it is already chosen, and a source's own account is shown on its row and in Change", async () => {
      const user = userEvent.setup();
      const { calls } = open([source("a", { connector: "demo/mailbox", account: "sam@example.com" })], {
        "GET watch/kinds": () => withAccounts(["pat@example.com", "sam@example.com"]),
        "GET settings": () => stored(items("demo/mailbox")),
        "POST watch/sources/a": () => SAVED([{ id: "a" }], [{ id: "a" }]),
      });
      expect(within(await row("Source a")).getByText(/Reads sam@example.com/)).toBeInTheDocument();
      await choose(user, "Source a", "Change");
      const form = await screen.findByRole("form", { name: "Change Source a" });
      const pick = await within(form).findByLabelText("Account to read");
      expect(pick).toHaveValue("sam@example.com");
      await user.selectOptions(pick, "pat@example.com");
      await waitFor(() => expect(within(form).getByLabelText("About folder")).toBeInTheDocument());
      await user.click(within(form).getByRole("button", { name: "Save changes" }));
      await waitFor(() => expect(body(calls, "POST watch/sources/a")).toBeDefined());
      expect(body(calls, "POST watch/sources/a")).toMatchObject({ account: "pat@example.com" });
    });

    test("a kind with no accounts has no account list and sends none", async () => {
      const user = userEvent.setup();
      open([], { "GET watch/kinds": () => KINDS }, { add: { plugin: "other", n: 1 } });
      const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
      await continueAdd(user, form);
      await screen.findByLabelText("How often to read");
      expect(within(form).queryByLabelText("Account to read")).toBeNull();
    });
  });

  test("when the saved settings don't hold the source's own, only its name and schedule can change", async () => {
    const user = userEvent.setup();
    const { calls } = open([source("a", { connector: "folder" })], {
      "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
      "POST watch/sources/a": () => SAVED([{ id: "a" }], [{ id: "a" }]),
    });
    await choose(user, "Source a", "Change");
    const form = await screen.findByRole("form", { name: "Change Source a" });
    expect(within(form).queryByLabelText("Folder")).toBeNull();
    await user.selectOptions(within(form).getByLabelText("How often to read"), "60");
    await user.click(within(form).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(body(calls, "POST watch/sources/a")).toBeDefined());
    expect(body(calls, "POST watch/sources/a")).toEqual({ label: "Source a", every_minutes: 60, author: null, fingerprint: "fp-1" });
  });

  test("Turn off acts at once, reads back with Undo, and a source that is off offers Turn on", async () => {
    const user = userEvent.setup();
    const { calls } = open([source("a")], {
      "POST watch/sources/a": () => SAVED([{ id: "a" }], [{ id: "a" }]),
      "POST settings": () => ({ changes: [], fingerprint: "fp-3", needs_restart: false }),
    });
    await choose(user, "Source a", "Turn off");
    await waitFor(() => expect(body(calls, "POST watch/sources/a")).toEqual({ enabled: false, fingerprint: "fp-1" }));
    expect(await screen.findByText("Turned off Source a.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(body(calls, "POST settings")).toEqual({ changes: { "watch.sources": [{ id: "a" }] }, reset: [], fingerprint: "fp-2" }));
  });

  test("Turn on turns a source that is off back on", async () => {
    const user = userEvent.setup();
    const { calls } = open([source("a", { enabled: false })], { "POST watch/sources/a": () => SAVED([{ id: "a" }], [{ id: "a" }]) });
    await choose(user, "Source a", "Turn on");
    await waitFor(() => expect(body(calls, "POST watch/sources/a")).toEqual({ enabled: true, fingerprint: "fp-1" }));
    expect(await screen.findByText("Turned on Source a.")).toBeInTheDocument();
  });

  test("Remove acts at once with Undo, naming the source", async () => {
    const user = userEvent.setup();
    const { calls } = open([source("a")], {
      "POST watch/sources/a/remove": () => SAVED([{ id: "a" }], []),
      "POST settings": () => ({ changes: [], fingerprint: "fp-3", needs_restart: false }),
    });
    await choose(user, "Source a", "Remove");
    await waitFor(() => expect(body(calls, "POST watch/sources/a/remove")).toEqual({ fingerprint: "fp-1" }));
    expect(await screen.findByText("Removed Source a. What it already brought in stays.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
  });

  test("Remove on a mailbox names the sent mail that goes with it", async () => {
    const user = userEvent.setup();
    open([source("a"), source("b", { mailbox: "a" })], { "POST watch/sources/a/remove": () => SAVED([{ id: "a" }, { id: "b" }], []) });
    await choose(user, "Source a", "Remove");
    expect(await screen.findByText("Removed Source a and Source b. What they already brought in stays.")).toBeInTheDocument();
  });

  test("a mailbox's sent mail says whose sides and privacy it has, and offers neither to change", async () => {
    const user = userEvent.setup();
    open([source("a", { connector: "folder" }), source("b", { connector: "folder", mailbox: "a" })]);
    await choose(user, "Source b", "Change");
    const form = await screen.findByRole("form");
    expect(await within(form).findByText(/This is part of Source a\. Its sides, privacy and account are the ones Source a has\./)).toBeInTheDocument();
    expect(within(form).queryByLabelText("Privacy")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await choose(user, "Source a", "Change");
    expect(await within(await screen.findByRole("form")).findByLabelText("Privacy")).toBeInTheDocument();
  });

  test("Undo after Remove puts the source back as it was", async () => {
    const user = userEvent.setup();
    const { calls } = open([source("a")], {
      "POST watch/sources/a/remove": () => SAVED([{ id: "a", settings: { path: "a-folder" } }], []),
      "POST settings": () => ({ changes: [], fingerprint: "fp-3", needs_restart: false }),
    });
    await choose(user, "Source a", "Remove");
    await user.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() => {
      const saved = calls.filter((c) => c.route === "POST settings");
      expect(saved).toHaveLength(1);
      expect(JSON.stringify(saved[0]!.body)).toContain("a-folder");
    });
  });

  test("when removing deletes a saved sign-in at once, Remove asks first, says the sign-in is lost even if Undo restores the source, and removes nothing until it is confirmed", async () => {
    const user = userEvent.setup();
    const { calls } = open([source("a", { removal_deletes_sign_in: true })], {
      "POST watch/sources/a/remove": () => SAVED([{ id: "a" }], []),
    });
    await choose(user, "Source a", "Remove");
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/Its saved sign-in is deleted from this computer now\. Undo brings Source a back, but not the sign-in/)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
    expect(calls.some((c) => c.route === "POST watch/sources/a/remove")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(calls.some((c) => c.route === "POST watch/sources/a/remove")).toBe(false);
    await choose(user, "Source a", "Remove");
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Remove it and delete the sign-in" }));
    await waitFor(() => expect(body(calls, "POST watch/sources/a/remove")).toEqual({ fingerprint: "fp-1", delete_sign_in: true }));
  });

  test("the Remove question names Delete everything as the way to delete what was read, only where the app offers it (S-1853)", async () => {
    for (const local of [true, false]) {
      const user = userEvent.setup();
      open([source("a", { removal_deletes_sign_in: true })], { "GET setup": () => ({ local }) });
      await choose(user, "Source a", "Remove");
      const dialog = await screen.findByRole("dialog");
      expect(dialog).toHaveTextContent("what it already read stays in your work");
      if (local) expect(dialog).toHaveTextContent("To delete what it read, use Delete everything in Settings, Advanced: it deletes all your work in the app, not only this.");
      else expect(dialog).not.toHaveTextContent("Delete everything");
      cleanup();
    }
  });

  test("a screen that was out of date: the server refuses, the question opens with the cursor on Cancel, its button sends the yes, and Cancel sends nothing more", async () => {
    const user = userEvent.setup();
    const { calls } = open([source("a", { removal_deletes_sign_in: false })], {
      "POST watch/sources/a/remove": (sent) =>
        (sent as { delete_sign_in?: boolean }).delete_sign_in
          ? SAVED([{ id: "a" }], [])
          : new Refuse(428, "Removing this deletes its saved sign-in from this computer now."),
    });
    await choose(user, "Source a", "Remove");
    let dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/Its saved sign-in is deleted from this computer now\. Undo brings Source a back, but not the sign-in/)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
    expect(screen.queryByText(/Removing this deletes its saved sign-in/)).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(calls.filter((c) => c.route === "POST watch/sources/a/remove")).toHaveLength(1);
    await choose(user, "Source a", "Remove");
    dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Remove it and delete the sign-in" }));
    await waitFor(() => expect(calls.filter((c) => c.route === "POST watch/sources/a/remove").at(-1)?.body).toEqual({ fingerprint: "fp-1", delete_sign_in: true }));
  });

  test("with nothing saved to lose, even with no grace period, Remove acts at once with Undo and asks nothing", async () => {
    const user = userEvent.setup();
    const { calls } = open([source("a", { removal_deletes_sign_in: false })], {
      "GET settings": () => ({ ...stored([{ id: "a", settings: { path: "a-folder" } }]), kept_secrets_undo_minutes: 0 }),
      "POST watch/sources/a/remove": () => SAVED([{ id: "a" }], []),
    });
    await choose(user, "Source a", "Remove");
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(body(calls, "POST watch/sources/a/remove")).toEqual({ fingerprint: "fp-1" }));
    expect(await screen.findByRole("button", { name: "Undo" })).toBeInTheDocument();
  });

  test("Remove says when the password kept for the source is deleted from this computer, once Undo can't need it", async () => {
    const user = userEvent.setup();
    open([source("a")], {
      "POST watch/sources/a/remove": () => ({ ...SAVED([{ id: "a" }], []), kept_secrets_going: 1, kept_secrets_undo_minutes: 10 }),
    });
    await choose(user, "Source a", "Remove");
    expect(await screen.findByText(/Removed Source a\. What it already brought in stays\. Its saved password or key is deleted from this computer in 10 minutes; Undo until then brings it back\./)).toBeInTheDocument();
  });

  test("Remove with no wait says the saved password or key was deleted", async () => {
    const user = userEvent.setup();
    open([source("a")], {
      "POST watch/sources/a/remove": () => ({ ...SAVED([{ id: "a" }], []), kept_secrets_going: 2, kept_secrets_undo_minutes: 0 }),
    });
    await choose(user, "Source a", "Remove");
    expect(await screen.findByText(/Removed Source a\. What it already brought in stays\. Its 2 saved passwords or keys were deleted from this computer\./)).toBeInTheDocument();
  });

  test("a refusal is said in a toast, and the source stays as it was", async () => {
    const user = userEvent.setup();
    open([source("a")], { "POST watch/sources/a/remove": () => new Refuse(409, "The settings changed. Try again.") });
    await choose(user, "Source a", "Remove");
    expect(await screen.findByText("That didn't work. The settings changed. Try again.")).toBeInTheDocument();
    expect(await row("Source a")).toBeInTheDocument();
  });
});

describe("a secret setting typed on the screen", () => {
  const post = (calls: ReturnType<typeof fakeApi>, route: string) => calls.find((c) => c.route === route)?.body;
  const MAIL = kind("demo/mailbox", "A mailbox", "demo", [
    field("host", "text"),
    field("password", "text", { secret: true, description: "Where the password is kept, as a reference." }),
  ]);
  const routes = (local = true, mine: Source[] = []) => ({
    "GET watch/kinds": () => [MAIL],
    "GET setup": () => ({ steps: [], finished: true, local, walkthrough: {} }),
    "GET settings": () =>
      stored(mine.map((s) => ({ id: s.id, settings: { host: "mail.example.com", password: "file:/home/me/.cockpit/keys/source-a-password" } }))),
    "POST watch/sources": () => SAVED([], [{ id: "work-mail" }]),
    "POST watch/sources/a": () => SAVED([], [{ id: "a" }]),
  });

  test("on a local app it is a password box, and what is typed goes apart from the settings", async () => {
    const user = userEvent.setup();
    const calls = open([], routes()).calls;
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /^A mailbox/ }));
    await continueAdd(user);
    await user.type(screen.getByLabelText("Name"), "Work mail");
    await user.type(screen.getByLabelText("About host"), "mail.example.com");
    const box = await screen.findByLabelText("Where the password is kept, as a reference.");
    expect(box).toHaveAttribute("type", "password");
    expect(screen.getByText(/Type or paste it\./)).toBeInTheDocument();
    await user.type(box, "typed-value");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    await waitFor(() => expect(post(calls, "POST watch/sources")).toBeDefined());
    expect(post(calls, "POST watch/sources")).toMatchObject({
      settings: { host: "mail.example.com" },
      secrets: { password: "typed-value" },
    });
    expect(JSON.stringify(post(calls, "POST watch/sources"))).not.toContain('"password":"file');
  });

  test("a form for a new connection doesn't offer to keep a secret somewhere else: it is typed or pasted", async () => {
    const user = userEvent.setup();
    const calls = open([], routes()).calls;
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /^A mailbox/ }));
    await continueAdd(user);
    await user.type(await screen.findByLabelText("Where the password is kept, as a reference."), "typed-here");
    expect(screen.queryByRole("button", { name: "Name where it is kept" })).toBeNull();
    await user.type(screen.getByLabelText("About host"), "mail.example.com");
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    await waitFor(() => expect(post(calls, "POST watch/sources")).toBeDefined());
    const sent = post(calls, "POST watch/sources") as { settings: unknown; secrets: unknown };
    expect(sent.settings).toEqual({ host: "mail.example.com" });
    expect(sent.secrets).toEqual({ password: "typed-here" });
  });

  test("a secret the app keeps shows Kept on this computer, and Replace takes a new one", async () => {
    const user = userEvent.setup();
    const mine = source("a", { connector: "demo/mailbox", secrets: [{ field: "password", where: "kept", name: null }] });
    const calls = open([mine], routes(true, [mine])).calls;
    await choose(user, "Source a", "Change");
    const form = await screen.findByRole("form", { name: /Change/ });
    expect(await within(form).findByText("Kept on this computer")).toBeInTheDocument();
    expect(within(form).queryByLabelText("Where the password is kept, as a reference.")).toBeNull();
    await user.click(within(form).getByRole("button", { name: "Replace Where the password is kept, as a reference." }));
    await user.type(within(form).getByLabelText("Where the password is kept, as a reference."), "new-value");
    await user.click(within(form).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(post(calls, "POST watch/sources/a")).toBeDefined());
    const sent = post(calls, "POST watch/sources/a") as { settings: Record<string, unknown>; secrets: unknown };
    expect(sent.secrets).toEqual({ password: "new-value" });
    expect(sent.settings).not.toHaveProperty("password");
  });

  test("a secret read from a named place says where, never its value, and keeping the current one sends nothing new", async () => {
    const user = userEvent.setup();
    const mine = source("a", { connector: "demo/mailbox", secrets: [{ field: "password", where: "env", name: "MAIL_PASSWORD" }] });
    const calls = open([mine], routes(true, [mine])).calls;
    await choose(user, "Source a", "Change");
    const form = await screen.findByRole("form", { name: /Change/ });
    expect(await within(form).findByText("Stored in the setting named MAIL_PASSWORD")).toBeInTheDocument();
    await user.click(within(form).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(post(calls, "POST watch/sources/a")).toBeDefined());
    expect(post(calls, "POST watch/sources/a")).not.toHaveProperty("secrets");
  });

  test("a calendar's private address is a password box beside the file choice, and what is typed goes apart from the settings", async () => {
    const user = userEvent.setup();
    const CALENDAR = kind("calendar", "A calendar", null, [
      field("address", "text", { secret: true, description: "Calendar link" }),
      field("file", "text", { picker: "file", file_types: [".ics"], description: "A calendar file on this computer." }),
    ]);
    const address = "https" + "://calendar.example.com/private/token-9.ics";
    const calls = open([], { ...routes(), "GET watch/kinds": () => [CALENDAR] }).calls;
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await continueAdd(user);
    const box = await screen.findByLabelText("Calendar link");
    expect(box).toHaveAttribute("type", "password");
    await user.type(box, address);
    await user.click(screen.getByRole("button", { name: "Add connection" }));
    await waitFor(() => expect(post(calls, "POST watch/sources")).toBeDefined());
    const sent = post(calls, "POST watch/sources") as { settings: Record<string, unknown>; secrets: Record<string, string> };
    expect(sent.secrets).toEqual({ address });
    expect(sent.settings).not.toHaveProperty("address");
    expect(JSON.stringify(sent.settings)).not.toContain(address);
  });

  test("on a hosted app only the box for where it is kept is offered", async () => {
    const user = userEvent.setup();
    open([], routes(false));
    await user.click(await screen.findByRole("button", { name: "Add mail, calendar or folder" }));
    await user.click(await screen.findByRole("radio", { name: /^A mailbox/ }));
    await continueAdd(user);
    const box = await screen.findByLabelText("Where the password is kept, as a reference.");
    await waitFor(() => expect(box).toHaveAttribute("type", "text"));
    expect(screen.getByText(/Enter the name of the environment variable storing this secret/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Name where it is kept" })).toBeNull();
  });
});

test("a count that is zero is never said: a read that found nothing has no item count, and the counts of a read leave out the zeros", async () => {
  open([
    source("a", { items: 0, last: run({ new: 0, changed: 3, removed: 0 }) }),
    source("b", { items: 5, last: run({ new: 0, changed: 0, removed: 2 }) }),
  ]);
  const a = await row("Source a");
  expect(a).toHaveTextContent("A folder");
  expect(a).not.toHaveTextContent(/\b0 items?\b/);
  expect(a).toHaveTextContent("3 changed");
  expect(a).not.toHaveTextContent(/\b0 (new|removed)\b/);
  const b = await row("Source b");
  expect(b).toHaveTextContent("5 items");
  expect(b).toHaveTextContent("2 removed");
  expect(b).not.toHaveTextContent(/\b0 (new|changed)\b/);
});

// ---- the sent folder, offered as a second source (design 6.33) ----------------------------------------------------

const mailbox = (extra: Partial<Source> = {}) => source("work-mail", { connector: "mailbox", connector_label: "A mail folder (IMAP)", reads: ["mail"], ...extra });
const folders = (extra: Partial<S["MailFoldersView"]> = {}): S["MailFoldersView"] => ({ folders: ["INBOX", "Sent Items", "Drafts"], sent: "Sent Items", taken: ["INBOX"], listed: true, ...extra });

test("a mailbox offers the folder its server marks as sent, picked already, with one button to read it too", async () => {
  const user = userEvent.setup();
  const { calls } = open([mailbox()], {
    "GET watch/work-mail/folders": () => folders(),
    "POST watch/work-mail/sent-folder": () => SAVED([], []),
  });
  const item = await row("Source work-mail");
  const list = await within(item).findByRole("combobox", { name: "Folder of the mail you sent" });
  expect(list).toHaveValue("Sent Items");
  expect(within(await snapshotOf(list)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Sent Items", "Drafts"]); // INBOX is read already
  expect(item).toHaveTextContent("Also read the mail you sent, so promises you make are noticed.");
  await user.click(within(item).getByRole("button", { name: "Read it too" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST watch/work-mail/sent-folder")?.body).toMatchObject({ folder: "Sent Items", label: "Source work-mail, sent" }));
});

test("when the server marks no sent folder the person picks, and the button waits for the pick", async () => {
  const user = userEvent.setup();
  open([mailbox()], { "GET watch/work-mail/folders": () => folders({ sent: null }) });
  const item = await row("Source work-mail");
  const list = await within(item).findByRole("combobox", { name: "Folder of the mail you sent" });
  expect(list).toHaveValue("");
  expect(within(item).getByRole("button", { name: "Read it too" })).toBeDisabled();
  await user.selectOptions(list, "Drafts");
  expect(within(item).getByRole("button", { name: "Read it too" })).toBeEnabled();
});

test("nothing is offered once the sent folder is read, for another kind of source, or while the mailbox can't be read", async () => {
  open([mailbox(), source("a"), mailbox({ id: "broken", label: "Broken", problem: "It can't be read: refused." })], {
    "GET watch/work-mail/folders": () => folders({ taken: ["INBOX", "Sent Items"] }),
  });
  await row("Source work-mail");
  await waitFor(() => expect(document.querySelector("[data-sent-offer]")).toBeNull());
  expect(screen.queryByRole("button", { name: "Read it too" })).toBeNull();
});

// ---- a pointer to Quick links, and a connection whose add-on is missing (design 7.9) --------------------------------------

test("Connections has one line pointing to Quick links, and a plain click opens it inside the app", async () => {
  const user = userEvent.setup();
  const onOpenLinks = vi.fn();
  open([source("a")], {}, { onOpenLinks });
  const line = (await screen.findByText(/Sites you only open yourself are not connections/)) as HTMLElement;
  expect(line).toHaveTextContent("Put those under Quick links.");
  const link = within(line).getByRole("link", { name: "Open Quick links" });
  expect(link.getAttribute("href")).toMatch(/#settings\/links$/);
  await user.click(link);
  expect(onOpenLinks).toHaveBeenCalledTimes(1);
});

const NOTHING_ADDED = {
  adds: { item_types: [], screens: 0, today: 0, ai_work: 0, actions: 0, setup_steps: 0, sources: 0 },
  reaches: { sign_ins: [], hosts: [], programs: [], keys: 0 },
  keeps: "open" as const,
};

const listed = (extra: Partial<S["PackView"]> = {}): S["PackView"] => ({
  id: "gone",
  name: "Calendar add-on",
  summary: "Reads a calendar",
  publisher: "A publisher",
  maintainers: false,
  updated: "2026-09-01",
  version: "1.0.0",
  price: { model: "free", amount: null, currency: "USD", period: null, note: "" },
  homepage: null,
  homepage_domain: null,
  install: "install it",
  compatible: null,
  installed_version: null,
  removable: false,
  enabled: false,
  installable: true,
  feed: "packs.example.com",
  what: NOTHING_ADDED,
  costs: [],
  ...extra,
});

const packs = (extra: Partial<S["PacksView"]> = {}): S["PacksView"] => ({ enabled: true, feeds: [], available: [], installed: [], ...extra });

const missing = source("m", { connector: "gone/calendar", connector_label: "", label: "Work calendar" });

test("a connection whose add-on isn't installed names the add-on in plain words and offers Install it on its row", async () => {
  const user = userEvent.setup();
  let installed = false;
  const { calls } = open([missing], {
    "GET packs": () => packs({ available: [listed()] }),
    "GET status": () => ({ can_restart: true }),
    "POST packs/gone/install": () => {
      installed = true;
      return { name: "gone", version: "1.0.0", needs_restart: true, libraries: [] };
    },
  });
  const item = await row("Work calendar");
  expect(await within(item).findByText("Calendar add-on isn't installed, so this connection can't be read.")).toBeInTheDocument();
  expect(item).not.toHaveTextContent("gone/calendar");
  await user.click(within(item).getByRole("button", { name: "Install Calendar add-on" }));
  await user.click(within(await screen.findByRole("dialog", { name: /^Before you add/ })).getByRole("button", { name: "Add" }));
  await waitFor(() => expect(installed).toBe(true));
  expect(calls.filter((c) => c.route === "POST packs/gone/install")).toHaveLength(1);
  // Installed, it waits for a restart the person chooses: the row says so with Restart now, and never restarts by itself.
  expect(await within(item).findByText("Calendar add-on is installed. Restart the app to read this connection again.")).toBeInTheDocument();
  expect(within(item).getByRole("button", { name: "Restart now" })).toBeInTheDocument();
  expect(within(item).queryByRole("button", { name: /^Install/ })).toBeNull();
  expect(calls.filter((c) => c.route === "POST restart")).toHaveLength(0);
});

test("an add-on that is installed and waits for a restart shows Restart now on the row, not Install it", async () => {
  open([missing], {
    "GET packs": () =>
      packs({
        available: [listed({ installed_version: "1.0.0", enabled: true })],
        installed: [{ name: "gone", version: "1.0.0", description: "", enabled: true, state: "off", reason: null, what: NOTHING_ADDED, removable: true }],
      }),
    "GET status": () => ({ can_restart: true }),
  });
  const item = await row("Work calendar");
  expect(await within(item).findByText("Calendar add-on is installed. Restart the app to read this connection again.")).toBeInTheDocument();
  expect(await within(item).findByRole("button", { name: "Restart now" })).toBeInTheDocument();
  expect(within(item).queryByRole("button", { name: /^Install/ })).toBeNull();
});

test("an add-on that is installed but off, or that no catalog lists, points to Add-ons instead of installing", async () => {
  const user = userEvent.setup();
  const onOpenAddons = vi.fn();
  open(
    [missing, source("n", { connector: "unlisted/feed", connector_label: "", label: "Other feed" })],
    {
      "GET packs": () =>
        packs({
          available: [listed({ installed_version: "1.0.0" })],
          installed: [{ name: "gone", version: "1.0.0", description: "", enabled: false, state: "off", reason: null, what: NOTHING_ADDED, removable: true }],
        }),
    },
    { onOpenAddons },
  );
  const off = await row("Work calendar");
  expect(await within(off).findByText("Calendar add-on is installed but turned off. Turn it on under Add-ons.")).toBeInTheDocument();
  const unlisted = await row("Other feed");
  // No catalog names it, so its name is the add-on's own, made readable.
  expect(await within(unlisted).findByText("Unlisted isn't installed. Find it under Add-ons.")).toBeInTheDocument();
  await user.click(within(unlisted).getByRole("button", { name: "Open Add-ons" }));
  expect(onOpenAddons).toHaveBeenCalledTimes(1);
  expect(within(unlisted).queryByRole("button", { name: /^Install/ })).toBeNull();
});

test("a connection the app itself reads has no add-on line", async () => {
  open([source("a", { connector: "folder", connector_label: "A folder" }), source("b", { connector: "folder", connector_label: "" })]);
  await row("Source a");
  await row("Source b");
  expect(screen.queryByText(/isn't installed/)).toBeNull();
});

test("a source reads through its add-on's sign-in: signed out of every one of them it says it is not read, and signed in to one it reads", () => {
  const signIn = (name: string, status: S["SignInView"]["status"]) => ({ name, label: `Service ${name}`, status }) as S["SignInView"];
  expect(signedOutOf({ connector: "pack/inbox", account: null }, [signIn("pack/account", "signed_out")])).toBe("Service pack/account");
  expect(signedOutOf({ connector: "pack/inbox", account: null }, [signIn("pack/account", "expired")])).toBe("Service pack/account");
  expect(signedOutOf({ connector: "pack/inbox", account: null }, [signIn("pack/a", "signed_out"), signIn("pack/b", "signed_in")])).toBeNull();
  // A connection of the app's own, or of an add-on with no sign-in, is never held back by one.
  // A source that names its sign-in is told from that one alone.
  expect(signedOutOf({ connector: "pack/inbox", account: null, sign_in: "pack/a" }, [signIn("pack/a", "signed_out"), signIn("pack/b", "signed_in")])).toBe("Service pack/a");
  expect(signedOutOf({ connector: "folder", account: null }, [signIn("pack/account", "signed_out")])).toBeNull();
  expect(signedOutOf({ connector: "other/inbox", account: null }, [signIn("pack/account", "signed_out")])).toBeNull();
  expect(signedOutOf({ connector: "pack/inbox", account: null }, undefined)).toBeNull();
});

describe("several accounts", () => {
  const ALEX = "alex@example.com";
  const BLAKE = "blake@example.com";
  const CASEY = "casey@example.com";
  const mailSource = (id: string, account: string, extra: Partial<Source> = {}) =>
    source(id, { label: `Inbox, ${account}`, connector: "pack/inbox", connector_label: "Mail", account, account_state: "signed_in", reads: ["mail"], ...extra });
  const signIn = (accounts: Array<{ address: string; status: "signed_in" | "expired" }>): S["SignInView"] =>
    ({
      name: "pack/account",
      label: "Pack mail",
      status: "signed_in",
      ready: true,
      several: true,
      accounts: accounts.map((a, n) => ({ key: `k${n}`, address: a.address, status: a.status, missing: [], acting: false })),
      callback: "http://127.0.0.1/api/sign-ins/callback",
      allows: [],
    }) as unknown as S["SignInView"];
  const openAccounts = (sources: Source[]) =>
    open(sources, { "GET sign-ins": () => [signIn([{ address: ALEX, status: "signed_in" }, { address: BLAKE, status: "expired" }, { address: CASEY, status: "signed_in" }])] });

  test("every control on every connection has a name no other connection's control shares, so a screen reader can tell them apart (S-0126)", async () => {
    const refused = run({ outcome: "failed", error_kind: "auth", started_at: "2026-03-04T11:00:00+00:00" });
    openAccounts([
      mailSource("a1", ALEX),
      mailSource("a2", ALEX, { label: `Calendar, ${ALEX}`, reads: ["calendar"] }),
      mailSource("b1", BLAKE, { last: refused, account_state: "expired", problem: "The service asked to sign in again." }),
      mailSource("b2", BLAKE, { label: `Calendar, ${BLAKE}`, reads: ["calendar"], last: refused, account_state: "expired" }),
      mailSource("c1", CASEY),
      mailSource("c2", CASEY, { label: `Calendar, ${CASEY}`, reads: ["calendar"] }),
      source("f1"),
      source("f2"),
    ]);
    await row("Source f2");
    await screen.findAllByRole("region", { name: new RegExp(`^${ALEX}|^${BLAKE}|^${CASEY}`) });
    const list = screen.getByRole("list", { name: "Connections" });
    const names = within(list)
      .getAllByRole("button")
      .map((b) => (b.getAttribute("aria-label") ?? b.textContent ?? "").trim());
    expect(names.length).toBeGreaterThan(8);
    const repeated = names.filter((n, i) => names.indexOf(n) !== i);
    expect(repeated).toEqual([]);
    // Each connection's own menu button names that connection.
    for (const label of [`Inbox, ${ALEX}`, `Calendar, ${ALEX}`, `Inbox, ${BLAKE}`, `Calendar, ${CASEY}`, "Source f1", "Source f2"]) {
      expect(names).toContain(`More actions for ${label}`);
    }
  });

  test("one account that has to sign in is one card naming it with Sign in again, and its rows say so, not Failed or Read", async () => {
    const refused = run({ outcome: "failed", error_kind: "auth", started_at: "2026-03-04T11:00:00+00:00" });
    openAccounts([
      mailSource("a", ALEX),
      mailSource("b1", BLAKE, { last: refused, account_state: "expired", problem: "The service asked to sign in again." }),
      mailSource("b2", BLAKE, { label: `Calendar, ${BLAKE}`, reads: ["calendar"], last: refused, account_state: "expired", problem: "The service asked to sign in again." }),
      mailSource("b3", BLAKE, { label: `Sent mail, ${BLAKE}`, author: "PER-1", last: run(), account_state: "expired" }),
      mailSource("c", CASEY),
    ]);
    const cards = await screen.findAllByRole("region", { name: new RegExp(`^${ALEX}|^${BLAKE}|^${CASEY}`) });
    // One card for each account, the one that needs the person first.
    expect(cards.map((c) => c.getAttribute("data-connection-card"))).toEqual([BLAKE, ALEX, CASEY]);
    const card = cards[0];
    expect(card).toHaveAttribute("data-need", "again");
    // The card: its name, its state in words with the time it was last read, and the one button that fixes it.
    expect(within(card).getByRole("heading", { name: BLAKE })).toBeInTheDocument();
    expect(within(card).getAllByText(/Needs sign-in since/).length).toBeGreaterThan(0);
    expect(within(card).getByRole("button", { name: `Sign in again as ${BLAKE}` })).toBeInTheDocument();
    expect(within(card).getAllByRole("listitem")).toHaveLength(3);
    // The rows of that account say what they need, never a green Read (the third's own last read was fine) and never a wall of problems.
    for (const label of [`Inbox, ${BLAKE}`, `Calendar, ${BLAKE}`, `Sent mail, ${BLAKE}`]) {
      const item = await row(label);
      expect(item.querySelector("[data-state-mark]")).toHaveTextContent(/^Not read (since |yet)/);
      expect(item.querySelector("[data-state-mark]")).not.toHaveTextContent(/^Read /);
      expect(within(item).queryByText("Failed")).toBeNull();
      expect(item.querySelector(".problem-note")).toBeNull();
    }
    // The healthy accounts are read, and each row names its own account.
    expect((await row(`Inbox, ${ALEX}`)).querySelector("[data-state-mark]")).toHaveTextContent(/^Read /);
    expect((await row(`Inbox, ${CASEY}`)).querySelector("[data-state-mark]")).toHaveTextContent(/^Read /);
  });

  test("the mail the person deleted is named Deleted mail and says what it is read for, for an add-on's account and a plain mailbox (S-2793)", async () => {
    const box = (id: string, extra: Partial<Source> = {}) => source(id, { label: "Home mail", connector: "mailbox", connector_label: "A mailbox", reads: ["mail"], ...extra });
    openAccounts([
      mailSource("a", ALEX),
      mailSource("a2", ALEX, { label: `Deleted, ${ALEX}`, role: "deleted" }),
      box("m"),
      box("m2", { label: "Home mail, deleted", mailbox: "m", role: "deleted" }),
    ]);
    for (const id of ["a2", "m2"]) {
      await waitFor(() => expect(document.querySelector(`[data-source-row="${id}"]`)).not.toBeNull());
      const item = document.querySelector<HTMLElement>(`[data-source-row="${id}"]`)!;
      expect(within(item).getByText("Deleted mail")).toBeInTheDocument();
      expect(item).toHaveTextContent("Mail you deleted, read for dates and to learn what you ignore, never for to-dos");
      expect(within(item).queryByText("Inbox")).toBeNull();
    }
  });

  test("no account shows two rows with the same name (S-2793)", async () => {
    openAccounts([
      mailSource("a", ALEX),
      mailSource("b", ALEX, { label: "Projects folder" }),
      mailSource("c1", ALEX, { label: "Calendar", reads: ["calendar"] }),
      mailSource("c2", ALEX, { label: "Calendar", reads: ["calendar"] }),
    ]);
    const card = await screen.findByRole("region", { name: new RegExp(`^${ALEX}`) });
    const names = [...card.querySelectorAll("[data-source-row] [data-part-name]")].map((el) => el.textContent);
    expect(names).toEqual([`Inbox, ${ALEX}`, "Projects folder", "Calendar 1", "Calendar 2"]);
  });

  test("a source with no account that the service refused says why in its own row, since no account card tells it", async () => {
    const refused = run({ outcome: "failed", error_kind: "auth", started_at: "2026-03-04T11:00:00+00:00" });
    open([source("plain", { label: "Plain mailbox", connector: "mailbox", last: refused, problem: "The service refused the password." })]);
    const item = await row("Plain mailbox");
    expect(item.querySelector(".problem-note")).toHaveTextContent("The service refused the password.");
  });

  test("an account that is signed out says it is not being read, and nothing says Read for it", async () => {
    openAccounts([mailSource("a", ALEX, { account_state: "signed_out" }), mailSource("c", CASEY)]);
    const card = await screen.findByRole("region", { name: ALEX });
    expect(card).toHaveAttribute("data-need", "signed_out");
    expect(card).toHaveTextContent(/Signed out since/);
    const item = await row(`Inbox, ${ALEX}`);
    expect(item.querySelector("[data-state-mark]")).toHaveTextContent(/^Not read /);
    expect(item.querySelector("[data-state-mark]")).not.toHaveTextContent(/^Read /);
    expect(item).toHaveTextContent(`Not read until you sign in to ${ALEX}`);
  });

  test("with every account signed in there is no line asking for a sign-in", async () => {
    openAccounts([mailSource("a", ALEX), mailSource("c", CASEY)]);
    await row(`Inbox, ${ALEX}`);
    expect(document.querySelector("[data-need]")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Sign in again as / })).toBeNull();
  });

  test("a connection's change form lists the sides it serves, and a tick is saved at once as its sides", async () => {
    const user = userEvent.setup();
    const sides = [{ project: "PRJ-2", kind: "business", name: "Harborview Community Support Partnership Incorporated" }];
    const saved: unknown[] = [];
    const item = mailSource("a", ALEX, { connector: "demo/mailbox" });
    open(
      [item],
      {
        "GET setup/business": () => ({ business: true, name: sides[0].name, personal: "PRJ-1", sides, chosen: null }),
        "GET settings": () => ({ fingerprint: "fp-1", items: [field("watch.sources", "other", { value: [{ id: "a", settings: {}, sides: [] }], editable: false, default: [] })] }),
        "POST settings": (body) => {
          saved.push(body);
          return { changes: [], fingerprint: "fp-2", needs_restart: false };
        },
      },
    );
    await choose(user, `Inbox, ${ALEX}`, "Change");
    const group = await screen.findByRole("group", { name: `Inbox, ${ALEX}: who is it for?` });
    expect(within(group).getByRole("checkbox", { name: "Personal" })).not.toBeChecked();
    await user.click(within(group).getByRole("checkbox", { name: sides[0].name }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect((saved[0] as { changes: Record<string, Array<{ sides: string[] }>> }).changes["watch.sources"][0].sides).toEqual(["PRJ-2"]);
  });
});

test("a folder with no new file for a while says so with the date and never says nothing is new", async () => {
  open([source("quiet", { last: run(), quiet_since: "2026-09-01T09:00:00Z" })]);
  const quiet = await row("Source quiet");
  expect(quiet).toHaveTextContent("No new files since");
  expect(quiet).toHaveTextContent("Whether it is still syncing can't be seen from here");
  expect(quiet).not.toHaveTextContent("Nothing new");
});

test("a folder that changed lately, or says nothing about its age, keeps Nothing new", async () => {
  open([source("fresh", { last: run() })]);
  expect(await row("Source fresh")).toHaveTextContent("Nothing new");
});

const reach = (days: number) => ({ days, count: 12, estimate_usd: 0.4, unpriced: 0, held: 0, reaches: true, capped: false, estimate: false, unknown: false, most_items: 0 });

test("sent here for older mail that waits, the account's details open with the choice in view and the cursor on its list, and no other's (S-3200)", async () => {
  const mail = (id: string, address: string, extra: Partial<Source> = {}) => source(id, { account: address, account_state: "signed_in", reads: ["mail"], label: `Mail ${id}`, ...extra });
  revealOrKeep("older_mail", "blake@example.com");
  const { calls } = open([mail("a", "alex@example.com"), mail("b", "blake@example.com"), mail("b2", "blake@example.com", { role: "sent", older_waits: true })], {
    "GET watch/b2/full-read": () => ({ answered: null, options: [reach(7), reach(14)] }),
  });
  const list = await screen.findByRole("combobox", { name: "Read in full from: blake@example.com" });
  await waitFor(() => expect(list).toHaveFocus());
  expect(screen.getByText("Older sent mail: read how far back?")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Hide details for blake@example.com" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Show details for alex@example.com" })).toBeInTheDocument();
  // Only the answer starts a read: getting here asked for the counts and nothing else.
  expect(calls.filter((c) => c.route.startsWith("POST"))).toEqual([]);
});
