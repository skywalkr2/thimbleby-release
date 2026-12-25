import "@testing-library/jest-dom/vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach } from "vitest";
import type { S } from "../lib/api";
import { useSideCounts } from "../lib/side-counts";
import { setSideChoice, type SideChoice } from "../lib/sides";
import { useTabCounts, waitingUnder, type WaitingScreen } from "../lib/waiting";
import { SideControl } from "../shell/SideControl";
import { fakeApi, findSideControl, renderApp, type Routes } from "../test-utils";

// Each choice of the header's "Filter by side" says how many wait under it on the screen showing (design 7.1, 7.8), in words for
// a screen reader; a choice with nothing waiting has no number. The counts are the screen's: the server's count of what waits on
// it (what is on no side is already in each), or what its open tab holds.

const PERSONAL = "PRJ-personal";
const SHOP = "PRJ-shop";
const DAY = "PRJ-day";
const business: Routes = {
  "GET setup/business": () => ({
    business: true,
    name: "Example Works",
    personal: PERSONAL,
    sides: [
      { project: SHOP, kind: "business", name: "Example Works" },
      { project: DAY, kind: "job", name: "Example Studio" },
    ],
  }),
  "GET views": () => [],
};
const count = (total: number, sides: Record<string, number>): S["WaitingCount"] => ({ total, sides: Object.entries(sides).map(([side, n]) => ({ side, count: n })) });
const waiting = (followups: S["WaitingCount"]): S["WaitingCounts"] => ({ changed: count(0, {}), followups, open: count(0, {}), handled: count(0, {}) });

/** A screen that counts what waits on it by the server's answer, as Handled for you and What changed do. */
function Waiting(props: { screen: WaitingScreen }) {
  useSideCounts(useTabCounts(props.screen));
  return null;
}

/** A screen that counts what its open tab holds, as Follow-ups and To-dos do. */
function OwnCounts(props: { counts: (choice: SideChoice) => number }) {
  useSideCounts(props.counts);
  return null;
}

const open = async (user: ReturnType<typeof userEvent.setup>) => user.click(await findSideControl());

beforeEach(() => setSideChoice("all"));

test("each tab says how many wait in it, and a side with nothing waiting has no number", async () => {
  const user = userEvent.setup();
  fakeApi({ ...business, "GET waiting": () => waiting(count(5, { [PERSONAL]: 2, [SHOP]: 4, [DAY]: 0 })) });
  renderApp(
    <>
      <SideControl />
      <Waiting screen="followups" />
    </>,
  );
  await screen.findByRole("button", { name: /^Filter by side/ });
  await open(user);
  // The words are the tab's name; the figure beside it is drawn only.
  expect(await screen.findByRole("radio", { name: "All, 5 waiting" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Personal, 2 waiting" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Example Works, 4 waiting" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Example Studio" })).toBeInTheDocument();
});

test("a screen that passes nothing waiting shows the tabs as they were", async () => {
  const user = userEvent.setup();
  fakeApi({ ...business, "GET waiting": () => waiting(count(5, { [PERSONAL]: 2 })) });
  renderApp(<SideControl />);
  await open(user);
  expect(await screen.findByRole("radio", { name: "Personal" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "All" })).toBeInTheDocument();
});

test("a count under a choice is all of them under All, else that side's (none for a side the answer lacks)", () => {
  const c = count(5, { [PERSONAL]: 2, [SHOP]: 4 });
  expect(waitingUnder(c, "all")).toBe(5);
  expect(waitingUnder(c, PERSONAL)).toBe(2);
  expect(waitingUnder(c, SHOP)).toBe(4);
  expect(waitingUnder(c, DAY)).toBe(0);
  expect(waitingUnder(undefined, "all")).toBe(0);
});

test("a screen's own counts replace the screen-wide ones, so a count never contradicts the tab under it", async () => {
  // The server says 5 wait on the screen; the open tab holds 1 under Example Works and nothing under the others.
  const user = userEvent.setup();
  fakeApi({ ...business, "GET waiting": () => waiting(count(5, { [PERSONAL]: 2, [SHOP]: 4 })) });
  renderApp(
    <>
      <SideControl />
      <OwnCounts counts={(choice) => (choice === "all" || choice === SHOP ? 1 : 0)} />
    </>,
  );
  await open(user);
  expect(await screen.findByRole("radio", { name: "All, 1 waiting" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Example Works, 1 waiting" })).toBeInTheDocument();
  // An empty choice has no number, and an empty tab shows none at all.
  expect(screen.getByRole("radio", { name: "Personal" })).toBeInTheDocument();
});
