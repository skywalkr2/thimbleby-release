import { clockTime, wallWhen } from "../lib/dates";
import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { focusManager } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { useEffect } from "react";
import type { S } from "../lib/api";
import { ConnectionProvider } from "../lib/connection";
import { RestartProvider } from "../lib/restart";
import { requestHandIn } from "../lib/open-hand-in";
import { announceSignIn } from "../lib/sign-in-window";
import { useToasts } from "../lib/toasts";
import { App } from "../App";
import { person } from "../lib/records-fixtures";
import { Refuse, fakeApi, rcFixture, renderApp, setupStep as step, setupView, statusFixture, snapshotOf, optionsOf, inHours, wholeText } from "../test-utils";

const RETRY = inHours(2);
import { Walkthrough } from "./Walkthrough";
import en from "../wording/en.json";
import { OptionalExtras } from "./OptionalExtras";

// The walkthrough's longer journeys click through several screens; on a slow runner they take longer than the
// default limit, so the file allows each test a limit that fits the work (the waits inside still wait for the screen).
vi.setConfig({ testTimeout: 20_000 });

/** The time zone the computer running the app reports: these tests describe a computer on UTC (the zone their workspace
 * holds), whatever the zone of the machine running them; a test of another computer sets its own. */
const realResolvedOptions = Intl.DateTimeFormat.prototype.resolvedOptions;
function computerZone(zone: string) {
  const real = realResolvedOptions;
  vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockImplementation(function (this: Intl.DateTimeFormat) {
    return { ...real.call(this), timeZone: zone };
  });
}
beforeEach(() => computerZone("UTC"));
afterEach(() => vi.restoreAllMocks());

/** Made-up addresses are built from this, so no address is written out whole. */
const WEB = "http" + "://";

const CORE = ["workspace", "work", "ai", "mail", "backup", "people", "template", "first_note", "addons"];
const SETTINGS = [
  {
    key: "ai.budgets.confirm_above_usd",
    file: "ai",
    group: "ai.budgets",
    description: "Ask for a go above this.",
    type: "number",
    options: [],
    value: 0.1,
    default: 0.1,
    source: "default",
    locked: false,
    basic: true,
    editable: true,
  },
  {
    key: "ai.budgets.per_day_usd",
    file: "ai",
    group: "ai.budgets",
    description: "Stop for the day above this.",
    type: "number",
    options: [],
    value: 2,
    default: 2,
    source: "default",
    locked: false,
    basic: true,
    editable: true,
  },
  {
    key: "workspace.name",
    file: "workspace",
    group: "workspace",
    description: "The workspace's name.",
    type: "text",
    options: [],
    value: "Workspace",
    default: "Workspace",
    source: "default",
    locked: false,
    basic: true,
    editable: true,
  },
  {
    key: "workspace.assistant_name",
    file: "workspace",
    group: "workspace",
    description: "The assistant's name.",
    type: "text",
    options: [],
    value: "Reginald",
    default: "Reginald",
    source: "default",
    locked: false,
    basic: true,
    editable: true,
  },
  {
    key: "workspace.user.timezone",
    file: "workspace",
    group: "workspace",
    description: "Your time zone.",
    type: "text",
    options: [],
    value: "UTC",
    default: "UTC",
    source: "default",
    locked: false,
    basic: true,
    editable: true,
  },
] as S["SettingItem"][];

/** The ids and names the work tests use; the names are made up and kept apart from the code that handles them. */
const PERSONAL = "PRJ-1";
const [EMPLOYER, SHOP, STUDIO] = ["Employer Example", "Shop Example", "Studio Example"];
const WORKS_ON = ["First thing", "Second thing", "Third thing"];
const side = (project: string, kind: "job" | "business", name: string, removable = false): S["SideView"] => ({ project, kind, name, removable, filed: 0 });
const stateWith = (sides: S["SideView"][], chosen: "me" | "work" | null = "work"): S["BusinessState"] => ({
  business: sides.length > 0,
  name: sides[0]?.name ?? null,
  personal: PERSONAL,
  sides,
  unassigned: false,
  chosen,
});

const NOTHING = { adds: { item_types: [], screens: 0, today: 0, ai_work: 0, actions: 0, setup_steps: 0, sources: 2 } };
const what = (over: Partial<S["PackSummary"]> = {}): S["PackSummary"] => ({
  ...NOTHING,
  reaches: { sign_ins: ["account"], hosts: ["api.service.example.com"], programs: [], keys: 0 },
  keeps: "internal",
  reads: ["mail", "calendar"],
  ...over,
});

const available = (id: string, over: Partial<S["PackView"]> = {}): S["PackView"] => ({
  id,
  name: `Service ${id}`,
  summary: `Reads from service ${id}.`,
  publisher: "Example",
  maintainers: true,
  updated: "",
  version: "1.0.0",
  price: { model: "free", amount: null, currency: "USD", period: null, note: "" },
  homepage: null,
  homepage_domain: null,
  install: "",
  compatible: true,
  installed_version: null,
  enabled: false,
  what: what(),
  costs: [],
  feed: "catalog.example.com",
  installable: true,
  removable: false,
  ...over,
});

const installedPack = (name: string, over: Partial<S["InstalledPackView"]> = {}): S["InstalledPackView"] => ({
  name,
  version: "1.0.0",
  description: `Reads from service ${name}.`,
  enabled: false,
  state: "off",
  reason: null,
  what: what(),
  removable: true,
  ...over,
});

const signIn = (name: string, over: Partial<S["SignInView"]> = {}): S["SignInView"] =>
  ({
    name,
    label: "The account",
    status: "signed_out",
    ready: true,
    callback: "http://localhost/api/sign-ins/callback",
    allows: ["Read your mail", "Read your calendar"],
    account: null,
    missing: [],
    app: "add-on",
    app_note: null,
    can_paste: false,
    needs_secret: false,
    set_aside: false,
    default_unusable: false,
    own_app_steps: [],
    not_reading: [],
    ...over,
  }) as S["SignInView"];

const source = (id: string, label: string, over: Partial<S["WatchSourceView"]> = {}): S["WatchSourceView"] => ({
  id,
  label,
  connector: "mail-addon/mail",
  connector_label: "",
  reads: ["mail"],
  enabled: true,
  every_minutes: 15,
  items: 0,
  last: null,
  read_at: null,
  failures: 0,
  problem: null,
  ...over,
});

/** The routes every screen of the walkthrough reads, answered with nothing set up. */
function routes(
  over: Record<string, (body: unknown) => unknown> = {},
  steps = CORE.map((id) => step(id)),
  walk: Partial<S["WalkthroughView"]> = {},
  view: Omit<NonNullable<Parameters<typeof setupView>[1]>, "walkthrough"> = {},
) {
  return {
    "GET setup": () => setupView(steps, { ...view, walkthrough: { open: true, ...walk } }),
    "GET settings": () => ({ fingerprint: "fp-1", items: SETTINGS }),
    "GET me": () => ({ person: null, full_name: "" }),
    "GET setup/business": () => ({ business: false, name: null, personal: PERSONAL, sides: [], chosen: null }),
    "GET projects": () => [],
    "GET people": () => [],
    "GET setup/people-suggestions": () => ({ people: [] }),
    // The server's one rule for a typed name: a first and a last name (two words or more) reads as a person.
    "POST setup/people-paste/preview": (body: unknown) => {
      const text = String((body as { text?: string }).text ?? "").trim();
      return text.split(/\s+/).length >= 2 ? { people: [{ name: text, relation: null, address: null, kind: "new", matches: [] }], left_out: [] } : { people: [], left_out: [text] };
    },
    "GET ai/endpoints": () => [],
    "GET ai/accounts": () => [],
    "GET ai/local": () => [],
    "GET packs": () => ({ enabled: true, feeds: [], available: [], installed: [] }),
    "GET sign-ins": () => [],
    "GET watch": () => [],
    "GET status": () => statusFixture(),
    "GET templates": () => [],
    "POST setup/walkthrough": (body: unknown) => ({ open: true, step: "you", closed: false, finished: false, ...(body as object) }),
    ...over,
  };
}

/** One service the AI screen offers, made up; the address is built so none is written out whole. */
const SERVICE: S["EndpointView"] = {
  id: "service-a",
  name: "Service A",
  adapter: "adapter-one",
  base_url: `${"https" + "://"}api.service-a.example.com/v1`,
  key_url: "",
  needs_key: true,
  local: false,
  note: "Pay as you go.",
  allowed_data: ["open"],
  program: "",
  model_examples: [],
  model_optional: false,
  recommended: true,
};
const WITH_SERVICE = { "GET ai/endpoints": () => [SERVICE] };

const handlers = () => ({
  onOpenPeople: vi.fn(),
  onOpenAddons: vi.fn(),
  onHandIn: vi.fn(),
  onOpenSources: vi.fn(),
  onDone: vi.fn(),
});

function open(props: { at?: { screen: S["WalkthroughView"]["step"]; n: number } | null; hellos?: number } = {}) {
  const h = handlers();
  const view = renderApp(
    <RestartProvider hellos={props.hellos ?? 1} pollSeconds={0.05} doneSeconds={0.05}>
      <Walkthrough at={props.at ?? null} {...h} />
    </RestartProvider>,
  );
  return { ...h, ...view };
}

const screenTitle = () => screen.findByRole("heading", { level: 2 });

describe("offline", () => {
  // No silent stop: with the connection down the guide says so in its own words, and that the answers are kept.
  test("the guide shows the offline banner with setup's own words", async () => {
    fakeApi({ ...routes({}, CORE.map((c) => step(c)), { step: "ai" }), ...WITH_SERVICE });
    const h = handlers();
    renderApp(
      <ConnectionProvider live={{ state: "offline", lastUpdate: new Date("2026-11-03T10:42:00Z"), refresh: () => undefined, reconnect: () => undefined }}>
        <RestartProvider hellos={1} pollSeconds={0.05} doneSeconds={0.05}>
          <Walkthrough at={null} {...h} />
        </RestartProvider>
      </ConnectionProvider>,
    );
    await screenTitle();
    const banner = document.querySelector("[data-offline-banner]") as HTMLElement;
    expect(banner).toHaveTextContent("You're offline.");
    expect(banner).toHaveTextContent("Your answers are kept");
  });
});

describe("opening", () => {
  beforeEach(() => {
    window.location.hash = "";
  });

  // Design 7.0: a step that opens by itself starts at its heading, never in a field, on a label or on the button that brought
  // the person there. A form the person opens inside a step is another matter: it takes the cursor in its first field.
  test.each(["welcome", "you", "work", "ai", "mail", "backup", "people", "done"] as const)(
    "the %s screen opens with the cursor on its heading",
    async (id) => {
      fakeApi({ ...routes({}, CORE.map((c) => step(c)), { step: id }), ...WITH_SERVICE });
      open();
      const heading = await screenTitle();
      await waitFor(() => expect(heading).toHaveFocus());
      expect(document.activeElement?.tagName).toBe("H2");
    },
  );

  test("going to another screen puts the cursor on its heading, not on the button that went there", async () => {
    const user = userEvent.setup();
    fakeApi({ ...routes({ "POST me": () => ({ person: "PER-1", full_name: "Sam Tester" }) }, CORE.map((c) => step(c)), { step: "you" }), ...WITH_SERVICE });
    open();
    await user.type(await screen.findByLabelText("Your full name"), "Sam Tester");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    const next = await screen.findByRole("heading", { level: 2, name: "What it's for" }, { timeout: 5000 });
    await waitFor(() => expect(next).toHaveFocus());
  });

  test("it opens by itself on a fresh workspace on one first screen: a short welcome, then the name and time zone, then Continue", async () => {
    const calls = fakeApi({
      ...routes({}, CORE.map((id) => step(id)), { step: "welcome" }),
      "GET panels": () => [],
      "GET asks": () => [],
      "GET changes": () => [],
      "GET followups": () => [],
      "GET runtime-config": () => ({ instance: null }),
    });
    renderApp(<App rc={rcFixture()} />);
    expect(await screen.findByRole("heading", { level: 1, name: "Getting started" })).toBeInTheDocument();
    expect(screen.getByText("About 10–20 minutes. You can stop and come back.")).toBeInTheDocument();
    // The welcome is the top of the You screen, not a screen of its own: no Welcome heading, no Start, no list of needs.
    expect(await screenTitle()).toHaveTextContent("You");
    expect(screen.queryByRole("heading", { level: 2, name: "Welcome" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Start" })).toBeNull();
    expect(screen.queryByRole("region", { name: "What you'll need" })).toBeNull();
    expect(screen.getByText(/reads your mail and calendar and keeps track of what you've promised and what you're owed/)).toBeInTheDocument();
    expect(document.querySelector("[data-brand-mark=day]")).not.toBeNull();
    expect(document.querySelector("[data-brand-line]")).toHaveTextContent("A little more room to think.");
    // Then the form, the place in the steps, and one footer with Continue and no Back (nothing comes before it).
    expect(screen.getByLabelText("Your full name")).toBeInTheDocument();
    expect(screen.getByText("You · 1 of 6")).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Setup steps" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Back" })).toBeNull();
    expect(screen.getByRole("button", { name: "Continue" })).toBeInTheDocument();
    // The cursor is on the heading, never in a field.
    await waitFor(() => expect(screen.getByRole("heading", { level: 2, name: "You" })).toHaveFocus());
    expect(screen.getByLabelText("Your full name")).not.toHaveFocus();
    expect(window.location.hash).toBe("#setup");
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/walkthrough" && (c.body as S["WalkthroughIn"]).step === "you")).toBe(true));
    expect(calls.some((c) => c.route === "POST setup/walkthrough" && (c.body as S["WalkthroughIn"]).step === "welcome")).toBe(false);
  });

  test("the first screen of a resumed walkthrough is You, not Welcome", async () => {
    fakeApi(routes());
    open();
    expect(await screenTitle()).toHaveTextContent("You");
    expect(screen.queryByRole("button", { name: "Start" })).toBeNull();
  });

  test("it does not open by itself when the server says it should not", async () => {
    fakeApi({
      ...routes({}, CORE.map((id) => step(id)), { open: false, closed: true }),
      "GET panels": () => [],
      "GET asks": () => [],
      "GET changes": () => [],
      "GET followups": () => [],
      "GET runtime-config": () => ({ instance: null }),
      "GET today/agenda": () => [],
      "GET today/todo": () => [],
      "GET today/arrived": () => ({ items: [], left_out: 0 }),
      "GET projects": () => [],
    });
    renderApp(<App rc={rcFixture()} />);
    expect(await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole("heading", { name: "Getting started" })).toBeNull();
    expect(window.location.hash).not.toBe("#setup");
  });

  test("an address that names Today stays on Today even while the server says setup is open", async () => {
    window.location.hash = "#today";
    const calls = fakeApi({
      ...routes({}, CORE.map((id) => step(id, { skipped: true })), { open: true, step: "you" }),
      "GET today/queue": () => [],
      "GET panels": () => [],
      "GET asks": () => [],
      "GET changes": () => [],
      "GET followups": () => [],
      "GET runtime-config": () => ({ instance: null }),
      "GET today/agenda": () => [],
      "GET today/todo": () => [],
      "GET today/arrived": () => ({ items: [], left_out: 0 }),
      "GET projects": () => [],
    });
    renderApp(<App rc={rcFixture()} />);
    expect(await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeInTheDocument();
    await waitFor(() => expect(calls.some((c) => c.route === "GET setup")).toBe(true));
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole("heading", { name: "Getting started" })).toBeNull();
    expect(window.location.hash).toBe("#today");
    // What was left out, after its confirmation, is settled: Today carries no line that counts it as unfinished.
    expect(screen.queryByRole("region", { name: /^Finish setting up/ })).toBeNull();
  });

  test("going to Today while setup is still being read keeps the person on Today", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const base = routes({}, CORE.map((id) => step(id)), { open: true, step: "you" });
    const calls = fakeApi({
      ...base,
      "GET setup": async () => {
        await held;
        return (base["GET setup"] as () => unknown)();
      },
      "GET panels": () => [],
      "GET asks": () => [],
      "GET changes": () => [],
      "GET followups": () => [],
      "GET runtime-config": () => ({ instance: null }),
      "GET today/agenda": () => [],
      "GET today/todo": () => [],
      "GET today/arrived": () => ({ items: [], left_out: 0 }),
      "GET projects": () => [],
    });
    window.location.hash = "";
    renderApp(<App rc={rcFixture()} />);
    await waitFor(() => expect(calls.some((c) => c.route === "GET setup")).toBe(true));
    window.location.hash = "#today";
    release();
    expect(await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole("heading", { name: "Getting started" })).toBeNull();
    expect(window.location.hash).toBe("#today");
  });

  test("it does not take the person from a hand-in they already started when setup is read late", async () => {
    const user = userEvent.setup();
    let release: () => void = () => {};
    const late = new Promise<void>((resolve) => {
      release = resolve;
    });
    const base = routes();
    fakeApi({
      ...base,
      "GET setup": async () => {
        await late;
        return base["GET setup"]();
      },
      "GET panels": () => [],
      "GET asks": () => [],
      "GET changes": () => [],
      "GET followups": () => [],
      "GET runtime-config": () => ({ instance: null }),
      "GET today/agenda": () => [],
      "GET today/todo": () => [],
      "GET today/arrived": () => ({ items: [], left_out: 0 }),
      "GET projects": () => [],
    });
    renderApp(<App rc={rcFixture()} />);
    expect(await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Hand something in" })[0]);
    await user.type(await screen.findByLabelText("Paste or type it here"), "Minutes from the call.");
    release();
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole("heading", { name: "Getting started" })).toBeNull();
    expect(screen.getByLabelText("Paste or type it here")).toHaveValue("Minutes from the call.");
  });

  test("while the server says the walkthrough may open, the first screen waits for setup and is the welcome, with no start screen before it", async () => {
    let release: () => void = () => {};
    const late = new Promise<void>((resolve) => {
      release = resolve;
    });
    const base = routes();
    fakeApi({
      ...base,
      "GET setup": async () => {
        await late;
        return base["GET setup"]();
      },
      "GET panels": () => [],
      "GET asks": () => [],
      "GET changes": () => [],
      "GET followups": () => [],
      "GET runtime-config": () => ({ instance: null }),
      "GET today/agenda": () => [],
      "GET today/todo": () => [],
      "GET today/arrived": () => ({ items: [], left_out: 0 }),
      "GET projects": () => [],
    });
    renderApp(<App rc={rcFixture({ walkthrough_may_open: true })} />);
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeNull();
    expect(screen.queryByRole("main")).toBeNull();
    release();
    expect(await screen.findByRole("heading", { level: 1, name: "Getting started" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeNull();
  });

  test("Hand in, asked for from the shell, opens the box over setup and leaves the person where they were", async () => {
    const user = userEvent.setup();
    fakeApi({
      ...routes({}, CORE.map((id) => step(id)), { step: "done" }),
      "GET panels": () => [],
      "GET asks": () => [],
      "GET changes": () => [],
      "GET followups": () => [],
      "GET runtime-config": () => ({ instance: null }),
      "GET today/agenda": () => [],
      "GET today/todo": () => [],
      "GET today/arrived": () => ({ items: [], left_out: 0 }),
    });
    renderApp(<App rc={rcFixture()} />);
    expect(await screen.findByRole("heading", { level: 1, name: "Getting started" })).toBeInTheDocument();
    // Hand in is asked for from the shell (the optional extras that held its button are in Settings now).
    act(() => requestHandIn());
    expect(await screen.findByLabelText("Paste or type it here")).toBeInTheDocument();
    // The box is modal, so the guide behind it is hidden from the screen reader but is still the page.
    expect(screen.getByText("Getting started")).toBeInTheDocument();
    expect(window.location.hash).toBe("#setup");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("heading", { level: 1, name: "Getting started" })).toBeInTheDocument();
  });

  test("it resumes at the screen the server kept", async () => {
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "backup" }));
    open();
    expect(await screenTitle()).toHaveTextContent("Backups");
    expect(screen.getByRole("button", { name: /Backups/, current: "step" })).toBeInTheDocument();
  });

  test("a line elsewhere that sends the person to a step opens that screen and keeps it", async () => {
    const calls = fakeApi(routes());
    open({ at: { screen: "people", n: 1 } });
    expect(await screenTitle()).toHaveTextContent("People");
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/walkthrough" && (c.body as S["WalkthroughIn"]).step === "people")).toBe(true));
  });

  test("opening it again after it was closed keeps it open", async () => {
    const calls = fakeApi(routes({}, CORE.map((id) => step(id)), { open: false, closed: true }));
    open();
    await screenTitle();
    await waitFor(() => expect(calls.find((c) => c.route === "POST setup/walkthrough")?.body).toMatchObject({ closed: false }));
  });

  test("opened again after it was finished, a step keeps it finished, offers Go to Today, and a step left out before goes on with Continue (S-1799)", async () => {
    const user = userEvent.setup();
    const steps = CORE.map((id) => step(id, id === "ai" ? { skipped: true } : {}));
    const calls = fakeApi({ ...routes({}, steps, { open: false, finished: true, step: "ai" }), ...WITH_SERVICE });
    const h = open({ at: { screen: "ai", n: 1 } });
    expect(await screenTitle()).toHaveTextContent(/AI/);
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/walkthrough")).toBe(true));
    // Looking at a step never takes back "finished": Today's setup lines stay as they were.
    expect(calls.filter((c) => c.route === "POST setup/walkthrough").every((c) => (c.body as S["WalkthroughIn"]).finished !== false)).toBe(true);
    // The step was left out before, and nothing is chosen on it: Continue still goes on, and Go to Today leaves.
    const carry = screen.getByRole("button", { name: "Continue" });
    expect(carry).toBeEnabled();
    const toToday = document.querySelector("[data-to-today]") as HTMLButtonElement;
    expect(toToday).toBeVisible();
    await user.click(toToday);
    await waitFor(() => expect(h.onDone).toHaveBeenCalled());
  });

  test("on a step left out before, Continue goes on only while the form is untouched: once a service is chosen it is held with the form's own reason, and letting it go frees it (S-1965)", async () => {
    const user = userEvent.setup();
    const steps = CORE.map((id) => step(id, id === "ai" ? { skipped: true } : {}));
    const calls = fakeApi({ ...routes({}, steps, { open: false, finished: true, step: "ai" }), ...WITH_SERVICE });
    open({ at: { screen: "ai", n: 1 } });
    await screenTitle();
    await user.click(await screen.findByRole("radio", { name: /Service A/ }));
    await screen.findByRole("heading", { name: "Service A" });
    const carry = screen.getByRole("button", { name: "Continue" });
    expect(carry).toBeDisabled();
    expect(carry).toHaveAccessibleDescription("Paste your key to go on.");
    await user.click(carry);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent(/AI/);
    expect(calls.some((c) => c.route === "POST setup/walkthrough" && (c.body as S["WalkthroughIn"]).step === "mail")).toBe(false);
    // Go to Today is the way out, so there is no second one beside it.
    expect(document.querySelector("[data-to-today]")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Skip for now" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Choose a different service" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled());
  });

  test("on an AI step already done, a second account that was begun holds Continue with its reason until it is let go (S-1986)", async () => {
    const user = userEvent.setup();
    const steps = CORE.map((id) => step(id, id === "ai" ? { done: true } : {}));
    const calls = fakeApi({ ...routes({}, steps, { step: "ai" }), ...WITH_SERVICE });
    open();
    await screenTitle();
    await user.click(await screen.findByRole("radio", { name: /Service A/ }));
    const key = await screen.findByLabelText("Access key");
    const carry = () => screen.getByRole("button", { name: "Continue" });
    expect(carry()).toBeEnabled(); // nothing is filled in, so nothing would be lost
    await user.type(key, "secret-value");
    await waitFor(() => expect(carry()).toBeDisabled());
    expect(carry()).toHaveAccessibleDescription(/\S/);
    await user.click(carry());
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent(/AI/);
    expect(calls.some((c) => c.route === "POST setup/walkthrough" && (c.body as S["WalkthroughIn"]).step === "mail")).toBe(false);
    // Emptying the box lets it go, and so does choosing a different service.
    await user.clear(screen.getByLabelText("Access key"));
    await waitFor(() => expect(carry()).toBeEnabled());
    await user.type(screen.getByLabelText("Access key"), "secret-value");
    await waitFor(() => expect(carry()).toBeDisabled());
    await user.click(screen.getByRole("button", { name: "Choose a different service" }));
    await waitFor(() => expect(carry()).toBeEnabled());
  });

  test("on the first way through, a step left out and gone back to can be left out again once its form is begun (S-1965)", async () => {
    const user = userEvent.setup();
    const steps = CORE.map((id) => step(id, id === "ai" ? { skipped: true } : {}));
    fakeApi({ ...routes({}, steps, { step: "ai" }), ...WITH_SERVICE });
    open();
    await screenTitle();
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Skip for now" })).toBeNull();
    await user.click(await screen.findByRole("radio", { name: /Service A/ }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled());
    // There is no Go to Today here, so Skip for now is the way on.
    expect(document.querySelector("[data-to-today]")).toBeNull();
    expect(screen.getByRole("button", { name: "Skip for now" })).toBeEnabled();
  });

  test("a name cleared on the first step after it was left out holds Continue with what is missing (S-1965)", async () => {
    const user = userEvent.setup();
    const steps = CORE.map((id) => step(id, id === "workspace" ? { skipped: true } : {}));
    fakeApi(routes({ "GET me": () => ({ person: "PER-1", full_name: "Avery Holt" }) }, steps, { open: false, finished: true, step: "you" }));
    open({ at: { screen: "you", n: 1 } });
    const name = await screen.findByLabelText("Your full name");
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
    await user.clear(name);
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Continue" })).toHaveAccessibleDescription("Fill in the empty box to go on.");
  });

  test("on a backup step left out before, a folder that was typed and refused holds Continue with its reason (S-1965)", async () => {
    const user = userEvent.setup();
    const steps = CORE.map((id) => step(id, id === "backup" ? { skipped: true } : {}));
    fakeApi({
      ...routes({}, steps, { open: false, finished: true, step: "backup" }, { local: false }),
      "GET setup/folder-check": () => ({ path: "/mnt/bad", ok: false, problem: "That folder isn't there.", free_mb: null }),
    });
    open({ at: { screen: "backup", n: 1 } });
    const folder = await screen.findByLabelText("Folder");
    const carry = () => screen.getByRole("button", { name: /^(Continue|Back up)/ });
    await waitFor(() => expect(carry()).toBeEnabled());
    await user.type(folder, "/mnt/bad");
    await user.tab();
    await waitFor(() => expect(carry()).toBeDisabled());
    expect(carry()).toHaveAccessibleDescription("Choose a folder that works to go on.");
  });

  test("opening it records the screen it shows, so it doesn't open by itself again once nothing it needs is missing", async () => {
    const calls = fakeApi(routes({}, CORE.map((id) => step(id)), { step: "people" }));
    open();
    await screenTitle();
    await waitFor(() =>
      expect(calls.find((c) => c.route === "POST setup/walkthrough")?.body).toEqual({ step: "people" }),
    );
  });

  test("where it stands is sent one request at a time, in the order the person made them", async () => {
    const user = userEvent.setup();
    fakeApi(routes({}, CORE.map((id) => step(id)), { open: false, closed: true }));
    // Answers to the keeps are held until the test lets them go, to see whether the next is sent before the last is back.
    const answer = globalThis.fetch;
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => (release = resolve));
    let sending = 0;
    let most = 0;
    const sent: S["WalkthroughIn"][] = [];
    vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
      if (!String(input).endsWith("setup/walkthrough")) return answer(input, init);
      sent.push(JSON.parse(String(init?.body)) as S["WalkthroughIn"]);
      sending += 1;
      most = Math.max(most, sending);
      await held;
      sending -= 1;
      return answer(input, init);
    });
    open({ at: { screen: "people", n: 1 } });
    await screenTitle();
    await waitFor(() => expect(sent.length).toBeGreaterThan(0));
    // Opening asks twice (the screen itself and the request to open at it), and the person moves on meanwhile.
    await user.click(screen.getByRole("button", { name: /^Backups/ }));
    expect(sent).toHaveLength(1);
    release();
    await waitFor(() => expect(sent).toHaveLength(3));
    expect(most).toBe(1);
    expect(sent.map((body) => body.step)).toEqual(["people", "people", "backup"]);
  });
});

describe("closing", () => {
  test("there is no way out of setup as a whole: no Finish later, and the steps are left out one at a time", async () => {
    fakeApi(routes());
    open();
    await screenTitle();
    expect(screen.queryByRole("button", { name: "Finish later" })).toBeNull();
  });

  test("the last button keeps it as finished and closes it", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes({}, CORE.map((id) => step(id)), { step: "done" }));
    const { onDone } = open();
    await user.click(await screen.findByRole("button", { name: "Go to Today" }));
    await waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(calls.filter((c) => c.route === "POST setup/walkthrough").at(-1)?.body).toEqual({ finished: true });
  });

  test("setup finished in another tab takes this window off the walkthrough without a reload", async () => {
    let walk: Partial<S["WalkthroughView"]> = { open: true, step: "mail" };
    fakeApi(routes({ "GET setup": () => setupView(CORE.map((id) => step(id)), { walkthrough: { ...walk } as S["WalkthroughView"] }) }));
    const { onDone, client } = open();
    await screenTitle();
    expect(onDone).not.toHaveBeenCalled();
    // Another tab finishes it; this window hears that something changed and reads setup again.
    walk = { open: false, finished: true, step: "done" };
    await act(async () => {
      await client.invalidateQueries({ queryKey: ["setup"] });
    });
    await waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
  });

  test("the last button lands on Today with the first-go line in focus, and the walkthrough is finished", async () => {
    const user = userEvent.setup();
    window.location.hash = "#setup";
    let finished = false;
    const waiting = {
      id: "REQ-1",
      version: 3,
      dismissed: false,
      stage_task: false,
      first_go: true,
      refused: false,
      state: "needs_you",
      approval: "required",
      waiting: "Waiting for your first go.",
      estimate_usd: 0.1,
      created_at: "2026-10-09T14:00:00Z",
      note: null,
      source: null,
      source_title: "Item REQ-1",
      changeset: null,
    } as S["ChangeItem"];
    fakeApi({
      ...routes(
        {
          "GET setup": () => setupView(CORE.map((id) => step(id)), { walkthrough: { open: !finished, step: "done", finished } }),
          "POST setup/walkthrough": (body) => {
            finished = (body as S["WalkthroughIn"]).finished ?? finished;
            return { open: false, step: "done", closed: false, finished };
          },
        },
      ),
      "GET panels": () => [],
      "GET asks": () => [],
      "GET changes": () => [waiting],
      "GET today/queue": () => [
        { key: "first_go", group: "decide", kind: "first_go", count: 1, estimate_usd: 0.1, unpriced: 0, untrusted: false, actions: [], questions: [], outcome: {} },
      ],
      "GET followups": () => [],
      "GET runtime-config": () => ({ instance: null }),
      "GET today/agenda": () => [],
      "GET today/todo": () => [],
      "GET today/arrived": () => ({ items: [], left_out: 0 }),
      "GET projects": () => [],
      "GET stages/records": () => [],
      "GET stages/ready": () => [],
      "GET stages/requests": () => [],
    });
    renderApp(<App rc={rcFixture()} />);
    await user.click(await screen.findByRole("button", { name: "Go to Today" }));
    const line = await screen.findByRole("group", { name: /^Start the assistant: 1 item/ });
    await waitFor(() => expect(line).toHaveFocus());
    expect(screen.queryByRole("heading", { name: "Getting started" })).toBeNull();
    expect(finished).toBe(true);
  });

  test("a closed walkthrough stays closed on Today, and Continue setup brings it back at the next step", async () => {
    const user = userEvent.setup();
    window.location.hash = "";
    let walk: Partial<S["WalkthroughView"]> = { open: false, closed: true, step: "mail" };
    const steps = CORE.map((id) => step(id, id === "workspace" || id === "work" || id === "ai" ? { done: true } : {}));
    fakeApi({
      ...routes({ "GET setup": () => setupView(steps, { walkthrough: walk }) }),
      "GET today/queue": () => [],
      "GET panels": () => [],
      "GET asks": () => [],
      "GET changes": () => [],
      "GET followups": () => [],
      "GET runtime-config": () => ({ instance: null }),
      "GET today/agenda": () => [],
      "GET today/todo": () => [],
      "GET today/arrived": () => ({ items: [], left_out: 0 }),
      "GET projects": () => [],
      "POST setup/walkthrough": (body) => {
        walk = { ...walk, open: true, closed: false, ...(body as object) };
        return { open: true, step: "mail", closed: false, finished: false, ...(body as object) };
      },
    });
    renderApp(<App rc={rcFixture()} />);
    const line = await screen.findByRole("region", { name: /^Finish setting up/ });
    expect(line).toHaveTextContent("3 of 6 done");
    expect(screen.queryByRole("heading", { name: "Getting started" })).toBeNull();
    await user.click(within(line).getByRole("button", { name: "Continue setup" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Getting started" })).toBeInTheDocument();
    expect(await screenTitle()).toHaveTextContent("Mail and calendar");
  });
});

describe("a way back to the step", () => {
  /** The walkthrough open at a step, with the quiet routes the other screens ask for. */
  function started(stepId: S["WalkthroughView"]["step"]) {
    window.location.hash = "";
    const steps = CORE.map((id) => step(id));
    return fakeApi({
      ...routes({ "GET setup": () => setupView(steps, { walkthrough: { open: true, step: stepId, closed: false } }) }),
      "GET panels": () => [],
      "GET asks": () => [],
      "GET changes": () => [],
      "GET followups": () => [],
      "GET runtime-config": () => ({ instance: null }),
      "GET today/agenda": () => [],
      "GET today/todo": () => [],
      "GET today/arrived": () => ({ items: [], left_out: 0 }),
      "GET projects": () => [],
      "GET people": () => [],
      "GET watch": () => [],
      "GET watch/kinds": () => [],
      "GET packs": () => ({ enabled: true, feeds: [], available: [], installed: [] }),
      "POST setup/walkthrough": (body) => ({ open: true, step: stepId, closed: false, finished: false, ...(body as object) }),
    });
  }

  test("Connect one on the mail step opens the form inside the step, in the wizard's own frame with none of the app's navigation, and cancelling comes back to the step", async () => {
    const user = userEvent.setup();
    started("mail");
    renderApp(<App rc={rcFixture()} />);
    // Today's own heading is on the page until the walkthrough has loaded, so the step is waited for first.
    const connect = await screen.findByRole("button", { name: "Connect one" });
    expect(await screenTitle()).toHaveTextContent("Mail and calendar");
    await user.click(connect);
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    // Still setup: never the app's side bar, header or Settings menu, and no way back to leave for.
    expect(screen.getByRole("heading", { level: 1, name: "Getting started" })).toBeInTheDocument();
    expect(screen.queryByRole("navigation", { name: "Views" })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Settings sections" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Back to setup" })).toBeNull();
    expect(await screenTitle()).toHaveTextContent("Mail and calendar");
    await user.click(within(form).getByRole("button", { name: "Cancel" }));
    expect(await screen.findByRole("button", { name: "Connect one" })).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Add mail, calendar or folder" })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Views" })).toBeNull();
  });

  test("How to get it leaves for the Add-ons screen, and Back to setup returns to the mail step", async () => {
    const user = userEvent.setup();
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({ enabled: true, feeds: [], available: [available("mail-addon", { installable: false })], installed: [] }),
      "GET watch": () => [],
      "GET watch/kinds": () => [],
    });
    renderApp(<App rc={rcFixture()} />);
    await user.click(await screen.findByRole("button", { name: "How to get it" }));
    await user.click(await screen.findByRole("button", { name: "Back to setup" }));
    expect(await screenTitle()).toHaveTextContent("Mail and calendar");
  });

  test("Back to setup is gone from the page setup opened once the last step is settled (S-3251)", async () => {
    const user = userEvent.setup();
    let steps = CORE.map((c) => step(c, c === "mail" ? {} : { done: true }));
    const calls = fakeApi({
      ...routes(),
      "GET setup": () => setupView(steps, { walkthrough: { open: true, step: "mail" } }),
      "GET packs": () => ({ enabled: true, feeds: [], available: [available("mail-addon", { installable: false })], installed: [] }),
      "GET watch/kinds": () => [],
    });
    renderApp(<App rc={rcFixture()} />);
    await user.click(await screen.findByRole("button", { name: "How to get it" }));
    expect(await screen.findByRole("button", { name: "Back to setup" })).toBeInTheDocument();
    steps = steps.map((s) => ({ ...s, done: true }));
    const asked = calls.filter((c) => c.route === "GET setup").length;
    // Coming back to the window asks for setup again, as it does when the last step was settled in another one.
    act(() => focusManager.setFocused(false));
    act(() => focusManager.setFocused(true));
    await waitFor(() => expect(calls.filter((c) => c.route === "GET setup").length).toBeGreaterThan(asked));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Back to setup" })).toBeNull());
  });
});

describe("toasts", () => {
  function Pusher() {
    const { push } = useToasts();
    return (
      <button type="button" onClick={() => push({ message: "Saved. Workspace name: Offsite team" })}>
        say something
      </button>
    );
  }
  const openWith = () => {
    const h = handlers();
    renderApp(
      <RestartProvider hellos={1} pollSeconds={0.05} doneSeconds={0.05}>
        <Walkthrough at={null} {...h} />
        <Pusher />
      </RestartProvider>,
    );
  };
  const region = () => screen.getByRole("region", { name: "Notifications" });

  test("what a screen said in a toast is gone when the walkthrough moves to another screen, by Continue, Back or the list", async () => {
    const user = userEvent.setup();
    fakeApi(routes({}, CORE.map((id) => step(id, id === "workspace" ? { done: true } : {})), { step: "you" }));
    openWith();
    await screenTitle();
    await user.click(screen.getByRole("button", { name: "say something" }));
    expect(within(region()).getByText("Saved. Workspace name: Offsite team")).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "What it's for" }, { timeout: 5000 })).toBeInTheDocument();
    expect(within(region()).queryByText(/Saved\./)).toBeNull();

    await user.click(screen.getByRole("button", { name: "say something" }));
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("heading", { level: 2, name: "You" }, { timeout: 5000 })).toBeInTheDocument();
    expect(within(region()).queryByText(/Saved\./)).toBeNull();

    await user.click(screen.getByRole("button", { name: "say something" }));
    await user.click(screen.getByRole("button", { name: /^Backups/ }));
    expect(await screen.findByRole("heading", { level: 2, name: "Backups" }, { timeout: 5000 })).toBeInTheDocument();
    expect(within(region()).queryByText(/Saved\./)).toBeNull();
  });

  test("a first reading that is already done is passed by: it is not in the list of steps and Back from People goes to Mail and calendar (H4-09)", async () => {
    const user = userEvent.setup();
    const steps = CORE.map((id) => step(id, id === "mail" || id === "ai" || id === "workspace" || id === "work" ? { done: true } : {}));
    fakeApi(routes({}, steps, { step: "people" }, { reading: { state: "done", sources: 1, read: 20, found: 3 }, first_go_given: true }));
    openWith();
    expect(await screen.findByRole("heading", { level: 2, name: "People" }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^First reading/ })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Mail and calendar" }, { timeout: 5000 })).toBeInTheDocument();
  });

  test("a step picked while Continue is still being answered is where the person stays (S-2048)", async () => {
    const user = userEvent.setup();
    const steps = CORE.map((id) => step(id, id === "workspace" ? { done: true } : {}));
    let held: Promise<void> | null = null;
    let release = () => {};
    const calls = fakeApi(
      routes(
        {
          "GET setup": async () => {
            if (held) await held;
            return setupView(steps, { walkthrough: { open: true, step: "you" } });
          },
        },
        steps,
        { step: "you" },
      ),
    );
    open();
    await screenTitle();
    const carry = await screen.findByRole("button", { name: "Continue" });
    held = new Promise((resolve) => (release = resolve));
    const before = calls.filter((c) => c.route === "GET setup").length;
    await user.click(carry);
    // Continue now waits for setup to be read again; the person goes on by the list meanwhile.
    await waitFor(() => expect(calls.filter((c) => c.route === "GET setup").length).toBeGreaterThan(before));
    await user.click(screen.getByRole("button", { name: /^Backups/ }));
    expect(await screen.findByRole("heading", { level: 2, name: "Backups" })).toBeInTheDocument();
    held = null;
    await act(async () => {
      release();
      await new Promise((later) => setTimeout(later, 50));
    });
    expect(screen.getByRole("heading", { level: 2, name: "Backups" })).toBeInTheDocument();
    expect(calls.filter((c) => c.route === "POST setup/walkthrough").at(-1)?.body).toMatchObject({ step: "backup" });
  });

  test("a toast stays while the person stays on the screen that made it", async () => {
    const user = userEvent.setup();
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "you" }));
    openWith();
    await screenTitle();
    await user.click(screen.getByRole("button", { name: "say something" }));
    await new Promise((r) => setTimeout(r, 50));
    expect(within(region()).getByText("Saved. Workspace name: Offsite team")).toBeInTheDocument();
  });

  test("a toast that arrives as the walkthrough opens at a screen is not cleared by opening", async () => {
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "ai" }));
    const h = handlers();
    function Early() {
      const { push } = useToasts();
      useEffect(() => push({ message: "Signed in to Example mail." }), [push]);
      return null;
    }
    renderApp(
      <RestartProvider hellos={1} pollSeconds={0.05} doneSeconds={0.05}>
        <Early />
        <Walkthrough at={null} {...h} />
      </RestartProvider>,
    );
    await screenTitle();
    expect(within(region()).getByText("Signed in to Example mail.")).toBeInTheDocument();
  });
});

describe("each screen", () => {
  test("You: asks only the person's name and the time zone; the workspace and assistant names are Settings', not asked here", async () => {
    fakeApi(routes());
    open();
    expect(await screenTitle()).toHaveTextContent("You");
    expect(await screen.findByLabelText("Your full name")).toBeInTheDocument();
    expect(screen.getByLabelText("Your time zone")).toBeInTheDocument();
    expect(screen.queryByLabelText("Name in the menu behind your initials")).toBeNull();
    expect(screen.queryByLabelText("Your assistant's name")).toBeNull();
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.queryByText(/Saving adds you to People/)).toBeNull();
  });

  test("what a screen saved is read again at once, so the list of steps and Today's line never lag behind", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes({
        "POST me": () => ({ person: "PER-1", full_name: "Sam Tester" }),
        "POST settings": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }),
      }),
    );
    open();
    await user.type(await screen.findByLabelText("Your full name"), "Sam Tester");
    const before = calls.filter((c) => c.route === "GET setup").length;
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "What it's for" })).toBeInTheDocument();
    await waitFor(() => expect(calls.filter((c) => c.route === "GET setup").length).toBeGreaterThan(before));
  });

  test("You: a reload keeps the name that was typed and says so", async () => {
    const user = userEvent.setup();
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "you" }));
    const first = open();
    await user.type(await screen.findByLabelText("Your full name"), "Avery Stone");
    first.unmount();
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "you" }));
    open();
    expect(await screen.findByLabelText("Your full name")).toHaveValue("Avery Stone");
    expect(document.querySelector("[data-draft-restored]")).toHaveTextContent("Picked up where you left off");
  });

  test("You: the name is saved on the person's record and a changed time zone as a setting, then it goes on to Work", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes({
        "POST me": () => ({ person: "PER-1", full_name: "Sam Tester" }),
        "POST settings": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }),
      }),
    );
    open();
    const full = await screen.findByLabelText("Your full name");
    await waitFor(() => expect(screen.getByRole("heading", { level: 2 })).toHaveFocus());
    expect(full).not.toHaveFocus();
    await user.type(full, "Sam Tester");
    const zone = screen.getByLabelText("Your time zone");
    await user.clear(zone);
    await user.type(zone, "Zone-Two");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "What it's for" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.find((c) => c.route === "POST me")!.body).toEqual({ full_name: "Sam Tester", workspace_name: "Sam's" });
    expect(calls.find((c) => c.route === "POST settings")!.body).toMatchObject({ changes: { "workspace.user.timezone": "Zone-Two" } });
    expect(calls.some((c) => c.route === "POST setup/business" || c.route === "POST setup/work")).toBe(false);
  });

  test("Work: your own life is always included, two tick boxes sit under it in one plain control, and leaving both empty is just me", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes(
        { "POST setup/work": () => stateWith([], "me") },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    expect(await screenTitle()).toHaveTextContent("What it's for");
    const first = await screen.findByRole("checkbox", { name: "A job" });
    await waitFor(() => expect(screen.getByRole("heading", { level: 2, name: "What it's for" })).toHaveFocus());
    expect(first).not.toHaveFocus();
    // The two choices are cards a finger can hit (a check in the corner when ticked), the question a heading and the always-included
    // line a quiet one with its check (G5c).
    expect(first.closest("[data-tick-card]")).not.toBeNull();
    expect(screen.getByRole("checkbox", { name: "My own business" }).closest("[data-tick-card]")).not.toBeNull();
    expect(document.querySelector("#work-always svg")).not.toBeNull();
    // One control: a line, then two tick boxes. No radio beside a box of tick boxes, no bordered frame with a legend.
    expect(screen.queryAllByRole("radio")).toHaveLength(0);
    const control = screen.getByRole("group", { name: "What will you use it for?" });
    expect(control.tagName).not.toBe("FIELDSET");
    expect(control).toHaveAccessibleDescription("Your own life is always included.");
    const also = within(control).getByRole("group", { name: "Also keep track of:" });
    expect(also).toHaveAccessibleDescription("Leave both empty to go on without either.");
    const boxes = within(also).getAllByRole("checkbox");
    expect(boxes.map((b) => (b.closest("label") as HTMLElement).textContent)).toEqual(["A job", "My own business"]);
    expect(boxes.every((b) => !(b as HTMLInputElement).checked)).toBe(true);
    expect(screen.queryByText(/employer's permission/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.find((c) => c.route === "POST setup/work")!.body).toEqual({ choice: "me" });
  });

  test("Work: A job asks the employer's name and shows the notice about work mail; My own business never shows it", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes(
        { "POST setup/business": (body) => ({ project: "PRJ-2", name: (body as { name: string }).name, kind: "job", created: true, changeset: "CS-1" }) },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("checkbox", { name: "A job" }));
    expect(screen.getByRole("note")).toHaveTextContent("Reading work mail may need your employer's permission. Check your workplace's rules before you connect a work mailbox.");
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    expect(screen.getByText("Give your employer a name to go on.")).toBeInTheDocument();
    await user.type(screen.getByLabelText("What is your employer called?"), EMPLOYER);
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.filter((c) => c.route === "POST setup/business").map((c) => c.body)).toEqual([{ name: EMPLOYER, kind: "job" }]);
    // The notice belongs to the job path alone: ticking only the business shows none.
    await user.click(screen.getByRole("button", { name: "Back" }));
    await user.click(await screen.findByRole("checkbox", { name: "My own business" }));
    expect(screen.queryByRole("note")).toBeNull();
  });

  test("Work: My own business asks its name and what it works on, and each line becomes a project inside it", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes(
        {
          "POST setup/business": (body) => ({ project: "PRJ-2", name: (body as { name: string }).name, kind: "business", created: true, changeset: "CS-1" }),
          "POST projects": () => ({ id: "PRJ-9" }),
        },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("checkbox", { name: "My own business" }));
    expect(screen.queryByRole("note")).toBeNull();
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    await user.type(screen.getByLabelText("What is your business called?"), SHOP);
    // The question names the business as it is typed.
    const works = await screen.findByLabelText(`Which projects does ${SHOP} have?`);
    await user.click(works);
    await user.paste(`- ${WORKS_ON[0]}\n${WORKS_ON[1]}\n\n2. ${WORKS_ON[2]}\n${WORKS_ON[1]}`);
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.filter((c) => c.route === "POST setup/business").map((c) => c.body)).toEqual([{ name: SHOP, kind: "business" }]);
    expect(calls.filter((c) => c.route === "POST projects").map((c) => c.body)).toEqual(WORKS_ON.map((name) => ({ name, parent: "PRJ-2" })));
  });

  test("Work in setup asks the kind and the name; what the business does and its projects wait in a closed, optional line (S-1336)", async () => {
    const user = userEvent.setup();
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "work" }));
    open();
    await user.click(await screen.findByRole("checkbox", { name: "My own business" }));
    expect(await screen.findByLabelText("What is your business called?")).toBeInTheDocument();
    const fold = document.querySelector("details[data-optional-fields]") as HTMLDetailsElement;
    expect(fold).not.toBeNull();
    expect(fold.open).toBe(false);
    expect(fold.querySelector("summary")).toHaveTextContent("What it does and its projects (optional, can wait)");
    // With a side ticked the note about leaving both empty is gone.
    expect(screen.queryByText("Leave both empty to go on without either.")).toBeNull();
  });

  test("Work: a line another side already holds is still added to this side, with no error", async () => {
    const user = userEvent.setup();
    const other = { id: "PRJ-8", name: WORKS_ON[0], parent: "PRJ-3" } as unknown as S["ProjectView"];
    const calls = fakeApi(
      routes(
        {
          "GET projects": () => [other],
          "POST setup/business": (body) => ({ project: "PRJ-2", name: (body as { name: string }).name, kind: "business", created: true, changeset: "CS-1" }),
          "POST projects": () => ({ id: "PRJ-9" }),
        },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("checkbox", { name: "My own business" }));
    await user.type(screen.getByLabelText("What is your business called?"), SHOP);
    await user.click(await screen.findByLabelText(`Which projects does ${SHOP} have?`));
    await user.paste(WORKS_ON[0]);
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.filter((c) => c.route === "POST projects").map((c) => c.body)).toEqual([{ name: WORKS_ON[0], parent: "PRJ-2" }]);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("Work: a bare tick, with nothing typed under it, is kept across a reload (Y07-5)", async () => {
    const user = userEvent.setup();
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "work" }));
    const first = open();
    await user.click(await screen.findByRole("checkbox", { name: "A job" }));
    first.unmount();
    open();
    expect(await screen.findByRole("checkbox", { name: "A job" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "My own business" })).not.toBeChecked();
  });

  test("Work: a reload keeps what was typed (ticks, employer, business, its projects and a group), says so, and a save forgets it", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes(
        {
          "POST setup/business": (body) => ({ project: "PRJ-2", name: (body as { name: string }).name, kind: "business", created: true, changeset: "CS-1" }),
          "POST projects": () => ({ id: "PRJ-9" }),
        },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    const first = open();
    await user.click(await screen.findByRole("checkbox", { name: "A job" }));
    await user.type(screen.getByLabelText(/employer/i), EMPLOYER);
    await user.click(screen.getByRole("checkbox", { name: "My own business" }));
    await user.type(screen.getByLabelText("What is your business called?"), SHOP);
    await user.click(await screen.findByLabelText(`Which projects does ${SHOP} have?`));
    await user.paste(`${WORKS_ON[0]}\n${WORKS_ON[1]}`);
    // The page is loaded again: the screen is built from nothing but the server and this tab.
    first.unmount();
    open();
    expect(await screen.findByRole("checkbox", { name: "A job" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "My own business" })).toBeChecked();
    expect(screen.getByLabelText(/employer/i)).toHaveValue(EMPLOYER);
    expect(screen.getByLabelText("What is your business called?")).toHaveValue(SHOP);
    expect(screen.getByLabelText(`Which projects does ${SHOP} have?`)).toHaveValue(`${WORKS_ON[0]}\n${WORKS_ON[1]}`);
    expect(screen.getByRole("status")).toHaveTextContent("Picked up where you left off");
    // Saving it keeps nothing behind: the next load starts clean.
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/business")).toBe(true));
    expect(Object.keys(window.sessionStorage).filter((k) => k.startsWith("setup-draft:work"))).toEqual([]);
  });

  test("Work: what the business is goes in its own box and is kept as its description; only the projects list becomes projects", async () => {
    const user = userEvent.setup();
    const sentence = `${SHOP} is an independent shop.`;
    const calls = fakeApi(
      routes(
        {
          "POST setup/business": (body) => ({ project: "PRJ-2", name: (body as { name: string }).name, kind: "business", created: true, changeset: "CS-1" }),
          "POST projects": () => ({ id: "PRJ-9" }),
        },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("checkbox", { name: "My own business" }));
    await user.type(screen.getByLabelText("What is your business called?"), SHOP);
    // A separate, optional box asks what it is, above the list of its projects.
    const about = await screen.findByLabelText(`What does ${SHOP} do?`);
    const list = screen.getByLabelText(`Which projects does ${SHOP} have?`);
    expect(about.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(about).not.toBeRequired();
    await user.type(about, sentence);
    await user.click(list);
    await user.paste(`${WORKS_ON[0]}\n${WORKS_ON[1]}`);
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.filter((c) => c.route === "POST setup/business").map((c) => c.body)).toEqual([{ name: SHOP, kind: "business", summary: sentence }]);
    // The description never becomes a project.
    expect(calls.filter((c) => c.route === "POST projects").map((c) => c.body)).toEqual(WORKS_ON.slice(0, 2).map((name) => ({ name, parent: "PRJ-2" })));
  });

  test("Work: a business with only a description and no projects can go on", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes(
        { "POST setup/business": (body) => ({ project: "PRJ-2", name: (body as { name: string }).name, kind: "business", created: true, changeset: "CS-1" }) },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("checkbox", { name: "My own business" }));
    await user.type(screen.getByLabelText("What is your business called?"), SHOP);
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    // No description, no list: the business is saved with its name alone, and nothing is added as a project.
    expect(calls.filter((c) => c.route === "POST setup/business").map((c) => c.body)).toEqual([{ name: SHOP, kind: "business" }]);
    expect(calls.some((c) => c.route === "POST projects")).toBe(false);
  });

  test("Work: a saved business has its own description box above the box for more projects, and a changed description is saved on the business", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes(
        {
          "GET setup/business": () => stateWith([{ ...side("PRJ-3", "business", SHOP, true), summary: "An old sentence." }]),
          "POST projects/PRJ-3": () => ({ ok: true }),
          "POST projects": () => ({ id: "PRJ-9" }),
        },
        CORE.map((id) => step(id, id === "work" ? { done: true } : {})),
        { step: "work" },
      ),
    );
    open();
    const about = await screen.findByLabelText(`What does ${SHOP} do?`);
    expect(about).toHaveValue("An old sentence.");
    const more = screen.getByLabelText(`Add more projects to ${SHOP}`);
    expect(about.compareDocumentPosition(more) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await user.clear(about);
    await user.type(about, "A new sentence.");
    await user.click(more);
    await user.paste(WORKS_ON[0]);
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST projects")).toBe(true));
    expect(calls.filter((c) => c.route === "POST projects/PRJ-3").map((c) => c.body)).toEqual([{ summary: "A new sentence." }]);
    expect(calls.filter((c) => c.route === "POST projects").map((c) => c.body)).toEqual([{ name: WORKS_ON[0], parent: "PRJ-3" }]);
  });

  test("Work: after what a business works on there is one closed line to group some of them; with no group named nothing is grouped and the word program never shows", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes(
        {
          "POST setup/business": (body) => ({ project: "PRJ-2", name: (body as { name: string }).name, kind: "business", created: true, changeset: "CS-1" }),
          "POST projects": () => ({ id: "PRJ-9" }),
        },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("checkbox", { name: "My own business" }));
    await user.type(screen.getByLabelText("What is your business called?"), SHOP);
    await user.click(await screen.findByLabelText(`Which projects does ${SHOP} have?`));
    await user.paste(WORKS_ON.join("\n"));
    const line = screen.getByText("Put some of these under one name (optional)");
    expect(line.closest("details")).not.toHaveAttribute("open");
    expect(document.body.textContent).not.toMatch(/program/i);
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.filter((c) => c.route === "POST projects").map((c) => c.body)).toEqual(WORKS_ON.map((name) => ({ name, parent: "PRJ-2" })));
  });

  test("Work: once a group is named it is said once above the jobs, each with its tick just before its name, and the group is made with the ticked jobs inside it (S-3107)", async () => {
    const user = userEvent.setup();
    const GROUP = "Trade customers";
    const calls = fakeApi(
      routes(
        {
          "POST setup/business": (body) => ({ project: "PRJ-2", name: (body as { name: string }).name, kind: "business", created: true, changeset: "CS-1" }),
          "POST projects": () => ({ id: "PRJ-9" }),
        },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("checkbox", { name: "My own business" }));
    await user.type(screen.getByLabelText("What is your business called?"), SHOP);
    await user.click(await screen.findByLabelText(`Which projects does ${SHOP} have?`));
    await user.paste(WORKS_ON.join("\n"));
    await user.click(screen.getByText("Put some of these under one name (optional)"));
    // No tick boxes before the group has a name.
    expect(screen.queryByRole("checkbox", { name: WORKS_ON[0] })).toBeNull();
    await user.type(screen.getByLabelText("Group name"), GROUP);
    const asked = screen.getByRole("group", { name: `Which of these are in ${GROUP}?` });
    const ticks = WORKS_ON.map((name) => within(asked).getByRole("checkbox", { name }));
    for (const [i, tick] of ticks.entries()) expect(tick.nextElementSibling).toHaveTextContent(WORKS_ON[i]);
    for (const line of within(asked).getAllByRole("listitem")) expect(line).not.toHaveTextContent(GROUP);
    await user.click(ticks[0]);
    await user.click(ticks[1]);
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.filter((c) => c.route === "POST projects").map((c) => c.body)).toEqual([
      { name: GROUP, parent: "PRJ-2" },
      { name: WORKS_ON[0], parent: "PRJ-9" },
      { name: WORKS_ON[1], parent: "PRJ-9" },
      { name: WORKS_ON[2], parent: "PRJ-2" },
    ]);
  });

  test("Work: ticking a project into a group never rewrites the typed list: not a line removed, none moved", async () => {
    const user = userEvent.setup();
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "work" }));
    open();
    await user.click(await screen.findByRole("checkbox", { name: "My own business" }));
    await user.type(screen.getByLabelText("What is your business called?"), SHOP);
    const box = await screen.findByLabelText(`Which projects does ${SHOP} have?`);
    await user.click(box);
    await user.paste(WORKS_ON.join("\n"));
    const before = (box as HTMLTextAreaElement).value;
    await user.click(screen.getByText("Put some of these under one name (optional)"));
    await user.type(screen.getByLabelText("Group name"), "Trade customers");
    for (const name of [WORKS_ON[1], WORKS_ON[0]]) {
      await user.click(screen.getByRole("checkbox", { name }));
      expect((screen.getByLabelText(`Which projects does ${SHOP} have?`) as HTMLTextAreaElement).value).toBe(before);
    }
    await user.click(screen.getByRole("checkbox", { name: WORKS_ON[1] }));
    expect((screen.getByLabelText(`Which projects does ${SHOP} have?`) as HTMLTextAreaElement).value).toBe(before);
  });

  test("Work: a group named with none of its jobs ticked holds Continue back and says so, so a typed name is never lost without a word", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes(
        {
          "POST setup/business": (body) => ({ project: "PRJ-2", name: (body as { name: string }).name, kind: "business", created: true, changeset: "CS-1" }),
          "POST projects": () => ({ id: "PRJ-9" }),
        },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("checkbox", { name: "My own business" }));
    await user.type(screen.getByLabelText("What is your business called?"), SHOP);
    await user.click(await screen.findByLabelText(`Which projects does ${SHOP} have?`));
    await user.paste(WORKS_ON.join("\n"));
    await user.click(screen.getByText("Put some of these under one name (optional)"));
    await user.type(screen.getByLabelText("Group name"), "Trade customers");
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    expect(screen.getByText("Tick the projects that are in Trade customers, or clear its name.")).toBeInTheDocument();
    // Clearing the name lets it go on, and makes only the projects.
    await user.clear(screen.getByLabelText("Group name"));
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.filter((c) => c.route === "POST projects").map((c) => c.body)).toEqual(WORKS_ON.map((name) => ({ name, parent: "PRJ-2" })));
  });

  test("Work: a saved group is listed with the jobs inside it", async () => {
    fakeApi(
      routes(
        {
          "GET setup/business": () => stateWith([side("PRJ-3", "business", SHOP, true)]),
          "GET projects": () => [
            { id: "PRJ-5", name: "Trade customers", parent: "PRJ-3" },
            { id: "PRJ-6", name: WORKS_ON[0], parent: "PRJ-5" },
            { id: "PRJ-7", name: WORKS_ON[1], parent: "PRJ-5" },
            { id: "PRJ-8", name: WORKS_ON[2], parent: "PRJ-3" },
          ],
        },
        CORE.map((id) => step(id, id === "work" ? { done: true } : {})),
        { step: "work" },
      ),
    );
    open();
    const added = await screen.findByRole("region", { name: "Added so far" });
    expect(within(added).getByText(`Projects: Trade customers (${WORKS_ON[0]}, ${WORKS_ON[1]}), ${WORKS_ON[2]}`)).toBeInTheDocument();
  });

  test("Work: Add another business repeats the name and what it works on, and a job and two businesses are saved in order", async () => {
    const user = userEvent.setup();
    const made: Record<string, string> = { [EMPLOYER]: "PRJ-2", [SHOP]: "PRJ-3", [STUDIO]: "PRJ-4" };
    const calls = fakeApi(
      routes(
        {
          "POST setup/business": (body) => {
            const { name, kind } = body as { name: string; kind: "job" | "business" };
            return { project: made[name], name, kind, created: true, changeset: "CS" };
          },
          "POST projects": () => ({ id: "PRJ-9" }),
        },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("checkbox", { name: "A job" }));
    await user.click(screen.getByRole("checkbox", { name: "My own business" }));
    await user.type(screen.getByLabelText("What is your employer called?"), EMPLOYER);
    await user.type(screen.getByLabelText("What is your business called?"), SHOP);
    await user.click(screen.getByRole("button", { name: "Add another business" }));
    const names = screen.getAllByLabelText("What is your business called?");
    expect(names).toHaveLength(2);
    await user.type(names[1], STUDIO);
    await user.click(await screen.findByLabelText(`Which projects does ${STUDIO} have?`));
    await user.paste(WORKS_ON[0]);
    // Each extra business can be taken out again before it is saved.
    expect(screen.getByRole("button", { name: `Remove this business: ${STUDIO}` })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.filter((c) => c.route === "POST setup/business").map((c) => c.body)).toEqual([
      { name: EMPLOYER, kind: "job" },
      { name: SHOP, kind: "business" },
      { name: STUDIO, kind: "business" },
    ]);
    expect(calls.filter((c) => c.route === "POST projects").map((c) => c.body)).toEqual([{ name: WORKS_ON[0], parent: "PRJ-4" }]);
  });

  test("Work: sides already saved are listed with their projects and stay ticked; Just me can't be picked", async () => {
    fakeApi(
      routes(
        {
          "GET setup/business": () => stateWith([side("PRJ-2", "job", EMPLOYER), side("PRJ-3", "business", SHOP, true)]),
          "GET projects": () => WORKS_ON.slice(0, 2).map((name, i) => ({ id: `PRJ-${i + 5}`, name, parent: "PRJ-3" })),
        },
        CORE.map((id) => step(id, id === "work" ? { done: true } : {})),
        { step: "work" },
      ),
    );
    open();
    const added = await screen.findByRole("region", { name: "Added so far" });
    const rows = within(added).getAllByRole("listitem");
    expect(rows.map((r) => r.getAttribute("data-kind"))).toEqual(["job", "business"]);
    expect(rows[1]).toHaveTextContent(`Projects: ${WORKS_ON[0]}, ${WORKS_ON[1]}`);
    expect(rows[0]).toHaveTextContent("Nothing under it yet.");
    // A side that is saved keeps its box ticked, and can't be unticked (which would be going back to just me).
    expect(screen.getByRole("checkbox", { name: "A job" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "A job" })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: "My own business" })).toBeChecked();
    // Remove is always offered, so what the screen says about it is so.
    expect(within(rows[0]).getByRole("button", { name: `Remove ${EMPLOYER}` })).toBeInTheDocument();
    expect(within(rows[1]).getByRole("button", { name: `Remove ${SHOP}` })).toBeInTheDocument();
    expect(screen.getByText(/stays part of this/)).toBeInTheDocument();
  });

  test("Work: a side with something filed under it keeps Remove, says what is filed, and asks where it goes", async () => {
    const user = userEvent.setup();
    const filed = { ...side("PRJ-2", "job", EMPLOYER), filed: 2 };
    const calls = fakeApi(
      routes(
        {
          "GET setup/business": () => stateWith([filed]),
          "POST sides/PRJ-2/remove": () => ({ changeset: "CS-9", acts: [], names: [] }),
        },
        CORE.map((id) => step(id, id === "work" ? { done: true } : {})),
        { step: "work" },
      ),
    );
    open();
    const added = await screen.findByRole("region", { name: "Added so far" });
    // Never "Nothing under it yet" while a person is filed there.
    expect(within(added).queryByText("Nothing under it yet.")).toBeNull();
    expect(within(added).getByText("2 people and items are filed under it.")).toBeInTheDocument();
    expect(screen.getByText(/if anything is filed under it, you choose where that goes/)).toBeInTheDocument();
    await user.click(within(added).getByRole("button", { name: `Remove ${EMPLOYER}` }));
    const ask = await within(added).findByRole("group", { name: "What happens to the projects and to-dos in Employer Example?" });
    expect(ask).toBeInTheDocument();
    await user.click(within(ask).getByRole("button", { name: /^Move them to/ }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST sides/PRJ-2/remove")?.body).toEqual({ where: "personal", organization: "keep" }));
  });

  test("Work: each business is its own block, its name with Remove beside it and its own boxes under it, and a new one has a heading too", async () => {
    const user = userEvent.setup();
    fakeApi(
      routes(
        { "GET setup/business": () => stateWith([side("PRJ-3", "business", SHOP, true), side("PRJ-4", "business", STUDIO, true)]) },
        CORE.map((id) => step(id, id === "work" ? { done: true } : {})),
        { step: "work" },
      ),
    );
    open();
    const added = await screen.findByRole("region", { name: "Added so far" });
    const blocks = Array.from(added.querySelectorAll<HTMLElement>("[data-saved-side]"));
    expect(blocks.map((b) => b.getAttribute("data-saved-side"))).toEqual(["PRJ-3", "PRJ-4"]);
    // The first business's Remove is in its own block, and the boxes after it belong to it, not to the next business.
    expect(within(blocks[0]).getByRole("button", { name: `Remove ${SHOP}` })).toBeInTheDocument();
    expect(within(blocks[0]).getByLabelText(`Add more projects to ${SHOP}`)).toBeInTheDocument();
    expect(within(blocks[0]).queryByRole("button", { name: `Remove ${STUDIO}` })).toBeNull();
    expect(within(blocks[1]).getByRole("button", { name: `Remove ${STUDIO}` })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add another business" }));
    expect(await screen.findByRole("heading", { level: 3, name: "A new business" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("What is your business called?"), "Third Example");
    expect(screen.getByRole("heading", { level: 3, name: "Third Example" })).toBeInTheDocument();
  });

  test("Work: going Back and changing a name renames the side's project and never posts the name again", async () => {
    const user = userEvent.setup();
    let name = SHOP;
    const calls = fakeApi(
      routes(
        {
          "GET setup/business": () => stateWith([side("PRJ-3", "business", name)]),
          "POST projects/PRJ-3": (body) => {
            name = (body as { name: string }).name;
            return { ok: "PRJ-3" };
          },
        },
        CORE.map((id) => step(id, id === "work" ? { done: true } : {})),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("button", { name: `Rename ${SHOP}` }));
    const field = screen.getByLabelText(`New name for ${SHOP}`);
    expect(field).toHaveValue(SHOP);
    await user.clear(field);
    await user.type(field, STUDIO);
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST projects/PRJ-3")).toBeDefined());
    expect(calls.find((c) => c.route === "POST projects/PRJ-3")!.body).toEqual({ name: STUDIO });
    expect(await screen.findByText(STUDIO)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.some((c) => c.route === "POST setup/business" || c.route === "POST setup/work")).toBe(false);
  });

  test("Work: Remove takes a side made here back out at once, and the toast's Undo calls the restore route", async () => {
    const user = userEvent.setup();
    const sideA = side("PRJ-2", "job", EMPLOYER);
    const sideB = { ...side("PRJ-3", "business", SHOP, true), hours: "any" as const };
    let sides = [sideA, sideB];
    const calls = fakeApi(
      routes(
        {
          "GET setup/business": () => stateWith(sides, sides.length ? "work" : null),
          "POST setup/sides/PRJ-3/remove": () => ((sides = [sideA]), stateWith(sides)),
          "POST setup/sides/PRJ-3/restore": () => ((sides = [sideA, sideB]), stateWith(sides)),
        },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("button", { name: `Remove ${SHOP}` }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/sides/PRJ-3/remove")).toBe(true));
    await waitFor(() => expect(screen.queryByRole("button", { name: `Rename ${SHOP}` })).toBeNull());
    expect(await screen.findByText(`Removed ${SHOP}.`)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST setup/sides/PRJ-3/restore")).toBeDefined());
    expect(calls.find((c) => c.route === "POST setup/sides/PRJ-3/restore")!.body).toEqual({ kind: "business", position: 1, hours: "any" });
    expect(await screen.findByRole("button", { name: `Rename ${SHOP}` })).toBeInTheDocument();
  });

  test("Work: a removal that couldn't be saved says so and offers Try again, which removes it", async () => {
    const user = userEvent.setup();
    const sideA = side("PRJ-2", "job", EMPLOYER);
    const sideB = side("PRJ-3", "business", SHOP, true);
    let sides = [sideA, sideB];
    let fail = true;
    const calls = fakeApi(
      routes(
        {
          "GET setup/business": () => stateWith(sides, sides.length ? "work" : null),
          "POST setup/sides/PRJ-3/remove": () => (fail ? new Refuse(500, "") : ((sides = [sideA]), stateWith(sides))),
        },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("button", { name: `Remove ${SHOP}` }));
    const problem = await screen.findByRole("alert");
    fail = false;
    await user.click(within(problem).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(calls.filter((c) => c.route === "POST setup/sides/PRJ-3/remove")).toHaveLength(2));
    await waitFor(() => expect(screen.queryByRole("button", { name: `Rename ${SHOP}` })).toBeNull());
  });

  test("Work: Remove of the only side leaves Just me chosen", async () => {
    const user = userEvent.setup();
    let sides = [side("PRJ-3", "business", SHOP, true)];
    const calls = fakeApi(
      routes(
        {
          "GET setup/business": () => stateWith(sides, sides.length ? "work" : null),
          "POST setup/sides/PRJ-3/remove": () => ((sides = []), stateWith([], null)),
        },
        CORE.map((id) => step(id)),
        { step: "work" },
      ),
    );
    open();
    await user.click(await screen.findByRole("button", { name: `Remove ${SHOP}` }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/sides/PRJ-3/remove")).toBe(true));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Added so far" })).toBeNull());
    // Neither box is ticked any more: just me.
    expect(screen.getByRole("checkbox", { name: "A job" })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "My own business" })).not.toBeChecked();
  });

  test("Your AI account: spending is one sentence with its starting amounts, and Continue saves a change to them", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes(
        { ...WITH_SERVICE, "POST settings": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }) },
        CORE.map((id) => step(id, id === "ai" ? { done: true } : {})),
        { step: "ai" },
      ),
    );
    open();
    expect(await screenTitle()).toHaveTextContent("Your AI account");
    const line = await screen.findByText(/It asks you before anything over/);
    expect(line).toHaveTextContent("It asks you before anything over $0.10, and stops for the day at $2.");
    await user.click(within(line).getByRole("button", { name: "Change" }));
    const confirm = screen.getByLabelText("Ask me before anything over");
    const day = screen.getByLabelText("Stop for the day at");
    expect(confirm).toHaveValue("$0.10");
    expect(day).toHaveValue("$2.00");
    expect(screen.getByText(/Starts at \$0\.10/)).toBeInTheDocument();
    expect(screen.getByText(/Starts at \$2/)).toBeInTheDocument();
    // There is no Save of its own: the screen's Continue is the one button.
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    await user.clear(day);
    await user.type(day, "5");
    await waitFor(() => expect(day).toHaveValue("5"), { timeout: 3000 });
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST settings")).toBe(true));
    expect(calls.find((c) => c.route === "POST settings")!.body).toEqual({
      changes: { "ai.budgets.per_day_usd": 5 },
      reset: [],
      fingerprint: "fp-1",
      by_setup: true,
    });
    expect(await screen.findByRole("heading", { level: 2, name: "Mail and calendar" }, { timeout: 5000 })).toBeInTheDocument();
  });

  test("a spending amount that is not a number stops Continue, and says why", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes(WITH_SERVICE, CORE.map((id) => step(id, id === "ai" ? { done: true } : {})), { step: "ai" }));
    open();
    await user.click(await screen.findByRole("button", { name: "Change" }));
    const day = screen.getByLabelText("Stop for the day at");
    await user.clear(day);
    await user.type(day, "lots");
    expect((await screen.findAllByText("Use a number, such as 0.10.")).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    expect(calls.some((c) => c.route === "POST settings")).toBe(false);
  });

  // A step reads the settings once however many parts of it ask, and moving on to the next step does not ask again.
  test("skipping the AI step and arriving on the next one asks for the settings once", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes({ ...WITH_SERVICE, "POST setup/ai/skip": () => ({ ok: "ai" }) }, CORE.map((id) => step(id)), { step: "ai" }));
    open();
    await user.click(await screen.findByRole("button", { name: "Skip for now" }));
    await user.click(await screen.findByRole("button", { name: "Leave it out" }));
    await screen.findByRole("heading", { level: 2, name: /mail/i });
    expect(calls.filter((c) => c.route === "GET settings")).toHaveLength(1);
  });

  test("Your AI account: Continue says what is missing until a service is chosen, and Skip for now skips it", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes({ ...WITH_SERVICE, "POST setup/ai/skip": () => ({ ok: "ai" }) }, CORE.map((id) => step(id)), { step: "ai" }));
    open();
    await screen.findByRole("radio", { name: /Service A/ });
    const go = screen.getByRole("button", { name: "Continue" });
    expect(go).toBeDisabled();
    expect(screen.getByText("Choose an AI service to go on.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Skip for now" }));
    // Nothing is left out until the confirmation says what that gives up and is answered.
    expect(calls.some((c) => c.route === "POST setup/ai/skip")).toBe(false);
    expect(screen.getByText(/reads nothing and drafts nothing/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Leave it out" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/ai/skip")).toBe(true));
  });

  test("Backups: with no drive found the folder form, and the one button says Continue", async () => {
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "backup" }));
    open();
    expect(await screenTitle()).toHaveTextContent("Backups");
    expect(await screen.findByLabelText("Folder")).toBeInTheDocument();
    const go = screen.getByRole("button", { name: "Continue" });
    expect(go).toBeDisabled();
    // The body already says what to do (a Choose a folder button and the named fallback), so the footer doesn't say it again.
    expect(screen.queryByText("Choose a folder to go on.")).toBeNull();
    expect(screen.getByText("No cloud drive found? Use a USB drive, or skip for now.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Choose a folder" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Check" })).toBeNull();
  });

  test("Backups: Continue saves the drive found and moves on", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes(
        {
          "GET setup/backup-folders": () => ({ folders: [{ name: "Drive One", recommended: true }], shown: "Backups › Example App" }),
          "POST setup/backup-folder/cloud": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }),
        },
        CORE.map((id) => step(id)),
        { step: "backup" },
      ),
    );
    open();
    const first = await screen.findByRole("radio", { name: /Drive One/ });
    expect(first).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/backup-folder/cloud")).toBe(true));
    expect(await screen.findByRole("heading", { level: 2, name: "Where things stand" }, { timeout: 5000 })).toBeInTheDocument();
  });

  test("People: one add row for the step, saved with the relation and the side picked in it; the people added are listed under their side", async () => {
    const user = userEvent.setup();
    let added = false;
    const calls = fakeApi(
      routes(
        {
          "GET people": () => (added ? [{ id: "PER-9", version: 1, name: "Pat Kin", role: null, aliases: [], status: "active", is_pm: false, relation: "my sister", side: "personal", sides: [PERSONAL] }] : []),
          "GET setup/business": () => stateWith([side("PRJ-2", "job", EMPLOYER), side("PRJ-3", "business", SHOP)]),
          "POST people": () => {
            added = true;
            return { id: "PER-9" };
          },
        },
        CORE.map((id) => step(id)),
        { step: "people" },
      ),
    );
    open();
    expect(await screenTitle()).toHaveTextContent("People");
    expect(screen.getByText(/You can skip this: the assistant asks about names it doesn't recognize/)).toBeInTheDocument();
    // There is one add row for the whole step, not a form for each side.
    const row = await screen.findByRole("form", { name: "Add someone" });
    expect(screen.getAllByRole("form")).toHaveLength(1);
    expect(within(row).getByLabelText("Name")).toBeInTheDocument();
    expect(within(row).getByLabelText(/^Email/)).toBeInTheDocument();
    expect(within(row).getByLabelText("Where they belong")).toHaveTextContent("Personal");
    expect(within(await snapshotOf(within(row).getByLabelText("Where they belong"))).getAllByRole("option").map((o) => o.textContent)).toEqual(["Personal", EMPLOYER, SHOP]);
    await user.type(within(row).getByLabelText("Name"), "Pat Kin");
    await user.selectOptions(within(row).getByLabelText("Who they are"), "sister");
    await user.click(within(row).getByRole("button", { name: "Add" }));
    expect(await screen.findByRole("region", { name: "The people in your life" })).toHaveTextContent(/Pat Kin\s*your sister/);
    expect(calls.find((c) => c.route === "POST people")!.body).toEqual({ full_name: "Pat Kin", aliases: [], sides: [PERSONAL], relation: "my sister" });
    // Paste a list is a link under the row, in the ink with an underline (the secondary path is not the loudest thing on the page).
    expect(screen.getByRole("button", { name: "Paste a list" }).className).toMatch(/pasteLink/);
  });

  describe("People: the personal side", () => {
    const personalOnly = (over: Record<string, (body: unknown) => unknown> = {}) =>
      fakeApi(routes(over, CORE.map((id) => step(id)), { step: "people" }));
    const addRow = async () => screen.findByRole("form", { name: "Add someone" });
    const relationBox = async () => within(await addRow()).getByLabelText("Who they are");

    test("with no business the add row has no Side and the relation box starts empty, so no one is filed under a relation nobody chose", async () => {
      const user = userEvent.setup();
      const calls = personalOnly({ "POST people": () => ({ id: "PER-9" }) });
      open();
      const box = await relationBox();
      expect(box).toHaveValue("");
      expect(within(await snapshotOf(box)).getAllByRole("option")[0]).toHaveTextContent("Choose…");
      expect(within(await addRow()).queryByLabelText("Where they belong")).toBeNull();
      // A name alone can be added: the relation is left empty, never guessed.
      await user.type(within(await addRow()).getByLabelText("Name"), "Pat Kin");
      await user.click(within(await addRow()).getByRole("button", { name: "Add" }));
      await waitFor(() => expect(calls.some((c) => c.route === "POST people")).toBe(true));
      expect(calls.find((c) => c.route === "POST people")!.body).toEqual({ full_name: "Pat Kin", aliases: [], side: "personal", relation: null });
    });

    test("an email is optional: left blank it is not sent, and one that is typed goes through as how to reach them", async () => {
      const user = userEvent.setup();
      const calls = personalOnly({ "POST people": () => ({ id: "PER-9" }) });
      open();
      const form = await addRow();
      await user.type(within(form).getByLabelText("Name"), "Pat Kin");
      await user.click(within(form).getByRole("button", { name: "Add" }));
      await waitFor(() => expect(calls.some((c) => c.route === "POST people")).toBe(true));
      expect(calls.find((c) => c.route === "POST people")!.body).toEqual({ full_name: "Pat Kin", aliases: [], side: "personal", relation: null });
      await user.type(within(form).getByLabelText("Name"), "Lee Kin");
      await user.type(within(form).getByLabelText(/^Email/), "lee@example.com");
      await user.click(within(form).getByRole("button", { name: "Add" }));
      await waitFor(() => expect(calls.filter((c) => c.route === "POST people")).toHaveLength(2));
      expect(calls.filter((c) => c.route === "POST people")[1].body).toEqual({ full_name: "Lee Kin", aliases: [], side: "personal", relation: null, how_to_reach: { email: ["lee@example.com"] } });
    });

    test("an email that isn't one is said so under the Email box, adds nobody, and keeps what was typed; corrected, Add adds the person (S-1796)", async () => {
      const user = userEvent.setup();
      const calls = personalOnly({ "POST people": () => ({ id: "PER-9" }) });
      open();
      const form = await addRow();
      await user.type(within(form).getByLabelText("Name"), "Lee Kin");
      await user.type(within(form).getByLabelText(/^Email/), "lee-at-example");
      await user.click(within(form).getByRole("button", { name: "Add" }));
      expect(await within(form).findByRole("alert")).toHaveTextContent("That doesn't look like an email address");
      expect(within(form).getByLabelText(/^Email/)).toHaveAttribute("aria-invalid", "true");
      expect(within(form).getByLabelText("Name")).toHaveValue("Lee Kin");
      expect(calls.some((c) => c.route === "POST people")).toBe(false);
      // S-1796: correcting the address clears the message, and Add then adds the person.
      await user.clear(within(form).getByLabelText(/^Email/));
      await user.type(within(form).getByLabelText(/^Email/), "lee@example.com");
      expect(within(form).queryByRole("alert")).toBeNull();
      expect(within(form).getByRole("button", { name: "Add" })).toBeEnabled();
      await user.click(within(form).getByRole("button", { name: "Add" }));
      await waitFor(() => expect(calls.some((c) => c.route === "POST people")).toBe(true));
      expect(calls.find((c) => c.route === "POST people")!.body).toEqual({ full_name: "Lee Kin", aliases: [], side: "personal", relation: null, how_to_reach: { email: ["lee@example.com"] } });
    });

    test("a refusal of what is typed says so under the Name box it belongs to, not under the list or the button (G5c)", async () => {
      const user = userEvent.setup();
      personalOnly({ "POST people": () => new Refuse(409, "That address is already Sam's.") });
      open();
      const form = await addRow();
      await user.type(within(form).getByLabelText("Name"), "Sam Twin");
      await user.click(within(form).getByRole("button", { name: "Add" }));
      const said = await within(form).findByRole("alert");
      expect(said).toHaveTextContent("That address is already Sam's.");
      // It stands inside the Name field, and the box points to it.
      expect(said.closest("[data-field]")).toContainElement(within(form).getByLabelText("Name"));
      expect(within(form).getByLabelText("Name")).toHaveAttribute("aria-describedby", said.id);
    });

    test.each([["Rosa"], ["李小龙"], ["Anna Bank"], ["BOB SMITH"], ["Jo (plumber)"]])("a name typed in the row is taken as it is, whatever it looks like: %s (S-2405)", async (typed) => {
      const user = userEvent.setup();
      const people: S["PersonView"][] = [];
      const calls = personalOnly({
        "GET people": () => [...people],
        "POST people": (body: unknown) => {
          people.push(person("PER-9", (body as S["PersonIn"]).full_name));
          return { id: "PER-9" };
        },
      });
      open();
      const form = await addRow();
      await user.type(within(form).getByLabelText("Name"), typed);
      await user.click(within(form).getByRole("button", { name: "Add" }));
      expect(await screen.findByRole("button", { name: `Remove ${typed}` })).toBeInTheDocument();
      expect(calls.find((c) => c.route === "POST people")?.body).toMatchObject({ full_name: typed });
      // The strict reading of a pasted list is not asked about a name typed on purpose.
      expect(calls.some((c) => c.route === "POST setup/people-paste/preview")).toBe(false);
      expect(within(form).getByLabelText("Name")).toHaveValue("");
    });

    test("a name with no letter in it is refused in words, nothing is added, and the cursor stays in the Name box (S-2405)", async () => {
      const user = userEvent.setup();
      const calls = personalOnly();
      open();
      const form = await addRow();
      await user.type(within(form).getByLabelText("Name"), "555 0100");
      await user.click(within(form).getByRole("button", { name: "Add" }));
      expect(await within(form).findByRole("alert")).toHaveTextContent("That has no letters in it.");
      expect(calls.some((c) => c.route === "POST people")).toBe(false);
      expect(within(form).getByLabelText("Name")).toHaveFocus();
    });

    test("a word that can name a company gets a hint, from the setting's own words, and Add still works (S-2405)", async () => {
      const user = userEvent.setup();
      const calls = fakeApi(routes({ "POST people": () => ({ id: "PER-9" }) }, CORE.map((id) => step(id)), { step: "people" }, { company_words: ["bank", "store"] }));
      open();
      const form = await addRow();
      const box = within(form).getByLabelText("Name");
      await user.type(box, "Anna Banks");
      expect(form.querySelector("[data-reads-as-company]")).toBeNull();
      await user.type(box, "{Backspace}");
      await waitFor(() => expect(box).toHaveAccessibleDescription("This can read as a company's name. It is added as a person."));
      await user.click(within(form).getByRole("button", { name: "Add" }));
      await waitFor(() => expect(calls.find((c) => c.route === "POST people")?.body).toMatchObject({ full_name: "Anna Bank" }));
    });

    test("the people ticked are added by the button at the foot, which says how many, and the next step opens (S-2403)", async () => {
      const user = userEvent.setup();
      const people: S["PersonView"][] = [];
      let suggested = SUGGESTED;
      const calls = fakeApi(
        routes(
          {
            // The step is done once someone is added, as the server has it.
            "GET setup": () => setupView(CORE.map((id) => step(id, id === "people" ? { done: people.length > 0 } : {})), { walkthrough: { open: true, step: "people" } }),
            "GET people": () => [...people],
            "GET setup/people-suggestions": () => suggested,
            "POST setup/people-add": (body: unknown) => {
              const { full_name, address } = body as { full_name: string; address: string };
              people.push(person(`PER-${people.length + 1}`, full_name));
              suggested = { people: suggested.people.filter((p) => p.address !== address) };
              return { id: "PER-9" };
            },
          },
          CORE.map((id) => step(id)),
          { step: "people" },
        ),
      );
      open();
      await user.click(await screen.findByRole("checkbox", { name: "Casey Kin" }));
      expect(screen.getByRole("button", { name: "Add 1 and go on" })).toBeEnabled();
      await user.click(screen.getByRole("checkbox", { name: "Lee Kin" }));
      expect(screen.queryByRole("button", { name: "Skip for now" })).toBeNull();
      await user.click(screen.getByRole("button", { name: "Add 2 and go on" }));
      expect(await screen.findByRole("heading", { level: 2, name: "Backups" }, { timeout: 5000 })).toBeInTheDocument();
      expect(calls.filter((c) => c.route === "POST setup/people-add").map((c) => (c.body as { full_name: string }).full_name)).toEqual(["Casey Kin", "Lee Kin"]);
      expect(calls.some((c) => c.route === "POST setup/people/skip")).toBe(false);
    });

    test("someone the foot's button couldn't add stays ticked and keeps the person on the step, with the reason (S-2403)", async () => {
      const user = userEvent.setup();
      let refuse = true;
      personalOnly({
        "GET setup/people-suggestions": () => SUGGESTED,
        "POST setup/people-add": () => (refuse ? new Refuse(422, "The disk is full.") : { id: "PER-9" }),
      });
      open();
      await user.click(await screen.findByRole("checkbox", { name: "Casey Kin" }));
      await user.click(screen.getByRole("button", { name: "Add 1 and go on" }));
      expect(await screen.findByText(/Casey Kin: The disk is full\./)).toBeInTheDocument();
      expect(screen.getByRole("heading", { level: 2, name: "People" })).toBeInTheDocument();
      expect(screen.getByRole("checkbox", { name: "Casey Kin" })).toBeChecked();
      refuse = false;
      await user.click(screen.getByRole("button", { name: "Add 1 and go on" }));
      expect(await screen.findByRole("heading", { level: 2, name: "Backups" }, { timeout: 5000 })).toBeInTheDocument();
    });

    test("someone ticked whose name is saved already is asked about before the step goes on; unticking them lets it go (S-2403)", async () => {
      const user = userEvent.setup();
      const calls = personalOnly({
        "GET people": () => [person("P-7", "Casey Kin", { is_pm: false })],
        "GET setup/people-suggestions": () => SUGGESTED,
        "POST setup/people-add": () => new Refuse(409, "Casey Kin is saved already.", { "X-Cockpit-Needs": "on-file" }),
      });
      open();
      await user.click(await screen.findByRole("checkbox", { name: "Casey Kin" }));
      await user.click(screen.getByRole("button", { name: "Add 1 and go on" }));
      expect(await screen.findByRole("button", { name: "That's them" })).toBeInTheDocument();
      expect(screen.getByRole("heading", { level: 2, name: "People" })).toBeInTheDocument();
      expect(await screen.findByText("Say whether Casey Kin is the person you have saved, or untick them, to go on.")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Add 1 and go on" })).toBeDisabled();
      await user.click(screen.getByRole("checkbox", { name: "Casey Kin" }));
      expect(screen.queryByRole("button", { name: "That's them" })).toBeNull();
      expect(document.querySelector("[data-step-footer]")).not.toHaveTextContent("Say whether");
      expect(calls.filter((c) => c.route === "POST setup/people-add")).toHaveLength(1);
    });

    test("a person typed in the row, or a pasted list not added, holds the button at the foot with the reason until it is added or cleared (S-2403)", async () => {
      const user = userEvent.setup();
      const calls = personalOnly();
      open();
      const form = await addRow();
      const go = () => screen.getByRole("button", { name: "Skip for now" });
      expect(go()).toBeEnabled();
      await user.type(within(form).getByLabelText(/^Email/), "pat@example.com");
      expect(go()).toBeDisabled();
      expect(screen.getByText("Press Add for the person you typed, or clear the boxes, to go on.")).toBeInTheDocument();
      await user.clear(within(form).getByLabelText(/^Email/));
      expect(go()).toBeEnabled();
      await user.click(screen.getByRole("button", { name: "Paste a list" }));
      await user.type(screen.getByLabelText(/^One name per line/), "Casey Kin");
      expect(go()).toBeDisabled();
      expect(screen.getByText("Add the people in your pasted list, or clear its box, to go on.")).toBeInTheDocument();
      expect(calls.some((c) => c.route === "POST setup/people/skip")).toBe(false);
      await user.clear(screen.getByLabelText(/^One name per line/));
      expect(go()).toBeEnabled();
    });

    test("going Back and coming again keeps who was ticked (S-2403)", async () => {
      const user = userEvent.setup();
      personalOnly({ "GET setup/people-suggestions": () => SUGGESTED });
      open();
      await user.click(await screen.findByRole("checkbox", { name: "Casey Kin" }));
      await user.click(screen.getByRole("button", { name: "Back" }));
      await screen.findByRole("heading", { level: 2, name: "Mail and calendar" }, { timeout: 5000 });
      await user.click(screen.getByRole("button", { name: /^People/ }));
      expect(await screen.findByRole("checkbox", { name: "Casey Kin" })).toBeChecked();
      expect(screen.getByRole("button", { name: "Add 1 and go on" })).toBeEnabled();
    });

    test("a name typed while the last one is still being added stays in the Name box", async () => {
      const user = userEvent.setup();
      let answer: (value: unknown) => void = () => undefined;
      const held = new Promise((resolve) => (answer = resolve));
      const calls = personalOnly({ "POST people": () => held });
      open();
      const form = await addRow();
      const name = within(form).getByLabelText("Name");
      await user.type(name, "Pat Kin");
      await user.click(within(form).getByRole("button", { name: "Add" }));
      await waitFor(() => expect(calls.some((c) => c.route === "POST people")).toBe(true));
      await user.type(name, "Q");
      answer({ id: "PER-9" });
      await waitFor(() => expect(calls.filter((c) => c.route === "GET people").length).toBeGreaterThan(1));
      await waitFor(() => expect(within(form).getByRole("button", { name: "Add" })).toBeEnabled());
      expect(name).toHaveValue("Pat KinQ");
    });

    test("the pasted-list box has a label that says what to type, and the link that opens it is in the ink with an underline (Y07-10)", async () => {
      const user = userEvent.setup();
      personalOnly();
      open();
      await user.click(await screen.findByRole("button", { name: "Paste a list" }));
      const box = await screen.findByLabelText(/^One name per line\./);
      expect(box.tagName).toBe("TEXTAREA");
      expect(box).toHaveFocus();
    });

    test("the list splits sister and brother and adds a landlord, a school and a tradesperson", async () => {
      personalOnly();
      open();
      const options = within(await snapshotOf(await relationBox())).getAllByRole("option").map((o) => o.textContent);
      expect(options).toEqual(expect.arrayContaining(["your sister", "your brother", "your landlord", "your school", "a tradesperson"]));
      expect(options).not.toContain("your sister or brother");
    });

    test("Someone else needs the person's own words before it can be added", async () => {
      const user = userEvent.setup();
      personalOnly();
      open();
      const row = await addRow();
      await user.type(within(row).getByLabelText("Name"), "Pat Kin");
      await user.selectOptions(within(row).getByLabelText("Who they are"), "other");
      expect(within(row).getByRole("button", { name: "Add" })).toBeDisabled();
      await user.type(within(row).getByLabelText("How they relate to you, in your words"), "my dentist");
      expect(within(row).getByRole("button", { name: "Add" })).toBeEnabled();
    });

    test("after Add the relation box is empty again, so the next person is not filed under the last choice", async () => {
      const user = userEvent.setup();
      personalOnly({ "POST people": () => ({ id: "PER-9" }) });
      open();
      const row = await addRow();
      await user.type(within(row).getByLabelText("Name"), "Pat Kin");
      await user.selectOptions(within(row).getByLabelText("Who they are"), "sister");
      await user.click(within(row).getByRole("button", { name: "Add" }));
      await waitFor(() => expect(within(row).getByLabelText("Name")).toHaveValue(""));
      expect(within(row).getByLabelText("Who they are")).toHaveValue("");
    });

    test("someone added with no relation can be given one from the list, including Someone else in the person's own words", async () => {
      const user = userEvent.setup();
      const kin = { id: "PER-9", version: 1, name: "Casey Kin", role: null, aliases: [], status: "active", is_pm: false, relation: null, side: "personal" };
      const calls = personalOnly({ "GET people": () => [kin], "POST people/PER-9": () => ({ id: "PER-9" }) });
      open();
      const box = await screen.findByLabelText("How Casey Kin relates to you");
      expect(within(await snapshotOf(box)).getAllByRole("option").map((o) => o.textContent)).toContain("Someone else");
      await user.selectOptions(box, "other");
      const words = await screen.findByLabelText("How they relate to you, in your words");
      expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
      await user.type(words, "my dentist");
      await user.click(screen.getByRole("button", { name: "Save" }));
      await waitFor(() => expect(calls.find((c) => c.route === "POST people/PER-9")?.body).toEqual({ relation: "my dentist", read_version: 1 }));
    });

    const SUGGESTED = { people: [
      { name: "Casey Kin", address: "casey@example.com", count: 4, why: "Someone you deal with." },
      { name: "Lee Kin", address: "lee@example.com", count: 1, why: "Someone you deal with." },
    ] };

    test("the people the person writes to are suggested, one row each with a tick box, and Add these adds the ticked rows with no relation", async () => {
      const user = userEvent.setup();
      let suggested = SUGGESTED;
      const calls = personalOnly({
        "GET setup/people-suggestions": () => suggested,
        "POST setup/people-add": () => {
          suggested = { people: SUGGESTED.people.slice(1) };
          return { id: "PER-9" };
        },
      });
      open();
      const list = await screen.findByRole("region", { name: "People you write to" });
      expect(within(list).getAllByRole("listitem").map((li) => li.textContent)).toEqual([expect.stringContaining("Casey Kin"), expect.stringContaining("Lee Kin")]);
      expect(list).toHaveTextContent("casey@example.com");
      expect(list).toHaveTextContent("4 messages");
      expect(list).toHaveTextContent("Someone you deal with.");
      // Nothing is ticked, so nothing can be added yet.
      expect(within(list).getByRole("button", { name: "Add these" })).toBeDisabled();
      expect(within(list).getAllByRole("checkbox")).toHaveLength(2);
      await user.click(within(list).getByRole("checkbox", { name: "Casey Kin" }));
      await user.click(within(list).getByRole("button", { name: "Add these" }));
      await waitFor(() => expect(calls.some((c) => c.route === "POST setup/people-add")).toBe(true));
      // The address the mail showed goes with the name, to be kept as the way to reach them; only the ticked row is added.
      expect(calls.filter((c) => c.route === "POST setup/people-add").map((c) => c.body)).toEqual([{ full_name: "Casey Kin", aliases: [], address: "casey@example.com", side: "personal" }]);
      // The one added leaves the suggestions.
      await waitFor(() => expect(within(screen.getByRole("region", { name: "People you write to" })).queryByText("Casey Kin")).toBeNull());
      expect(screen.getByText("Lee Kin")).toBeInTheDocument();
    });

    test("Leave these out sends the ticked addresses and they leave the list and nobody is added", async () => {
      const user = userEvent.setup();
      let suggested = SUGGESTED;
      const calls = personalOnly({
        "GET setup/people-suggestions": () => suggested,
        "POST setup/people-suggestions/leave-out": () => {
          suggested = { people: SUGGESTED.people.slice(1) };
          return { ok: "1" };
        },
      });
      open();
      const list = await screen.findByRole("region", { name: "People you write to" });
      await user.click(within(list).getByRole("checkbox", { name: "Casey Kin" }));
      await user.click(within(list).getByRole("button", { name: "Leave these out" }));
      await waitFor(() => expect(calls.find((c) => c.route === "POST setup/people-suggestions/leave-out")?.body).toEqual({ addresses: ["casey@example.com"] }));
      expect(calls.some((c) => c.route === "POST setup/people-add")).toBe(false);
      await waitFor(() => expect(within(screen.getByRole("region", { name: "People you write to" })).queryByText("Casey Kin")).toBeNull());
    });

    test.each([
      ["no_account", "No assistant is chosen yet"],
      ["not_yet", "Your mail has not been read yet"],
      ["working", "The assistant is reading who you deal with"],
      ["waiting", "is waiting for your go"],
      ["looked", "looked at who you deal with in your mail and found no one new you write to"],
      ["reading_more", "The rest of your year of mail is still being read"],
      ["too_little", "holds too little so far to tell who you deal with"],
    ])("with no offer and the look at %s the step says so in plain words, with no tick boxes and a way to add by hand", async (state, words) => {
      personalOnly({ "GET setup/people-suggestions": () => ({ people: [], state }) });
      open();
      const list = await screen.findByRole("region", { name: "People you write to" });
      expect(list).toHaveTextContent(words);
      expect(list).toHaveTextContent("Add anyone by hand below");
      expect(within(list).queryAllByRole("checkbox")).toHaveLength(0);
      expect(screen.getByRole("button", { name: "Paste a list" })).toBeInTheDocument();
    });

    test("people the assistant added are said with how many, never that it found no one, and there is nothing to tick (S-1975)", async () => {
      personalOnly({ "GET setup/people-suggestions": () => ({ people: [], state: "looked", added: 2 }) });
      open();
      const list = await screen.findByRole("region", { name: "People you write to" });
      expect(list).toHaveTextContent("added 2 people you write to");
      expect(list).not.toHaveTextContent("found no one");
      expect(within(list).queryAllByRole("checkbox")).toHaveLength(0);
    });

    test("with no offer and a first read waiting for the mail service, People says until when (S-0667)", async () => {
      const until = inHours(2);
      personalOnly({ "GET setup/people-suggestions": () => ({ people: [], state: "not_yet", until }) });
      open();
      const list = await screen.findByRole("region", { name: "People you write to" });
      expect(list).toHaveTextContent("waiting for the mail service");
      expect(list).toHaveTextContent(clockTime(until));
    });

    test("a first look that waits for the go shows its estimate and a button that starts it, with the way to add by hand still there", async () => {
      const user = userEvent.setup();
      const calls = personalOnly({
        "GET setup/people-suggestions": () => ({ people: [], state: "waiting", request: "REQ-4", read_version: 3, estimate_usd: 0.2 }),
        "POST requests/REQ-4/go": () => ({ ok: "queued" }),
      });
      open();
      const list = await screen.findByRole("region", { name: "People you write to" });
      expect(list).toHaveTextContent("Nothing is spent until you start it");
      expect(screen.getByRole("button", { name: "Paste a list" })).toBeInTheDocument();
      await user.click(within(list).getByRole("button", { name: "Start it" }));
      await waitFor(() => expect(calls.find((c) => c.route === "POST requests/REQ-4/go")?.body).toEqual({ read_version: 3 }));
    });

    test("with a business the place is chosen once for everyone ticked, Personal first, and both people are added there", async () => {
      const user = userEvent.setup();
      const calls = fakeApi(
        routes(
          {
            "GET setup/business": () => stateWith([side("PRJ-3", "business", SHOP)]),
            "GET setup/people-suggestions": () => SUGGESTED,
            "POST setup/people-add": () => ({ id: "PER-9" }),
          },
          CORE.map((id) => step(id)),
          { step: "people" },
        ),
      );
      open();
      const list = await screen.findByRole("region", { name: "People you write to" });
      // One tick box per person, and one place choice for the step, not one per row.
      expect(within(list).getAllByRole("checkbox")).toHaveLength(2);
      const place = within(list).getByRole("combobox", { name: "Add the ticked people to" });
      expect(within(list).getAllByRole("combobox")).toHaveLength(1);
      expect(place).toHaveValue("personal");
      expect(within(await snapshotOf(place)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Personal", SHOP]);
      await user.click(within(list).getByRole("checkbox", { name: "Casey Kin" }));
      await user.click(within(list).getByRole("checkbox", { name: "Lee Kin" }));
      await user.selectOptions(place, "PRJ-3");
      await user.click(within(list).getByRole("button", { name: "Add these" }));
      await waitFor(() => expect(calls.filter((c) => c.route === "POST setup/people-add")).toHaveLength(2));
      expect(calls.filter((c) => c.route === "POST setup/people-add").map((c) => c.body)).toEqual([
        { full_name: "Casey Kin", aliases: [], address: "casey@example.com", sides: ["PRJ-3"] },
        { full_name: "Lee Kin", aliases: [], address: "lee@example.com", sides: ["PRJ-3"] },
      ]);
    });

    test("left on its default, the place is Personal for everyone ticked", async () => {
      const user = userEvent.setup();
      const calls = fakeApi(
        routes(
          {
            "GET setup/business": () => stateWith([side("PRJ-3", "business", SHOP)]),
            "GET setup/people-suggestions": () => SUGGESTED,
            "POST setup/people-add": () => ({ id: "PER-9" }),
          },
          CORE.map((id) => step(id)),
          { step: "people" },
        ),
      );
      open();
      const list = await screen.findByRole("region", { name: "People you write to" });
      for (const box of within(list).getAllByRole("checkbox")) await user.click(box);
      await user.click(within(list).getByRole("button", { name: "Add these" }));
      await waitFor(() => expect(calls.filter((c) => c.route === "POST setup/people-add")).toHaveLength(2));
      expect(calls.filter((c) => c.route === "POST setup/people-add").map((c) => (c.body as { sides: string[] }).sides)).toEqual([[PERSONAL], [PERSONAL]]);
    });

    test("a long name and a short one are laid out the same way: a tick box and the words in one label, the place choice outside the rows", async () => {
      const long = { name: "Wilhelmina Featherstonehaugh-Cholmondeley-Throckmorton", address: "wilhelmina.featherstonehaugh@example.com", count: 12, why: "Someone you deal with." };
      const short = { name: "Jo Li", address: "jo@example.com", count: 1, why: "Someone you deal with." };
      fakeApi(
        routes(
          { "GET setup/business": () => stateWith([side("PRJ-3", "business", SHOP)]), "GET setup/people-suggestions": () => ({ people: [long, short] }) },
          CORE.map((id) => step(id)),
          { step: "people" },
        ),
      );
      open();
      const list = await screen.findByRole("region", { name: "People you write to" });
      const shape = (li: HTMLElement) => ({
        children: Array.from(li.children).map((c) => c.tagName + "." + c.className),
        inLabel: li.querySelector("label input[type=checkbox]") !== null,
        controls: li.querySelectorAll("select, button").length,
      });
      const [a, b] = within(list).getAllByRole("listitem");
      expect(shape(a)).toEqual(shape(b));
      expect(shape(a).controls).toBe(0);
      expect(list.querySelector("[data-suggest-foot]")).toContainElement(within(list).getByRole("combobox"));
    });

    test("with no mail to suggest from, there is no heading over nothing; once everyone found is added, it says they were all added", async () => {
      const user = userEvent.setup();
      personalOnly();
      const first = open();
      await screen.findByRole("form", { name: "Add someone" });
      expect(screen.queryByRole("region", { name: "People you write to" })).toBeNull();
      expect(screen.queryByText(/No one to suggest yet/)).toBeNull();
      first.unmount();
      let suggested = SUGGESTED;
      personalOnly({
        "GET setup/people-suggestions": () => suggested,
        "POST setup/people-add": () => {
          suggested = { people: [] };
          return { id: "PER-9" };
        },
      });
      open();
      const list = await screen.findByRole("region", { name: "People you write to" });
      for (const box of within(list).getAllByRole("checkbox")) await user.click(box);
      await user.click(within(list).getByRole("button", { name: "Add these" }));
      expect(await screen.findByText("You've added everyone found in your mail. Add anyone else below.")).toBeInTheDocument();
      expect(screen.queryByText(/No one to suggest yet/)).toBeNull();
    });

    test("each suggestion is one tick box named by the person, with their address and count read after it", async () => {
      personalOnly({ "GET setup/people-suggestions": () => SUGGESTED });
      open();
      const list = await screen.findByRole("region", { name: "People you write to" });
      const box = within(list).getByRole("checkbox", { name: "Casey Kin" });
      expect(box).toHaveAccessibleDescription("casey@example.com · 4 messages");
    });

    test("typing a name that is already on the list says so and adds nobody until the person says it is someone else", async () => {
      const user = userEvent.setup();
      const calls = personalOnly({
        "POST setup/people-paste/preview": () => ({ people: [{ name: "Pat Kin", relation: null, address: null, kind: "ask", matches: [] }], left_out: [] }),
        "GET people": () => [person("P-7", "Pat Kin", { sides: ["PRJ-1"] })],
        "POST people": () => ({ id: "P-8" }),
      });
      open();
      const box = await screen.findByLabelText("Name");
      await user.type(box, "Pat Kin");
      await user.click(screen.getByRole("button", { name: /^Add$/ }));
      expect(await screen.findByText(/^Pat Kin.* is saved already\. Is that them\?$/)).toBeInTheDocument();
      expect(calls.some((c) => c.route === "POST people")).toBe(false);
      await user.click(screen.getByRole("button", { name: "Someone else with the same name" }));
      await waitFor(() => expect(calls.find((c) => c.route === "POST people")?.body).toMatchObject({ full_name: "Pat Kin", distinct: true }));
    });

    test("Paste a list is a link under the add row that opens a box with the cursor in it; what will be added is shown first, then each is added, and what was on file is said", async () => {
      const user = userEvent.setup();
      const calls = personalOnly({
        "POST setup/people-paste/preview": () => ({
          people: [
            { name: "Casey Kin", relation: null, address: null, kind: "new", matches: [] },
            { name: "Lee Kin", relation: null, address: "lee@example.com", kind: "new", matches: [] },
            { name: "Pat Kin", relation: null, address: null, kind: "on_file", matches: [] },
          ],
          left_out: [],
        }),
        "POST setup/people-paste": () => ({ added: ["Casey Kin", "Lee Kin"], updated: [], skipped: ["Pat Kin"], asked: [], waiting: "", left_out: [] }),
      });
      open();
      await user.click(await screen.findByRole("button", { name: "Paste a list" }));
      const box = screen.getByLabelText("One name per line. A line like Name <address> works too, and so does Name, my sister.");
      await waitFor(() => expect(box).toHaveFocus());
      await user.type(box, "Casey Kin{Enter}Lee Kin <lee@example.com>{Enter}Pat Kin");
      await user.click(screen.getByRole("button", { name: "Show who will be added" }));
      // Nothing is added yet: the list shows who will be.
      const preview = await screen.findByRole("region", { name: "These will be added" });
      expect(within(preview).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Casey Kin", "Lee Kin · lee@example.com"]);
      expect(preview).toHaveTextContent("Already on your list: Pat Kin.");
      expect(calls.some((c) => c.route === "POST setup/people-paste")).toBe(false);
      await user.click(within(preview).getByRole("button", { name: "Add 2 people" }));
      await waitFor(() => expect(calls.some((c) => c.route === "POST setup/people-paste")).toBe(true));
      expect(calls.find((c) => c.route === "POST setup/people-paste")!.body).toEqual({ text: "Casey Kin\nLee Kin <lee@example.com>\nPat Kin", side: "personal", answers: {} });
      expect(await screen.findByRole("status")).toHaveTextContent("Added 2 people. You can say how they relate to you in the list above. Already on your list: Pat Kin.");
      // The preview of what was just added is gone, so the same names are never offered to add twice (H2-06).
      expect(screen.queryByRole("region", { name: "These will be added" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Add 2 people" })).toBeNull();
    });

    test("a pasted name that someone on the side already has asks, and Save sends the chosen answer", async () => {
      const user = userEvent.setup();
      const calls = personalOnly({
        "POST setup/people-paste/preview": () => ({
          people: [
            { name: "Casey Kin", relation: null, address: null, kind: "new", matches: [] },
            { name: "Pat Kin", relation: null, address: null, kind: "ask", matches: [{ key: "p1", id: "p1", name: "Pat Kin", address: "pat@example.com", sides: ["Personal"] }] },
          ],
          left_out: [],
        }),
        "POST setup/people-paste": () => ({ added: ["Casey Kin", "Pat Kin"], updated: [], skipped: [], asked: [], waiting: "", left_out: [] }),
      });
      open();
      await user.click(await screen.findByRole("button", { name: "Paste a list" }));
      await user.type(screen.getByLabelText(/^One name per line/), "x");
      await user.click(screen.getByRole("button", { name: "Show who will be added" }));
      const preview = await screen.findByRole("region", { name: "These will be added" });
      expect(preview).toHaveTextContent("Is Pat Kin the same as Pat Kin (pat@example.com)?");
      const pick = within(preview).getByLabelText(/^Is Pat Kin the same as/);
      await user.selectOptions(pick, "someone_else");
      await user.click(within(preview).getByRole("button", { name: "Add 2 people" }));
      await waitFor(() => expect(calls.some((c) => c.route === "POST setup/people-paste")).toBe(true));
      expect(calls.find((c) => c.route === "POST setup/people-paste")!.body).toMatchObject({ answers: { "1": "someone_else" } });
    });

    test("a pasted name that several people have asks which one, and what still waits stays in the box", async () => {
      const user = userEvent.setup();
      const matches = [
        { key: "p1", id: "p1", name: "Pat Kin", address: "pat@example.com", sides: ["Personal"] },
        { key: "p2", id: "p2", name: "Pat Kin", address: null, sides: ["Job one"] },
      ];
      const ask = { name: "Pat Kin", relation: null, address: "new@example.com", kind: "ask", matches };
      const calls = personalOnly({
        "POST setup/people-paste/preview": () => ({ people: [ask, { ...ask, address: "other@example.com" }], left_out: ["12345"] }),
        "POST setup/people-paste": () => ({
          added: [], updated: ["Pat Kin"], skipped: [], asked: ["Pat Kin"], waiting: "Pat Kin <other@example.com>", left_out: ["12345"],
        }),
      });
      open();
      await user.click(await screen.findByRole("button", { name: "Paste a list" }));
      await user.type(screen.getByLabelText(/^One name per line/), "x");
      await user.click(screen.getByRole("button", { name: "Show who will be added" }));
      const pick = await screen.findByLabelText("Which of these is Pat Kin · new@example.com?");
      await user.click(pick);
      expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([
        "Choose an answer", "The same as Pat Kin · pat@example.com · Personal", "The same as Pat Kin · Job one", "No, someone else",
      ]);
      await user.click(screen.getByRole("option", { name: "The same as Pat Kin · Job one" }));
      await user.click(screen.getByRole("button", { name: "Save your answers" }));
      await waitFor(() => expect(calls.find((c) => c.route === "POST setup/people-paste")?.body).toMatchObject({ answers: { "0": "p2" } }));
      const said = await screen.findByText(/what's new is on their entry: Pat Kin/);
      expect(said).toHaveTextContent("Waiting for your answer, so not added: Pat Kin.");
      expect(said).toHaveTextContent("Skipped 1 line that isn't a name: 12345");
      expect(screen.getByLabelText(/^One name per line/)).toHaveValue("Pat Kin <other@example.com>");
    });

    test("a pasted list of people on the list already is offered, and what differs is said to stay as it is (S-2583)", async () => {
      const user = userEvent.setup();
      const on = { relation: null, address: null, kind: "on_file", matches: [] };
      const calls = personalOnly({
        "POST setup/people-paste/preview": () => ({
          people: [
            { ...on, name: "Casey Kin", gains: "side", stays: null },
            { ...on, name: "Lee Kin", gains: "details", stays: null },
            { ...on, name: "Pat Kin", gains: null, stays: "my aunt" },
          ],
          left_out: [],
        }),
        "POST setup/people-paste": () => ({ added: [], updated: ["Casey Kin", "Lee Kin"], skipped: ["Pat Kin"], kept: [{ name: "Pat Kin", stays: "my aunt" }], asked: [], waiting: "", left_out: [] }),
      });
      open();
      await user.click(await screen.findByRole("button", { name: "Paste a list" }));
      await user.type(screen.getByLabelText(/^One name per line/), "x");
      await user.click(screen.getByRole("button", { name: "Show who will be added" }));
      const preview = await screen.findByRole("region", { name: "People already on your list" });
      expect(preview).toHaveTextContent("These will be put on Personal too: Casey Kin.");
      expect(preview).toHaveTextContent("What's new will go on their entry: Lee Kin.");
      expect(preview).toHaveTextContent("Already on your list: Pat Kin.");
      expect(preview).toHaveTextContent("What they are to you stays as it is on your list: Pat Kin (your aunt).");
      expect(preview).not.toHaveTextContent("No new names to add.");
      expect(screen.getByRole("button", { name: "Skip for now" })).toBeDisabled();
      await user.click(within(preview).getByRole("button", { name: "Update 2 people" }));
      await waitFor(() => expect(calls.some((c) => c.route === "POST setup/people-paste")).toBe(true));
      const said = await screen.findByRole("status");
      expect(said).toHaveTextContent("Already on your list, and what's new is on their entry: Casey Kin, Lee Kin. Already on your list: Pat Kin. What they are to you stays as it is on your list: Pat Kin (your aunt).");
      await waitFor(() => expect(screen.getByRole("button", { name: "Skip for now" })).toBeEnabled());
    });

    test("a pasted list that adds nothing says so and holds nothing back; changing it holds the button again (S-2583)", async () => {
      const user = userEvent.setup();
      personalOnly({
        "POST setup/people-paste/preview": () => ({ people: [{ name: "Pat Kin", relation: null, address: null, kind: "on_file", matches: [], gains: null, stays: null }], left_out: [] }),
      });
      open();
      await user.click(await screen.findByRole("button", { name: "Paste a list" }));
      await user.type(screen.getByLabelText(/^One name per line/), "Pat Kin");
      expect(screen.getByRole("button", { name: "Skip for now" })).toBeDisabled();
      await user.click(screen.getByRole("button", { name: "Show who will be added" }));
      const preview = await screen.findByRole("region", { name: "These will be added" });
      expect(preview).toHaveTextContent("No new names to add.");
      expect(within(preview).getByRole("button", { name: "Add 0 people" })).toBeDisabled();
      await waitFor(() => expect(screen.getByRole("button", { name: "Skip for now" })).toBeEnabled());
      await user.click(within(preview).getByRole("button", { name: "Change the list" }));
      expect(screen.getByRole("button", { name: "Skip for now" })).toBeDisabled();
    });

    test("a pasted list with junk lines shows them as left out and adds only the people, with how they relate", async () => {
      const user = userEvent.setup();
      const calls = personalOnly({
        "POST setup/people-paste/preview": () => ({
          people: [
            { name: "Jody Kin", relation: "my sister", address: null, kind: "new", matches: [] },
            { name: "Drew Kin", relation: "my accountant", address: null, kind: "new", matches: [] },
          ],
          left_out: ["12345", "!!!", `${WEB}example.com`],
        }),
        "POST setup/people-paste": () => ({ added: ["Jody Kin", "Drew Kin"], updated: [], skipped: [], asked: [], waiting: "", left_out: ["12345", "!!!", `${WEB}example.com`] }),
      });
      open();
      await user.click(await screen.findByRole("button", { name: "Paste a list" }));
      await user.type(screen.getByLabelText(/^One name per line/), "x");
      await user.click(screen.getByRole("button", { name: "Show who will be added" }));
      const preview = await screen.findByRole("region", { name: "These will be added" });
      expect(within(preview).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Jody Kin · your sister", "Drew Kin · your accountant"]);
      expect(preview).toHaveTextContent(`Skipped 3 lines that aren't names: 12345, !!!, ${WEB}example.com`);
      // The preview stands above the form that adds one name (S-1337), and the skipped lines are counted and not ended with a stray stop.
      expect(preview.compareDocumentPosition(screen.getByRole("form", { name: "Add someone" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(preview.textContent).not.toMatch(/ \.$/);
      await user.click(within(preview).getByRole("button", { name: "Change the list" }));
      expect(screen.getByLabelText(/^One name per line/)).toHaveValue("x");
      expect(calls.some((c) => c.route === "POST setup/people-paste")).toBe(false);
    });

    test("a reload keeps a name typed in the add row and a pasted list that was not added", async () => {
      const user = userEvent.setup();
      personalOnly();
      const first = open();
      await user.type(within(await addRow()).getByLabelText("Name"), "Pat Kin");
      await user.click(screen.getByRole("button", { name: "Paste a list" }));
      await user.type(screen.getByLabelText(/^One name per line/), "Casey Kin");
      first.unmount();
      personalOnly();
      open();
      expect(within(await addRow()).getByLabelText("Name")).toHaveValue("Pat Kin");
      expect(await screen.findByLabelText(/^One name per line/)).toHaveValue("Casey Kin");
    });

    test("every person listed has a Remove that acts at once, and the toast's Undo puts them back", async () => {
      const user = userEvent.setup();
      const kin = { id: "PER-9", version: 1, name: "Casey Kin", role: null, aliases: [], status: "active", is_pm: false, relation: "my sister", side: "personal" };
      const calls = personalOnly({
        "GET people": () => [kin],
        "POST people/PER-9/remove": () => ({ ok: "PER-9" }),
        "POST people/PER-9/restore": () => ({ ok: "PER-9" }),
      });
      open();
      await user.click(await screen.findByRole("button", { name: "Remove Casey Kin" }));
      await waitFor(() => expect(calls.some((c) => c.route === "POST people/PER-9/remove")).toBe(true));
      await user.click(await screen.findByRole("button", { name: "Undo" }));
      await waitFor(() => expect(calls.some((c) => c.route === "POST people/PER-9/restore")).toBe(true));
    });

    test("a person added with no relation can be given one from the list", async () => {
      const user = userEvent.setup();
      const calls = personalOnly({
        "GET people": () => [{ id: "PER-9", version: 1, name: "Casey Kin", role: null, aliases: [], status: "active", is_pm: false, relation: null, side: "personal" }],
        "POST people/PER-9": () => ({ ok: "PER-9" }),
      });
      open();
      await user.selectOptions(await screen.findByLabelText("How Casey Kin relates to you"), "landlord");
      await waitFor(() => expect(calls.some((c) => c.route === "POST people/PER-9")).toBe(true));
      expect(calls.find((c) => c.route === "POST people/PER-9")!.body).toEqual({ relation: "our landlord", read_version: 1 });
    });
  });

  test("People: a job's parts and a business's parts are one list that follows the side picked, saved on that side by its id", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(
      routes(
        {
          "GET setup/business": () => stateWith([side("PRJ-2", "job", EMPLOYER), side("PRJ-3", "business", SHOP)]),
          "POST people": () => ({ id: "PER-9" }),
        },
        CORE.map((id) => step(id)),
        { step: "people" },
      ),
    );
    open();
    const row = await screen.findByRole("form", { name: "Add someone" });
    const options = async () => (await optionsOf(within(row).getByLabelText("Who they are"))).map((o) => o.textContent);
    await user.selectOptions(within(row).getByLabelText("Where they belong"), EMPLOYER);
    expect(await options()).toEqual(expect.arrayContaining(["manager", "colleague"]));
    await user.selectOptions(within(row).getByLabelText("Where they belong"), SHOP);
    expect(await options()).toEqual(expect.arrayContaining(["customer", "supplier", "staff"]));
    // "customer" stays and "client" is gone: two words for one part left people choosing between them.
    expect(await options()).not.toContain("client");
    expect(await options()).not.toContain("manager");
    // Nothing is preselected: the part starts empty on every side, so no one is filed under a part nobody chose.
    expect(within(row).getByLabelText("Who they are")).toHaveValue("");
    await user.type(within(row).getByLabelText("Name"), "Drew Kin");
    await user.selectOptions(within(row).getByLabelText("Who they are"), "supplier");
    await user.click(within(row).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST people")).toBe(true));
    expect(calls.find((c) => c.route === "POST people")!.body).toEqual({ full_name: "Drew Kin", aliases: [], sides: ["PRJ-3"], role: "supplier" });
  });

  test("People: someone added to a business or job with no part gets a box to set it, from that side's own list", async () => {
    const user = userEvent.setup();
    const drew = { id: "PER-8", version: 1, name: "Drew Kin", role: null, aliases: [], status: "active", is_pm: false, relation: null, side: "business", sides: ["PRJ-3"] };
    const calls = fakeApi(
      routes(
        {
          "GET people": () => [drew],
          "GET setup/business": () => stateWith([side("PRJ-3", "business", SHOP)]),
          "POST people/PER-8": () => ({ id: "PER-8" }),
        },
        CORE.map((id) => step(id)),
        { step: "people" },
      ),
    );
    open();
    const box = await screen.findByLabelText("Drew Kin's part");
    expect(within(await snapshotOf(box)).getAllByRole("option").map((o) => o.textContent)).toEqual(expect.arrayContaining(["customer", "supplier", "staff", "Something else"]));
    expect(within(await snapshotOf(box)).getAllByRole("option").map((o) => o.textContent)).not.toContain("manager");
    await user.selectOptions(box, "supplier");
    await waitFor(() => expect(calls.find((c) => c.route === "POST people/PER-8")?.body).toEqual({ role: "supplier", read_version: 1 }));
  });

  test("People: a listed person's side is shown and can be changed there, keeping any other side they are on, with one Undo (S-3115)", async () => {
    const user = userEvent.setup();
    const held = { sides: [PERSONAL, "PRJ-2"] };
    const calls = fakeApi(
      routes(
        {
          "GET people": () => [{ id: "PER-8", version: 4, name: "Drew Kin", role: null, aliases: [], status: "active", is_pm: false, relation: null, side: "both", ...held }],
          "GET setup/business": () => stateWith([side("PRJ-2", "job", EMPLOYER), side("PRJ-3", "business", SHOP)]),
          "POST people/PER-8": (body) => ((held.sides = (body as { sides: string[] }).sides), { ok: "PER-8", changeset: "CS-9" }),
          "POST changesets/CS-9/undo": () => ({ ok: "CS-9" }),
        },
        CORE.map((id) => step(id)),
        { step: "people" },
      ),
    );
    open();
    const mine = await screen.findByRole("region", { name: "The people in your life" });
    const belongs = within(mine).getByLabelText("Where Drew Kin belongs");
    expect(within(await snapshotOf(belongs)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Personal", EMPLOYER, SHOP]);
    await user.selectOptions(belongs, SHOP);
    await waitFor(() => expect(calls.find((c) => c.route === "POST people/PER-8")?.body).toEqual({ sides: ["PRJ-2", "PRJ-3"], read_version: 4 }));
    expect(await screen.findByText(`Drew Kin now belongs to ${SHOP}.`)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("region", { name: "The people in your life" })).toBeNull());
    await user.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-9/undo")).toBe(true));
  });

  test("People: with no side of work, only the people in the person's life are asked, saved on the personal side", async () => {
    fakeApi(routes({ "GET people": () => [] }, CORE.map((id) => step(id)), { step: "people" }));
    open();
    await screen.findByRole("form", { name: "Add someone" });
    expect(screen.queryByRole("heading", { name: /The people at/ })).toBeNull();
    expect(screen.queryByLabelText("Where they belong")).toBeNull();
  });

  test("Skip for now skips the step and moves to the next screen; Back and the list move too, and each is kept", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes({ "POST setup/people/skip": () => ({ ok: "people" }) }, CORE.map((id) => step(id)), { step: "people" }));
    open();
    await screenTitle();
    await user.click(screen.getByRole("button", { name: "Skip for now" }));
    // People is passed over in the one press: nothing is asked first.
    expect(await screen.findByRole("heading", { level: 2, name: "Backups" }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.some((c) => c.route === "POST setup/people/skip")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("heading", { level: 2, name: "People" }, { timeout: 5000 })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /^Your AI account/ }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    const kept = calls.filter((c) => c.route === "POST setup/walkthrough").map((c) => (c.body as S["WalkthroughIn"]).step);
    expect(kept).toEqual(expect.arrayContaining(["backup", "people", "ai"]));
  });

  test("People: Skip for now, the button Continue becomes with nobody added, skips the step in one press with no question (S-1117)", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes({ "GET people": () => [], "POST setup/people/skip": () => ({ ok: "people" }) }, CORE.map((id) => step(id)), { step: "people" }));
    open();
    await screenTitle();
    await user.click(screen.getByRole("button", { name: "Skip for now" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Backups" }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.filter((c) => c.route === "POST setup/people/skip")).toHaveLength(1);
  });

  test("a screen that is done offers Continue, not Skip for now", async () => {
    fakeApi(routes({}, CORE.map((id) => step(id, id === "workspace" ? { done: true } : {}))));
    open();
    expect(await screen.findByRole("button", { name: "Continue" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Skip for now" })).toBeNull();
  });
});

describe("Mail and calendar", () => {
  /** A fake service that moves through the states the screen shows: not here, installed and off, on and waiting for the
   * restart, then running. The restart changes the app's start so the screen sees it come back. */
  function service(start: "none" | "off" | "on", over: { signed?: boolean; canRestart?: boolean; assistantOn?: boolean } = {}) {
    const state = { here: start !== "none", enabled: start === "on", running: start === "on", signed: !!over.signed, restarted: 0 };
    const id = "mail-addon";
    const login = "http://localhost:9090/login?x=1";
    const calls = fakeApi({
      ...routes({}, CORE.map((c) => (over.assistantOn && c === "ai" ? step(c, { done: true }) : step(c))), { step: "mail" }, { first_go_given: !!over.assistantOn }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [available(id, { installed_version: state.here ? "1.0.0" : null, enabled: state.enabled })],
        installed: state.here
          ? [installedPack(id, { enabled: state.enabled, state: state.running ? "enabled" : "off" })]
          : [],
      }),
      "POST packs/mail-addon/install": () => {
        state.here = true;
        return { name: id, version: "1.0.0", needs_restart: true };
      },
      "POST packs/mail-addon/on": () => {
        state.enabled = true;
        return { changes: [], fingerprint: "fp-2", needs_restart: true };
      },
      "GET status": () => statusFixture({ can_restart: over.canRestart ?? true }),
      "POST restart": () => {
        // The app is gone for a moment and comes back as a new start.
        setTimeout(() => {
          state.restarted += 1;
          state.running = state.enabled;
        }, 150);
        return { restarting: true };
      },
      "GET runtime-config": () => ({ instance: `start-${state.restarted}` }),
      "GET sign-ins": () => (state.running ? [signIn(`${id}/account`, state.signed ? { status: "signed_in", account: "me@example.com" } : {})] : []),
      "POST sign-ins/mail-addon/account/start": () => ({ url: login }),
      "GET watch": () =>
        state.signed ? [source("s1", "Your inbox"), source("s2", "Your calendar", { reads: ["calendar"] })] : [],
    });
    return { calls, state, login };
  }

  let opener: ReturnType<typeof vi.fn>;
  let popup: { closed: boolean; close: ReturnType<typeof vi.fn>; location: { href: string } };
  let assign: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    assign = vi.fn();
    popup = { closed: false, close: vi.fn(), location: { href: "" } };
    opener = vi.fn(() => popup);
    vi.stubGlobal("location", { ...window.location, assign });
    vi.stubGlobal("open", opener);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const row = async () => (await screen.findByText("Service mail-addon")).closest("li") as HTMLElement;
  /** The side question of each account row is closed until its Pick (or Change) is pressed: opens every row's. */
  /** Opens the panel that holds the ways to add an account, and returns it. */
  const panel = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole("button", { name: "Connect another account" }));
    return await screen.findByRole("dialog", { name: "Connect another account" });
  };
  const oneButton = "Connect Service mail-addon";

  test("a service that is not installed: the row is one line and one button; one click installs, turns on, restarts, then waits for the person's own click to open the sign-in window", async () => {
    const user = userEvent.setup();
    const { calls, login } = service("none");
    open();
    expect(await screenTitle()).toHaveTextContent("Mail and calendar");
    const mine = await row();
    expect(within(mine).getByText("Reads your mail and calendar")).toBeInTheDocument();
    // The service is named as the person knows it (the add-on's display name), never by the id of its sign-in.
    expect(within(mine).getByText("You'll sign in on the service's own page. The app restarts for a few seconds first.")).toBeInTheDocument();
    // One short word beside every service's name, and the whole of it for a screen reader (S-3114).
    expect(within(mine).getAllByRole("button").map((b) => b.textContent)).toEqual(["Connect"]);
    expect(within(mine).getByRole("button")).toHaveAccessibleName("Connect Service mail-addon");
    for (const plumbing of [/Not on this computer/, /add-on/, /Made by/, /password/, /key/i]) expect(within(mine).queryByText(plumbing, { ignore: "details *" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Restart to finish connecting/ })).toBeNull();
    // Nothing restarts before the click.
    expect(calls.some((c) => c.route === "POST restart")).toBe(false);
    await user.click(within(mine).getByRole("button", { name: oneButton }));
    // After the restart the sign-in is a button to press: a window the app opens by itself is blocked as a pop-up.
    const signIn = await screen.findByRole("button", { name: "Sign in to Service mail-addon" }, { timeout: 3000 });
    expect(signIn).toHaveAttribute("data-variant", "primary");
    expect(signIn).toHaveFocus();
    expect(opener).not.toHaveBeenCalled();
    expect(popup.location.href).toBe("");
    await user.click(signIn);
    await waitFor(() => expect(popup.location.href).toBe(login), { timeout: 3000 });
    const routesCalled = calls.map((c) => c.route);
    expect(routesCalled.indexOf("POST packs/mail-addon/install")).toBeLessThan(routesCalled.indexOf("POST packs/mail-addon/on"));
    expect(routesCalled.indexOf("POST packs/mail-addon/on")).toBeLessThan(routesCalled.indexOf("POST restart"));
    expect(calls.filter((c) => c.route === "POST restart")).toHaveLength(1);
    expect(opener).toHaveBeenCalledWith("", "_blank");
    // The app's own window never goes to the service.
    expect(assign).not.toHaveBeenCalled();
    expect(await screen.findByText(/Finish signing in in the window that opened/)).toBeInTheDocument();
  });

  test("a refused sign-in shows the service's reason in plain words and Try again", async () => {
    const user = userEvent.setup();
    service("on");
    open();
    const mine = await row();
    await user.click(within(mine).getByRole("button", { name: "Sign in to The account" }));
    expect(await screen.findByText(/Finish signing in in the window that opened/)).toBeInTheDocument();
    // While the window is open the banner is the one state: the button is gone, with no "Opening the sign-in page" beside it.
    expect(screen.queryByText("Opening the sign-in page…")).toBeNull();
    expect(within(mine).queryByRole("button", { name: /^Sign in/ })).toBeNull();
    act(() => announceSignIn({ outcome: "refused", name: "mail-addon/account", error: "access_denied", detail: "Not on the testers list" }));
    expect(await screen.findByText("The service didn't allow the sign-in (access_denied): Not on the testers list")).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Sign in to The account" }));
    expect(opener).toHaveBeenCalledTimes(2);
  });

  test("a sign-in window closed with no answer says so, with Try again", async () => {
    const user = userEvent.setup();
    service("on");
    open();
    const mine = await row();
    await user.click(within(mine).getByRole("button", { name: "Sign in to The account" }));
    expect(await screen.findByText(/Finish signing in in the window that opened/)).toBeInTheDocument();
    popup.closed = true;
    expect(await screen.findByText("The sign-in window was closed before you finished.", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in to The account" })).toHaveTextContent("Try again");
  });

  test("when the app can't restart itself, nothing restarts and the visible restart line stays", async () => {
    const user = userEvent.setup();
    const { calls } = service("none", { canRestart: false });
    open();
    const mine = await row();
    await user.click(within(mine).getByRole("button", { name: oneButton }));
    await waitFor(() => expect(within(mine).getByText("Ready after the restart below.")).toBeInTheDocument());
    expect(calls.some((c) => c.route === "POST restart")).toBe(false);
    expect(screen.getByText(/Close and reopen the app/)).toBeInTheDocument();
    expect(opener).not.toHaveBeenCalled();
  });

  test("a service installed but off: one click turns it on, with no install, then restarts and shows Sign in to it", async () => {
    const user = userEvent.setup();
    const { calls, login } = service("off");
    open();
    const mine = await row();
    expect(within(mine).getByText(/^You'll sign in on .* own page\./)).toBeInTheDocument();
    await user.click(within(mine).getByRole("button", { name: oneButton }));
    await user.click(await screen.findByRole("button", { name: "Sign in to Service mail-addon" }, { timeout: 3000 }));
    await waitFor(() => expect(popup.location.href).toBe(login), { timeout: 3000 });
    expect(calls.some((c) => c.route === "POST packs/mail-addon/install?then_on=true")).toBe(false);
    expect(calls.some((c) => c.route === "POST packs/mail-addon/on")).toBe(true);
  });

  test("a service that is on goes straight to Sign in, with no restart in the way", async () => {
    const user = userEvent.setup();
    const { calls, login } = service("on");
    open();
    const mine = await row();
    expect(within(mine).getByText("Ready. Sign in to start reading.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Restart to finish connecting/ })).toBeNull();
    expect(within(mine).queryByRole("button", { name: /^Connect Service/ })).toBeNull();
    await user.click(within(mine).getByRole("button", { name: "Sign in to The account" }));
    await waitFor(() => expect(popup.location.href).toBe(login));
    expect(assign).not.toHaveBeenCalled();
    expect(calls.some((c) => c.route === "POST restart")).toBe(false);
  });

  test("a service row says in plain words what it gives and who made it, with what it reaches behind a disclosure (S-1804)", async () => {
    service("on");
    open();
    const mine = await row();
    expect(within(mine).getByText("Reads your mail and calendar")).toBeInTheDocument();
    // The reach details are not on the row until asked for, and they are in plain words; who made it is among them. An add-on
    // the product's own makers ship names the product as its maker, never the account it is published from.
    const reach = within(mine).getByText("What it can access").closest("details")!;
    expect(reach).not.toHaveAttribute("open");
    expect(within(reach).getByText(`Made by ${en["app.name"]}`)).toBeInTheDocument();
    expect(within(reach).queryByText("Made by Example")).toBeNull();
    expect(within(reach).getByText(/You sign in on the service's own page/)).toBeInTheDocument();
    expect(within(reach).getByText("Connects to: api.service.example.com")).toBeInTheDocument();
    for (const jargon of [/Signs in to/, /Internet:/, /Keys you provide/, /^account$/]) expect(mine.textContent).not.toMatch(jargon);
  });

  test("what a service reaches in keys and programs is said as what it needs, not as a count", async () => {
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [
          available("mail-addon", {
            what: what({ reaches: { sign_ins: ["account"], hosts: [], programs: ["a-helper"], keys: 2 } }),
          }),
        ],
        installed: [],
      }),
    });
    open();
    const reach = within(await row()).getByText("What it can access").closest("details")!;
    expect(within(reach).getByText("Runs these programs on this computer: a-helper")).toBeInTheDocument();
    expect(within(reach).getByText("Needs 2 keys from you")).toBeInTheDocument();
  });

  test.each([
    ["skipped", { aiSkipped: true }, /no AI account is on, so nothing in it goes to an AI/],
    ["removed", {}, /no AI account is on, so nothing in it goes to an AI/],
    ["waiting", { aiDone: true, given: false }, /saved but the assistant isn't on yet/],
    ["active", { aiDone: true, given: true }, /While this is on, every message's sender, subject and category go to your AI account/],
  ])("the mail step's screening words follow the assistant being %s, and connecting stays its own choice (S-0916)", async (_name, state, said) => {
    const { aiSkipped, aiDone, given } = state as { aiSkipped?: boolean; aiDone?: boolean; given?: boolean };
    const steps = CORE.map((id) => (id === "ai" ? step(id, { done: !!aiDone, skipped: !!aiSkipped }) : step(id)));
    fakeApi({
      ...routes({}, steps, { step: "mail" }, { first_go_given: !!given }),
      "GET packs": () => ({ enabled: true, feeds: [], available: [available("mail-addon")], installed: [] }),
    });
    open();
    await screen.findByRole("checkbox", { name: "Set aside newsletters, sales and mailing lists" });
    expect(await screen.findByText(said)).toBeInTheDocument();
    // Connecting is offered whatever the state: the set-aside choice does not hold it back.
    expect(screen.getByRole("checkbox", { name: "Set aside newsletters, sales and mailing lists" })).toBeEnabled();
  });

  test("the assistant's sorting of what the rules can't place is on by default and one switch turns it off", async () => {
    const user = userEvent.setup();
    let sorting = "ai";
    const item = (value: string) =>
      ({
        key: "watch.sorting",
        file: "watch",
        group: "watch",
        description: "How unplaced mail is sorted.",
        type: "choice",
        options: ["ai", "rules"],
        value,
        default: "ai",
        source: "default",
        locked: false,
        basic: false,
        editable: true,
      }) as S["SettingItem"];
    const calls = fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({ enabled: true, feeds: [], available: [available("mail-addon")], installed: [] }),
      "GET settings": () => ({ fingerprint: "fp-1", items: [...SETTINGS, item(sorting)] }),
      "POST settings": (body) => {
        const changes = (body as { changes: Record<string, string> }).changes;
        sorting = changes["watch.sorting"];
        return {
          changes: [{ key: "watch.sorting", before: "ai", after: sorting, was_default: true, is_default: false }],
          fingerprint: "fp-2",
          needs_restart: false,
        };
      },
    });
    open();
    const box = await screen.findByRole("checkbox", { name: "Set aside newsletters, sales and mailing lists" });
    await waitFor(() => expect(box).toBeChecked());
    // With no account yet, the privacy sentence sits behind a fold of its own (S-1652, S-3111).
    const privacy = screen.getByText(/not the message body/).closest("details") as HTMLDetailsElement;
    expect(privacy).toHaveAttribute("data-sorting-privacy");
    expect(privacy.open).toBe(false);
    expect(within(privacy).getByText("What the sorting reads")).toBeInTheDocument();
    await user.click(box);
    await waitFor(() => expect(calls.some((c) => c.route === "POST settings")).toBe(true));
    expect(calls.find((c) => c.route === "POST settings")!.body).toEqual({
      changes: { "watch.sorting": "rules" },
      reset: [],
      fingerprint: "fp-1",
    });
    await waitFor(() => expect(box).not.toBeChecked());
  });

  test("a service the catalog names no publisher for shows none", async () => {
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [available("mail-addon", { publisher: "", maintainers: false })],
        installed: [],
      }),
    });
    open();
    expect(within(await row()).queryByText(/^Made by/)).toBeNull();
  });

  test("an add-on someone else made names its publisher as the maker (S-1804)", async () => {
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({ enabled: true, feeds: [], available: [available("mail-addon", { maintainers: false })], installed: [] }),
    });
    open();
    const reach = within(await row()).getByText("What it can access").closest("details")!;
    expect(within(reach).getByText("Made by Example")).toBeInTheDocument();
  });

  test("once signed in the account is a row that says what is read there and how it stands, and the service offers no Sign in", async () => {
    service("on", { signed: true });
    open();
    const rows = await screen.findByRole("list", { name: "What you connected" });
    const mine = within(rows).getAllByRole("listitem");
    expect(mine).toHaveLength(1);
    expect(within(mine[0]).getByText("Your inbox and your calendar")).toBeInTheDocument();
    expect(within(mine[0]).getByText("Connected")).toBeInTheDocument();
    // The service's own card, with its sign-in, is not on the page once an account is connected: adding is in the panel.
    expect(document.querySelector("[data-service]")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Sign in/ })).toBeNull();
    expect(screen.queryByText("Services you can connect")).toBeNull();
  });

  test("a service that names its accounts lists each one signed in and offers Add another account, which opens the sign-in again", async () => {
    const user = userEvent.setup();
    const { state } = service("on");
    state.signed = false;
    const accounts = [
      { key: "k1", address: "me@example.com", status: "signed_in" as const, missing: [] as string[], acting: false },
      { key: "k2", address: "work@example.com", status: "signed_in" as const, missing: [] as string[], acting: false },
    ];
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [available("mail-addon", { installed_version: "1.0.0", enabled: true })],
        installed: [installedPack("mail-addon", { enabled: true, state: "enabled" })],
      }),
      "GET sign-ins": () => [
        signIn("mail-addon/account", { status: "signed_in", several: true, account: "me@example.com", accounts }),
      ],
      "POST sign-ins/mail-addon/account/start": () => ({ url: "http://localhost:9090/login?another=1" }),
    });
    open();
    const mine = within(await panel(user));
    // The accounts are the rows on the page, not lines in the panel: the panel only offers to add another.
    expect(mine.queryByText(/^Signed in as /)).toBeNull();
    await user.click(mine.getByRole("button", { name: "Add another account to The account" }));
    await waitFor(() => expect(popup.location.href).toBe("http://localhost:9090/login?another=1"));
  });

  describe("whether the assistant may also send there, asked before the sign-in (S-2735)", () => {
    const START = "POST sign-ins/mail-addon/account/start";
    const mayAct = () => screen.findByRole("checkbox", { name: /^Let .+ send mail and change calendar entries here, each time after your yes$/ });
    /** A running service that can send and names its accounts, with nobody signed in until `state.signed`. */
    function sending(over: Partial<S["SignInView"]> = {}) {
      const state = { signed: false };
      const account = { key: "k1", address: "me@example.com", status: "signed_in" as const, missing: [] as string[], acting: false };
      const calls = fakeApi({
        ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
        "GET packs": () => ({
          enabled: true,
          feeds: [],
          available: [available("mail-addon", { installed_version: "1.0.0", enabled: true })],
          installed: [installedPack("mail-addon", { enabled: true, state: "enabled" })],
        }),
        "GET sign-ins": () => [
          signIn("mail-addon/account", { can_act: true, several: true, ...(state.signed ? { status: "signed_in", account: "me@example.com", accounts: [account] } : {}), ...over }),
        ],
        "GET watch": () => (state.signed ? [source("s1", "Your inbox", { account: "me@example.com", account_state: "signed_in" })] : []),
        [START]: () => ({ url: "http://localhost:9090/login?reading=1" }),
        [`${START}?acting=true&turn_on=true`]: () => ({ url: "http://localhost:9090/login?both=1" }),
        [`${START}?account=me%40example.com`]: () => ({ url: "http://localhost:9090/login?again=1" }),
      });
      return { state, calls };
    }
    const comesBack = (state: { signed: boolean }, over: Record<string, unknown>) => {
      state.signed = true;
      act(() => announceSignIn({ outcome: "done", name: "mail-addon/account", error: "", detail: "", ...over }));
    };

    test("what the service's own page will warn about is said before the sign-in button (S-3111)", async () => {
      sending({ app_note: "The page says this app isn't verified yet. Choose Advanced, then Continue." });
      open();
      const note = await screen.findByText(/this app isn't verified yet/);
      const button = screen.getByRole("button", { name: "Sign in to The account" });
      expect(note.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    test("the box starts empty, says where to turn it on later, and left alone the sign-in asks for reading only", async () => {
      const user = userEvent.setup();
      sending();
      open();
      expect(await mayAct()).not.toBeChecked();
      expect(screen.getByText("Left off, it only reads. You can turn this on later in Settings, You.")).toBeInTheDocument();
      expect(await screenTitle()).toHaveFocus();
      await user.click(screen.getByRole("button", { name: "Sign in to The account" }));
      await waitFor(() => expect(popup.location.href).toBe("http://localhost:9090/login?reading=1"));
    });

    test("ticked, one page is asked for both, and once connected the step says it is on", async () => {
      const user = userEvent.setup();
      const { state } = sending();
      open();
      await user.click(await mayAct());
      await user.click(screen.getByRole("button", { name: "Sign in to The account" }));
      await waitFor(() => expect(popup.location.href).toBe("http://localhost:9090/login?both=1"));
      expect(opener).toHaveBeenCalledTimes(1);
      comesBack(state, { acting: "on", lacks: [] });
      expect(await screen.findByText("Sending mail and changing calendar entries is on for the account you just connected, each time after your yes.")).toBeInTheDocument();
    });

    test("an access unticked on the service's page is named, and the step says sending stays off and where to turn it on", async () => {
      const user = userEvent.setup();
      const { state } = sending();
      open();
      await user.click(await mayAct());
      await user.click(screen.getByRole("button", { name: "Sign in to The account" }));
      await waitFor(() => expect(popup.location.href).not.toBe(""));
      comesBack(state, { acting: "off", lacks: ["service.example/auth/mail.send"] });
      expect(await screen.findByText(/stays off: on the service's page you didn't allow mail\.send\. You can turn it on later in Settings, You\./)).toBeInTheDocument();
    });

    test("the box for another account starts empty again, and an account that ran out is signed in again by its address with no box", async () => {
      const user = userEvent.setup();
      const { state } = sending();
      state.signed = true;
      const { unmount } = open();
      const opened = within(await panel(user));
      expect(opened.getByRole("checkbox", { name: /send mail and change calendar entries here/ })).not.toBeChecked();
      unmount();
      sending({ status: "expired", accounts: [{ key: "k1", address: "me@example.com", status: "expired", missing: [], acting: true, acting_missing: [] }] });
      open();
      await user.click(await screen.findByRole("button", { name: "Sign in again to The account" }));
      expect(screen.queryByRole("checkbox", { name: /send mail and change calendar entries here/ })).toBeNull();
      await waitFor(() => expect(popup.location.href).toBe("http://localhost:9090/login?again=1"));
    });
  });

  test("each signed-in account has its own Sign out, asked about first, and signing out calls for that account only", async () => {
    const user = userEvent.setup();
    const { state } = service("on");
    state.signed = false;
    let out = false;
    const account = (key: string, address: string) => ({ key, address, status: out && key === "k2" ? ("expired" as const) : ("signed_in" as const), missing: [] as string[], acting: false });
    const calls = fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [available("mail-addon", { installed_version: "1.0.0", enabled: true })],
        installed: [installedPack("mail-addon", { enabled: true, state: "enabled" })],
      }),
      "GET sign-ins": () => [signIn("mail-addon/account", { status: "signed_in", several: true, account: "me@example.com", accounts: [account("k1", "me@example.com"), account("k2", "work@example.com")] })],
      "GET watch": () =>
        [["me@example.com", "k1"], ["work@example.com", "k2"]].flatMap(([address, key], i) => [
          source(`i${i}`, "Your inbox", { account: address, ...(out && key === "k2" ? { account_state: "signed_out" } : {}) }),
          source(`c${i}`, "Your calendar", { reads: ["calendar"], account: address, ...(out && key === "k2" ? { account_state: "signed_out" } : {}) }),
        ]),
      "DELETE sign-ins/mail-addon/account?account=k2": () => {
        out = true;
        return { ok: "signed_out" };
      },
    });
    open();
    // Each account's row has its own Sign out.
    await user.click(await screen.findByRole("button", { name: "Sign out work@example.com" }));
    // Nothing is signed out until the question is answered.
    expect(calls.some((c) => c.route.startsWith("DELETE"))).toBe(false);
    await user.click(await screen.findByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(calls.some((c) => c.route === "DELETE sign-ins/mail-addon/account?account=k2")).toBe(true));
    expect(calls.filter((c) => c.route.startsWith("DELETE"))).toHaveLength(1);
    // The step then says that account is signed out, and the other is still a connected row.
    expect(await screen.findByText(/1 of 2 accounts are connected\./)).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /^Sign in again/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign out me@example.com" })).toBeInTheDocument();
  });

  test("a sign-out that fails on the mail step names the account and that it is still signed in (S-2123)", async () => {
    const user = userEvent.setup();
    const { state } = service("on");
    state.signed = false;
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({ enabled: true, feeds: [], available: [available("mail-addon", { installed_version: "1.0.0", enabled: true })], installed: [installedPack("mail-addon", { enabled: true, state: "enabled" })] }),
      "GET sign-ins": () => [signIn("mail-addon/account", { status: "signed_in", several: true, account: "me@example.com", accounts: [{ key: "k1", address: "me@example.com", status: "signed_in", missing: [], acting: false }] })],
      "GET watch": () => [source("i1", "Your inbox", { account: "me@example.com" })],
      "DELETE sign-ins/mail-addon/account?account=k1": () => new Refuse(500, ""),
      "DELETE sign-ins/mail-addon/account": () => new Refuse(500, ""),
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Sign out me@example.com" }));
    await user.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByText(wholeText("Couldn't sign out of me@example.com. You are still signed in."))).toBeInTheDocument();
    expect(screen.queryByText(/That didn't work/)).toBeNull();
  });

  test("signing out the only account returns the step to its start: the services to connect, no signed-out list, nothing said to be connected (S-0638)", async () => {
    const user = userEvent.setup();
    const { state } = service("on");
    state.signed = false;
    let out = false;
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [available("mail-addon", { installed_version: "1.0.0", enabled: true })],
        installed: [installedPack("mail-addon", { enabled: true, state: "enabled" })],
      }),
      "GET sign-ins": () => [
        out
          ? signIn("mail-addon/account", { status: "signed_out", several: true, account: null, accounts: [] })
          : signIn("mail-addon/account", { status: "signed_in", several: true, account: "me@example.com", accounts: [{ key: "k1", address: "me@example.com", status: "signed_in" as const, missing: [] as string[], acting: false }] }),
      ],
      "GET watch": () => [
        source("i0", "Your inbox", { account: "me@example.com", ...(out ? { account_state: "signed_out" } : {}) }),
        source("c0", "Your calendar", { reads: ["calendar"], account: "me@example.com", ...(out ? { account_state: "signed_out" } : {}) }),
      ],
      "DELETE sign-ins/mail-addon/account?account=k1": () => {
        out = true;
        return { ok: "signed_out" };
      },
      "DELETE sign-ins/mail-addon/account": () => {
        out = true;
        return { ok: "signed_out" };
      },
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Sign out me@example.com" }));
    await user.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("button", { name: "Sign in to The account" })).toBeInTheDocument();
    expect(screen.queryByText(/until you sign in again/)).toBeNull();
    expect(screen.queryByText(/is connected\./)).toBeNull();
    expect(screen.queryByRole("button", { name: "Connect another account" })).toBeNull();
    expect(screen.queryByText("Your inbox")).toBeNull();
  });

  test("a sign-in that comes back as an account already signed in says it refreshed it, in the one wording every screen uses", async () => {
    const user = userEvent.setup();
    const { state } = service("on");
    state.signed = false;
    const accounts = [{ key: "k1", address: "me@example.com", status: "signed_in" as const, missing: [] as string[], acting: false }];
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [available("mail-addon", { installed_version: "1.0.0", enabled: true })],
        installed: [installedPack("mail-addon", { enabled: true, state: "enabled" })],
      }),
      "GET sign-ins": () => [signIn("mail-addon/account", { status: "signed_in", several: true, account: "me@example.com", accounts })],
      "POST sign-ins/mail-addon/account/start": () => ({ url: "http://localhost:9090/login?again=1" }),
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Connect another account" }));
    const mine = await row();
    await user.click(within(mine).getByRole("button", { name: "Add another account to The account" }));
    await waitFor(() => expect(popup.location.href).toBe("http://localhost:9090/login?again=1"));
    act(() => announceSignIn({ outcome: "done", name: "mail-addon/account", error: "", detail: "", again: "me@example.com" }));
    expect(await within(mine).findByText("Already signed in as me@example.com; refreshed.")).toBeInTheDocument();
  });

  test("a sign-in that has run out still offers Sign in, and the row doesn't claim to be reading", async () => {
    const { state } = service("on");
    state.signed = false;
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [available("mail-addon", { installed_version: "1.0.0", enabled: true })],
        installed: [installedPack("mail-addon", { enabled: true, state: "enabled" })],
      }),
      "GET sign-ins": () => [signIn("mail-addon/account", { status: "expired", account: "me@example.com" })],
    });
    open();
    const mine = await row();
    expect(await within(mine).findByRole("button", { name: "Sign in again to The account" })).toBeInTheDocument();
    expect(within(mine).queryByText(/^Reading your/)).toBeNull();
    expect(mine).not.toHaveAttribute("data-signed-in");
  });

  test("after signing in the step leads with the result: what is connected and read, what happens to it next, one Continue in the footer and the list folded", async () => {
    const user = userEvent.setup();
    service("on", { signed: true });
    open();
    const reading = await screen.findByText("Service mail-addon is connected.");
    const block = reading.closest("[data-mail-result]") as HTMLElement;
    // The result is the first thing in the step's body, ahead of the services list.
    const step = block.closest(".mail-step") as HTMLElement;
    expect(step.firstElementChild).toBe(block);
    // The account is one row that says what is read there; the headline does not say it again.
    expect(within(block).getByRole("list", { name: "What you connected" })).toBeInTheDocument();
    expect(within(block).getByText("Your inbox and your calendar")).toBeInTheDocument();
    expect(within(block).getByText(/Your mail and calendar are fetched when you sign in\. Without an AI account nothing in them is read/)).toBeInTheDocument();
    // That the reading waits for the first Go is said once on the screen, not again in the step's own lead line.
    expect(screen.getAllByText(/Your mail and calendar are fetched when you sign in/)).toHaveLength(1);
    // Exactly one Continue, in the footer on the column's edge like every other step's, not in the body; the list is behind
    // "Connect another" and shows when it is pressed.
    expect(screen.getAllByRole("button", { name: "Continue" })).toHaveLength(1);
    expect(block.contains(screen.getByRole("button", { name: "Continue" }))).toBe(false);
    expect((document.querySelector("[data-step-footer]") as HTMLElement).contains(screen.getByRole("button", { name: "Continue" }))).toBe(true);
    expect(screen.queryByText("Services you can connect")).toBeNull();
    expect(document.querySelector("[data-service]")).toBeNull();
    expect(screen.queryByRole("button", { name: "Add mail, calendar or folder" })).toBeNull();
    // Nothing about adding is laid out on the page: the panel opens over it, holds every way to add, and closes back.
    const open_ = await panel(user);
    expect(within(open_).getByRole("button", { name: "Add mail, calendar or folder" })).toBeInTheDocument();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Connect another account" })).toBeNull());
    expect(screen.getAllByRole("button", { name: "Continue" })).toHaveLength(1);
    await waitFor(() => expect(screen.getByRole("button", { name: "Connect another account" })).toHaveFocus());
  });

  test("with nothing connected yet it is one first-account card: the services to sign in with, the plain mailbox folded inside it", async () => {
    service("on");
    open();
    expect(await screen.findByText("Connect your first account")).toBeInTheDocument();
    expect(screen.queryByText("Services you can connect")).toBeNull();
    expect(screen.queryByText(/is connected\./)).toBeNull();
    expect(screen.queryByRole("button", { name: "Connect another account" })).toBeNull();
    // The mailbox choice is the quieter second one, folded, and the way into the full form is inside it.
    const fold = document.querySelector("[data-mailbox-choice]") as HTMLDetailsElement;
    expect(fold.open).toBe(false);
    expect(within(fold).getByText("Use a mailbox with an app password instead")).toBeInTheDocument();
    // The services and the mailbox are inside the one card.
    const card = document.querySelector("[data-first-card]") as HTMLElement;
    expect(card.contains(fold)).toBe(true);
    expect(card.querySelector("[data-first-account]")).not.toBeNull();
    expect(card.querySelector("[data-service]")).not.toBeNull();
  });

  test("the set-aside choice is one line with Change, which shows the switch in place", async () => {
    const user = userEvent.setup();
    service("on", { signed: true, assistantOn: true });
    open();
    const line = (await screen.findByText(/The assistant looks at each message and sorts it itself; your rules only give it hints\./)).closest("[data-set-aside-line]") as HTMLElement;
    expect(screen.queryByRole("checkbox", { name: "Set aside newsletters, sales and mailing lists" })).toBeNull();
    // "Change" is a link in the accent colour, underlined, never plain grey text (Y01, G5c).
    expect(within(line).getByRole("button", { name: "Change how mail is sorted" }).className).toMatch(/link/);
    await user.click(within(line).getByRole("button", { name: "Change how mail is sorted" }));
    expect(await within(line).findByRole("checkbox", { name: "Set aside newsletters, sales and mailing lists" })).toBeInTheDocument();
    expect(within(line).getByText(/not the message body/)).toBeInTheDocument();
  });

  /** The mail step with a job and a business beside Personal and two sources whose ticks save through `post`, as the settings route
   * does; `held` is what the sources serve when the step opens. */
  function ticks(post: (body: { changes: { "watch.sources": Array<Record<string, unknown>> } }) => unknown) {
    service("on", { signed: true });
    const sources: Array<Record<string, unknown>> = [
      { id: "s1", connector: "mail-addon/mail", label: "Your inbox", settings: {} },
      { id: "s2", connector: "mail-addon/mail", label: "Your calendar", settings: {} },
    ];
    const state = { sources };
    const calls = fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [available("mail-addon", { installed_version: "1.0.0", enabled: true })],
        installed: [installedPack("mail-addon", { enabled: true, state: "enabled" })],
      }),
      "GET sign-ins": () => [signIn("mail-addon/account", { status: "signed_in", account: "me@example.com" })],
      "GET watch": () => [source("s1", "Your inbox"), source("s2", "Your calendar", { reads: ["calendar"] })],
      "GET setup/business": () => stateWith([side("PRJ-2", "job", EMPLOYER), side("PRJ-3", "business", SHOP)]),
      "GET settings": () => ({
        fingerprint: "fp-1",
        items: [
          ...SETTINGS,
          { key: "watch.sources", file: "watch", group: "watch", description: "", type: "other", options: [], value: state.sources, default: [], source: "file", locked: false, basic: false, editable: false },
        ],
      }),
      "POST settings": async (body) => {
        const answer = await post(body as { changes: { "watch.sources": Array<Record<string, unknown>> } });
        if (answer instanceof Refuse) return answer;
        const before = state.sources;
        const sent = (body as { changes: { "watch.sources"?: Array<Record<string, unknown>> } }).changes["watch.sources"];
        if (sent) state.sources = sent;
        return { changes: [{ key: "watch.sources", before, after: state.sources, was_default: false, is_default: false }], fingerprint: "fp-2", needs_restart: false };
      },
    });
    return { calls, state };
  }

  test("the setting that sorts mail, saved at once, offers Try again when it couldn't be saved", async () => {
    const user = userEvent.setup();
    let fail = true;
    const { calls } = ticks(async () => (fail ? new Refuse(500, "") : undefined));
    open();
    await user.click(await screen.findByRole("button", { name: "Change how mail is sorted" }));
    const sorting = await screen.findByRole("checkbox", { name: "Set aside newsletters, sales and mailing lists" });
    await user.click(sorting);
    const problem = await screen.findByRole("alert");
    fail = false;
    await user.click(within(problem).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(calls.filter((c) => c.route === "POST settings")).toHaveLength(2));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  /** Two sign-ins of one service, each with an inbox and a calendar, and a job and a business beside Personal. Ticks save
   * through the settings route, which keeps the list of sources. */
  function twoAccounts(accounts: string[] = ["sam@example.com", "pat@example.com"], expired?: string, level?: "restricted", edit: (s: S["WatchSourceView"]) => S["WatchSourceView"] = (x) => x, aiDone = false) {
    service("on", { signed: true });
    const state = {
      sources: accounts.flatMap((_, i) => [
        { id: `i${i}`, connector: "mail-addon/mail", label: "Your inbox", settings: {} },
        { id: `c${i}`, connector: "mail-addon/mail", label: "Your calendar", settings: {} },
      ]) as Array<Record<string, unknown>>,
      later: false,
    };
    const calls = fakeApi({
      ...routes({}, CORE.map((c) => (aiDone && c === "ai" ? step(c, { done: true }) : step(c))), { step: "mail" }),
      // The confirmed "I'll say later" is kept by the server with the setup's other answers.
      "GET setup": () => setupView(CORE.map((c) => (aiDone && c === "ai" ? step(c, { done: true }) : step(c))), { sides_later: state.later, walkthrough: { open: true, step: "mail" } }),
      "POST setup/mail_sides/skip": () => ((state.later = true), { ok: "mail_sides" }),
      "POST setup/mail_sides/reopen": () => ((state.later = false), { ok: "mail_sides" }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [available("mail-addon", { installed_version: "1.0.0", enabled: true })],
        installed: [installedPack("mail-addon", { enabled: true, state: "enabled" })],
      }),
      "GET sign-ins": () => [
        signIn("mail-addon/account", {
          status: "signed_in",
          several: true,
          account: accounts[0],
          accounts: accounts.map((address, i) => ({ key: `k${i}`, address, status: "signed_in" as const, missing: [] as string[], acting: false })),
        }),
      ],
      "GET watch": () =>
        accounts.flatMap((address, i) => [
          source(`i${i}`, "Your inbox", { account: address, ...(level ? { data_level: level } : {}), ...(address === expired ? { account_state: "expired" } : {}) }),
          source(`c${i}`, "Your calendar", { reads: ["calendar"], account: address, ...(level ? { data_level: level } : {}), ...(address === expired ? { account_state: "expired" } : {}) }),
        ]).map(edit),
      "GET watch/i0/full-read": () => ({ options: [] }),
      "GET setup/business": () => stateWith([side("PRJ-2", "job", EMPLOYER), side("PRJ-3", "business", SHOP)]),
      "GET settings": () => ({
        fingerprint: "fp-1",
        items: [
          ...SETTINGS,
          { key: "watch.sources", file: "watch", group: "watch", description: "", type: "other", options: [], value: state.sources, default: [], source: "file", locked: false, basic: false, editable: false },
        ],
      }),
      "POST settings": (body) => {
        const before = state.sources;
        state.sources = (body as { changes: { "watch.sources": Array<Record<string, unknown>> } }).changes["watch.sources"];
        return { changes: [{ key: "watch.sources", before, after: state.sources, was_default: false, is_default: false }], fingerprint: "fp-2", needs_restart: false };
      },
    });
    return { calls, state };
  }

  const radios = (scope: HTMLElement) => within(scope).getAllByRole("radio").map((r) => (r.closest("label") as HTMLElement).textContent);

  test("with a side of work, a connected account asks what it is for as a list to pick from, and the pick is saved as the sides of the account's sources", async () => {
    const user = userEvent.setup();
    const { state } = twoAccounts(["sam@example.com"]);
    open();
    const rows = await screen.findByRole("list", { name: "What you connected" });
    const mine = within(rows).getAllByRole("listitem");
    expect(mine).toHaveLength(1);
    expect(within(mine[0]).getByText("Your inbox and your calendar")).toBeInTheDocument();
    // The question is the step's own choice, on the row: a list to pick from, never a link or a box to type in.
    const question = within(mine[0]).getByRole("group", { name: "What is this account for?" });
    expect(radios(question)).toEqual(["Personal", EMPLOYER, SHOP, "Every side"]);
    expect(within(mine[0]).queryByRole("textbox")).toBeNull();
    expect(screen.queryByText(/Tick every one it serves/)).toBeNull();
    expect(screen.queryByText("For")).toBeNull();
    expect(screen.queryByRole("button", { name: /^Change the sides/ })).toBeNull();
    await user.click(within(question).getByRole("radio", { name: EMPLOYER }));
    await waitFor(() => expect(state.sources.map((x) => [x.id, x.sides])).toEqual([["i0", ["PRJ-2"]], ["c0", ["PRJ-2"]]]));
    await waitFor(() => expect(within(question).getByRole("radio", { name: EMPLOYER })).toBeChecked());
    // Every side is one pick too, saved in the order of the sides.
    await user.click(within(question).getByRole("radio", { name: "Every side" }));
    await waitFor(() => expect(state.sources.map((x) => x.sides)).toEqual([[PERSONAL, "PRJ-2", "PRJ-3"], [PERSONAL, "PRJ-2", "PRJ-3"]]));
  });

  test("two accounts are asked one question each, named by the row, and a pick saves to that account's sources only", async () => {
    const user = userEvent.setup();
    const { state } = twoAccounts();
    open();
    const rows = await screen.findByRole("list", { name: "What you connected" });
    const [sam, pat] = within(rows).getAllByRole("listitem");
    expect(screen.getAllByRole("group", { name: "What is this account for?" })).toHaveLength(2);
    await user.click(within(sam).getByRole("radio", { name: SHOP }));
    await waitFor(() => expect(state.sources.map((x) => [x.id, x.sides])).toEqual([["i0", ["PRJ-3"]], ["c0", ["PRJ-3"]], ["i1", undefined], ["c1", undefined]]));
    expect(within(pat).getAllByRole("radio").every((r) => !(r as HTMLInputElement).checked)).toBe(true);
  });

  test("a third account is asked what it is for too, and its pick shows on its own row (S-1652)", async () => {
    const user = userEvent.setup();
    const { state } = twoAccounts(["sam@example.com", "pat@example.com", "lee@example.com"]);
    open();
    const rows = await screen.findByRole("list", { name: "What you connected" });
    const all = within(rows).getAllByRole("listitem");
    expect(all).toHaveLength(3);
    for (const row of all) expect(within(row).getByRole("group", { name: "What is this account for?" })).toBeInTheDocument();
    await user.click(within(all[2]).getByRole("radio", { name: SHOP }));
    await waitFor(() => expect(state.sources.filter((x) => x.id === "i2" || x.id === "c2").map((x) => x.sides)).toEqual([["PRJ-3"], ["PRJ-3"]]));
    await waitFor(() => expect(within(all[2]).getByRole("radio", { name: SHOP })).toBeChecked());
  });

  test("Continue waits for every account to be answered, and I'll say later, once confirmed, goes on and shows the account as not assigned", async () => {
    const user = userEvent.setup();
    twoAccounts(["sam@example.com"]);
    open();
    const rows = await screen.findByRole("list", { name: "What you connected" });
    const next = screen.getByRole("button", { name: "Continue" });
    expect(next).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "I'll say later" }));
    // Nothing is left out until it is confirmed, and the safe answer is the one the cursor starts on.
    const dialog = await screen.findByRole("dialog", { name: "Leave these accounts not assigned?" });
    await user.click(within(dialog).getByRole("button", { name: "Keep this step" }));
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "I'll say later" }));
    await user.click(within(await screen.findByRole("dialog", { name: "Leave these accounts not assigned?" })).getByRole("button", { name: "Leave it out" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled());
    expect(within(rows).getByText("Not assigned")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "I'll say later" })).toBeNull();
  });

  test("an account whose inbox and calendar are on different sides shows no pick, keeps Continue off and says where its mail goes now; one with none says it goes to no side (S-1685)", async () => {
    const sides: Record<string, string[]> = { i0: [PERSONAL], c0: ["PRJ-3"] };
    const { state } = twoAccounts(["sam@example.com", "pat@example.com"], undefined, undefined, (x) => (sides[x.id] ? { ...x, sides: sides[x.id] } : x));
    state.sources = state.sources.map((x) => (sides[x.id as string] ? { ...x, sides: sides[x.id as string] } : x));
    open();
    const rows = await screen.findByRole("list", { name: "What you connected" });
    const [sam, pat] = within(rows).getAllByRole("listitem");
    await waitFor(() => expect(within(sam).getByText(`Now Your inbox goes to Personal; Your calendar goes to ${SHOP}. Pick one for the whole account.`)).toBeInTheDocument());
    expect(within(sam).getAllByRole("radio").every((r) => !(r as HTMLInputElement).checked)).toBe(true);
    expect(within(pat).getByText("Until you pick one, its mail and calendar go to no side.")).toBeInTheDocument();
    // Neither account shows a pick, so the step can't go on past them.
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    expect(screen.getByText("Say what each account is for to go on (2 still to say), or choose “I'll say later”.")).toBeInTheDocument();
  });

  test("I'll say later stands once, under the last question still open, and the rows carry no mark of privacy the step doesn't explain (S-3114)", async () => {
    const user = userEvent.setup();
    const answered = (x: S["WatchSourceView"]) => ({ ...x, sides: (kept.state.sources.find((s) => s.id === x.id)?.sides ?? []) as string[] });
    const kept: ReturnType<typeof twoAccounts> = twoAccounts(["sam@example.com", "pat@example.com"], undefined, "restricted", answered);
    open();
    const rows = await screen.findByRole("list", { name: "What you connected" });
    const [sam, pat] = within(rows).getAllByRole("listitem");
    const later = await within(pat).findByRole("button", { name: "I'll say later" });
    expect(within(pat).getByRole("group", { name: "What is this account for?" }).compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "I'll say later" })).toHaveLength(1);
    expect(rows).not.toHaveTextContent(/private|confidential/i);
    // With the second answered, it stands with the one question left.
    await user.click(within(pat).getByRole("radio", { name: SHOP }));
    expect(await within(sam).findByRole("button", { name: "I'll say later" })).toBeInTheDocument();
    expect(within(pat).queryByRole("button", { name: "I'll say later" })).toBeNull();
  });

  test("a confirmed I'll say later is still confirmed when the step is opened again after Back and Continue (H4-08)", async () => {
    const user = userEvent.setup();
    twoAccounts(["sam@example.com"]);
    const first = open();
    await screen.findByRole("list", { name: "What you connected" });
    await user.click(screen.getByRole("button", { name: "I'll say later" }));
    await user.click(within(await screen.findByRole("dialog", { name: "Leave these accounts not assigned?" })).getByRole("button", { name: "Leave it out" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled());
    first.unmount();
    open();
    const rows = await screen.findByRole("list", { name: "What you connected" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled());
    expect(within(rows).getByText("Not assigned")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "I'll say later" })).toBeNull();
  });

  test("one account is one row that says what is read there and carries its own question about who it is for", async () => {
    twoAccounts(["sam@example.com"]);
    open();
    const rows = await screen.findByRole("list", { name: "What you connected" });
    const mine = within(rows).getAllByRole("listitem");
    expect(mine).toHaveLength(1);
    expect(within(mine[0]).getByText("Your inbox and your calendar")).toBeInTheDocument();
    // The question is on the row, asked there once, and nowhere above the rows.
    expect(within(mine[0]).getByRole("group", { name: "What is this account for?" })).toBeInTheDocument();
    expect(screen.getAllByRole("group")).toHaveLength(1);
  });

  test("while anything is still being read a line beside Continue says the mail keeps coming in, and an account's card says what its read is doing, the second as the first (S-0667, H5-08, H5-10, H5-12)", async () => {
    const { state } = twoAccounts(["sam@example.com", "pat@example.com"], undefined, undefined, (x) =>
      x.account === "pat@example.com" && x.reads?.[0] === "mail" ? { ...x, read_at: null, last: { started_at: "2026-11-19T19:00:00Z", outcome: "throttled", retry_at: RETRY, new: 0, changed: 0, removed: 0, skipped: {} } } : { ...x, read_at: "2026-11-19T18:00:00Z" },
      true,
    );
    state.later = true;
    open();
    const rows = await screen.findByRole("list", { name: "The accounts being read" });
    const [sam, pat] = within(rows).getAllByRole("listitem");
    expect(sam).not.toHaveTextContent(/first look/);
    expect(pat).toHaveTextContent(`Waiting around ${clockTime(RETRY)} for the first look`);
    expect(await screen.findByText("Your mail keeps coming in while you go on. The next screen shows where it is.")).toBeInTheDocument();
  });

  test("the line about what keeps coming in names what is connected: a calendar alone is never called mail, and with no AI account no next screen is promised (S-1969)", async () => {
    const unread = (x: S["WatchSourceView"]) => (x.reads?.[0] === "mail" ? { ...x, enabled: false } : { ...x, read_at: null, last: null });
    const { state } = twoAccounts(["sam@example.com"], undefined, undefined, unread, true);
    state.later = true;
    const first = open();
    expect(await screen.findByText("Your calendar keeps coming in while you go on. The next screen shows where it is.")).toBeInTheDocument();
    first.unmount();
    const without = twoAccounts(["sam@example.com"], undefined, undefined, (x) => ({ ...x, read_at: null, last: null }));
    without.state.later = true;
    open();
    expect(await screen.findByText("Your mail keeps coming in while you go on.")).toBeInTheDocument();
  });

  test("an account whose full-read question is unanswered makes Continue ask first, and going on without choosing goes on (S-0667, H5-12)", async () => {
    const user = userEvent.setup();
    const { state } = twoAccounts(["sam@example.com"], undefined, undefined, (x) => ({ ...x, read_at: "2026-11-19T18:00:00Z", full_read_open: x.id === "i0" ? true : undefined }));
    state.later = true;
    open();
    await screen.findByRole("list", { name: "What you connected" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { name: "Go on without choosing how far back to read?" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Choose how far back" }));
    expect(screen.queryByRole("heading", { name: "Go on without choosing how far back to read?" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(await screen.findByRole("button", { name: "Go on without choosing" }));
    await waitFor(() => expect(screen.queryByRole("list", { name: "What you connected" })).toBeNull());
  });

  test("two accounts: the reading is one row per account, with its address and what is read there", async () => {
    twoAccounts(undefined, undefined, undefined, undefined, true);
    open();
    const rows = await screen.findByRole("list", { name: "The accounts being read" });
    expect(screen.getByText("Helper is reading 2 accounts.")).toBeInTheDocument();
    const [sam, pat] = within(rows).getAllByRole("listitem");
    expect(sam).toHaveTextContent("sam@example.com");
    expect(sam).toHaveTextContent("Your inbox and your calendar");
    expect(pat).toHaveTextContent("pat@example.com");
    expect(screen.queryByText(/Tick every one it serves/)).toBeNull();
  });

  test("with no AI account the accounts are said to be connected, never to be read", async () => {
    twoAccounts();
    open();
    await screen.findByRole("list", { name: "What you connected" });
    expect(screen.getByText("2 accounts connected.")).toBeInTheDocument();
    expect(screen.queryByText(/is reading 2 accounts/)).toBeNull();
    expect(screen.getByText(/Without an AI account nothing in them is read/)).toBeInTheDocument();
  });

  test("an account that needs signing in again is the shared row with its state and Sign in again, not Connected", async () => {
    twoAccounts(["sam@example.com", "pat@example.com"], "pat@example.com");
    open();
    const rows = await screen.findByRole("list", { name: "What you connected" });
    const [sam, pat] = within(rows).getAllByRole("listitem");
    expect(sam).toHaveTextContent("Connected");
    expect(pat).not.toHaveTextContent("Connected");
    expect(pat).toHaveTextContent(/Needs sign-in/);
    expect(within(pat).getByRole("button", { name: /Sign in again/ })).toBeInTheDocument();
    // Its question is in the same row, as for the others.
    expect(within(pat).getByRole("group", { name: "What is this account for?" })).toBeInTheDocument();
    // The lead line is counted from how each account stands, so it never says "connected" over a row that needs signing in, and the
    // fix is the outline weight so Continue stays the one filled button (G5c).
    expect(screen.getByText(/1 of 2 accounts are connected\./)).toBeInTheDocument();
    expect(screen.queryByText(/is reading 2 accounts/)).toBeNull();
    expect(within(pat).getByRole("button", { name: /Sign in again/ })).toHaveAttribute("data-variant", "secondary");
  });

  test("with every account connected the service is said once above the rows and the rows do not repeat it (G5c)", async () => {
    twoAccounts(["sam@example.com", "pat@example.com"], undefined, "restricted", undefined, true);
    open();
    const rows = await screen.findByRole("list", { name: "The accounts being read" });
    for (const row of within(rows).getAllByRole("listitem")) {
      expect(row).toHaveTextContent("Connected");
      expect(row).not.toHaveTextContent("Private to you");
    }
    expect(screen.getByText(/is reading 2 accounts\./)).toBeInTheDocument();
  });

  test("while the service's window is open the step says to finish there and that this page carries on by itself, with a way to cancel", async () => {
    const user = userEvent.setup();
    service("on");
    open();
    const mine = await row();
    await user.click(within(mine).getByRole("button", { name: "Sign in to The account" }));
    const banner = await waitFor(() => {
      const found = document.querySelector<HTMLElement>("[data-sign-in-waiting]");
      expect(found).not.toBeNull();
      return found!;
    });
    expect(banner).toHaveTextContent("Finish signing in in the window that opened. This page carries on by itself when you're done.");
    await user.click(within(banner).getByRole("button", { name: "Cancel" }));
    expect(document.querySelector("[data-sign-in-waiting]")).toBeNull();
    // Nothing is signed in, and the button is there to start again.
    expect(screen.getByRole("button", { name: "Sign in to The account" })).toBeEnabled();
  });

  test("connecting another account: the panel opens over the step, the sign-in runs in it, and it closes back to one row more, with the page no longer", async () => {
    const user = userEvent.setup();
    service("on");
    const accounts = ["sam@example.com"];
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [available("mail-addon", { installed_version: "1.0.0", enabled: true })],
        installed: [installedPack("mail-addon", { enabled: true, state: "enabled" })],
      }),
      "GET sign-ins": () => [
        signIn("mail-addon/account", {
          status: "signed_in",
          several: true,
          account: accounts[0],
          accounts: accounts.map((address, i) => ({ key: `k${i}`, address, status: "signed_in" as const, missing: [] as string[], acting: false })),
        }),
      ],
      "POST sign-ins/mail-addon/account/start": () => ({ url: "http://localhost:9090/login?another=1" }),
      "GET watch": () =>
        accounts.flatMap((address, i) => [
          source(`i${i}`, "Your inbox", { account: address }),
          source(`c${i}`, "Your calendar", { reads: ["calendar"], account: address }),
        ]),
    });
    open();
    const rows = () => within(screen.getByRole("list", { name: "What you connected" })).getAllByRole("listitem");
    await screen.findByRole("list", { name: "What you connected" });
    expect(rows()).toHaveLength(1);
    const before = document.body.textContent?.length ?? 0;
    // Nothing about adding is on the page before the button is pressed.
    expect(document.querySelector("[data-service], [data-mailbox-choice]")).toBeNull();
    const inPanel = within(await panel(user));
    await user.click(inPanel.getByRole("button", { name: "Add another account to The account" }));
    await waitFor(() => expect(popup.location.href).toBe("http://localhost:9090/login?another=1"));
    // The service's page signs the second account in.
    accounts.push("pat@example.com");
    act(() => announceSignIn({ outcome: "done", name: "mail-addon/account", error: "", detail: "", again: "" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Connect another account" })).toBeNull());
    await waitFor(() => expect(rows()).toHaveLength(2));
    // The new account says so in its own row (S-3114).
    await waitFor(() => expect(rows()[1].querySelector("[data-account-added]")).toHaveTextContent("pat@example.com is connected."));
    expect(document.querySelectorAll("[data-account-added]")).toHaveLength(1);
    // The page is no longer than two rows make it, and the bar is the step's own footer, not part of the body.
    expect(document.querySelector("[data-service], [data-mailbox-choice]")).toBeNull();
    expect(document.body.textContent?.length ?? 0).toBeLessThan(before + 400);
    expect((document.querySelector("[data-step-footer]") as HTMLElement).contains(screen.getByRole("button", { name: "Continue" }))).toBe(true);
  });

  test("the sorting line says what sorts the mail now, with the day's cost, and keeps no word of the old rule", async () => {
    service("on", { signed: true, assistantOn: true });
    open();
    const line = (await screen.findByText(/looks at each message and sorts it itself/)).closest("[data-set-aside-line]") as HTMLElement;
    expect(line).toHaveTextContent(/your rules only give it hints/);
    expect(screen.queryByText(/Newsletters, sales and mailing lists are set aside/)).toBeNull();
  });

  test("with no side of work, the mailboxes are not asked which they serve", async () => {
    service("on", { signed: true });
    open();
    await screen.findByText("Service mail-addon is connected.");
    expect(screen.queryByRole("group")).toBeNull();
  });

  test("where the app can't restart itself the step says to close and start it, and offers no restart button", async () => {
    const user = userEvent.setup();
    const state = { enabled: false };
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [available("mail-addon", { installed_version: "1.0.0", enabled: state.enabled })],
        installed: [installedPack("mail-addon", { enabled: state.enabled })],
      }),
      "POST packs/mail-addon/on": () => ((state.enabled = true), { changes: [], fingerprint: "fp-2", needs_restart: true }),
      "GET status": () => statusFixture({ can_restart: false }),
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Connect Service mail-addon" }));
    expect(await screen.findByText(/Close and reopen the app to finish adding the add-on/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Restart to finish connecting/ })).toBeNull();
  });

  test("a refusal from the install is said on the row in the server's words, and nothing is turned on", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({ enabled: true, feeds: [], available: [available("mail-addon")], installed: [] }),
      "POST packs/mail-addon/install": () => new Refuse(409, "The release file could not be checked."),
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Connect Service mail-addon" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The release file could not be checked.");
    expect(calls.some((c) => c.route === "POST packs/mail-addon/on")).toBe(false);
    expect(screen.queryByRole("button", { name: /Restart to finish connecting/ })).toBeNull();
  });

  test("a private download says so in plain words, asks for the access key right there, keeps it for that release's host, and offers the mailbox with an app password instead", async () => {
    const user = userEvent.setup();
    let given = false;
    const calls = fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({ enabled: true, feeds: [], available: [available("mail-addon", { release_host: "files.example.com" })], installed: [] }),
      "POST packs/mail-addon/install": () =>
        given
          ? { name: "mail-addon", version: "1.0.0", needs_restart: true }
          : new Refuse(409, "This add-on's download is private, so it needs an access key, or its address is wrong.", { "X-Cockpit-Needs": "read-token" }),
      "POST packs/mail-addon/token": () => ((given = true), { changes: [], fingerprint: "fp-2", needs_restart: false }),
      "GET watch/mail-services": () => [
        { id: "svc", name: "Example Mail", user_hint: "", app_password_steps: ["Make one."], app_password_page: "", calendar_steps: [] },
      ],
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Connect Service mail-addon" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("This add-on is kept private. Paste the access key you were given for it, then try again.");
    for (const plumbing of [/release/i, /token/i, /the place it is kept/i]) expect(alert).not.toHaveTextContent(plumbing);
    // The key is asked for right here, with the cursor in it.
    const box = await screen.findByLabelText("Access key");
    expect(box).toHaveFocus();
    await user.type(box, "pasted-key-value");
    await user.click(screen.getByRole("button", { name: "Save access key" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST packs/mail-addon/token")).toBe(true));
    expect(calls.find((c) => c.route === "POST packs/mail-addon/token")!.body).toMatchObject({ token: "pasted-key-value" });
    await user.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(calls.filter((c) => c.route === "POST packs/mail-addon/install?then_on=true")).toHaveLength(2));
  });

  test("with a private download refused, Or connect your mailbox with an app password goes to the guided mailbox", async () => {
    const user = userEvent.setup();
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({ enabled: true, feeds: [], available: [available("mail-addon", { release_host: "files.example.com" })], installed: [] }),
      "POST packs/mail-addon/install": () => new Refuse(409, "private", { "X-Cockpit-Needs": "read-token" }),
      "GET watch/mail-services": () => [
        { id: "svc", name: "Example Mail", user_hint: "", app_password_steps: ["Make one."], app_password_page: "", calendar_steps: [] },
      ],
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Connect Service mail-addon" }));
    await user.click(await screen.findByRole("button", { name: "Or connect your mailbox with an app password" }));
    expect(await screen.findByLabelText("Mail service")).toHaveFocus();
  });

  test("an add-on that reads no mail or calendar is not offered, and another mail or calendar opens the core's forms", async () => {
    const user = userEvent.setup();
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET watch/kinds": () => [],
      "GET watch/authors": () => [],
      "GET packs": () => ({
        enabled: true,
        feeds: [],
        available: [
          available("mail-addon"),
          available("other-addon", { what: what({ reads: [] }) }),
          available("no-sign-in-addon", { what: what({ reaches: { sign_ins: [], hosts: [], programs: [], keys: 0 } }) }),
        ],
        installed: [],
      }),
    });
    open();
    expect(await screen.findByText("Service mail-addon")).toBeInTheDocument();
    expect(screen.queryByText("Service other-addon")).toBeNull();
    expect(screen.queryByText("Service no-sign-in-addon")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Add mail, calendar or folder" }));
    // The form opens inside the step, which comes back when it is cancelled.
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    expect(screen.getByRole("heading", { level: 2, name: "Mail and calendar" })).toBeInTheDocument();
    await user.click(within(form).getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("Service mail-addon")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Add mail, calendar or folder" })).toBeNull();
  });

  test("a list of add-ons that couldn't be read is said so with its reason, never as an add-on not installed, and Try again brings the sign-in (S-2098)", async () => {
    const user = userEvent.setup();
    const feed = { domain: "lists.example.com", read_at: null, error: "Offline: this computer couldn't reach it", notes: [], signed: false, unsigned_own: false };
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({ enabled: true, feeds: [feed], available: [], installed: [] }),
      "POST packs/refresh": () => ({ enabled: true, feeds: [{ ...feed, error: null }], available: [available("mail-addon")], installed: [] }),
    });
    open();
    const none = await waitFor(() => {
      const found = document.querySelector<HTMLElement>("[data-mail-none]");
      expect(found?.textContent).toContain("the list of add-ons couldn't be read. Offline: this computer couldn't reach it.");
      return found!;
    });
    expect(none).not.toHaveTextContent("isn't installed yet");
    await user.click(within(none).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Service mail-addon")).toBeInTheDocument();
  });

  test("with no service listed and nothing read the step is one sentence and one button, and the way out is the step's own skip", async () => {
    const user = userEvent.setup();
    fakeApi({ ...routes({}, CORE.map((c) => step(c)), { step: "mail" }), "GET watch/kinds": () => [], "GET watch/authors": () => [] });
    open();
    expect(
      await screen.findByText("Mail and calendar sign-in comes with an add-on that isn't installed yet. You can connect your mailbox or a calendar link now, or skip this and hand things in by pasting."),
    ).toBeInTheDocument();
    // The old second sentence, and the mail-sorting choices that mean nothing before any mail is read, are not there.
    expect(screen.queryByText(/No services listed/)).toBeNull();
    expect(screen.queryByText(/Connect another service/)).toBeNull();
    expect(screen.queryByRole("checkbox", { name: "Set aside newsletters, sales and mailing lists" })).toBeNull();
    const none = document.querySelector<HTMLElement>("[data-mail-none]")!;
    expect(within(none).getByText("Connect your first account")).toBeInTheDocument();
    const buttons = within(none).getAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual(["Connect one"]);
    await user.click(buttons[0]);
    expect(await screen.findByRole("form", { name: "Add mail, calendar or folder" })).toBeInTheDocument();
  });

  test("Another mailbox goes straight to the mailbox's own fields: no list of kinds and no list of services again", async () => {
    const user = userEvent.setup();
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET watch/kinds": () => [
        {
          name: "mailbox",
          label: "Your mailbox (address and app password)",
          plugin: null,
          first_run: "intake",
          reads: ["mail"],
          items: [
            { key: "host", file: "source", group: "", description: "The mail server's name.", type: "text", options: [], value: "", default: "", source: "default", locked: false, basic: false, editable: true },
          ],
        },
      ],
      "GET watch/authors": () => [],
      "GET watch/mail-services": () => [
        { id: "svc", name: "Example Mail", user_hint: "", app_password_steps: ["Make one."], app_password_page: "", calendar_steps: [] },
      ],
    });
    open();
    await user.selectOptions(await screen.findByLabelText("Mail service"), "other");
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    expect(within(form).getByLabelText("Mail server")).toBeInTheDocument();
    expect(within(form).queryByRole("radio")).toBeNull();
    expect(within(form).queryByLabelText("Mail service")).toBeNull();
    expect(within(form).getByText("About the mailbox")).toBeInTheDocument();
  });

  /** A server whose list of connections grows with each one added, as the real one's does: a mailbox by its address (its sent mail with
   * it), a calendar by its label. */
  const growing = (start: S["WatchSourceView"][] = []) => {
    const list = [...start];
    return {
      "GET watch/kinds": () => [MAILBOX_KIND],
      "GET watch/authors": () => [],
      "GET watch/mail-services": () => [
        { id: "svc", name: "Example Mail", user_hint: "", app_password_steps: ["Make one."], app_password_page: "", calendar_steps: ["Copy the private address."] },
        { id: "plain", name: "Plain Mail", user_hint: "", app_password_steps: ["Make one."], app_password_page: "", calendar_steps: [] },
      ],
      "GET watch": () => [...list],
      "POST watch/sources": (body: unknown) => {
        const asked = body as S["WatchSourceIn"];
        const label = asked.label ?? "";
        list.push(source(label, label, { connector: asked.connector, connector_label: asked.connector, reads: [asked.connector === "calendar" ? "calendar" : "mail"] }));
        return { changes: [], fingerprint: "fp-2", needs_restart: false };
      },
    };
  };
  const MAILBOX_KIND = {
    name: "mailbox",
    label: "Your mailbox (address and app password)",
    plugin: null,
    first_run: "intake",
    reads: ["mail"],
    items: [{ key: "host", file: "source", group: "", description: "The mail server's name.", type: "text", options: [], value: "", default: "", source: "default", locked: false, basic: false, editable: true }],
  };
  /** Connects a mailbox by its service, in the step or in the panel over it. */
  const connectMailbox = async (user: ReturnType<typeof userEvent.setup>, where: HTMLElement, address: string, service = "svc") => {
    await user.selectOptions(await within(where).findByLabelText("Mail service"), service);
    await user.type(within(where).getByLabelText("Your address"), address);
    await user.type(within(where).getByLabelText("App password"), "app-pass-value");
    await user.click(within(where).getByRole("button", { name: /^Connect (Example|Plain) Mail$/ }));
  };

  /** A mailbox connected with an app password, as the server lists it: its inbox, and its sent mail as a part of it. */
  const withSent = (over: Partial<S["WatchSourceView"]> = {}) => [
    source("mailbox-1", "ada@example.com", { connector: "mailbox", ...over }),
    source("mailbox-1-sent", "ada@example.com, sent", { connector: "mailbox", author: "PER-1", mailbox: "mailbox-1", ...over }),
  ];

  test("a mailbox and its sent mail are one row with one question, and the reason under Continue names it, never an id (S-2404)", async () => {
    fakeApi({ ...routes({ "GET setup/business": () => stateWith([side("PRJ-3", "business", SHOP, true)]) }, CORE.map((c) => step(c)), { step: "mail" }), ...growing(withSent()) });
    open();
    const rows = await screen.findByRole("list", { name: /^(The accounts being read|What you connected)$/ });
    expect(within(rows).getAllByRole("listitem")).toHaveLength(1);
    expect(rows).toHaveTextContent("Your inbox and the mail you sent");
    expect(within(rows).getAllByRole("button", { name: /^Remove / })).toHaveLength(1);
    expect(await screen.findByText("Say what ada@example.com is for to go on, or choose “I'll say later”.")).toBeInTheDocument();
    expect(screen.queryByText(/mailbox-1/)).toBeNull();
  });

  test("a mailbox connected with an app password offers how far back to read on its row, for its sent mail too (S-2552)", async () => {
    const reach = { days: 30, count: 12, estimate_usd: 0.4, unpriced: 0, reaches: true, capped: false, estimate: false, unknown: false, most_items: 0 };
    const user = userEvent.setup();
    const calls = fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      ...growing(withSent({ full_read_open: true, read_at: "2026-11-19T18:00:00Z" })),
      "GET watch/mailbox-1/full-read": () => ({ answered: null, options: [reach] }),
      "GET watch/mailbox-1-sent/full-read": () => ({ answered: null, options: [{ ...reach, count: 5 }] }),
    });
    open();
    const rows = await screen.findByRole("list", { name: /^(The accounts being read|What you connected)$/ });
    await user.click(await within(rows).findByRole("combobox", { name: "Read in full from: ada@example.com" }));
    expect(await screen.findByRole("option", { name: /1 month: 17 messages/ })).toBeInTheDocument();
    expect(calls.filter((c) => c.route.endsWith("/full-read")).map((c) => c.route)).toEqual(["GET watch/mailbox-1/full-read", "GET watch/mailbox-1-sent/full-read"]);
  });

  test("the first mailbox's calendar is offered under its row once it is listed, until it is answered (S-2402)", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({ ...routes({}, CORE.map((c) => step(c)), { step: "mail" }), ...growing() });
    open();
    await connectMailbox(user, document.body, "ada@example.com");
    const rows = await screen.findByRole("list", { name: /^(The accounts being read|What you connected)$/ });
    const offer = await within(rows).findByRole("group", { name: "Add your calendar too" });
    expect(offer.closest("li")).toHaveTextContent("ada@example.com");
    const box = within(offer).getByLabelText("The calendar's private address");
    await waitFor(() => expect(box).toHaveFocus());
    // Something typed and not added is never left behind by Continue; it is said, and either answer frees it.
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
    await user.type(box, "private-address");
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    expect(screen.getByText("Choose Add calendar or Not now above to go on.")).toBeInTheDocument();
    await user.click(within(offer).getByRole("button", { name: "Add calendar" }));
    await waitFor(() => expect(screen.queryByRole("group", { name: "Add your calendar too" })).toBeNull());
    expect(calls.filter((c) => c.route === "POST watch/sources").map((c) => (c.body as S["WatchSourceIn"]).connector)).toEqual(["mailbox", "calendar"]);
    expect(await within(rows).findByRole("button", { name: "Remove Example Mail calendar" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
  });

  test("a mailbox added in the panel closes it and offers its calendar under its own row; one with no calendar steps offers none (S-2402)", async () => {
    const user = userEvent.setup();
    fakeApi({ ...routes({}, CORE.map((c) => step(c)), { step: "mail" }), ...growing([source("first", "first@example.com", { connector: "mailbox", reads: ["mail"] })]) });
    open();
    await user.click(await screen.findByRole("button", { name: "Connect another account" }));
    await connectMailbox(user, await screen.findByRole("dialog"), "ada@example.com");
    const offer = await screen.findByRole("group", { name: "Add your calendar too" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(offer.closest("li")).toHaveTextContent("ada@example.com");
    await waitFor(() => expect(within(offer).getByLabelText("The calendar's private address")).toHaveFocus());
    // Another one connected before the first offer is answered leaves that offer where it is.
    await user.click(screen.getByRole("button", { name: "Connect another account" }));
    await connectMailbox(user, await screen.findByRole("dialog"), "plain@example.com", "plain");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByRole("button", { name: "Remove plain@example.com" })).toBeInTheDocument();
    expect(screen.getAllByRole("group", { name: "Add your calendar too" })).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Not now" }));
    expect(screen.queryByRole("group", { name: "Add your calendar too" })).toBeNull();
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
  });

  test("Another mailbox in the panel goes straight to the mailbox's own fields too (S-2402)", async () => {
    const user = userEvent.setup();
    fakeApi({ ...routes({}, CORE.map((c) => step(c)), { step: "mail" }), ...growing([source("first", "first@example.com", { connector: "mailbox", reads: ["mail"] })]) });
    open();
    await user.click(await screen.findByRole("button", { name: "Connect another account" }));
    await user.selectOptions(await within(await screen.findByRole("dialog")).findByLabelText("Mail service"), "other");
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(within(form).getByLabelText("Mail server")).toBeInTheDocument();
    expect(within(form).queryByRole("radio")).toBeNull();
    expect(within(form).queryByLabelText("Mail service")).toBeNull();
  });

  /** Opens the form that adds a connection over the mail step, at the mailbox's own fields when `kind` says so. */
  const openForm = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(await screen.findByRole("button", { name: /^(Connect one|Add mail, calendar or folder)$/ }));
    return screen.findByRole("form", { name: "Add mail, calendar or folder" });
  };

  test.each([
    ["Back", "Your AI account"],
    ["Skip for now", "People"],
    ["the step list", "Backups"],
  ])("the form that adds a connection goes with the mail step: %s shows the next screen's own content (S-2403)", async (way, title) => {
    const user = userEvent.setup();
    fakeApi({ ...routes({ ...WITH_SERVICE, "POST setup/mail/skip": () => ({ ok: "mail" }) }, CORE.map((c) => step(c)), { step: "mail" }), ...growing() });
    open();
    await openForm(user);
    if (way === "Back") await user.click(screen.getByRole("button", { name: "Back" }));
    else if (way === "the step list") await user.click(screen.getByRole("button", { name: /^Backups/ }));
    else {
      await user.click(screen.getByRole("button", { name: "Skip for now" }));
      await user.click(await screen.findByRole("button", { name: "Leave it out" }));
    }
    expect(await screen.findByRole("heading", { level: 2, name: title }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Add mail, calendar or folder" })).toBeNull();
    if (title === "People") expect(await screen.findByRole("form", { name: "Add someone" })).toBeInTheDocument();
    // Nothing was typed, so nothing was asked; and the form does not wait on the mail step either.
    expect(screen.queryByText("Discard what you typed?")).toBeNull();
    await user.click(screen.getByRole("button", { name: /^Mail and calendar/ }));
    expect(await screen.findByRole("heading", { level: 2, name: "Mail and calendar" }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Add mail, calendar or folder" })).toBeNull();
  });

  test.each([
    ["Back", "Your AI account"],
    ["Skip for now", "People"],
    ["the step list", "Backups"],
  ])("with something typed in the form, %s asks before it goes, and Keep editing keeps it (S-2403)", async (way, title) => {
    const user = userEvent.setup();
    const calls = fakeApi({ ...routes({ ...WITH_SERVICE, "POST setup/mail/skip": () => ({ ok: "mail" }) }, CORE.map((c) => step(c)), { step: "mail" }), ...growing() });
    open();
    const form = await openForm(user);
    // The two boxes of a mail service count as typed, as the form's own do.
    await user.selectOptions(await within(form).findByLabelText("Mail service"), "svc");
    await user.type(within(form).getByLabelText("Your address"), "ada@example.com");
    const leave = async () => {
      if (way === "Back") await user.click(screen.getByRole("button", { name: "Back" }));
      else if (way === "the step list") await user.click(screen.getByRole("button", { name: /^Backups/ }));
      else {
        await user.click(screen.getByRole("button", { name: "Skip for now" }));
        await user.click(await screen.findByRole("button", { name: "Leave it out" }));
      }
      return screen.findByRole("dialog", { name: "Discard what you typed?" });
    };
    const ask = await leave();
    expect(within(ask).getByRole("button", { name: "Keep editing" })).toHaveFocus();
    await user.click(within(ask).getByRole("button", { name: "Keep editing" }));
    expect(screen.getByLabelText("Your address")).toHaveValue("ada@example.com");
    expect(calls.some((c) => c.route === "POST setup/mail/skip")).toBe(false);
    await user.click(within(await leave()).getByRole("button", { name: "Discard" }));
    expect(await screen.findByRole("heading", { level: 2, name: title }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.some((c) => c.route === "POST setup/mail/skip")).toBe(way === "Skip for now");
  });

  /** Leaves the mail step one of its ways; "Skip for now" confirms leaving it out first. */
  const leaveBy = async (user: ReturnType<typeof userEvent.setup>, way: string) => {
    if (way === "the step list") await user.click(screen.getByRole("button", { name: /^Backups/ }));
    else await user.click(screen.getByRole("button", { name: way }));
    if (way === "Skip for now") await user.click(await screen.findByRole("button", { name: "Leave it out" }));
  };

  test.each([
    ["Back", "Your AI account", {}],
    ["Skip for now", "People", {}],
    ["the step list", "Backups", {}],
    ["Continue", "People", { skipped: true }],
  ])("with an address and a password typed on the step itself, %s asks before they go, and Keep editing keeps both (S-2590)", async (way, title, state) => {
    const user = userEvent.setup();
    const calls = fakeApi({
      ...routes({ ...WITH_SERVICE, "POST setup/mail/skip": () => ({ ok: "mail" }) }, CORE.map((c) => step(c, c === "mail" ? state : {})), { step: "mail" }),
      ...growing(),
    });
    open();
    await user.selectOptions(await screen.findByLabelText("Mail service"), "svc");
    await user.type(screen.getByLabelText("Your address"), "ada@example.com");
    await user.type(screen.getByLabelText("App password"), "app-pass-value");
    await leaveBy(user, way);
    await user.click(within(await screen.findByRole("dialog", { name: "Discard what you typed?" })).getByRole("button", { name: "Keep editing" }));
    expect(screen.getByLabelText("Your address")).toHaveValue("ada@example.com");
    expect(screen.getByLabelText("App password")).toHaveValue("app-pass-value");
    expect(calls.some((c) => c.route === "POST setup/mail/skip")).toBe(false);
    await leaveBy(user, way);
    await user.click(within(await screen.findByRole("dialog", { name: "Discard what you typed?" })).getByRole("button", { name: "Discard" }));
    expect(await screen.findByRole("heading", { level: 2, name: title }, { timeout: 5000 })).toBeInTheDocument();
    // It is gone, as said: coming back finds the boxes empty.
    await user.click(screen.getByRole("button", { name: /^Mail and calendar/ }));
    expect(await screen.findByLabelText("Mail service")).toHaveValue("");
  });

  test("a mail service picked with nothing typed is left without a question (S-2590)", async () => {
    const user = userEvent.setup();
    fakeApi({ ...routes(WITH_SERVICE, CORE.map((c) => step(c)), { step: "mail" }), ...growing() });
    open();
    await user.selectOptions(await screen.findByLabelText("Mail service"), "svc");
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByText("Discard what you typed?")).toBeNull();
  });

  test("a look at Another mailbox and back keeps what was typed on the step (S-2590)", async () => {
    const user = userEvent.setup();
    fakeApi({ ...routes(WITH_SERVICE, CORE.map((c) => step(c)), { step: "mail" }), ...growing() });
    open();
    await user.selectOptions(await screen.findByLabelText("Mail service"), "svc");
    await user.type(screen.getByLabelText("Your address"), "ada@example.com");
    await user.selectOptions(screen.getByLabelText("Mail service"), "other");
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    await user.click(within(form).getByRole("button", { name: "Cancel" }));
    expect(await screen.findByLabelText("Mail service")).toHaveValue("svc");
    expect(screen.getByLabelText("Your address")).toHaveValue("ada@example.com");
  });

  test("the panel over the step asks before it closes on something typed, and connecting asks nothing (S-2590)", async () => {
    const user = userEvent.setup();
    fakeApi({ ...routes({}, CORE.map((c) => step(c)), { step: "mail" }), ...growing([source("first", "first@example.com", { connector: "mailbox", reads: ["mail"] })]) });
    open();
    await user.click(await screen.findByRole("button", { name: "Connect another account" }));
    const panel = await screen.findByRole("dialog");
    await user.selectOptions(await within(panel).findByLabelText("Mail service"), "plain");
    await user.type(within(panel).getByLabelText("Your address"), "ada@example.com");
    await user.keyboard("{Escape}");
    await user.click(await screen.findByRole("button", { name: "Keep editing" }));
    expect(screen.getByLabelText("Your address")).toHaveValue("ada@example.com");
    await user.type(screen.getByLabelText("App password"), "app-pass-value");
    await user.click(screen.getByRole("button", { name: "Connect Plain Mail" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByRole("button", { name: "Remove ada@example.com" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByText("Discard what you typed?")).toBeNull();
  });

  test("an account that lands while something is typed for another mailbox leaves it in sight (S-2590)", async () => {
    const user = userEvent.setup();
    const list: S["WatchSourceView"][] = [];
    fakeApi({ ...routes(WITH_SERVICE, CORE.map((c) => step(c)), { step: "mail" }), ...growing(), "GET watch": () => [...list] });
    const { client } = open();
    await user.selectOptions(await screen.findByLabelText("Mail service"), "svc");
    await user.type(screen.getByLabelText("Your address"), "ada@example.com");
    list.push(source("first", "first@example.com", { connector: "mailbox", reads: ["mail"] }));
    await act(() => client.invalidateQueries({ queryKey: ["watch"] }));
    expect(within(await screen.findByRole("dialog")).getByLabelText("Your address")).toHaveValue("ada@example.com");
  });

  test("a half-typed calendar address holds nothing back once its mailbox is removed (S-2591)", async () => {
    const user = userEvent.setup();
    const base = growing([source("first", "first@example.com", { connector: "mailbox", reads: ["mail"] })]);
    const gone = new Set<string>();
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      ...base,
      "GET watch": () => base["GET watch"]().filter((s) => !gone.has(s.id)),
      [`POST watch/sources/${encodeURIComponent("ada@example.com")}/remove`]: () => {
        gone.add("ada@example.com");
        return { changes: [], fingerprint: "fp-3", needs_restart: false };
      },
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Connect another account" }));
    await connectMailbox(user, await screen.findByRole("dialog"), "ada@example.com");
    await user.type(within(await screen.findByRole("group", { name: "Add your calendar too" })).getByLabelText("The calendar's private address"), "half");
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Remove ada@example.com" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Remove ada@example.com" })).toBeNull());
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
    expect(screen.queryByText("Choose Add calendar or Not now above to go on.")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("heading", { level: 2, name: "Your AI account" }, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByText("Discard what you typed?")).toBeNull();
  });

  test("with an account connected, Continue waits for the form open over the step, and Cancel gives it back (S-2403)", async () => {
    const user = userEvent.setup();
    fakeApi({ ...routes({}, CORE.map((c) => step(c, c === "mail" ? { done: true } : {})), { step: "mail" }), ...growing([source("first", "first@example.com", { connector: "mailbox", reads: ["mail"] })]) });
    open();
    await user.click(await screen.findByRole("button", { name: "Connect another account" }));
    await user.selectOptions(await within(await screen.findByRole("dialog")).findByLabelText("Mail service"), "other");
    const form = await screen.findByRole("form", { name: "Add mail, calendar or folder" });
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    expect(screen.getByText("Finish the form above, or press Cancel in it, to go on.")).toBeInTheDocument();
    await user.click(within(form).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled());
  });

  test("a calendar still offered is there again after a form opened over the step is cancelled, with what its box held (S-2402)", async () => {
    const user = userEvent.setup();
    fakeApi({ ...routes({}, CORE.map((c) => step(c)), { step: "mail" }), ...growing() });
    open();
    await connectMailbox(user, document.body, "ada@example.com");
    await user.type(await screen.findByLabelText("The calendar's private address"), "half-typed");
    await user.click(screen.getByRole("button", { name: "Connect another account" }));
    await user.selectOptions(await within(await screen.findByRole("dialog")).findByLabelText("Mail service"), "other");
    await user.click(within(await screen.findByRole("form", { name: "Add mail, calendar or folder" })).getByRole("button", { name: "Cancel" }));
    expect(await screen.findByLabelText("The calendar's private address")).toHaveValue("half-typed");
    // Leaving the step with it in the box asks, as the form does.
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("dialog", { name: "Discard what you typed?" })).toBeInTheDocument();
  });

  test("a connection read here can be removed right here, with Undo", async () => {
    const user = userEvent.setup();
    const mailbox = {
      id: "work-mail",
      label: "ada@example.com",
      connector: "mailbox",
      connector_label: "Your mailbox",
      enabled: true,
      every_minutes: 60,
      items: 0,
      last: null,
      read_at: null,
      failures: 0,
      problem: null,
      reads: ["mail"],
    };
    const calls = fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET watch": () => [mailbox],
      "POST watch/sources/work-mail/remove": () => ({
        changes: [{ key: "watch.sources", before: [{ id: "work-mail" }], after: [], was_default: false, is_default: false }],
        fingerprint: "fp-2",
        needs_restart: false,
      }),
      "POST settings": () => ({ changes: [], fingerprint: "fp-3", needs_restart: false }),
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Remove ada@example.com" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST watch/sources/work-mail/remove")?.body).toEqual({ fingerprint: "fp-1" }));
    expect(await screen.findByText(wholeText("Removed ada@example.com. What it already brought in stays."))).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
  });

  test("a folder added on the mail step is listed with Remove, Continue goes on, and with no AI account it says it waits for one (S-1801)", async () => {
    const user = userEvent.setup();
    const folder = {
      id: "notes",
      label: "Notes",
      connector: "folder",
      connector_label: "A folder",
      enabled: true,
      every_minutes: 60,
      items: 0,
      last: null,
      read_at: null,
      failures: 0,
      problem: null,
      reads: [],
    };
    const keeps: S["WalkthroughIn"][] = [];
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET watch": () => [folder],
      "POST setup/walkthrough": (body: unknown) => {
        keeps.push(body as S["WalkthroughIn"]);
        return { open: true, step: "mail", closed: false, finished: false, ...(body as object) };
      },
    });
    open();
    // It is connected, and nothing on the step says it is being read, or that mail is coming in, with none connected (S-1969).
    const rows = await screen.findByRole("list", { name: "What you connected" });
    expect(within(rows).getAllByRole("listitem")).toHaveLength(1);
    expect(within(rows).getByRole("button", { name: "Remove Notes" })).toBeInTheDocument();
    expect(document.querySelector("[data-continue-note]")).toBeNull();
    expect(screen.queryByText(/keeps coming in/)).toBeNull();
    expect(screen.queryByRole("list", { name: "The accounts being read" })).toBeNull();
    expect(document.querySelector("[data-besides-wait]")).toHaveTextContent("Nothing added here is read until you add an AI account.");
    // The step goes on with Continue, never only with Skip.
    const carry = screen.getByRole("button", { name: "Continue" });
    expect(carry).toBeEnabled();
    await user.click(carry);
    await waitFor(() => expect(keeps.some((k) => k.step && k.step !== "mail")).toBe(true));
  });

  test("a service the app can't install from here points to the Add-ons screen", async () => {
    const user = userEvent.setup();
    fakeApi({
      ...routes({}, CORE.map((c) => step(c)), { step: "mail" }),
      "GET packs": () => ({ enabled: true, feeds: [], available: [available("mail-addon", { installable: false })], installed: [] }),
    });
    const { onOpenAddons } = open();
    await user.click(await screen.findByRole("button", { name: "How to get it" }));
    expect(onOpenAddons).toHaveBeenCalledTimes(1);
  });

  test("an add-on's own steps for mail show on this screen, not under the extras", async () => {
    fakeApi(
      routes(
        {},
        [...CORE.map((c) => step(c)), step("demo/tidy", { label: "Choose which folders to read", plugin: "demo", group: "mail" })],
        { step: "mail" },
      ),
    );
    open();
    expect(await screen.findByRole("heading", { name: "Choose which folders to read" })).toBeInTheDocument();
  });
});

describe("Done", () => {
  const steps = (over: Record<string, Partial<S["SetupStepView"]>>) =>
    CORE.map((id) => step(id, over[id] ?? {}));

  test("it lists what was set up and what was skipped, each skipped item with a Set up button that goes to its screen", async () => {
    const user = userEvent.setup();
    fakeApi(
      routes({}, steps({ workspace: { done: true }, ai: { done: true }, mail: { skipped: true }, backup: { done: true }, people: { skipped: true } }), {
        step: "done",
      }),
    );
    open();
    const recap = await screen.findByRole("list", { name: "What was set up" });
    const item = (id: string) => recap.querySelector(`[data-step="${id}"]`) as HTMLElement;
    expect(item("workspace")).toHaveTextContent("You");
    expect(item("workspace")).toHaveTextContent("Done");
    expect(item("ai")).toHaveTextContent("Done");
    expect(item("mail")).toHaveTextContent("Mail and calendar");
    expect(item("mail")).toHaveTextContent("Skipped");
    expect(item("people")).toHaveTextContent("Skipped");
    expect(within(item("workspace")).queryByRole("button")).toBeNull();
    expect(within(item("mail")).getByRole("button", { name: "Set up: Mail and calendar" })).toBeInTheDocument();
    await user.click(within(item("people")).getByRole("button", { name: "Set up: People" }));
    expect(await screen.findByRole("heading", { level: 2, name: "People" }, { timeout: 5000 })).toBeInTheDocument();
  });

  test("each step is one compact row: the step, how it stands, then Set up, and a done step has no button", async () => {
    fakeApi(routes({}, steps({ workspace: { done: true }, ai: { skipped: true } }), { step: "done" }));
    open();
    const recap = await screen.findByRole("list", { name: "What was set up" });
    const row = (id: string) => recap.querySelector(`[data-step="${id}"]`) as HTMLElement;
    // Three cells, in that order, so one line each (the layout gives them columns, not a card).
    expect([...row("ai").children].map((c) => c.textContent?.replace(/^[✓–○]\s*/, "").trim())).toEqual(["Your AI account", "Skipped", "Set up"]);
    expect([...row("workspace").children].map((c) => c.textContent?.replace(/^[✓–○]\s*/, "").trim())).toEqual(["You", "Done", ""]);
    expect(within(row("workspace")).queryByRole("button")).toBeNull();
  });

  test("the last screen is the finished state: the mark, one status pattern, Go to Today as the one filled button, and the extras folded (G5c)", async () => {
    fakeApi(routes({}, steps({ workspace: { done: true }, ai: { skipped: true } }), { step: "done" }));
    open();
    const recap = await screen.findByRole("list", { name: "What was set up" });
    expect(document.querySelector("[data-brand-mark=day]")).not.toBeNull();
    const row = (id: string) => recap.querySelector(`[data-step="${id}"]`) as HTMLElement;
    // A finished step is a check (its word said to a screen reader); every other state is a dot and its word.
    expect(row("workspace").querySelector("svg")).not.toBeNull();
    expect(row("workspace").querySelector("[data-state-mark]")).toBeNull();
    expect(row("ai").querySelector("[data-state-mark]")).toHaveTextContent("Skipped");
    expect(row("work").querySelector("[data-state-mark]")).toHaveTextContent("Not set up yet");
    // Every unfinished row's Set up is quiet; Go to Today is the one filled button.
    const filled = Array.from(screen.getByRole("main").querySelectorAll("button")).filter((b) => b.getAttribute("data-variant") === "primary");
    expect(filled.map((b) => b.textContent)).toEqual(["Go to Today"]);
    // The optional extras are not here: a line says they are in Settings, and the summary row is a star in the rail, not a number.
    expect(document.querySelector("details[data-extras-fold]")).toBeNull();
    expect(screen.getByText(/Optional extras are in Settings, under You/)).toBeInTheDocument();
    // What a person finds out too late is said here: nothing reaches them once the window is closed (S-1850).
    // In two short sentences that start with who it is: when it tells, and what to do about the rest (S-3117).
    expect(document.querySelector("[data-window-only]")).toHaveTextContent(
      "Thimbleby tells you things only while its window is open. With it closed, reminders can go to your own calendar or mailbox: Settings, Your day.",
    );
    // It is said as a fact where it matters, with no list of missing things to open (S-3250).
    expect(document.querySelector("[data-window-only] a")).toBeNull();
    expect(document.querySelector('[data-screen="done"] [class*="star"]')).not.toBeNull();
  });

  test("each finished step says what it set up, by name: the person, their sides, the accounts, how many people and the folder (S-3117)", async () => {
    const done = Object.fromEntries(CORE.map((id) => [id, { done: true }]));
    const person = (id: string, name: string, over: object = {}) => ({ id, version: 1, name, role: null, aliases: [], status: "active", is_pm: false, relation: null, side: "personal", sides: [PERSONAL], ...over });
    fakeApi(
      routes(
        {
          "GET people": () => [person("PER-1", "Ada Example", { is_pm: true }), person("PER-2", "Bo Example"), person("PER-3", "Cy Example"), person("PER-4", "Left Example", { status: "left" })],
          "GET setup/business": () => stateWith([side("PRJ-2", "job", EMPLOYER), side("PRJ-3", "business", SHOP)]),
          "GET ai/endpoints": () => [SERVICE],
          "GET ai/accounts": () => [{ name: "main", label: "Everyday account", kind: SERVICE.id }, { name: "second", label: "", kind: SERVICE.id }],
          "GET watch": () => [
            source("i0", "Your inbox", { account: "sam@example.com" }),
            source("c0", "Your calendar", { reads: ["calendar"], account: "sam@example.com" }),
            source("i1", "Your inbox", { account: "pat@example.com" }),
            source("i2", "Your inbox", { account: "gone@example.com", account_state: "signed_out" }),
          ],
          "GET settings": () => ({ fingerprint: "fp-1", items: [...SETTINGS.filter((i) => i.key !== "storage.backups.targets"), { key: "storage.backups.targets", value: [{ path: "/mnt/drive/Copies", label: "" }] }] }),
        },
        steps(done),
        { step: "done" },
      ),
    );
    open();
    const recap = await screen.findByRole("list", { name: "What was set up" });
    const said = (id: string) => [...(recap.querySelector(`[data-step="${id}"]`)?.firstElementChild?.children ?? [])].slice(1).map((line) => line.textContent);
    await waitFor(() => expect(said("people")).toEqual(["2 people"]));
    expect(said("workspace")).toEqual(["Ada Example"]);
    expect(said("work")).toEqual([EMPLOYER, SHOP]);
    await waitFor(() => expect(said("ai")).toEqual(["Everyday account", expect.stringContaining("Service A")]));
    expect(said("mail")).toEqual(["sam@example.com", "pat@example.com"]);
    expect(said("backup")).toEqual(["Copies"]);
  });

  /** The last screen with the setup as given and `waiting` runs held for the person's first go. */
  const doneWith = (setupSteps: S["SetupStepView"][], waiting: number) =>
    fakeApi(routes({ "GET setup": () => setupView(setupSteps, { first_go_waiting: waiting, walkthrough: { open: true, step: "done" } }) }, setupSteps, { step: "done" }));

  test("with everything skipped it is not headed Done and promises no line to start the assistant or items to approve", async () => {
    doneWith(steps(Object.fromEntries(CORE.map((id) => [id, { skipped: true }]))), 0);
    open();
    expect(await screen.findByRole("heading", { level: 2, name: "Where things stand" })).toBeInTheDocument();
    expect(screen.getByText(/Today keeps one setup line for what is left/)).toBeInTheDocument();
    expect(screen.queryByText(/start the assistant/)).toBeNull();
    expect(screen.queryByText(/approve the first items/)).toBeNull();
    expect(screen.getByText(/no AI account yet, so it can't read anything/)).toBeInTheDocument();
  });

  test("it says Today shows the line to start the assistant only while items wait for that go, and not after Start was pressed", async () => {
    const done = Object.fromEntries(["workspace", "work", "ai", "mail", "backup", "people"].map((id) => [id, { done: true }]));
    doneWith(steps(done), 3);
    const first = open();
    expect(await screen.findByRole("heading", { level: 2, name: "You're set." })).toBeInTheDocument();
    expect(screen.getByText(/Today shows one line to start the assistant/)).toBeInTheDocument();
    expect(screen.getByText(/approve the first items/)).toBeInTheDocument();
    first.unmount();
    doneWith(steps(done), 0);
    open();
    expect(await screen.findByRole("heading", { level: 2, name: "You're set." })).toBeInTheDocument();
    expect(screen.queryByText(/Today shows one line to start the assistant/)).toBeNull();
    expect(screen.queryByText(/approve the first items/)).toBeNull();
    expect(screen.getByText(/you can hand in a note or paste something/)).toBeInTheDocument();
  });

  /** The optional extras as Settings shows them, on the same fixtures. */
  const showExtras = () => renderApp(<OptionalExtras onOpenPeople={() => undefined} onOpenAddons={() => undefined} onHandIn={() => undefined} onChooseSource={() => undefined} />);

  test("the optional extras, in Settings, are folded and do not count: the last button of setup is there with them undone", async () => {
    fakeApi(
      routes(
        {
          "GET templates": () => [{ id: "tpl-a", name: "Book project", description: "Chapters and drafts.", set_up: false, adds: [] }],
          // A person with work: a side beside Personal.
          "GET setup/business": () => ({ business: true, name: "Harbor Goods", personal: "PRJ-p", sides: [{ project: "PRJ-b", kind: "business", name: "Harbor Goods" }], chosen: "work" }),
        },
        steps({}),
        { step: "done" },
      ),
    );
    showExtras();
    (await screen.findByText("Optional extras", { selector: "summary" })).click();
    const extras = await screen.findByRole("region", { name: "Optional extras" });
    expect(await within(extras).findByText("Book project")).toBeInTheDocument();
    expect(within(extras).getByRole("heading", { name: "What kind of work is this?" })).toBeInTheDocument();
    expect(within(extras).getByRole("heading", { name: "Hand in a first note" })).toBeInTheDocument();
    // The counted steps are not among the extras.
    expect(within(extras).queryByRole("heading", { name: "Choose a backup folder" })).toBeNull();
  });

  test("a person with no side besides Personal is never offered the starting template for work", async () => {
    fakeApi(
      routes(
        {
          "GET templates": () => [{ id: "tpl-a", name: "Book project", description: "Chapters and drafts.", set_up: false, adds: [] }],
          "GET setup/business": () => ({ business: false, name: null, personal: "PRJ-p", sides: [], chosen: "me" }),
          "GET projects": () => [{ id: "PRJ-p", name: "Personal", group: null, status: null, phase: null, target: null, owner: null, owner_name: null, summary: null, language: "en-US", language_own: false, role: "run", completed: false, spent_usd: 0, open_actions: 0, open_questions: 0, no_end: true }],
        },
        steps({}),
        { step: "done" },
      ),
    );
    showExtras();
    (await screen.findByText("Optional extras", { selector: "summary" })).click();
    const extras = await screen.findByRole("region", { name: "Optional extras" });
    expect(await within(extras).findByRole("heading", { name: "Hand in a first note" })).toBeInTheDocument();
    expect(within(extras).queryByRole("heading", { name: "What kind of work is this?" })).toBeNull();
    expect(within(extras).queryByText("Book project")).toBeNull();
    expect(within(extras).queryByRole("button", { name: /^Use / })).toBeNull();
  });

  test("the extras include an add-on's step that is not about mail", async () => {
    fakeApi(routes({}, [...steps({}), step("demo/tidy", { label: "Connect the tidy-up tool", plugin: "demo" })], { step: "done" }));
    showExtras();
    (await screen.findByText("Optional extras", { selector: "summary" })).click();
    const extras = await screen.findByRole("region", { name: "Optional extras" });
    expect(await within(extras).findByRole("heading", { name: "Connect the tidy-up tool" })).toBeInTheDocument();
  });
});

// The look (design 7.8): the list marks only what is done or skipped and where the person is; one primary button, with
// Skip as a quiet button; and the screen's own form, as wide as what it holds.
// These walk several screens with typing, about four seconds each alone, so a busy machine gets more time for them.
describe("the look", { timeout: 20_000 }, () => {
  const primaries = (root: HTMLElement) => Array.from(root.querySelectorAll("button")).filter((b) => /primary/.test(b.className) && !b.disabled);

  test("the time it takes is said once, on Welcome, and the numerals count the numbered steps, each step with the number its title says (S-1334)", async () => {
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "people" }));
    open();
    await screenTitle();
    expect(screen.queryByText("About 10–20 minutes. You can stop and come back.")).toBeNull();
    const list = screen.getByRole("navigation", { name: "Setup steps" });
    const numeral = (id: string) => list.querySelector(`[data-screen="${id}"] [class*="numeral"]`)?.textContent;
    expect(["you", "work", "ai", "mail", "people", "backup"].map(numeral)).toEqual(["1", "2", "3", "4", "5", "6"]);
    expect(screen.getByText("People · 5 of 6")).toBeInTheDocument();
  });

  test("the list has no \"Not done yet\" on a row, marks done and skipped ones, and says which screen is open", async () => {
    fakeApi(routes({}, CORE.map((id) => step(id, id === "workspace" ? { done: true } : id === "ai" ? { skipped: true } : {})), { step: "people" }));
    open();
    await screenTitle();
    const list = screen.getByRole("navigation", { name: "Setup steps" });
    expect(within(list).queryByText("Not done yet")).toBeNull();
    const row = (id: string) => list.querySelector<HTMLElement>(`[data-screen="${id}"]`)!;
    expect(row("you")).toHaveTextContent("Done");
    expect(row("ai")).toHaveTextContent("Skipped");
    const here = row("people");
    expect(here).toHaveAttribute("aria-current", "step");
    expect(here).toHaveTextContent("You are here");
    expect(within(list).getAllByText("You are here")).toHaveLength(1);
  });

  test("People with nobody added has one skip control: its primary, Skip for now, and no second one beside it", async () => {
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "people" }));
    open();
    await screenTitle();
    const main = screen.getByRole("main");
    expect(primaries(main).map((b) => b.textContent)).toEqual(["Skip for now"]);
    expect(within(main).getAllByRole("button", { name: "Skip for now" })).toHaveLength(1);
    expect(within(main).getByRole("button", { name: "Skip for now" })).toBeEnabled();
    expect(await within(main).findByRole("button", { name: "Add" })).toBeDisabled();
  });

  test("a screen that is done has the same primary button, Continue, and no Skip for now", async () => {
    fakeApi(routes({}, CORE.map((id) => step(id, id === "people" ? { done: true } : {})), { step: "people" }));
    open();
    await screenTitle();
    const main = screen.getByRole("main");
    expect(primaries(main).map((b) => b.textContent)).toEqual(["Continue"]);
    expect(within(main).queryByRole("button", { name: "Skip for now" })).toBeNull();
  });

  test("the mail step with nothing connected has one way on, Skip for now, and no Continue beside it", async () => {
    fakeApi(routes({}, CORE.map((id) => step(id)), { step: "mail" }));
    open();
    await screenTitle();
    const main = screen.getByRole("main");
    expect(within(main).getByRole("button", { name: "Skip for now" })).toBeEnabled();
    expect(within(main).queryByRole("button", { name: "Continue" })).toBeNull();
    expect(primaries(main)).toEqual([]);
  });

  test("the mail step says what is kept and how to delete it, before anything is connected and after (S-1853)", async () => {
    for (const done of [false, true]) {
      fakeApi(routes({}, CORE.map((id) => step(id, id === "mail" && done ? { done: true } : {})), { step: "mail" }));
      const { unmount } = open();
      await screenTitle();
      const kept = await screen.findByText(/^What it reads is kept/);
      expect(kept).toHaveTextContent("What it reads is kept with the rest of your work, and stays if you remove the account later. To delete it, use Delete everything in Settings, Advanced");
      unmount();
    }
  });

  test("the mail step has Continue once something is connected, and no Skip for now", async () => {
    fakeApi(routes({}, CORE.map((id) => step(id, id === "mail" ? { done: true } : {})), { step: "mail" }));
    open();
    await screenTitle();
    const main = screen.getByRole("main");
    expect(primaries(main).map((b) => b.textContent)).toEqual(["Continue"]);
    expect(within(main).queryByRole("button", { name: "Skip for now" })).toBeNull();
  });

  test("a mail step left for later offers Continue when it is opened again", async () => {
    fakeApi(routes({}, CORE.map((id) => step(id, id === "mail" ? { skipped: true } : {})), { step: "mail" }));
    open();
    await screenTitle();
    expect(within(screen.getByRole("main")).getByRole("button", { name: "Continue" })).toBeInTheDocument();
  });

  test("You: Continue says what is missing, then saves the form and opens the next screen", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes({ "POST me": () => ({ person: "PER-1", full_name: "Harbor Work" }) }));
    open();
    const name = await screen.findByLabelText("Your full name");
    const main = screen.getByRole("main");
    // Until something is entered Continue is off, and says why under itself.
    await waitFor(() => expect(within(main).getByRole("button", { name: "Continue" })).toBeDisabled());
    expect(within(main).getByText("Enter your full name to go on.")).toBeInTheDocument();
    await user.click(name);
    await user.paste("Harbor Work");
    await waitFor(() => expect(within(main).getByRole("button", { name: "Continue" })).toBeEnabled(), { timeout: 5000 });
    expect(within(main).queryByRole("button", { name: "Save and continue" })).toBeNull();
    await user.click(within(main).getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "What it's for" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.find((c) => c.route === "POST me")!.body).toEqual({ full_name: "Harbor Work", workspace_name: "Harbor's" });
  });

  test("You: on a computer in another time zone, Continue still waits for a name, then saves the name and the zone", async () => {
    computerZone("America/New_York");
    const user = userEvent.setup();
    const calls = fakeApi(routes({ "POST me": () => ({ person: "PER-1", full_name: "Harbor Work" }), "POST settings": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }) }));
    open();
    const name = await screen.findByLabelText("Your full name");
    const main = screen.getByRole("main");
    // The zone offered from this computer is no name: Continue is off until one is entered.
    await waitFor(() => expect(within(main).getByRole("button", { name: "Continue" })).toBeDisabled());
    expect(within(main).getByText("Enter your full name to go on.")).toBeInTheDocument();
    await user.click(name);
    await user.paste("Harbor Work");
    await waitFor(() => expect(within(main).getByRole("button", { name: "Continue" })).toBeEnabled(), { timeout: 5000 });
    await user.click(within(main).getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "What it's for" }, { timeout: 5000 })).toBeInTheDocument();
    expect(calls.find((c) => c.route === "POST settings")!.body).toMatchObject({ changes: { "workspace.user.timezone": "America/New_York" } });
  });

  test("a screen that was already done also saves with Continue, and moves on", async () => {
    const user = userEvent.setup();
    let zone = "UTC";
    const calls = fakeApi(
      routes(
        {
          "GET settings": () => ({ fingerprint: "fp-1", items: SETTINGS.map((i) => (i.key === "workspace.user.timezone" ? { ...i, value: zone, default: "Zone-Default" } : i)) }),
          "GET me": () => ({ person: "PER-1", full_name: "Sam Tester" }),
          "POST settings": (body) => {
            zone = String((body as { changes: Record<string, string> }).changes["workspace.user.timezone"]);
            return { changes: [], fingerprint: "fp-2", needs_restart: false };
          },
        },
        CORE.map((id) => step(id, id === "workspace" ? { done: true } : {})),
      ),
    );
    open();
    const box = await screen.findByLabelText("Your time zone");
    await user.clear(box);
    await user.click(box);
    await user.paste("Zone-Two");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    // A busy computer takes longer than the default second to save and move on.
    await waitFor(() => expect(calls.some((c) => c.route === "POST settings")).toBe(true), { timeout: 5000 });
    expect(await screen.findByRole("heading", { level: 2, name: "What it's for" }, { timeout: 5000 })).toBeInTheDocument();
  });

  test("a screen's Continue that couldn't save keeps the person on it", async () => {
    const user = userEvent.setup();
    fakeApi(
      routes(
        {
          "GET setup/backup-folders": () => ({ folders: [{ name: "Drive One", recommended: true }], shown: "Backups › Example App" }),
          "POST setup/backup-folder/cloud": () => new Refuse(400, "That drive isn't on this computer. Choose another folder."),
        },
        CORE.map((id) => step(id)),
        { step: "backup" },
      ),
    );
    open();
    await screen.findByRole("radio", { name: /Drive One/ });
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That drive isn't on this computer.");
    expect(screen.getByRole("heading", { level: 2, name: "Backups" })).toBeInTheDocument();
  });
});

describe("one list of six steps", () => {
  const SIX: [S["WalkthroughView"]["step"], string][] = [
    ["you", "You"],
    ["work", "What it's for"],
    ["ai", "Your AI account"],
    ["mail", "Mail and calendar"],
    ["people", "People"],
    ["backup", "Backups"],
  ];

  test("progress counts the six steps Today's setup line counts, 1 of 6 through 6 of 6, and the ending has no number of its own (X87)", async () => {
    const ending: [S["WalkthroughView"]["step"], string][] = [...SIX, ["done", "Where things stand"]];
    for (const [at, label] of ending) {
      fakeApi({ ...routes({}, CORE.map((id) => step(id)), { step: at }), "GET watch": () => [] });
      const { unmount } = open();
      expect(await screenTitle()).toHaveTextContent(label);
      const n = ending.findIndex(([id]) => id === at) + 1;
      if (at === "done") {
        // The summary row is not a step: nothing says "7 of 7", and the setup line's six are the ones counted above.
        expect(screen.queryByText(/ of 7/)).toBeNull();
        expect(screen.queryByText(/^Step \d+ of/)).toBeNull();
      } else {
        expect(await screen.findByText(`${label} · ${n} of 6`)).toBeInTheDocument();
        expect(screen.getByText(`Step ${n} of 6`)).toBeInTheDocument();
      }
      expect(document.querySelectorAll("#walkthrough-steps [data-screen]")).toHaveLength(7);
      unmount();
    }
  });

  test("the step list is the six counted steps and Done, each with the standing the server gave it", async () => {
    const steps = CORE.map((id) =>
      id === "workspace" ? step(id, { done: true }) : id === "work" ? step(id, { skipped: true }) : step(id),
    );
    fakeApi({ ...routes({}, steps, { step: "ai" }), "GET watch": () => [] });
    open();
    await screen.findByRole("navigation", { name: "Setup steps" });
    const list = within(document.getElementById("walkthrough-steps")!);
    expect(list.getAllByRole("button").map((b) => b.getAttribute("data-screen"))).toEqual([
      "you", "work", "ai", "mail", "people", "backup", "done",
    ]);
    const at = (id: string) => document.querySelector(`#walkthrough-steps [data-screen="${id}"]`);
    expect(at("you")).toHaveAttribute("data-state", "done");
    expect(at("work")).toHaveAttribute("data-state", "skipped");
    expect(at("mail")).toHaveAttribute("data-state", "todo");
  });

  test("on a narrow window the list of steps is behind a Steps button, and choosing a step closes it", async () => {
    const user = userEvent.setup();
    document.documentElement.setAttribute("data-narrow", "");
    try {
      fakeApi({ ...routes({}, CORE.map((id) => step(id)), { step: "you" }), "GET watch": () => [] });
      open();
      expect(await screen.findByText("You · 1 of 6")).toBeInTheDocument();
      const steps = screen.getByRole("button", { name: "Steps" });
      const list = document.getElementById("walkthrough-steps")!;
      expect(steps).toHaveAttribute("aria-expanded", "false");
      expect(list).toHaveAttribute("data-open", "false");
      await user.click(steps);
      expect(steps).toHaveAttribute("aria-expanded", "true");
      expect(list).toHaveAttribute("data-open", "true");
      await user.click(within(list).getByRole("button", { name: /^Backups/ }));
      expect(await screenTitle()).toHaveTextContent("Backups");
      expect(screen.getByRole("button", { name: "Steps" })).toHaveAttribute("aria-expanded", "false");
      expect(screen.getByText("Backups · 6 of 6")).toBeInTheDocument();
    } finally {
      document.documentElement.removeAttribute("data-narrow");
    }
  });

  test("Done lists all six with Done or Skipped", async () => {
    const steps = CORE.map((id) =>
      id === "workspace"
        ? step(id, { done: true })
        : id === "mail"
          ? step(id, { skipped: true })
          : id === "work"
            ? step(id, { skipped: true })
            : step(id),
    );
    fakeApi({ ...routes({}, steps, { step: "done" }), "GET watch": () => [] });
    open();
    const recap = within(await screen.findByRole("list", { name: "What was set up" }));
    const rows = recap.getAllByRole("listitem");
    expect(rows.map((r) => r.getAttribute("data-step"))).toEqual(["workspace", "work", "ai", "mail", "people", "backup"]);
    expect(rows[0]).toHaveTextContent("Done");
    expect(rows[1]).toHaveTextContent("Skipped");
    expect(rows[3]).toHaveTextContent("Skipped");
    expect(rows[2]).toHaveTextContent("Not set up yet");
  });
});

describe("names", () => {
  test("You says what the assistant is called, and Rename turns it into a field in place that saves through the settings", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      ...routes(),
      "POST settings": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }),
    });
    open();
    expect(await screen.findByText("Your assistant is called Reginald.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Rename" }));
    const field = await screen.findByLabelText("Your assistant's name");
    expect(field).toHaveValue("Reginald");
    await waitFor(() => expect(field).toHaveFocus());
    await user.clear(field);
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await user.type(field, "Pilot");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST settings")).toBe(true));
    expect(calls.find((c) => c.route === "POST settings")!.body).toEqual({
      changes: { "workspace.assistant_name": "Pilot" },
      reset: [],
      fingerprint: "fp-1",
      by_setup: true,
    });
  });

  test("the recap marks a done step by its check and does not write Done down the list", async () => {
    fakeApi({
      ...routes({}, CORE.map((id) => step(id, { done: true })), { step: "done" }),
      "GET watch": () => [],
    });
    open();
    const recap = await screen.findByRole("list", { name: "What was set up" });
    const visible = Array.from(recap.querySelectorAll("li")).flatMap((li) => Array.from(li.querySelectorAll("span:not(.sr)")).filter((n) => n.children.length === 0 && n.textContent === "Done"));
    expect(visible).toEqual([]);
    expect(recap.querySelectorAll(".sr").length).toBeGreaterThan(0);
  });

  test("Done lists the rows in the order of the steps, every unfinished one with a quiet Set up, and Go to Today as the one primary (S-1339)", async () => {
    fakeApi({ ...routes({}, CORE.map((id) => step(id)), { step: "done" }), "GET watch": () => [] });
    open();
    const recap = await screen.findByRole("list", { name: "What was set up" });
    const order = Array.from(recap.querySelectorAll("li")).map((li) => li.querySelector(".what")?.textContent);
    expect(order).toEqual(["You", "What it's for", "Your AI account", "Mail and calendar", "People", "Backups"]);
    const main = screen.getByRole("main");
    expect(Array.from(main.querySelectorAll("button")).filter((b) => /primary/.test(b.className)).map((b) => b.textContent)).toEqual(["Go to Today"]);
    expect(within(recap).getAllByRole("button", { name: /^Set up:/ }).every((b) => !/primary/.test(b.className))).toBe(true);
    // The workspace's name is not asked on this screen, and Today's setup line is not named as the way back.
    expect(screen.queryByRole("button", { name: "Rename" })).toBeNull();
    expect(document.body.textContent).not.toMatch(/The name at the top of the screen/);
  });
});

describe("Reginald is turned on in the AI step, the first reading is waited for, and nothing is skipped without a confirmation", () => {
  const DONE_AI = CORE.map((id) => (id === "ai" ? step(id, { done: true }) : step(id)));
  const COST = { "GET watch/sorting-cost": () => ({ kind: "money", messages: 30, runs: 1, estimate_usd: 0.12, measured: false }) };

  test("the AI step offers the first go with what it starts and its estimate, Continue waits for it, and giving it turns Reginald on (S-0595)", async () => {
    const user = userEvent.setup();
    let given = false;
    const calls = fakeApi({
      ...routes({ ...WITH_SERVICE, ...COST, "POST runs/first-go": () => ((given = true), { started: 0 }) }, DONE_AI, { step: "ai" }),
      "GET setup": () => setupView(DONE_AI, { first_go_given: given, walkthrough: { open: true, step: "ai" } }),
    });
    open();
    expect(await screen.findByRole("heading", { level: 3, name: "Turn Helper on" })).toBeInTheDocument();
    // No mail or calendar is connected yet, so it doesn't say it will read them now.
    expect(screen.queryByText(/First it will read your mail and calendar/)).toBeNull();
    expect(screen.getByText(/Once your mail and calendar are connected, it will read them first/)).toBeInTheDocument();
    expect(await screen.findByText(/30 messages/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    expect(screen.getByText("Turn Helper on to go on.")).toBeInTheDocument();
    // The account is saved but off: that is its own named state, apart from the check and from On (S-0918).
    expect(screen.getByText("Saved, not on.")).toBeInTheDocument();
    expect(screen.queryByText("Not tested yet")).toBeNull();
    expect(calls.some((c) => c.route === "POST runs/first-go")).toBe(false); // nothing is started before the person turns it on
    await user.click(screen.getByRole("button", { name: "Turn on" }));
    expect(await screen.findByText("Helper is on.")).toBeInTheDocument();
    expect(calls.filter((c) => c.route === "POST runs/first-go")).toHaveLength(1);
    expect(screen.queryByText("Saved, not on.")).toBeNull();
    await waitFor(() => expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled());
  });

  test("leaving the AI step out asks first, in words, what that gives up and how the steps after it change, and nothing is kept until it is answered (S-0597)", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes({ ...WITH_SERVICE, "POST setup/ai/skip": () => ({ ok: "ai" }) }, CORE.map((id) => step(id)), { step: "ai" }));
    open();
    await user.click(await screen.findByRole("button", { name: "Skip for now" }));
    expect(await screen.findByText(/reads nothing and drafts nothing/)).toBeInTheDocument();
    expect(screen.getByText(/People will only let you add people by hand/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Keep this step" }));
    expect(calls.some((c) => c.route === "POST setup/ai/skip")).toBe(false);
    expect(screen.queryByText(/reads nothing and drafts nothing/)).toBeNull();
  });

  test("leaving Mail out says nothing is read and People will be by hand, then goes past the wait to People, by hand only, and is never offered as unfinished (S-0596, S-0597)", async () => {
    const user = userEvent.setup();
    let left = false;
    const calls = fakeApi({
      ...routes({ "POST setup/mail/skip": () => ((left = true), { ok: "mail" }) }, DONE_AI, { step: "mail" }),
      "GET setup": () =>
        setupView(
          left ? DONE_AI.map((st) => (st.id === "mail" ? { ...st, skipped: true } : st)) : DONE_AI,
          { first_go_given: true, people_by_hand: left, reading: left ? { state: "none", why: "no_mail" } : { state: "working", stage: "fetching", sources: 1, read: 0 }, walkthrough: { open: true, step: "mail" } },
        ),
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Skip for now" }));
    expect(await screen.findByText(/Nothing is read from your mail or your calendar/)).toBeInTheDocument();
    expect(screen.getByText(/There is no first reading to wait for, and People will only let you add people by hand/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Leave it out" }));
    expect(await screen.findByRole("heading", { level: 2, name: "People" }, { timeout: 5000 })).toBeInTheDocument();
    expect(await screen.findByText("Add the people you want Helper to know about here. Once it has read your mail, it adds the people you write to.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "People we found in your mail" })).toBeNull();
    expect(calls.some((c) => c.route === "GET setup/people-suggestions")).toBe(false);
    expect(screen.queryByRole("heading", { level: 2, name: "First reading" })).toBeNull();
  });

  test("after Mail the person waits on screen while the first reading works, with what it is doing and a way on that leaves it running (S-0596)", async () => {
    const user = userEvent.setup();
    fakeApi(routes({}, DONE_AI, { step: "reading" }, { reading: { state: "working", stage: "sorting", sources: 2, read: 2 } }));
    open();
    expect(await screenTitle()).toHaveTextContent("First reading");
    expect(await screen.findByText("Sorting what it found.")).toBeInTheDocument();
    expect(screen.getByText(/This usually takes a few minutes/)).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Setup steps" })).toHaveTextContent("First reading");
    // The way on is the step's one filled button, not a plain one.
    expect(screen.getByRole("button", { name: "Go on while it works" }).className).toMatch(/primary/);
    await user.click(screen.getByRole("button", { name: "Go on while it works" }));
    expect(await screen.findByRole("heading", { level: 2, name: "People" })).toBeInTheDocument();
  });

  test("First reading says work waits for a restart, with Restart now as Today has it, and nothing when none waits (H5-18)", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({
      ...routes({}, DONE_AI, { step: "reading" }, { reading: { state: "working", stage: "sorting", sources: 2, read: 2, restart_waits: 2 } }),
      "GET status": () => statusFixture({ can_restart: true }),
      "POST restart": () => ({ restarting: true }),
    });
    const view = open();
    expect(await screen.findByText("Restart to resume 2 waiting tasks")).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Restart now" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST restart")).toBe(true));
    view.unmount();
    fakeApi(routes({}, DONE_AI, { step: "reading" }, { reading: { state: "working", stage: "sorting", sources: 2, read: 2 } }));
    open();
    expect(await screen.findByText("Sorting what it found.")).toBeInTheDocument();
    expect(screen.queryByText(/Restart to resume/)).toBeNull();
  });

  test("First reading names what is still being read, or counts when the list is long, and a source the service asked to wait on is waiting with its time and lets the person go on (S-0667, H5-14)", async () => {
    const first = { state: "working" as const, stage: "fetching" as const, sources: 6, read: 5, pending: ["Your sent mail, Pat"] };
    fakeApi(routes({}, DONE_AI, { step: "reading" }, { reading: first }));
    const view = open();
    expect(await screen.findByText("Still reading: Your sent mail, Pat.")).toBeInTheDocument();
    expect(screen.queryByText(/5 of 6/)).toBeNull();
    view.unmount();
    fakeApi(routes({}, DONE_AI, { step: "reading" }, { reading: { ...first, read: 3, pending: [] } }));
    open();
    expect(await screen.findByText("3 of your 6 mailboxes and calendars are read.")).toBeInTheDocument();
    expect(screen.queryByText(/Still reading/)).toBeNull();
  });

  test.each([
    ["seconds", 40_000, "read again in about a minute\\."],
    ["minutes", 150_000, "read again in a few minutes\\."],
  ])("the Mail step says a wait of %s in words, not by a time of day (H5-07)", async (_name, ms, said) => {
    const until = new Date(Date.now() + ms).toISOString();
    fakeApi(routes({}, DONE_AI, { step: "reading" }, { reading: { state: "working", stage: "waiting", sources: 2, read: 1, waiting: 1, until, pending: [] } }));
    open();
    expect((await screen.findByText(/1 is waiting: the mail service asked to slow down/)).textContent).toMatch(new RegExp(said));
  });

  test("a first read the service asked to wait on says it waits and until when, and Go on while it works is still the way on (S-0667)", async () => {
    const user = userEvent.setup();
    const until = inHours(2);
    fakeApi(routes({}, DONE_AI, { step: "reading" }, { reading: { state: "working", stage: "waiting", sources: 2, read: 1, waiting: 1, until, pending: [] } }));
    open();
    const line = await screen.findByText(/1 is waiting: the mail service asked to slow down, so it is read again around/);
    expect(line).toHaveTextContent(clockTime(until));
    await user.click(screen.getByRole("button", { name: "Go on while it works" }));
    expect(await screen.findByRole("heading", { level: 2, name: "People" })).toBeInTheDocument();
  });

  test.each([
    ["day", "Today's AI spending limit is reached, so the sorting waits. It carries on at"],
    ["month", "This month's AI spending limit is reached, so the sorting waits. It carries on at"],
  ])("First reading held by the %s spending limit says so, with when it lifts and where to raise it, and Go on while it works is still the way on (H5-39)", async (limit, said) => {
    const user = userEvent.setup();
    const until = inHours(5);
    fakeApi(routes({}, DONE_AI, { step: "reading" }, { reading: { state: "working", stage: "limit", sources: 2, read: 2, limit: limit as "day" | "month", limit_until: until, found: 40 } }));
    open();
    const line = await screen.findByText(new RegExp(said));
    expect(line).toHaveTextContent(wallWhen(until));
    expect(line).toHaveTextContent("under AI spending in Settings");
    expect(screen.queryByText("Sorting what it found.")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Go on while it works" }));
    expect(await screen.findByRole("heading", { level: 2, name: "People" })).toBeInTheDocument();
  });

  test("with the first reading done, going on from Mail passes the wait and lands on People, where Reginald's offers are (S-0596)", async () => {
    const user = userEvent.setup();
    const asked: string[] = [];
    fakeApi({
      ...routes({ "GET setup/people-suggestions": () => (asked.push("seen"), { people: [], state: "looked" }) }, DONE_AI.map((st) => (st.id === "mail" ? { ...st, done: true } : st)), { step: "mail" }, { reading: { state: "done", sources: 1, read: 1 } }),
    });
    open();
    await user.click(await screen.findByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("heading", { level: 2, name: "People" }, { timeout: 5000 })).toBeInTheDocument();
    await waitFor(() => expect(asked.length).toBeGreaterThan(0));
  });

  test("coming back to the wait by the list shows it done and stays: a finished reading moves on by itself only when the person was going forward", async () => {
    fakeApi(routes({}, DONE_AI, { step: "reading" }, { reading: { state: "done", sources: 1, read: 1 } }));
    open();
    expect(await screen.findByText("The first reading is done.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "First reading" })).toBeInTheDocument();
  });

  test("there is no way out of setup as a whole: no Finish later in the header", async () => {
    fakeApi(routes());
    open();
    await screenTitle();
    expect(screen.queryByRole("button", { name: /Finish later/ })).toBeNull();
  });
});
