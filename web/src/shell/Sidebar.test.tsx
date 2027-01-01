import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { project } from "../lib/records-fixtures";
import { fakeApi, renderApp } from "../test-utils";
import { act, renderHook } from "@testing-library/react";
import { vi } from "vitest";
import { setSideChoice } from "../lib/sides";
import { MENU_FROM } from "../lib/widths";
import { Sidebar, useSidebarMode } from "./Sidebar";

const panel = (name: string, tab: string, title: string): S["PanelView"] => ({
  name,
  title,
  tab,
  kind: "demo/goal",
  view: "table",
  columns: ["title"],
  primary_action: null,
  row_actions: [],
});

const change = (id: string, state: string) => ({ id, state, changeset: null }) as unknown as S["ChangeItem"];

const line = (key: string): S["QueueLineView"] => ({ key, group: "review", kind: "review", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} });
const plugin = { plugin: "demo", id: "L-1", text: "Look at this", about: null, action: null, action_is: null, why: "", until: null };

const none = (): S["WaitingCount"] => ({ total: 0, sides: [] });
const waitingFixture = (): S["WaitingCounts"] => ({ changed: { total: 2, sides: [] }, followups: { total: 3, sides: [] }, open: { total: 4, sides: [] }, handled: { total: 1, sides: [] } });

function show(opts: { current?: Parameters<typeof Sidebar>[0]["current"]; expanded?: boolean; panels?: S["PanelView"][]; onToggle?: () => void; waiting?: S["WaitingCounts"]; hasStages?: boolean } = {}) {
  fakeApi({
    "GET waiting": () => opts.waiting ?? { changed: none(), followups: none(), open: none(), handled: none() },
    "GET panels": () => opts.panels ?? [],
    "GET status": () => ({ has_stages: opts.hasStages ?? true }),
    "GET changes": () => [change("a", "review"), change("b", "needs_you"), change("c", "done")],
    "GET followups": () => [{ person: "p", name: "Sam", is_pm: false, message: "", questions: [], actions: [], to_send: 3 }],
    "GET today/queue": () => [line("a"), line("b"), line("c")],
    "GET plugin-today": () => [plugin],
    "GET stages/requests": () => [],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
  });
  renderApp(<Sidebar current={opts.current ?? "today"} expanded={opts.expanded ?? true} onToggle={opts.onToggle ?? (() => undefined)} />);
}

const nav = () => screen.getByRole("navigation", { name: "Views" });

test("the views are links, in the fixed groups, with plugin panels only under Work or Records", async () => {
  show({
    panels: [panel("demo/goals", "work", "Goals"), panel("demo/contacts", "people", "Contacts"), panel("demo/admin", "settings", "Admin things"), panel("demo/board", "today", "Board")],
  });
  // Wait for the panels to arrive by their text, which is cheap to poll; then read every link once, because looking each
  // one up by role and name walks the whole tree again and is what made this test slow under load.
  await screen.findByText("Goals");
  const links = within(nav())
    .getAllByRole("link")
    .map((a) => ({ label: a.querySelector('[class*="label"]')?.textContent, href: a.getAttribute("href") }));
  expect(links.map((l) => l.label)).toEqual([
    "Today",
    "Schedule",
    "What Helper did",
    "Follow-ups",
    "To-dos",
    "Stages",
    "Goals",
    "Projects",
    "People",
    "Files",
    "Notes",
    "What Helper has learned",
    "Contacts",
    "Settings",
  ]);
  const href = (label: string) => links.find((l) => l.label === label)?.href;
  for (const link of links) expect(link.href).toContain("#");
  expect(href("Stages")).toMatch(/#work\/stages$/);
  expect(href("Goals")).toMatch(/#work\/panel\/demo%2Fgoals$/);
  expect(href("Contacts")).toMatch(/#records\/panel\/demo%2Fcontacts$/);
});

test("the side menu has no Connections, Add-ons or Waiting to go out entry: they are Settings' sections and Follow-ups' To send tab", async () => {
  show();
  await screen.findByText("Follow-ups");
  for (const name of ["Connections", "Add-ons", "Waiting to go out"]) expect(within(nav()).queryByRole("link", { name })).toBeNull();
  expect(within(nav()).getByRole("link", { name: "Settings" })).toBeInTheDocument();
});

test("the current view is marked, and it is the only one", async () => {
  show({ current: "work/followups" });
  const current = await screen.findAllByRole("link", { current: "page" });
  expect(current).toHaveLength(1);
  expect(current[0]).toHaveTextContent("Follow-ups");
});

test("a plugin panel is the current view when its address is", async () => {
  show({ current: "work/panel/demo%2Fgoals", panels: [panel("demo/goals", "work", "Goals")] });
  expect(await screen.findByRole("link", { name: "Goals", current: "page" })).toBeInTheDocument();
});

test("counts show where they help and an empty count shows nothing", async () => {
  show({ waiting: { changed: none(), followups: { total: 3, sides: [] }, open: none(), handled: none() } });
  const changed = await screen.findByRole("link", { name: /^What Helper did/ });
  await waitFor(() => expect(screen.getByRole("link", { name: /^Follow-ups/ })).toHaveTextContent("3"));
  // Nothing waiting on What changed (the answer holds none): no badge.
  expect(changed).toHaveTextContent(/^What Helper did$/);
  // Today counts its own lines (the queue's and the add-ons'), the same number its heading gives; the views with no count
  // have none.
  await within(screen.getByRole("link", { name: /^Today/ })).findByText("4");
  expect(screen.getByRole("link", { name: "Stages" })).toHaveTextContent(/^Stages$/);
});

test("only what waits for the person has a number, said in words too; what the assistant did and who it added have none", async () => {
  show({ waiting: waitingFixture() });
  // The words are for a screen reader: the figure is drawn, and the name of the link carries what it counts.
  expect(await screen.findByRole("link", { name: "Follow-ups, 3 follow-ups to send" })).toBeInTheDocument();
  // What the assistant did is one entry: there is nothing to do about its changes, so they are not counted.
  expect(screen.getByRole("link", { name: "What Helper did" })).toHaveTextContent(/^What Helper did$/);
  expect(screen.queryByRole("link", { name: /^Taken care of/ })).toBeNull();
  expect(screen.getByRole("link", { name: "To-dos, 4 open to-dos and questions" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /^Today, 4 things need you/ })).toBeInTheDocument();
  // The figure itself is drawn but not read a second time.
  const followups = screen.getByRole("link", { name: /^Follow-ups/ });
  expect(followups.querySelector('[class*="count"]')).toHaveAttribute("aria-hidden", "true");
  expect(followups.querySelector('[class*="count"]')).toHaveTextContent("3");
  // A view with nothing waiting has no badge at all.
  expect(screen.getByRole("link", { name: "People" })).toHaveTextContent(/^People$/);
});

test("a count of one is singular in words, and a view with nothing waiting has no count", async () => {
  show({ waiting: { changed: { total: 1, sides: [] }, followups: { total: 1, sides: [] }, open: none(), handled: none() } });
  expect(await screen.findByRole("link", { name: "Follow-ups, 1 follow-up to send" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "What Helper did" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "To-dos" })).toBeInTheDocument();
});

test("with the sidebar collapsed to a rail, each icon still has its name, and the toggle pins it open", async () => {
  const user = userEvent.setup();
  const onToggle = vi.fn();
  show({ expanded: false, onToggle });
  const stages = await screen.findByRole("link", { name: "Stages" });
  while (document.activeElement !== stages) await user.tab();
  expect(await screen.findByRole("tooltip")).toHaveTextContent("Stages");
  await user.click(screen.getByRole("button", { name: "Keep the side menu open" }));
  expect(onToggle).toHaveBeenCalledTimes(1);
});

test("the toggle collapses a sidebar that shows labels", async () => {
  show({ expanded: true });
  expect(await screen.findByRole("button", { name: "Hide the side menu" })).toBeInTheDocument();
});

// ---- sides (design 6.32, 7.8) ---------------------------------------------------------------------------------------

const PERSONAL = "PRJ-personal";
const FIRST = { project: "PRJ-first", kind: "business", name: "Orchard Press" };
const SECOND = { project: "PRJ-second", kind: "job", name: "Lantern Works" };

/** The sidebar once the person's sides have been read, with the other views as in any workspace. */
function showWithSides(sides: Array<typeof FIRST>, expanded = true) {
  fakeApi({
    "GET status": () => ({ has_stages: sides.length > 0 }),
    "GET panels": () => [],
    "GET changes": () => [],
    "GET followups": () => [],
    "GET today/queue": () => [],
    "GET plugin-today": () => [],
    "GET stages/requests": () => [],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET setup/business": () => ({ business: sides.length > 0, name: sides[0]?.name ?? null, personal: PERSONAL, sides, chosen: null }),
    // The person's projects: Personal's own, and each side's top project.
    "GET projects": () => [project(PERSONAL, "Personal"), ...sides.map((s) => project(s.project, s.name))],
  });
  renderApp(<Sidebar current="today" expanded={expanded} onToggle={() => undefined} />);
}

const labels = () =>
  within(nav())
    .getAllByRole("link")
    .map((a) => a.querySelector('[class*="label"]')?.textContent);

test("with no side besides Personal the first group has no Work heading, and Stages and Projects are not listed", async () => {
  showWithSides([]);
  await screen.findByRole("link", { name: "Personal" });
  expect(labels()).toEqual([
    "Today",
    "Schedule",
    "What Helper did",
    "Follow-ups",
    "To-dos",
    "Personal",
    "People",
    "Files",
    "Notes",
    "What Helper has learned",
    "Settings",
  ]);
  expect(within(nav()).queryByText("Work")).toBeNull();
  // The group is still one group for a screen reader, named without the word.
  expect(within(nav()).getByRole("group", { name: "Keeping track" })).toBeInTheDocument();
  // Personal is a page of its own: the Personal project's page.
  expect(screen.getByRole("link", { name: "Personal" })).toHaveAttribute("href", expect.stringMatching(new RegExp(`#records/project/${PERSONAL}$`)));
});

test("with sides the menu has one Projects entry and no group of sides, and the work views return", async () => {
  showWithSides([FIRST, SECOND]);
  await screen.findByRole("link", { name: "Projects" });
  expect(labels()).toEqual([
    "Today",
    "Schedule",
    "What Helper did",
    "Follow-ups",
    "To-dos",
    "Stages",
    "Projects",
    "People",
    "Files",
    "Notes",
    "What Helper has learned",
    "Settings",
  ]);
  expect(within(nav()).getByText("Work")).toBeInTheDocument();
  // The sides are chosen in the header's Filter by side, and each side's page is reached from the Projects page.
  expect(within(nav()).queryByRole("group", { name: "Your sides" })).toBeNull();
  for (const name of ["Personal", FIRST.name, SECOND.name]) expect(within(nav()).queryByRole("link", { name })).toBeNull();
  expect(screen.getByRole("link", { name: "Projects" })).toHaveAttribute("href", expect.stringMatching(/#records\/projects$/));
});

test("on a side's own page the menu marks Projects, the page it is reached from", async () => {
  fakeApi({
    "GET panels": () => [],
    "GET changes": () => [],
    "GET followups": () => [],
    "GET today/queue": () => [],
    "GET plugin-today": () => [],
    "GET setup/business": () => ({ business: true, name: FIRST.name, personal: PERSONAL, sides: [FIRST], chosen: "work" }),
    "GET projects": () => [project(PERSONAL, "Personal"), project(FIRST.project, FIRST.name)],
  });
  renderApp(<Sidebar current={`records/project/${FIRST.project}`} expanded onToggle={() => undefined} />);
  expect(await screen.findByRole("link", { name: "Projects", current: "page" })).toBeInTheDocument();
  expect(within(nav()).getAllByRole("link").filter((a) => a.getAttribute("aria-current") === "page")).toHaveLength(1);
});

test("a workspace with projects of its own and no side keeps the Projects and Stages entries", async () => {
  fakeApi({
    "GET status": () => ({ has_stages: true }),
    "GET panels": () => [],
    "GET changes": () => [],
    "GET followups": () => [],
    "GET today/queue": () => [],
    "GET plugin-today": () => [],
    "GET setup/business": () => ({ business: false, name: null, personal: PERSONAL, sides: [], chosen: null }),
    "GET projects": () => [project(PERSONAL, "Personal"), project("PRJ-own", "A project of its own")],
  });
  renderApp(<Sidebar current="today" expanded onToggle={() => undefined} />);
  await screen.findByText("Work");
  await screen.findByRole("link", { name: "Stages" });
  expect(labels()).toEqual(expect.arrayContaining(["Stages", "Projects"]));
  expect(labels()).not.toContain("Personal");
});

test("the Schedule is the open view when it is shown, and Today is not", async () => {
  show({ current: "schedule" });
  const schedule = await screen.findByRole("link", { name: "Schedule" });
  expect(schedule).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: /^Today/ })).not.toHaveAttribute("aria-current");
  expect(schedule).toHaveAttribute("href", expect.stringMatching(/#schedule$/));
});

test("Notes and Knowledge have icons of their own, so two destinations never look the same in the list", async () => {
  show();
  const view = await screen.findByRole("link", { name: "Notes" });
  const icon = (name: string) => within(nav()).getByRole("link", { name }).querySelector("[data-icon]")?.getAttribute("data-icon");
  expect(view).toBeInTheDocument();
  expect(icon("Notes")).toBe("note");
  expect(icon("What Helper has learned")).toBe("book");
});

test("a long name in the side menu shows whole on focus, as a tooltip", async () => {
  const user = userEvent.setup();
  show();
  const link = await screen.findByRole("link", { name: "Notes" });
  while (document.activeElement !== link) await user.tab();
  expect(await screen.findByRole("tooltip")).toHaveTextContent("Notes");
});

test.each([
  [false, "Keep the side menu open", "panel-left-open", "false"],
  [true, "Hide the side menu", "panel-left-close", "true"],
] as const)("the menu's toggle (expanded: %s) is %s with the %s icon, and says whether the menu is open", async (expanded, name, icon, open) => {
  show({ expanded });
  const toggle = await screen.findByRole("button", { name });
  expect(toggle.querySelector("[data-icon]")?.getAttribute("data-icon")).toBe(icon);
  expect(toggle).toHaveAttribute("aria-expanded", open);
});

test("Stages is in the menu only while some kind of record has stages", async () => {
  show({ hasStages: false });
  await screen.findByRole("link", { name: /^What Helper did/ });
  await waitFor(() => expect(screen.queryByRole("link", { name: "Stages" })).toBeNull());
});

test("Stages is in the menu when a kind of record has stages", async () => {
  show({ hasStages: true });
  expect(await screen.findByRole("link", { name: "Stages" })).toBeInTheDocument();
});

// Design 7.13: the menu gives way before a second column does, and comes back by itself.
describe("where the page has no room for the menu's words and two columns, the menu turns to icons (S-2824)", () => {
  let width = 1440;
  const listeners = new Set<() => void>();
  const resize = (to: number) => act(() => { width = to; for (const fn of listeners) fn(); });
  beforeEach(() => {
    window.localStorage.removeItem("cockpit:sidebar");
    listeners.clear();
    vi.stubGlobal("matchMedia", (query: string) => ({
      get matches() { return query.includes("min-width") && width >= Number(/(\d+)px/.exec(query)?.[1]); },
      media: query,
      addEventListener: (_: string, fn: () => void) => listeners.add(fn),
      removeEventListener: (_: string, fn: () => void) => listeners.delete(fn),
    }));
  });
  afterEach(() => {
    window.localStorage.removeItem("cockpit:sidebar");
    vi.unstubAllGlobals();
  });

  // The title is the one its story cites; the widths themselves are those of lib/widths.ts.
  test("the side menu is the icon rail where the window has no room for its labels, and shows them where it has, and the person's own choice wins at any width", () => {
    for (const [at, expanded] of [[1440, true], [1280, true], [MENU_FROM, true], [MENU_FROM - 1, false], [1024, false], [900, false]] as const) {
      width = at;
      expect(renderHook(() => useSidebarMode()).result.current.expanded, `${at}px`).toBe(expanded);
    }
  });

  test("also when the person had it open, and it opens again by itself", () => {
    window.localStorage.setItem("cockpit:sidebar", "expanded");
    width = 1440;
    const { result } = renderHook(() => useSidebarMode());
    expect(result.current.expanded).toBe(true);
    resize(MENU_FROM - 1);
    expect(result.current.expanded).toBe(false);
    resize(MENU_FROM);
    expect(result.current.expanded).toBe(true);
  });

  test("the toggle in a narrow window opens it there, and changes nothing for a wide one", () => {
    width = 1000;
    const { result } = renderHook(() => useSidebarMode());
    act(() => result.current.toggle());
    expect(result.current.expanded).toBe(true);
    expect(window.localStorage.getItem("cockpit:sidebar")).toBeNull();
    resize(1440);
    resize(1000);
    expect(result.current.expanded).toBe(false);
  });

  test("a menu the person closed stays closed in a wide window", () => {
    width = 1440;
    const { result } = renderHook(() => useSidebarMode());
    act(() => result.current.toggle());
    resize(1000);
    resize(1440);
    expect(result.current.expanded).toBe(false);
  });
});

test("with a side chosen in the header, each number in the menu is that side's, and All brings the whole numbers back (S-3209)", async () => {
  const PERSONAL = "PRJ-personal";
  const SHOP = "PRJ-shop";
  const on = (all: number, own: number, shop: number): S["WaitingCount"] => ({ total: all, sides: [{ side: PERSONAL, count: own }, { side: SHOP, count: shop }] });
  setSideChoice("all");
  fakeApi({
    "GET setup/business": () => ({ business: true, personal: PERSONAL, name: "Orrin Prints", sides: [{ project: SHOP, kind: "business", name: "Orrin Prints" }] }),
    "GET views": () => [],
    "GET waiting": () => ({ changed: none(), followups: on(6, 2, 5), open: on(9, 7, 0), handled: none() }),
    "GET panels": () => [],
    "GET status": () => ({ has_stages: false }),
    "GET today/queue": () => [line("a"), { ...line("b"), side: SHOP }, { ...line("c"), side: PERSONAL }],
    [`GET today/queue?side=${SHOP}`]: () => [line("a"), { ...line("b"), side: SHOP }],
    "GET plugin-today": () => [],
  });
  renderApp(<Sidebar current="today" expanded onToggle={() => undefined} />);
  const says = (view: string) => nav().querySelector(`a[data-view='${view}'] [data-nav-count]`)?.textContent ?? "";
  await waitFor(() => expect([says("today"), says("work/followups"), says("work/open")]).toEqual(["3", "6", "9"]));
  act(() => setSideChoice(SHOP));
  // Nothing waits among this side's to-dos: the entry then has no number, never another side's.
  await waitFor(() => expect([says("today"), says("work/followups"), says("work/open")]).toEqual(["2", "5", ""]));
  expect(within(nav()).getByRole("link", { name: "To-dos" })).toBeInTheDocument();
  act(() => setSideChoice("all"));
  await waitFor(() => expect([says("today"), says("work/followups"), says("work/open")]).toEqual(["3", "6", "9"]));
});
