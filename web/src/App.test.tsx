import { PANE_QUERY } from "./lib/widths";
import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "./lib/api";
import { actFixture } from "./lib/acts-fixtures";
import { setSideChoice } from "./lib/sides";
import { person } from "./lib/records-fixtures";
import { fakeApi, renderApp, setupView, statusFixture } from "./test-utils";
import { App } from "./App";
import { requestAsk } from "./lib/ask-request";
import { reveal, useReveal } from "./lib/reveal";

const rc = (extra: Partial<S["RuntimeConfig"]> = {}): S["RuntimeConfig"] => ({
  api_base: "api",
  walkthrough_may_open: false,
  browser_notices: false,
  assistant_name: "Helper",
  assistant_named: true,
  base_path: "",
  demo: false,
  feedback_to: "feedback@example.com",
  report_enabled: false,
  narrow_below_px: 640,
  logo: false,
  theme: "system",
  density: "comfortable",
  text_size: "normal",
  language: "en-US",
  timezone: "UTC",
  pm: null,
  shortcuts: { undo: "u", hand_in: "n", help: "?", ask: "/" },
  toast_seconds: 0,
  toast_undo_seconds: 0,
  request_timeout_seconds: 30,
  long_request_timeout_seconds: 300,
  title_words: 12,
  rail_rows: 3,
  heavy_day_from: 30,
  group_rows: 5,
  twin_window_minutes: 10,
  time_format: "auto",
  short_wait_minutes: 5,
  time_step: 15,
  version: "9.8.7",
  wording: {},
  workspace_name: "Workspace",
  ...extra,
});

test("the Help menu says the version and opens Send feedback, whose first choice is an idea or a comment, and focus comes back to the Help button", async () => {
  fakeApi({ "GET panels": () => [], "GET asks": () => [] });
  renderApp(<App rc={rc()} />);
  const user = userEvent.setup();
  const help = screen.getByRole("button", { name: "Help" });
  await user.click(help);
  expect(screen.getByRole("menuitem", { name: "Version 9.8.7" })).toHaveAttribute("aria-disabled", "true");
  await user.click(screen.getByRole("menuitem", { name: "Send feedback" }));
  await user.click(await screen.findByRole("button", { name: "An idea or a comment" }));
  const dialog = await screen.findByRole("dialog", { name: "Your idea or comment" });
  await user.type(screen.getByLabelText("What happened, or what would help?"), "Hello");
  // The preview is plain words; the app's version is under "Details for the makers".
  expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("Hello\n\nScreen: Today");
  expect((screen.getByLabelText("Details for the makers") as HTMLTextAreaElement).value).toBe("App version: 9.8.7");
  await user.keyboard("{Escape}");
  await waitFor(() => expect(dialog).not.toBeInTheDocument());
  await waitFor(() => expect(help).toHaveFocus());
});

test("with a form to send to, an idea or a comment goes to it as a comment on Send, with no email to open; focus comes back to Help (S-1993)", async () => {
  const calls = fakeApi({
    "GET panels": () => [],
    "GET asks": () => [],
    "GET report/facts": () => ({ enabled: true, version: "9.8.7", system: "Example OS", reply_to: "" }),
    "POST report/send": () => ({ ok: true, why: null }),
  });
  renderApp(<App rc={rc({ report_enabled: true })} />);
  const user = userEvent.setup();
  const help = screen.getByRole("button", { name: "Help" });
  await user.click(help);
  await user.click(screen.getByRole("menuitem", { name: "Send feedback" }));
  await user.click(await screen.findByRole("button", { name: "An idea or a comment" }));
  const dialog = await screen.findByRole("dialog", { name: "Your idea or comment" });
  await user.type(screen.getByLabelText("What happened, or what would help?"), "Hello");
  expect(screen.queryByRole("button", { name: "Open in your email app" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(dialog).not.toBeInTheDocument());
  expect(calls.filter((c) => c.route === "POST report/send").map((c) => c.body)).toEqual([expect.objectContaining({ kind: "comment", words: "Hello", problems: "", details: "" })]);
  await waitFor(() => expect(help).toHaveFocus());
});

test("Send feedback offers a problem report only when the app has an address for it, and focus comes back to Help when it closes", async () => {
  fakeApi({ "GET panels": () => [], "GET asks": () => [], "GET report/facts": () => ({ enabled: true, version: "9.8.7", system: "Example OS", reply_to: "" }), "GET feedback/problems": () => ({ problems: [] }) });
  const first = renderApp(<App rc={rc()} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Help" }));
  await user.click(screen.getByRole("menuitem", { name: "Send feedback" }));
  expect(await screen.findByRole("button", { name: "An idea or a comment" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Something isn't working" })).toBeNull();
  first.unmount();
  renderApp(<App rc={rc({ report_enabled: true })} />);
  const help = screen.getByRole("button", { name: "Help" });
  await user.click(help);
  await user.click(screen.getByRole("menuitem", { name: "Send feedback" }));
  await user.click(await screen.findByRole("button", { name: "Something isn't working" }));
  const dialog = await screen.findByRole("dialog", { name: "Report a problem" });
  await user.keyboard("{Escape}");
  await waitFor(() => expect(dialog).not.toBeInTheDocument());
  await waitFor(() => expect(help).toHaveFocus());
});

test("a screen that offers a fix opens Ask with the request already written, and each new request replaces the words", async () => {
  fakeApi({ "GET panels": () => [], "GET asks": () => [] });
  renderApp(<App rc={rc()} />);
  await screen.findAllByRole("searchbox");
  act(() => requestAsk("Draft a short note that I'll be late to the call."));
  expect(await screen.findByDisplayValue("Draft a short note that I'll be late to the call.")).toBeInTheDocument();
  act(() => requestAsk("A second request."));
  expect(await screen.findByDisplayValue("A second request.")).toBeInTheDocument();
});

test("the Ask key comes from the configured shortcuts", async () => {
  fakeApi({ "GET panels": () => [], "GET asks": () => [] });
  renderApp(<App rc={rc({ shortcuts: { undo: "u", hand_in: "n", help: "?", ask: "g" } })} />);
  const user = userEvent.setup();
  await user.keyboard("/");
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.keyboard("g");
  expect(screen.getAllByRole("searchbox")[0]).toHaveFocus();
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("the slash key puts the cursor in the header search field, and Ask is its last row", async () => {
  fakeApi({ "GET panels": () => [], "GET asks": () => [], "GET search": () => ({ results: [{ kind: "person", id: "P-1", title: "Priya Example", detail: null }] }) });
  renderApp(<App rc={rc()} />);
  const user = userEvent.setup();
  await user.keyboard("/");
  const field = screen.getAllByRole("searchbox")[0];
  expect(field).toHaveFocus();
  await user.keyboard("pri");
  expect(field).toHaveValue("pri");
  const rows = await screen.findAllByRole("button", { name: /Priya Example|Ask Helper about/ });
  expect(rows[rows.length - 1]).toHaveTextContent("Ask Helper about “pri”");
});

beforeEach(() => {
  window.location.hash = "";
});

const today = {
  "GET panels": () => [],
  "GET asks": () => [],
  "GET today/agenda": () => [],
  "GET today/todo": () => [],
  "GET today/arrived": () => ({ items: [], left_out: 0 }),
  "GET watch": () => [],
  "GET watch/kinds": () => [
    { name: "demo/feed", label: "A feed", plugin: "demo", items: [] },
    { name: "folder", label: "A folder", plugin: null, items: [] },
  ],
  "GET projects": () => [],
};

test("Connect on Today's empty card opens Sources with the add form open, and only that time", async () => {
  fakeApi(today);
  renderApp(<App rc={rc()} />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Connect a calendar" }));
  // The add form opens in a drawer over Connections, which the drawer sets aside while it is open.
  const drawer = await screen.findByRole("dialog", { name: "Add mail, calendar or folder" });
  expect(within(drawer).getByRole("form", { name: "Add mail, calendar or folder" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Connections", hidden: true })).toBeInTheDocument();
  // Going away and coming back by the views doesn't open it again.
  await user.click(within(drawer).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await user.click(screen.getByRole("link", { name: "Go to Today · Workspace" }));
  expect(await screen.findByRole("button", { name: "Connect a mailbox" })).toBeInTheDocument();
  await user.click(within(screen.getByRole("navigation", { name: "Views" })).getByRole("link", { name: "Settings" }));
  await user.click(await within(await screen.findByRole("navigation", { name: "Settings sections" })).findByRole("link", { name: "Connections" }));
  expect(await screen.findByRole("heading", { name: "Connections" })).toBeInTheDocument();
  expect(screen.queryByRole("form", { name: "Add mail, calendar or folder" })).toBeNull();
});

test("Connect a mailbox on Today shows the services to sign in to when there are some, and the form only when there are none", async () => {
  const service: S["SignInView"] = {
    name: "demo/account",
    label: "Demo account",
    status: "signed_out",
    ready: true,
    callback: "http://localhost:8080/auth/demo/callback",
    app: "workspace",
    can_paste: false,
    needs_secret: false,
    set_aside: false,
    several: false,
    default_unusable: false,
    can_act: false,
    own_app_steps: [],
  };
  fakeApi({ ...today, "GET sign-ins": () => [service] });
  renderApp(<App rc={rc()} />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Connect a mailbox" }));
  const title = await screen.findByRole("heading", { name: "Accounts" });
  await waitFor(() => expect(title).toHaveFocus());
  expect(screen.queryByRole("form", { name: "Add mail, calendar or folder" })).toBeNull();
});

test("the workspace name goes to Today from any screen", async () => {
  fakeApi(today);
  renderApp(<App rc={rc()} />);
  const user = userEvent.setup();
  await user.click(within(screen.getByRole("navigation", { name: "Views" })).getByRole("link", { name: "Settings" }));
  await user.click(await within(await screen.findByRole("navigation", { name: "Settings sections" })).findByRole("link", { name: "Connections" }));
  expect(await screen.findByRole("heading", { name: "Connections" })).toBeInTheDocument();
  await user.click(screen.getByRole("link", { name: "Go to Today · Workspace" }));
  expect(await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeInTheDocument();
});

const quiet = {
  ...today,
  "GET status": () => statusFixture(),
  "GET changes": () => [],
  "GET acts": () => ({ acts: [] }),
  "GET followups": () => [],
  "GET me": () => ({ full_name: "Casey Example", person: null }),
  "GET setup": () => setupView([], { finished: true }),
  "GET runtime-config": () => ({ instance: null }),
};

test("an address names the view it opens, and the sidebar marks it", async () => {
  window.location.hash = "#work/followups";
  fakeApi(quiet);
  renderApp(<App rc={rc()} />);
  expect(await screen.findByRole("heading", { level: 1, name: "Follow-ups" })).toBeInTheDocument();
  expect(within(screen.getByRole("navigation", { name: "Views" })).getByRole("link", { name: "Follow-ups", current: "page" })).toBeInTheDocument();
});

test.each(["#nonsense", "#settings/nonsense"])("an address nobody knows (%s) opens the Not here page with the way back, never another screen", async (hash) => {
  window.location.hash = hash;
  fakeApi(quiet);
  renderApp(<App rc={rc()} />);
  expect(await screen.findByRole("heading", { level: 1, name: "This page isn't here any more: it was removed or its link is old." })).toBeInTheDocument();
  await userEvent.setup().click(screen.getByRole("link", { name: "Back to Today" }));
  expect(await screen.findByRole("heading", { level: 1, name: /Today|Good/ })).toBeInTheDocument();
});

test("a person's page that is gone keeps People marked in the navigation", async () => {
  window.location.hash = "#records/person/PER-9999";
  fakeApi(quiet);
  renderApp(<App rc={rc()} />);
  expect(await within(await screen.findByRole("navigation", { name: "Views" })).findByRole("link", { name: "People", current: "page" })).toBeInTheDocument();
});

test("the old address of Waiting to go out opens Follow-ups on its To send tab, and the address says so", async () => {
  window.location.hash = "#work/outgoing";
  fakeApi({ ...quiet, "GET acts": () => ({ acts: [actFixture()] }) });
  renderApp(<App rc={rc()} />);
  expect(await screen.findByRole("heading", { level: 1, name: "Follow-ups" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^To send/ })).toHaveAttribute("aria-pressed", "true");
  expect(await screen.findByRole("list", { name: "Waiting to go out" })).toBeInTheDocument();
  expect(window.location.hash).toBe("#work/followups");
  expect(within(screen.getByRole("navigation", { name: "Views" })).getByRole("link", { name: "Follow-ups", current: "page" })).toBeInTheDocument();
  expect(within(screen.getByRole("navigation", { name: "Views" })).queryByRole("link", { name: "Waiting to go out" })).toBeNull();
});

test.each([
  ["#sources", "Connections", "#settings/connections"],
  ["#addons", "Add-ons", "#settings/addons"],
])("the old address %s opens the %s section of Settings, beside Settings' side bar, and the address says so", async (hash, name, now) => {
  window.location.hash = hash;
  fakeApi({ ...quiet, "GET watch": () => [], "GET packs": () => ({ enabled: true, feeds: [], available: [], installed: [] }) });
  renderApp(<App rc={rc()} />);
  // Every page of Settings has the same title, and its own section is the heading under it.
  expect(await screen.findByRole("heading", { level: 2, name })).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 1, name: "Settings" })).toBeInTheDocument();
  expect(window.location.hash).toBe(now);
  const sections = screen.getByRole("navigation", { name: "Settings sections" });
  expect(within(sections).getByRole("link", { name: "Connections" })).toBeInTheDocument();
  expect(within(sections).getByRole("link", { name: "Add-ons" })).toBeInTheDocument();
  expect(within(sections).getByRole("link", { name })).toHaveAttribute("aria-current", "page");
  // Settings stays marked in the side menu, which has neither entry of its own.
  const views = within(screen.getByRole("navigation", { name: "Views" }));
  expect(views.getByRole("link", { name: "Settings", current: "page" })).toBeInTheDocument();
  expect(views.queryByRole("link", { name: "Connections" })).toBeNull();
  expect(views.queryByRole("link", { name: "Add-ons" })).toBeNull();
});

test("the projects and people views open the people and projects screen at their own part", async () => {
  // Someone who hasn't said their life is all personal gets the Projects table (personal only opens Personal's page).
  fakeApi({ ...quiet, "GET setup/business": () => ({ business: false, name: null, personal: null, sides: [], chosen: null }), "GET people": () => [], "GET organizations": () => [], "GET projects": () => [], "GET notes": () => [], "GET sync": () => ({}), "GET jobs": () => [] });
  window.location.hash = "#records/projects";
  const { unmount } = renderApp(<App rc={rc()} />);
  expect(await screen.findByRole("heading", { level: 1, name: "Projects" })).toBeInTheDocument();
  unmount();
  window.location.hash = "#records/people";
  fakeApi({ ...quiet, "GET people": () => [], "GET organizations": () => [], "GET projects": () => [], "GET notes": () => [], "GET sync": () => ({}), "GET jobs": () => [] });
  renderApp(<App rc={rc()} />);
  expect(await screen.findByRole("heading", { level: 1, name: "People" })).toBeInTheDocument();
});

test("older fragments still open their view", async () => {
  window.location.hash = "#welcome";
  fakeApi({ ...quiet, "GET setup": () => setupView([], { finished: false }), "GET packs": () => ({ enabled: true, feeds: [], available: [], installed: [] }) });
  renderApp(<App rc={rc()} />);
  expect(await screen.findByRole("heading", { level: 1, name: "Getting started" })).toBeInTheDocument();
});

test("going to another view moves focus to its heading, but the first load does not take focus", async () => {
  window.location.hash = "";
  fakeApi(quiet);
  renderApp(<App rc={rc()} />);
  const user = userEvent.setup();
  expect(await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).not.toHaveFocus();
  await user.click(within(screen.getByRole("navigation", { name: "Views" })).getByRole("link", { name: "Follow-ups" }));
  await waitFor(() => expect(screen.getByRole("heading", { level: 1, name: "Follow-ups" })).toHaveFocus());
});

test("Today's heading carries the date, and every view has one h1", async () => {
  window.location.hash = "";
  fakeApi(quiet);
  renderApp(<App rc={rc()} />);
  const heading = await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ });
  expect(heading.closest("[data-page-header]")?.textContent).toMatch(/^Good (morning|afternoon|evening)\S.*\d/);
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
});

test("the style guide opens in a demo workspace, and is not there otherwise", async () => {
  vi.stubEnv("DEV", false);
  window.location.hash = "#styleguide";
  fakeApi(quiet);
  const hidden = renderApp(<App rc={rc()} />);
  await screen.findByRole("link", { name: "Go to Today · Workspace" });
  // Outside a demo or development workspace the page says it isn't there, with a way back, never a blank page.
  expect(await screen.findByText("This page isn't available here.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Back to Today" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { level: 2, name: "Type scale" })).toBeNull();
  hidden.unmount();
  fakeApi(quiet);
  renderApp(<App rc={rc({ demo: true })} />);
  expect(await screen.findByRole("heading", { level: 1, name: "Style guide" })).toBeInTheDocument();
  expect(screen.queryByText("This page isn't available here.")).toBeNull();
  vi.unstubAllEnvs();
});

test("the sidebar is not in the style guide's navigation", async () => {
  window.location.hash = "";
  fakeApi(quiet);
  renderApp(<App rc={rc()} />);
  await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ });
  expect(within(screen.getByRole("navigation", { name: "Views" })).queryByRole("link", { name: "Style guide" })).toBeNull();
});

test("the browser going offline shows in the status chip at once for an app served from another computer", async () => {
  window.location.hash = "";
  const real = window.location;
  Object.defineProperty(window, "location", { configurable: true, value: { ...real, hostname: "app.example.com", hash: "" } });
  try {
    fakeApi(quiet);
    renderApp(<App rc={rc()} />);
    await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ });
    act(() => {
      window.dispatchEvent(new Event("offline"));
    });
    expect(await screen.findByRole("button", { name: "App status: Offline" })).toBeInTheDocument();
    // The query library pauses its requests while the browser says it is offline; leave it as found.
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
  } finally {
    Object.defineProperty(window, "location", { configurable: true, value: real });
  }
});

test("the browser going offline does not show an app on this computer as offline", async () => {
  window.location.hash = "";
  fakeApi(quiet);
  renderApp(<App rc={rc()} />);
  await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ });
  act(() => {
    window.dispatchEvent(new Event("offline"));
  });
  expect(screen.queryByRole("button", { name: "App status: Offline" })).toBeNull();
  act(() => {
    window.dispatchEvent(new Event("online"));
  });
});

test("below the configured width the sidebar gives way to the bottom bar", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: /max-width/.test(query), addEventListener: () => undefined, removeEventListener: () => undefined }));
  window.location.hash = "";
  fakeApi(quiet);
  renderApp(<App rc={rc()} />);
  await screen.findByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ });
  const bar = screen.getByRole("navigation", { name: "Views" });
  expect(within(bar).getByRole("button", { name: "More" })).toBeInTheDocument();
  expect(within(bar).queryByRole("link", { name: "Stages" })).toBeNull();
  expect(document.documentElement).toHaveAttribute("data-narrow");
  expect(within(screen.getByRole("banner")).queryByRole("button", { name: "Hand something in" })).toBeNull();
  vi.unstubAllGlobals();
  document.documentElement.removeAttribute("data-narrow");
});

test("a plugin's panel on the work tab is a sidebar entry that opens its panel", async () => {
  window.location.hash = "";
  fakeApi({
    ...quiet,
    "GET panels": () => [{ name: "demo/goals", title: "Goals", tab: "work", kind: "demo/goal", view: "table", columns: ["title"], primary_action: null, row_actions: [], new_action: null }],
    "GET panel-rows?name=demo/goals": () => [],
  });
  renderApp(<App rc={rc()} />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("link", { name: "Goals" }, { timeout: 4000 }));
  expect(await screen.findByRole("heading", { level: 1, name: "Goals" })).toBeInTheDocument();
});

test("a new name for the workspace shows in the header at once, with no reload", async () => {
  let name = "Workspace";
  fakeApi({ ...today, "GET runtime-config": () => rc({ workspace_name: name }) });
  const { client } = renderApp(<App rc={rc()} />);
  expect(await screen.findByRole("link", { name: "Go to Today · Workspace" })).toBeInTheDocument();
  // Saving the name asks every screen to read again, as every save does.
  name = "My projects";
  await act(() => client.invalidateQueries());
  expect(await screen.findByRole("link", { name: "Go to Today · My projects" })).toBeInTheDocument();
  // The header names the product beside the mark; the workspace's name is the link's name and leads the tab's title.
  expect(within(screen.getByRole("banner")).getByText("Thimbleby")).toBeInTheDocument();
  expect(within(screen.getByRole("banner")).queryByText("My projects")).toBeNull();
  await waitFor(() => expect(document.title).toBe("My projects · Thimbleby"));
});

test("the accent color is applied from what the app has now, so a saved color shows with no reload", async () => {
  fakeApi({ "GET panels": () => [], "GET asks": () => [] });
  renderApp(<App rc={rc({ brand_color: "#3446b5" })} />);
  await waitFor(() => expect(document.documentElement.style.getPropertyValue("--brand-600")).toBe("#3446b5"));
  document.documentElement.removeAttribute("style");
});

test("Back from a record restores the selected row and the scroll of the list it was opened from", async () => {
  window.location.hash = "#records/people";
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === PANE_QUERY, media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
  const people = [person("PER-1", "Ana Person"), person("PER-2", "Ben Person"), person("PER-3", "Cleo Person")];
  fakeApi({ ...quiet, "GET people": () => people, "GET organizations": () => [], "GET projects": () => [], "GET notes": () => [], "GET sync": () => ({}), "GET jobs": () => [], "GET teams": () => [] });
  renderApp(<App rc={rc()} />);
  const user = userEvent.setup();
  const link = await screen.findByRole("link", { name: "Cleo Person" });
  // The page was scrolled down when the person used the third row's name.
  Object.defineProperty(window, "scrollY", { configurable: true, get: () => 420 });
  await user.click(link);
  await waitFor(() => expect(window.location.hash).toBe("#records/person/PER-3"));
  expect(screen.queryByRole("link", { name: "Cleo Person" })).toBeNull();
  Object.defineProperty(window, "scrollY", { configurable: true, get: () => 0 });
  scrollTo.mockClear();
  // Browser Back: People again, with that row selected (its pane open), the page scrolled where it was, and the cursor on the name.
  window.history.back();
  const again = await screen.findByRole("link", { name: "Cleo Person" });
  await waitFor(() => expect(again).toHaveFocus());
  expect(again.closest("tr")).toHaveAttribute("aria-selected", "true");
  expect(screen.getByRole("link", { name: "Ana Person" }).closest("tr")).toHaveAttribute("aria-selected", "false");
  expect(scrollTo).toHaveBeenCalledWith(0, 420);
  Object.defineProperty(window, "scrollY", { configurable: true, get: () => 0 });
  vi.unstubAllGlobals();
});

test("Back after taking a side offer puts the cursor on the same control of its line when the line is drawn again", async () => {
  fakeApi({ "GET panels": () => [], "GET asks": () => [] });
  function Holder() {
    useReveal("line", () => ({ hidden: "PRJ-9", name: "Elsewhere" }));
    return null;
  }
  renderApp(
    <>
      <App rc={rc()} />
      <Holder />
    </>,
  );
  const user = userEvent.setup();
  const draw = () => {
    const row = document.createElement("div");
    row.dataset.lineKey = "L-1";
    const control = document.createElement("button");
    control.dataset.key = "primary";
    row.append(control);
    document.body.append(row);
    return { row, control };
  };
  const before = draw();
  before.control.focus();
  act(() => {
    reveal("line", "L-2");
  });
  await user.click(await screen.findByRole("button", { name: "Show Elsewhere" }));
  // The side switch draws the line again: a new row with a new control, as the list does when its side comes back.
  before.row.remove();
  const after = draw();
  act(() => {
    window.history.back();
  });
  await waitFor(() => expect(after.control).toHaveFocus());
});

// Following the Handled badge opens the list that holds the rows it counts; with no number it opens what the assistant did.
describe("the Handled count and where it leads", () => {
  const handledRow = (id: string): S["HandledRow"] =>
    ({ id, version: 1, tab: "read", kind: "other", title: `Statement ${id}`, sender: null, source: "Inbox", received: "2026-10-11T08:30:00+00:00", reason: null, link: null, preview: [], saved: null, address: "", domain: null, section: "notices", request: null, item: "mail", rule: null, change: null, older_version: false, sender_group: "", sender_name: "" }) as S["HandledRow"];
  const list = (tab: "set_aside" | "read", ids: string[]): S["HandledView"] => ({
    tab,
    group: "kind",
    query: "",
    item: null,
    kept_days: 30,
    page_rows: 25,
    more_groups: 0,
    counts: { set_aside: 0, read: ids.length, work: 0 },
    kinds: [],
    groups: [{ key: "kind:other", label: null, count: ids.length, items: ids.map(handledRow) }],
  });
  const waitingWith = (handled: S["WaitingCount"]): S["WaitingCounts"] => ({ changed: { total: 0, sides: [] }, followups: { total: 0, sides: [] }, open: { total: 0, sides: [] }, handled });
  const work = { query: "", kept_days: 30, page_rows: 25, counts: { set_aside: 0, read: 2, work: 0 }, days: [], unread: [] };

  test("a badge of two new read messages opens the Read list holding those two", async () => {
    window.location.hash = "#today";
    const calls = fakeApi({
      ...quiet,
      "GET waiting": () => waitingWith({ total: 2, tab: "read", sides: [] }),
      "GET handled?tab=read&q=": () => list("read", ["a", "b"]),
      "GET handled?tab=set_aside&q=": () => list("set_aside", []),
      "GET handled/work": () => work,
      "GET silent-closes": () => ({ count: 0, closes: [], measure: { days: 14, since: "", until: "", total: 0, silent: 0, by_person: 0, approved: 0, rate: null, kinds: [] } }),
    });
    renderApp(<App rc={rc()} />);
    await within(screen.getByRole("navigation", { name: "Views" })).findByRole("link", { name: /^What .+ did, 2 things/ });
    window.location.hash = "#work/handled";
    expect(await screen.findByRole("heading", { level: 1, name: /^What .+ did$/ })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /^Read\b/ })).toHaveAttribute("aria-pressed", "true");
    expect(within(screen.getByRole("group", { name: "Which list" })).getByRole("button", { name: /^What .+ did/ })).toHaveAttribute("aria-pressed", "false");
    await waitFor(() => expect(calls.some((c) => c.route.startsWith("GET handled?tab=read"))).toBe(true));
    expect(calls.some((c) => c.route.startsWith("GET handled/work") && !c.route.startsWith("GET handled/work/new"))).toBe(false);
  });

  test("one new Set aside row and one new Read row: the badge says 2, the screen opens on Set aside and the Read tab says one is new", async () => {
    window.location.hash = "#today";
    let looked = false;
    fakeApi({
      ...quiet,
      "GET waiting": () => (looked ? waitingWith({ total: 0, sides: [] }) : waitingWith({ total: 2, tab: "set_aside", tabs: { set_aside: 1, read: 1 }, sides: [] })),
      "POST waiting/looked": () => {
        looked = true;
        return { ok: "handled" };
      },
      "GET handled?tab=set_aside&q=": () => list("set_aside", ["a"]),
      "GET handled?tab=read&q=": () => list("read", ["b"]),
      "GET handled/work": () => work,
      "GET silent-closes": () => ({ count: 0, closes: [], measure: { days: 14, since: "", until: "", total: 0, silent: 0, by_person: 0, approved: 0, rate: null, kinds: [] } }),
    });
    const { client } = renderApp(<App rc={rc()} />);
    const user = userEvent.setup();
    await within(screen.getByRole("navigation", { name: "Views" })).findByRole("link", { name: /^What .+ did, 2 things/ });
    window.location.hash = "#work/handled";
    const aside = await screen.findByRole("button", { name: /^Set aside/ });
    expect(aside).toHaveAttribute("aria-pressed", "true");
    expect(aside).toHaveAccessibleName(/1 new/);
    expect(await screen.findByText("Statement a")).toBeInTheDocument();
    const read = screen.getByRole("button", { name: /^Read\b/ });
    expect(read).toHaveAccessibleName(/1 new/);
    // The screen's mark-seen call runs and the live badge in the side menu clears; the tabs keep what was new on arrival.
    window.dispatchEvent(new Event("pagehide"));
    await waitFor(() => expect(looked).toBe(true));
    await act(() => client.invalidateQueries({ queryKey: ["waiting"] }));
    await waitFor(() => expect(within(screen.getByRole("navigation", { name: "Views" })).queryByRole("link", { name: /^What .+ did, 2 things/ })).toBeNull());
    expect(within(screen.getByRole("navigation", { name: "Views" })).getByRole("link", { name: /^What .+ did/ })).toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "Which list" })).queryByRole("button", { name: /^What .+ did.*new/ })).toBeNull();
    await user.click(read);
    expect(read).toHaveAttribute("aria-pressed", "true");
    // The visit has marked everything seen, yet the tabs keep saying what was new when it opened.
    expect(read).toHaveAccessibleName(/1 new/);
    expect(await screen.findByText("Statement b")).toBeInTheDocument();
  });

  test("switching sides inside Handled shows each side's own share of what was new on arrival, even after the badge clears", async () => {
    window.location.hash = "#today";
    setSideChoice("P-a");
    const two = { project: "P-a", kind: "business", name: "Side A" };
    const other = { project: "P-b", kind: "business", name: "Side B" };
    let looked = false;
    // Side A: one new Read row; side B: one new Set aside row and none on Read.
    const arriving = waitingWith({
      total: 2,
      tab: "set_aside",
      tabs: { set_aside: 1, read: 1 },
      sides: [
        { side: "P-a", count: 1, tab: "read", tabs: { read: 1 } },
        { side: "P-b", count: 1, tab: "set_aside", tabs: { set_aside: 1 } },
      ],
    });
    fakeApi({
      ...quiet,
      "GET setup/business": () => ({ business: true, name: "Example Works", personal: null, sides: [two, other] }),
      "GET views": () => [],
      "GET waiting": () => (looked ? waitingWith({ total: 0, sides: [] }) : arriving),
      "POST waiting/looked": () => {
        looked = true;
        return { ok: "handled" };
      },
      "GET handled?tab=read&q=&side=P-a": () => list("read", ["a"]),
      "GET handled?tab=set_aside&q=&side=P-a": () => list("set_aside", []),
      "GET handled?tab=read&q=&side=P-b": () => list("read", []),
      "GET handled?tab=set_aside&q=&side=P-b": () => list("set_aside", ["b"]),
      "GET handled/work": () => work,
      "GET silent-closes": () => ({ count: 0, closes: [], measure: { days: 14, since: "", until: "", total: 0, silent: 0, by_person: 0, approved: 0, rate: null, kinds: [] } }),
    });
    const { client } = renderApp(<App rc={rc()} />);
    const user = userEvent.setup();
    await within(screen.getByRole("navigation", { name: "Views" })).findByRole("link", { name: /^What .+ did, 2 things/ });
    window.location.hash = "#work/handled";
    const read = await screen.findByRole("button", { name: /^Read\b/ });
    expect(read).toHaveAttribute("aria-pressed", "true");
    expect(read).toHaveAccessibleName(/1 new/);
    expect(screen.getByRole("button", { name: /^Set aside/ })).not.toHaveAccessibleName(/new/);
    expect(await screen.findByText("Statement a")).toBeInTheDocument();
    // The visit marks everything seen and the live count clears.
    window.dispatchEvent(new Event("pagehide"));
    await waitFor(() => expect(looked).toBe(true));
    await act(() => client.invalidateQueries({ queryKey: ["waiting"] }));
    // On side B: its own share, Set aside one new and Read none, with B's rows.
    await act(async () => setSideChoice("P-b"));
    await waitFor(() => expect(screen.getByRole("button", { name: /^Set aside/ })).toHaveAccessibleName(/1 new/));
    expect(screen.getByRole("button", { name: /^Read\b/ })).not.toHaveAccessibleName(/new/);
    expect(screen.queryByText("Statement a")).toBeNull();
    await user.click(screen.getByRole("button", { name: /^Set aside/ }));
    expect(await screen.findByText("Statement b")).toBeInTheDocument();
    // Back on side A: the numbers taken on arrival are still there.
    await act(async () => setSideChoice("P-a"));
    await waitFor(() => expect(screen.getByRole("button", { name: /^Read\b/ })).toHaveAccessibleName(/1 new/));
    expect(screen.getByRole("button", { name: /^Set aside/ })).not.toHaveAccessibleName(/new/);
    setSideChoice("all");
  });

  test("with no number on the badge it opens what the assistant did", async () => {
    window.location.hash = "#today";
    fakeApi({ ...quiet, "GET waiting": () => waitingWith({ total: 0, sides: [] }), "GET handled/work": () => work });
    renderApp(<App rc={rc()} />);
    await within(screen.getByRole("navigation", { name: "Views" })).findByRole("link", { name: /^What .+ did/ });
    window.location.hash = "#work/handled";
    expect(await within(await screen.findByRole("group", { name: "Which list" })).findByRole("button", { name: /^What .+ did/ })).toHaveAttribute("aria-pressed", "true");
  });

  test("opened straight onto the screen before the count is known, it stays on what the assistant did when the count arrives", async () => {
    window.location.hash = "#work/handled";
    let answer: (() => void) | null = null;
    fakeApi({
      ...quiet,
      "GET waiting": () => new Promise((resolve) => (answer = () => resolve(waitingWith({ total: 2, tab: "set_aside", tabs: { set_aside: 2 }, sides: [] })))),
      "GET handled?tab=set_aside&q=": () => list("set_aside", ["a", "b"]),
      "GET handled/work": () => work,
    });
    renderApp(<App rc={rc()} />);
    const workTab = await within(await screen.findByRole("group", { name: "Which list" })).findByRole("button", { name: /^What .+ did/ });
    expect(workTab).toHaveAttribute("aria-pressed", "true");
    await waitFor(() => expect(answer).not.toBeNull());
    await act(async () => answer!());
    await within(screen.getByRole("navigation", { name: "Views" })).findByRole("link", { name: /^What .+ did, 2 things/ });
    expect(within(screen.getByRole("group", { name: "Which list" })).getByRole("button", { name: /^What .+ did/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /^Set aside/ })).toHaveAttribute("aria-pressed", "false");
  });
});
