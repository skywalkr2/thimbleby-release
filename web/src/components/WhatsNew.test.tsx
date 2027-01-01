// What's new after an upgrade (S-3233): the page opens by itself once as Today opens, never over anything else, and is there again from
// Help and from Today's line. The versions and highlights are made up.
import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { requestHandIn } from "../lib/open-hand-in";
import { Refuse, fakeApi, rcFixture, renderApp, setupView, type Routes } from "../test-utils";
import { App } from "../App";

const PAGE = "https" + "://example.com/releases/v0.4.0";
const NEWEST: S["WhatsNewRelease"] = {
  version: "0.4.0",
  date: null,
  highlights: [
    { title: "Lists are quicker", words: "They open at once.", picture: null },
    { title: "A new view", words: "It shows a month.", picture: { file: "whats-new/month.png", shows: "A month of meetings" } },
  ],
};
const EARLIER: S["WhatsNewRelease"] = { version: "0.2.0", date: "2026-11-01", highlights: [{ title: "The first one", words: "It does a thing.", picture: null }] };

const line = (kind: S["QueueLineView"]["kind"], extra: Partial<S["QueueLineView"]> = {}) => ({ key: kind, kind, group: "review", count: 1, names: [], actions: [], sides: [], ...extra }) as unknown as S["QueueLineView"];
const updated = line("updated", { key: "updated:0.4.0", subject: "0.4.0", state: "highlights", names: ["Lists are quicker", "A new view"] });

/** The app on Today after an upgrade: what hasn't been seen is `show` until it is told that it has. */
function upgraded(over: Routes = {}, show: S["WhatsNewRelease"][] = [NEWEST], lines: S["QueueLineView"][] = []) {
  let left = show;
  const calls = fakeApi({
    "GET panels": () => [],
    "GET asks": () => [],
    "GET setup": () => setupView([]),
    "GET whats-new": () => ({ show: left, all: [NEWEST, EARLIER], page: PAGE }),
    "GET today/queue": () => [...lines, ...(left.length ? [updated] : [])],
    "POST whats-new/seen": () => {
      left = [];
      return { ok: "seen" };
    },
    ...over,
  });
  window.location.hash = "#today";
  return { ...renderApp(<App rc={rcFixture()} />), seen: () => calls.filter((c) => c.route === "POST whats-new/seen").length };
}

const page = () => screen.queryByRole("dialog", { name: "Thimbleby 0.4.0" });
const row = (hidden = false) => screen.findByRole("region", { name: "Updated", hidden });
/** The line stands on Today, and the page has had the time to open beside it. */
async function onlyTheLine(under = false): Promise<HTMLElement> {
  const found = await row(under);
  await act(async () => void (await new Promise((done) => setTimeout(done, 50))));
  expect(page()).toBeNull();
  return found;
}

/** Today's lines on a slow computer: none is known until `answer` is called. */
function slowQueue() {
  let answer: () => void = () => undefined;
  const ready = new Promise<void>((resolve) => (answer = resolve));
  return { answer, route: { "GET today/queue": () => ready.then(() => [updated]) } as Routes };
}

test("as Today opens after an upgrade the page opens by itself once, with the cursor on the version's name, and Escape closes it", async () => {
  const user = userEvent.setup();
  const { seen, unmount } = upgraded();
  const dialog = await screen.findByRole("dialog", { name: "Thimbleby 0.4.0" });
  await waitFor(() => expect(within(dialog).getByRole("heading", { name: "Thimbleby 0.4.0" })).toHaveFocus());
  expect(dialog).toHaveTextContent("What's new");
  expect(within(dialog).getAllByRole("listitem").map((x) => x.textContent)).toEqual(["Lists are quickerThey open at once.", "A new viewIt shows a month."]);
  expect(within(dialog).getByRole("img", { name: "A month of meetings" })).toHaveAttribute("src", "whats-new/month.png");
  expect(within(dialog).getByRole("link", { name: "All the changes, example.com, opens in a new tab" })).toHaveAttribute("href", PAGE);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(page()).toBeNull());
  // What the page showed is on no line of Today, and the cursor is at the top of Today.
  await waitFor(() => expect(screen.queryByRole("region", { name: "Updated" })).toBeNull());
  await waitFor(() => expect(document.querySelector("main h1")).toHaveFocus());
  expect(seen()).toBe(1);
  unmount();
});

test("each version skipped has its own part, newest first, and one button closes the page", async () => {
  const user = userEvent.setup();
  upgraded({}, [NEWEST, EARLIER]);
  const dialog = await screen.findByRole("dialog", { name: "Thimbleby 0.4.0" });
  const part = within(dialog).getByRole("region", { name: /Thimbleby 0.2.0/ });
  expect(part).toHaveTextContent("November 1, 2026");
  expect(within(part).getByRole("heading", { name: "The first one" })).toBeInTheDocument();
  expect(within(dialog).getAllByRole("button")).toHaveLength(1);
  await user.click(within(dialog).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(page()).toBeNull());
});

test("with nothing new no page opens, and Help has every version, newest first", async () => {
  const user = userEvent.setup();
  const { seen } = upgraded({}, []);
  const help = await screen.findByRole("button", { name: "Help" });
  await waitFor(async () => {
    if (!screen.queryByRole("menu")) await user.click(help);
    expect(screen.getByRole("menuitem", { name: "What's new" })).toBeInTheDocument();
  });
  expect(page()).toBeNull();
  await user.click(screen.getByRole("menuitem", { name: "What's new" }));
  const dialog = await screen.findByRole("dialog", { name: "Thimbleby 0.4.0" });
  expect(within(dialog).getByRole("region", { name: /Thimbleby 0.2.0/ })).toBeInTheDocument();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(help).toHaveFocus());
  expect(seen()).toBe(0);
});

test("an app with no highlights at all, as a hosted one, has no What's new in Help", async () => {
  const user = userEvent.setup();
  upgraded({ "GET whats-new": () => ({ show: [], all: [], page: null }), "GET today/queue": () => [] });
  await user.click(await screen.findByRole("button", { name: "Help" }));
  expect(screen.getByRole("menuitem", { name: "Send feedback" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "What's new" })).toBeNull();
});

test("a warning on Today keeps the page closed: the line stays, and its What's new opens the page in the app", async () => {
  const user = userEvent.setup();
  const { seen } = upgraded({}, [NEWEST], [line("offline", { group: "risk" })]);
  const found = await onlyTheLine();
  expect(seen()).toBe(0);
  expect(found).toHaveTextContent("Lists are quicker");
  expect(within(found).queryByRole("link")).toBeNull();
  await user.click(within(found).getByRole("button", { name: "What's new in 0.4.0" }));
  await screen.findByRole("dialog", { name: "Thimbleby 0.4.0" });
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("region", { name: "Updated" })).toBeNull());
  expect(seen()).toBe(1);
});

test("a backup that fails is a warning, and the offer of a newer version is not", async () => {
  const { unmount } = upgraded({}, [NEWEST], [line("backup", { group: "risk", state: "failed" })]);
  await onlyTheLine();
  unmount();
  upgraded({}, [NEWEST], [line("update", { group: "decide", subject: "0.5.0" })]);
  await screen.findByRole("dialog", { name: "Thimbleby 0.4.0" });
});

test("during setup the page stays closed", async () => {
  upgraded({ "GET setup": () => ({ ...setupView([]), walkthrough: { ...setupView([]).walkthrough, open: true } }) });
  await onlyTheLine();
});

test("while something is handed in the page stays closed, then and after", async () => {
  const user = userEvent.setup();
  const slow = slowQueue();
  upgraded(slow.route);
  await screen.findByRole("button", { name: "Help" });
  act(() => requestHandIn());
  const sheet = await screen.findByRole("dialog");
  await act(async () => slow.answer());
  await onlyTheLine(true);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(sheet).not.toBeInTheDocument());
  await onlyTheLine();
});

test("once the person has pressed something the page waits for the next time Today opens", async () => {
  const user = userEvent.setup();
  const slow = slowQueue();
  upgraded(slow.route);
  await screen.findByRole("button", { name: "Help" });
  await user.click(document.getElementById("main")!);
  await act(async () => slow.answer());
  await onlyTheLine();
  act(() => void (window.location.hash = "#records/files"));
  await waitFor(() => expect(screen.queryByRole("region", { name: "Updated" })).toBeNull());
  act(() => void (window.location.hash = "#today"));
  await screen.findByRole("dialog", { name: "Thimbleby 0.4.0" });
});

test("the page stays closed when what is new can't be read; its line reads it again, and says so when that fails too", async () => {
  const user = userEvent.setup();
  let works = false;
  upgraded({ "GET whats-new": () => (works ? { show: [NEWEST], all: [NEWEST], page: PAGE } : new Refuse(500, "The list can't be read.")) });
  const found = await onlyTheLine();
  const toasts = () => document.querySelector<HTMLElement>("[data-toast-region]")?.textContent ?? "";
  expect(toasts()).toBe("");
  await user.click(within(found).getByRole("button", { name: "What's new in 0.4.0" }));
  await waitFor(() => expect(toasts()).not.toBe(""));
  works = true;
  await user.click(within(found).getByRole("button", { name: "What's new in 0.4.0" }));
  await screen.findByRole("dialog", { name: "Thimbleby 0.4.0" });
});

test("when it can't be kept that the page was seen, it still shows, with no message, and the line stays", async () => {
  const user = userEvent.setup();
  upgraded({ "POST whats-new/seen": () => new Refuse(500, "no") });
  await screen.findByRole("dialog", { name: "Thimbleby 0.4.0" });
  await user.keyboard("{Escape}");
  await waitFor(() => expect(page()).toBeNull());
  expect(await row()).toBeInTheDocument();
  const toasts = document.querySelector<HTMLElement>("[data-toast-region]");
  expect(toasts?.textContent ?? "").toBe("");
});
