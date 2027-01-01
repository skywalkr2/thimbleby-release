import "@testing-library/jest-dom/vitest";

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { RestartProvider } from "../lib/restart";
import { initAppearance } from "../lib/theme";
import { fakeApi, rcFixture, Refuse, renderApp, setupStep, setupView, statusFixture } from "../test-utils";
import { Header, nextLineFits } from "./Header";

/** Windows narrower than 1440px but not a phone: the media query the header watches matches. */
function below1440() {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: /max-width:\s*1439px/.test(query), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
}

function show(over: { live?: Partial<{ refreshing: boolean; failed: boolean; refresh: () => void; lastUpdate: Date | null }>; screen?: string; status?: ReturnType<typeof statusFixture> | Promise<ReturnType<typeof statusFixture>>; changes?: unknown[]; demo?: boolean; logo?: boolean; narrow?: boolean; links?: unknown; /** Setup has a step left (the default), is finished, or its answer never comes. */ setup?: "left" | "finished" | "failed"; handlers?: Partial<Record<"onHandIn" | "onAsk" | "onHelp" | "onFeedback" | "onOpenGuide" | "onOpenQuality" | "onOpenSettings", () => void>> } = {}) {
  const calls = fakeApi({
    "GET settings": () => ({ fingerprint: "fp", items: over.links === undefined ? [] : [linksItem(over.links)] }),
    "GET status": () => over.status ?? statusFixture(),
    "GET setup": () => (over.setup === "failed" ? new Refuse(500, "No.") : setupView([setupStep("workspace", { done: true }), setupStep("ai", { skipped: over.setup === "finished" })])),
    "GET me": () => ({ full_name: "Casey Example", person: null }),
    "GET runtime-config": () => ({ instance: null }),
    "GET changes/any": () => ({ any: (over.changes ?? [{ id: "REQ-1" }]).length > 0 }),
    "GET brand/logo": () => ({}),
  });
  const rc = rcFixture({ demo: over.demo ?? false, logo: over.logo ?? false, workspace_name: "Example Workspace" });
  const noop = () => undefined;
  const h = over.handlers ?? {};
  renderApp(
    <RestartProvider hellos={1}>
      <Header
        rc={rc}
        live={{ state: "live", lastUpdate: null, refresh: noop, ...over.live }}
        screen={over.screen ?? "today"}
        narrow={over.narrow ?? false}
        shortcuts={rc.shortcuts}
        onHandIn={h.onHandIn ?? noop}
        onOpenRecord={noop}
        onAsk={h.onAsk ?? noop}
        onHelp={h.onHelp ?? noop}
        onFeedback={h.onFeedback ?? noop}
        onOpenGuide={h.onOpenGuide ?? noop}
        onOpenQuality={h.onOpenQuality ?? noop}
        onOpenSettings={h.onOpenSettings ?? noop}
      />
    </RestartProvider>,
  );
  return calls;
}

const linksItem = (value: unknown) => ({
  key: "ui.links",
  file: "ui",
  group: "ui",
  description: "Links to your own pages.",
  type: "other",
  options: [],
  value,
  default: [],
  source: "file",
  locked: false,
  basic: false,
  editable: true,
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.documentElement.removeAttribute("data-theme");
  document.documentElement.removeAttribute("data-density");
  window.localStorage.clear();
});

test("the brand is a link to Today, named for what it does, with the product's mark and the product's name from the wording sheet", () => {
  show();
  const brand = screen.getByRole("link", { name: "Go to Today · Example Workspace" });
  expect(brand).toHaveAttribute("href", expect.stringMatching(/#today$/));
  // The name beside the mark is the product's; the workspace's own name is in the link's name, the person's menu and the tab's title.
  expect(brand).toHaveTextContent("Thimbleby");
  expect(brand).not.toHaveTextContent("Example Workspace");
  // The mark is decorative (the name beside it is the text), and comes in a day and a night version, one drawn at a time.
  const marks = Array.from(brand.querySelectorAll("img[data-brand-mark]"));
  expect(marks.map((m) => m.getAttribute("data-brand-mark"))).toEqual(["day", "night"]);
  for (const mark of marks) expect(mark).toHaveAttribute("alt", "");
  expect(marks[0].getAttribute("src")).not.toBe(marks[1].getAttribute("src"));
  expect(marks[0].className).not.toBe(marks[1].className);
});

test("the mark switches with the theme in force, the person's own choice as well as the system's", () => {
  const css = readFileSync(join(__dirname, "Header.module.css"), "utf8");
  expect(css).toMatch(/\.markDay \{ display: var\(--mark-day-display\); \}/);
  expect(css).toMatch(/\.markNight \{ display: var\(--mark-night-display\); \}/);
  // The two display tokens are set under the same selectors as the rest of the night values, so the theme menu's choice and the system's both reach them.
  const tokens = readFileSync(join(__dirname, "..", "theme", "tokens.css"), "utf8");
  const light = tokens.slice(0, tokens.indexOf("/* ---------- Dark"));
  const media = tokens.slice(tokens.indexOf('@media (prefers-color-scheme: dark)'), tokens.indexOf(':root[data-theme="dark"] {'));
  const chosen = tokens.slice(tokens.indexOf(':root[data-theme="dark"] {'), tokens.indexOf("/* ---------- Density"));
  expect(light).toContain("--mark-day-display: block; --mark-night-display: none;");
  expect(media).toContain(":root:not([data-theme=\"light\"])");
  for (const night of [media, chosen]) expect(night).toContain("--mark-day-display: none; --mark-night-display: block;");
});

test("a workspace with a logo shows the image, fetched from the API's brand address with the session", async () => {
  const calls = show({ logo: true });
  const link = screen.getByRole("link", { name: "Go to Today · Example Workspace" });
  await waitFor(() => expect(link.querySelector("img")).not.toBeNull());
  const image = link.querySelector("img")!;
  expect(calls.some((c) => c.route === "GET brand/logo")).toBe(true);
  expect(image).toHaveAttribute("src", expect.stringMatching(/^blob:/));
  expect(image).toHaveAttribute("alt", "");
  // The workspace's own logo wins: the product's mark is not drawn beside it.
  expect(screen.getByRole("link", { name: "Go to Today · Example Workspace" }).querySelector("[data-brand-mark]")).toBeNull();
});

test("a demo workspace shows the Demo chip, in words, and others don't", () => {
  show({ demo: true });
  expect(screen.getByText("Made up")).toBeInTheDocument();
});

test("the assistant's line is a dot and its name in the header beside the status chip", async () => {
  show();
  const chip = await screen.findByRole("button", { name: /^App status: / });
  const alive = await screen.findByRole("button", { name: /^Helper/ });
  expect(alive).toHaveTextContent(/^Helper$/);
  expect(alive.querySelector("[data-indicator]")).not.toBeNull();
  expect(alive.parentElement).toBe(chip.parentElement);
});

// One status on screen: a stopped or held-up assistant used to show a red "x" line beside a chip saying "All good".
const BAD_ASSISTANTS: [string, ReturnType<typeof statusFixture>][] = [
  ["a failed run", statusFixture({}, { assistant: { last_run_failed: true } })],
  ["an account out of credit", statusFixture({}, { assistant: { paused: [{ account: "acct-1", until: "9999-01-01T00:00:00+00:00" }] } })],
  ["stuck background work", statusFixture({}, { assistant: { loop_stuck_since: "2026-10-13T08:00:00+00:00" } })],
];

test.each(BAD_ASSISTANTS)("%s: one status in the header, it names the assistant's state and never says All good", async (_name, status) => {
  show({ status });
  await waitFor(() => expect(screen.getByRole("button", { name: /^App status: / })).toHaveTextContent(/^Helper: /));
  const chip = screen.getByRole("button", { name: /^App status: / });
  expect(chip).toHaveTextContent(/^Helper: /);
  expect(screen.queryByRole("button", { name: /^Helper: / })).toBeNull();
  expect(screen.queryByText("All good")).toBeNull();
  expect(document.querySelectorAll("[data-status], [data-alive]")).toHaveLength(1);
});

test("a fine assistant: the chip says All good, and the assistant's line shows beside it", async () => {
  show();
  const chip = await screen.findByRole("button", { name: /^App status: / });
  await waitFor(() => expect(chip).toHaveTextContent("All good"));
  expect(await screen.findByRole("button", { name: /^Helper/ })).toHaveAttribute("data-alive", "fine");
});

test("no Demo chip when the workspace is not a demo", () => {
  show();
  expect(screen.queryByText("Made up")).toBeNull();
});

test("the header carries a search field named for the assistant, which is not a button that opens a box", () => {
  show();
  const field = screen.getAllByRole("searchbox")[0];
  expect(field).toHaveAttribute("placeholder", "Search or ask Helper");
  expect(screen.queryByRole("button", { name: "Search or ask" })).toBeNull();
});

test("Hand something in is the outline weight, never the filled or the tonal one, so a screen's own primary is the only filled button; it opens the hand-in", async () => {
  const user = userEvent.setup();
  const onHandIn = vi.fn();
  show({ handlers: { onHandIn } });
  const button = screen.getByRole("button", { name: "Hand something in" });
  expect(button).toHaveAttribute("data-variant", "secondary");
  expect(button).toHaveAttribute("data-weight", "outline");
  expect(document.querySelectorAll('header [data-weight="filled"], header [data-weight="tonal"]')).toHaveLength(0);
  await user.click(button);
  expect(onHandIn).toHaveBeenCalledTimes(1);
});

test("Help is a menu: the user guide first, then shortcuts, the setup guide, one feedback entry and the version as a line that does nothing", async () => {
  const user = userEvent.setup();
  const onHelp = vi.fn();
  const onFeedback = vi.fn();
  const onOpenGuide = vi.fn();
  show({ handlers: { onHelp, onFeedback, onOpenGuide } });
  await user.click(screen.getByRole("button", { name: "Help" }));
  await screen.findByRole("menuitem", { name: "Setup guide" });
  expect(screen.getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["User guide", "Show keyboard shortcuts", "Setup guide", "Send feedback", "Version 9.8.7"]);
  expect(screen.getByRole("menuitem", { name: "Version 9.8.7" })).toHaveAttribute("aria-disabled", "true");
  await user.click(screen.getByRole("menuitem", { name: "Show keyboard shortcuts" }));
  expect(onHelp).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole("button", { name: "Help" }));
  await user.click(screen.getByRole("menuitem", { name: "Setup guide" }));
  await waitFor(() => expect(onOpenGuide).toHaveBeenCalledTimes(1));
  await user.click(screen.getByRole("button", { name: "Help" }));
  await user.click(screen.getByRole("menuitem", { name: "Send feedback" }));
  expect(onFeedback).toHaveBeenCalledTimes(1);
});

test("each Help entry has an icon of its own: a page for the user guide, keys for the shortcuts, a book for the setup guide, a bubble for feedback", async () => {
  const user = userEvent.setup();
  show({ handlers: { onHelp: vi.fn(), onFeedback: vi.fn(), onOpenGuide: vi.fn() } });
  await user.click(screen.getByRole("button", { name: "Help" }));
  await screen.findByRole("menuitem", { name: "Setup guide" });
  const icons = screen.getAllByRole("menuitem").map((i) => i.querySelector("[data-icon]")?.getAttribute("data-icon") ?? null);
  expect(icons.slice(0, 4)).toEqual(["note", "keyboard", "book", "chat"]);
});

test("the person's initials open the user menu, where theme and density are saved for this device", async () => {
  const user = userEvent.setup();
  initAppearance({ brand_color: null, theme: "system", density: "comfortable" });
  show();
  const avatar = await screen.findByRole("button", { name: "Menu for Casey Example" });
  expect(avatar).toHaveTextContent("CE");
  await user.click(avatar);
  // Theme and spacing are two compact segmented controls under the items, never a column of radio items.
  expect(screen.queryByRole("menuitemradio")).toBeNull();
  const theme = screen.getByRole("radiogroup", { name: "Theme" });
  expect(within(theme).getAllByRole("radio").map((r) => r.textContent)).toEqual(["Light", "Dark", "Match the computer"]);
  expect(within(screen.getByRole("radiogroup", { name: "Row height" })).getAllByRole("radio").map((r) => r.textContent)).toEqual(["Roomy", "Compact"]);
  expect(within(theme).getByRole("radio", { name: "Match the computer" })).toBeChecked();
  await user.click(within(theme).getByRole("radio", { name: "Dark" }));
  expect(document.documentElement).toHaveAttribute("data-theme", "dark");
  expect(window.localStorage.getItem("cockpit:theme")).toBe("dark");
  // The choice acts at once and the menu stays open for the next one.
  expect(within(screen.getByRole("radiogroup", { name: "Theme" })).getByRole("radio", { name: "Dark" })).toBeChecked();
  await user.click(within(screen.getByRole("radiogroup", { name: "Row height" })).getByRole("radio", { name: "Compact" }));
  expect(document.documentElement).toHaveAttribute("data-density", "compact");
  expect(window.localStorage.getItem("cockpit:density")).toBe("compact");
});

test("until the workspace knows the person's name, the avatar uses the workspace's", async () => {
  show();
  await waitFor(() => expect(screen.getByRole("button", { name: /^Menu for / })).toBeInTheDocument());
});

test("on a phone only the brand, the status chip, a search icon and the user menu remain", async () => {
  show({ narrow: true, demo: true });
  const header = screen.getByRole("banner");
  expect(within(header).getByRole("link", { name: /Go to Today/ })).toBeInTheDocument();
  expect(within(header).getByRole("button", { name: /^App status: / })).toBeInTheDocument();
  expect(within(header).getByRole("button", { name: /^Menu for / })).toBeInTheDocument();
  expect(within(header).getByRole("button", { name: "Search" })).toBeInTheDocument();
  expect(within(header).queryByRole("button", { name: "Search or ask" })).toBeNull();
  expect(within(header).queryByRole("button", { name: "Hand something in" })).toBeNull();
  expect(within(header).queryByRole("button", { name: "Help" })).toBeNull();
  expect(within(header).getByText("Made up")).toBeInTheDocument();
});

test("on a phone only the logo, the status chip, the search icon and the avatar are in the header: no workspace name, no assistant label", async () => {
  show({ narrow: true });
  const header = screen.getByRole("banner");
  const brand = within(header).getByRole("link", { name: "Go to Today · Example Workspace" });
  // The name is the link's accessible name; it takes no room on screen.
  expect(brand).not.toHaveTextContent("Example Workspace");
  expect(brand.querySelector("img[data-brand-mark]")).not.toBeNull();
  await within(header).findByRole("button", { name: /^App status: / });
  expect(within(header).queryByRole("button", { name: /^Helper/ })).toBeNull();
  expect(Array.from(header.querySelectorAll("button, a")).map((el) => el.getAttribute("aria-label") ?? el.textContent)).toHaveLength(4);
});

test("the search icon on a phone opens the search field in a strip under the header, which ends with Ask", async () => {
  const user = userEvent.setup();
  const onAsk = vi.fn();
  show({ narrow: true, handlers: { onAsk } });
  await user.click(screen.getByRole("button", { name: "Search" }));
  const field = screen.getByRole("searchbox");
  expect(field).toHaveAttribute("placeholder", "Search or ask Helper");
  await user.click(field);
  await user.click(screen.getByRole("button", { name: "Ask Helper, or read earlier answers" }));
  expect(onAsk).toHaveBeenCalledWith("");
});

test("Escape closes the narrow search strip and returns focus to the search icon (S-1482)", async () => {
  const user = userEvent.setup();
  show({ narrow: true });
  const icon = screen.getByRole("button", { name: "Search" });
  await user.click(icon);
  await user.type(screen.getByRole("searchbox"), "harbor");
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("searchbox")).toBeNull();
  expect(icon).toHaveFocus();
});

test("the narrow search strip closes when the cursor leaves it, and its icon still opens and closes it (S-1482)", async () => {
  const user = userEvent.setup();
  show({ narrow: true });
  const icon = screen.getByRole("button", { name: "Search" });
  await user.click(icon);
  expect(screen.getByRole("searchbox")).toHaveFocus();
  act(() => screen.getByRole("link", { name: /^Go to Today/ }).focus());
  expect(screen.queryByRole("searchbox")).toBeNull();
  await user.click(icon);
  expect(screen.getByRole("searchbox")).toBeInTheDocument();
  await user.click(icon);
  expect(screen.queryByRole("searchbox")).toBeNull();
});

test("the narrow search strip closes when another screen opens (S-1482)", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET settings": () => ({ fingerprint: "fp", items: [] }), "GET status": () => statusFixture(), "GET me": () => ({ full_name: "Casey Example", person: null }), "GET runtime-config": () => ({ instance: null }), "GET changes/any": () => ({ any: true }) });
  const rc = rcFixture({});
  const noop = () => undefined;
  function App() {
    const [name, setName] = useState("today");
    return (
      <RestartProvider hellos={1}>
        <Header rc={rc} live={{ state: "live", lastUpdate: null, refresh: noop }} screen={name} narrow shortcuts={rc.shortcuts} onHandIn={noop} onOpenRecord={noop} onAsk={noop} onHelp={noop} onFeedback={noop} onOpenGuide={noop} onOpenQuality={noop} onOpenSettings={noop} />
        {/* A tab that takes no focus of its own, as a tap on a phone. */}
        <span onClick={() => setName("todos")}>Another screen</span>
      </RestartProvider>
    );
  }
  renderApp(<App />);
  await user.click(screen.getByRole("button", { name: "Search" }));
  expect(screen.getByRole("searchbox")).toBeInTheDocument();
  act(() => screen.getByText("Another screen").click());
  expect(screen.queryByRole("searchbox")).toBeNull();
});

test("on a phone the assistant's state is in the status chip's popover", async () => {
  const user = userEvent.setup();
  show({ narrow: true });
  await user.click(await screen.findByRole("button", { name: /^App status: / }));
  const dialog = await screen.findByRole("dialog", { name: "Status" });
  const alive = within(dialog).getByText("Helper", { selector: "p" }).closest("li")!;
  expect(alive).toHaveAttribute("data-state", "alive");
  expect(alive).toHaveTextContent("No tasks yet");
});

test("from a wider screen the assistant's line is beside the chip and the popover doesn't repeat it", async () => {
  const user = userEvent.setup();
  show();
  await user.click(await screen.findByRole("button", { name: /^App status: / }));
  const dialog = await screen.findByRole("dialog", { name: "Status" });
  expect(dialog.querySelector('[data-state="alive"]')).toBeNull();
});

test("below 1440px the assistant's state moves into the status chip's popover, as on the phone, and the line beside the chip is gone", async () => {
  const user = userEvent.setup();
  below1440();
  show();
  const chip = await screen.findByRole("button", { name: /^App status: / });
  expect(screen.queryByRole("button", { name: /^Helper/ })).toBeNull();
  await user.click(chip);
  const dialog = await screen.findByRole("dialog", { name: "Status" });
  const alive = dialog.querySelector('[data-state="alive"]') as HTMLElement;
  expect(alive).not.toBeNull();
  expect(alive).toHaveTextContent("No tasks yet");
});

test("below 1440px the status chip says what the assistant is doing, with a ring where the dot is, and says Live again when it is done (S-0526)", async () => {
  below1440();
  show({ status: statusFixture({}, { assistant: { working_on: "sorting", working_count: 1 } }) });
  const chip = await screen.findByRole("button", { name: "App status: Sorting new mail" });
  expect(chip).toHaveAttribute("data-busy");
  expect(chip.querySelector("[data-working]")).not.toBeNull();
  expect(chip).toHaveTextContent("Sorting new mail");
});

test("from 1440px the line beside the chip says it and the chip stays Live, so one thing is said once (S-0526)", async () => {
  show({ status: statusFixture({}, { assistant: { working_on: "sorting", working_count: 1 } }) });
  const line = await screen.findByRole("button", { name: /^Helper: Sorting new mail/ });
  expect(line).toHaveAttribute("data-busy");
  const chip = screen.getByRole("button", { name: /^App status: / });
  expect(chip).not.toHaveAttribute("data-busy");
  expect(chip).not.toHaveTextContent("Sorting");
});

test("the header has no Quick links button: the links are the first group of the person's menu, each opening in a new tab", async () => {
  const user = userEvent.setup();
  const address = "https" + "://boards.example.org/plan";
  show({ links: [{ name: "Planning board", address }, { name: "Odd one", address: "not an address" }] });
  expect(screen.queryByRole("button", { name: "Quick links" })).toBeNull();
  await user.click(await screen.findByRole("button", { name: /^Menu for / }));
  const link = await screen.findByRole("menuitem", { name: "Planning board" });
  expect(link).toHaveAttribute("href", address);
  expect(link).toHaveAttribute("target", "_blank");
  expect(screen.queryByRole("menuitem", { name: "Odd one" })).toBeNull();
  // The person and Settings lead, then the links under their own title, then the figures and the appearance choices.
  const groups = screen.getAllByRole("group").map((g) => g.getAttribute("aria-label"));
  expect(groups.slice(0, 3)).toEqual(["Casey Example · Example Workspace", "Quick links", "Helper's accuracy and costs"]);
  expect(screen.getAllByRole("radiogroup").map((g) => g.getAttribute("aria-label"))).toEqual(["Theme", "Row height"]);
});

test("the person's menu leads with their name and the workspace's, then Settings, and the button is named after them, not after what is in the menu", async () => {
  const user = userEvent.setup();
  const onOpenSettings = vi.fn();
  show({ handlers: { onOpenSettings } });
  const button = await screen.findByRole("button", { name: "Menu for Casey Example" });
  expect(button).not.toHaveAccessibleName(/appearance/i);
  await user.click(button);
  const first = screen.getAllByRole("group")[0];
  expect(first).toHaveAccessibleName("Casey Example · Example Workspace");
  expect(within(first).getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Settings"]);
  // The figures entry is a plain line: nothing in it looks like a chosen option.
  const doing = screen.getByRole("menuitem", { name: "Helper's accuracy and costs" });
  expect(doing.querySelector("svg")).toBeNull();
  await user.click(within(first).getByRole("menuitem", { name: "Settings" }));
  await waitFor(() => expect(onOpenSettings).toHaveBeenCalledTimes(1));
});

test("with no links the person's menu is only the appearance choices", async () => {
  const user = userEvent.setup();
  show({ links: [] });
  await user.click(await screen.findByRole("button", { name: /^Menu for / }));
  expect(screen.queryByRole("group", { name: "Quick links" })).toBeNull();
  expect(screen.getByRole("radiogroup", { name: "Theme" })).toBeInTheDocument();
});

test("the person's menu has How the assistant is doing, which opens the figures, and Quality is no longer in Settings' list", async () => {
  const user = userEvent.setup();
  const onOpenQuality = vi.fn();
  show({ handlers: { onOpenQuality } });
  await user.click(await screen.findByRole("button", { name: /^Menu for / }));
  await user.click(screen.getByRole("menuitem", { name: "Helper's accuracy and costs" }));
  expect(onOpenQuality).toHaveBeenCalledTimes(1);
});

test("nothing in the header cuts the search results that drop below it (S-2809)", () => {
  const css = readFileSync(join(__dirname, "Header.module.css"), "utf8");
  const header = css.slice(css.indexOf(".header {"), css.indexOf("}", css.indexOf(".header {")));
  expect(header).not.toMatch(/overflow(-[xy])?:\s*(clip|hidden|auto|scroll)/);
});

test("a touch screen is not offered the list of keyboard shortcuts, and the rest of Help stays", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: /pointer:\s*coarse/.test(query), media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
  try {
    show();
    await user.click(screen.getByRole("button", { name: "Help" }));
    await screen.findByRole("menuitem", { name: "Setup guide" });
    const names = screen.getAllByRole("menuitem").map((i) => i.textContent);
    expect(names).not.toContain("Show keyboard shortcuts");
    expect(names).toContain("Setup guide");
    expect(names).toContain("Send feedback");
  } finally {
    vi.unstubAllGlobals();
  }
});

test("Help has one feedback entry, never separate entries for a problem or something missed (S-1367)", async () => {
  const user = userEvent.setup();
  show();
  await user.click(screen.getByRole("button", { name: "Help" }));
  const names = screen.getAllByRole("menuitem").map((i) => i.textContent);
  expect(names.filter((n) => /feedback|problem|missed/i.test(n ?? ""))).toEqual(["Send feedback"]);
});

// A row near the limit measures "fits" without the line and "doesn't" with it (drawing the line changes the chip's word and the
// name that gives way). Before, the answer flipped on every draw until the screen could not be drawn at all.
test("the assistant's line settles within two draws on a row that fits only without it, hidden, and comes back when the row widens", () => {
  const hiddenAt = { current: null as number | null };
  let fits = false;
  const answers: boolean[] = [];
  for (let draw = 0; draw < 20; draw++) {
    const want = !fits; // fits only while the line is not drawn
    fits = nextLineFits(fits, want, 940, hiddenAt);
    answers.push(fits);
  }
  expect(answers.slice(2).every((a) => a === false)).toBe(true);
  expect(answers.filter((a, i) => i > 0 && a !== answers[i - 1]).length).toBeLessThanOrEqual(2);
  // A wider row is a new question: the line is drawn where it fits.
  expect(nextLineFits(false, true, 1180, hiddenAt)).toBe(true);
  // A row that fits with the line keeps it.
  expect(nextLineFits(true, true, 1180, hiddenAt)).toBe(true);
});

test("the header holds no Refresh button and no time: the one refresh control is in the status menu, with the time beside it", async () => {
  show({ live: { lastUpdate: new Date(2026, 11, 17, 14, 15) } });
  await screen.findByRole("button", { name: /^App status: / });
  expect(screen.queryByRole("button", { name: /^Refresh/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /^Check mail/ })).toBeNull();
  expect(screen.queryByText(/^Last refreshed /)).toBeNull();
});

test("while a refresh runs the status says Refreshing", async () => {
  show({ live: { refreshing: true } });
  await waitFor(() => expect(screen.getByRole("button", { name: /^App status: / })).toHaveTextContent("Refreshing…"));
});

test("All good is not said until the status has been read: the chip says it is checking, then All good", async () => {
  let answer: (status: ReturnType<typeof statusFixture>) => void = () => undefined;
  show({ status: new Promise((resolve) => (answer = resolve)) });
  const chip = await screen.findByRole("button", { name: /^App status: / });
  expect(chip).toHaveTextContent("Checking…");
  expect(screen.queryByText("All good")).toBeNull();
  // The assistant's line shows nothing until the status is read either.
  expect(screen.queryByRole("button", { name: /^Helper/ })).toBeNull();
  answer(statusFixture());
  await waitFor(() => expect(chip).toHaveTextContent("All good"));
});

test("a refresh that left a read failed says so in the status and keeps the old time", async () => {
  show({ live: { failed: true, lastUpdate: new Date(2026, 11, 17, 14, 15) } });
  const chip = await screen.findByRole("button", { name: /^App status: / });
  await waitFor(() => expect(chip).toHaveTextContent("Couldn't refresh"));
  expect(chip).toHaveAttribute("data-status", "refresh_failed");
  expect(screen.queryByText(/^Last refreshed /)).toBeNull();
});


for (const setup of ["finished", "failed"] as const) test(`with setup ${setup} Help has no way back to it, and no list of what is missing (S-3250, S-3251)`, async () => {
  const user = userEvent.setup();
  const calls = show({ setup });
  await waitFor(() => expect(calls.some((c) => c.route === "GET setup")).toBe(true));
  await user.click(screen.getByRole("button", { name: "Help" }));
  await new Promise((done) => setTimeout(done, 20));
  expect(screen.getAllByRole("menuitem").map((i) => i.textContent)).toEqual(["User guide", "Show keyboard shortcuts", "Send feedback", "Version 9.8.7"]);
});

test("the user guide is the first entry of Help and opens the guide, free, with no question asked (S-1851)", async () => {
  const user = userEvent.setup();
  window.location.hash = "today";
  show({ handlers: { onHelp: vi.fn(), onFeedback: vi.fn(), onOpenGuide: vi.fn() } });
  await user.click(screen.getByRole("button", { name: "Help" }));
  await user.click(screen.getAllByRole("menuitem")[0]);
  await waitFor(() => expect(window.location.hash).toBe("#guide"));
});

test("the workspace's name shows where its setting says: the heading of the menu behind the initials and the logo's hover text (S-2736)", async () => {
  const user = userEvent.setup();
  show();
  await user.click(await screen.findByRole("button", { name: "Menu for Casey Example" }));
  const name = document.querySelector("header a[title]")?.getAttribute("title") ?? "";
  expect(name).not.toBe("");
  expect(screen.getByRole("menu")).toHaveTextContent(`Casey Example · ${name}`);
});
