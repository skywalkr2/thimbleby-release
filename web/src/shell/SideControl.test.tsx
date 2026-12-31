import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { useSideCounts } from "../lib/side-counts";
import { setSideChoice, stored, type SideChoice } from "../lib/sides";
import { fakeApi, findSideControl, pickSide, renderApp, sideChoices, type Routes } from "../test-utils";
import { openSideControl, SideControl } from "./SideControl";

// The one "Filter by side" control in the header (design 6.32, 7.1; S-1655). The names are made up here.
const PERSONAL = "PRJ-personal";
const SHOP = "PRJ-shop";
const CLUB = "PRJ-club";
const LONG = "The Northern Valley Community Gardening and Seed Library Cooperative Association";

const business = (sides: { project: string; name: string }[], over: { unassigned?: boolean } = {}): Routes => ({
  "GET setup/business": () => ({ business: sides.length > 0, name: sides[0]?.name ?? null, personal: PERSONAL, sides: sides.map((s) => ({ ...s, kind: "business" })), ...over }),
});
const twoSides = business([
  { project: SHOP, name: "Shop" },
  { project: CLUB, name: "Club" },
]);
const view = (id: string, name: string, side: string): S["WorkViewView"] => ({ id, name, label: name, side, side_name: "", projects: [] });

function show(routes: Routes, ui: React.ReactNode = <SideControl />) {
  fakeApi({ "GET views": () => [], "GET projects": () => [], ...routes });
  return renderApp(ui);
}

beforeEach(() => {
  window.localStorage.clear();
  setSideChoice("all");
  window.localStorage.clear();
});

test("a person with nothing beside Personal has no Filter by side, whatever this browser remembered", async () => {
  window.localStorage.setItem("cockpit:side-filter", PERSONAL);
  show(business([]));
  await waitFor(() => expect(document.querySelector("[data-side-pending]")).toBeNull());
  // Give the sides' answer time to arrive: still no control.
  await act(async () => undefined);
  expect(screen.queryByRole("button", { name: /^Filter by side/ })).toBeNull();
});

test("the control names itself and the side picked in words, and its list is headed Choose a side, with All, Personal and each side in order", async () => {
  const user = userEvent.setup();
  show(twoSides);
  const button = await findSideControl();
  expect(button).toHaveAccessibleName("Filter by side: All");
  expect(button).toHaveTextContent("Filter by side");
  expect(button).toHaveTextContent("All");
  expect(await sideChoices(user)).toEqual(["All", "Personal", "Shop", "Club"]);
  await user.click(button);
  const dialog = await screen.findByRole("dialog", { name: "Choose a side" });
  expect(within(dialog).getByRole("heading", { name: "Choose a side" })).toBeInTheDocument();
  expect(within(dialog).getByText("Applies to every screen.")).toBeInTheDocument();
  // The pick is a checked radio, never a color alone.
  expect(within(dialog).getByRole("radio", { name: "All" })).toBeChecked();
  expect(within(dialog).getByRole("radio", { name: "Shop" })).not.toBeChecked();
});

test("a pick applies at once to the one shared choice, the button names it with its dot, and Done closes the list back to the button", async () => {
  const user = userEvent.setup();
  show(twoSides);
  const button = await findSideControl();
  await user.click(button);
  await user.click(await screen.findByRole("radio", { name: "Club" }));
  // Applied before the list closes: the shared choice every screen reads.
  expect(stored()).toBe(CLUB);
  expect(screen.getByRole("radio", { name: "Club" })).toBeChecked();
  await user.click(screen.getByRole("button", { name: "Done" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(await findSideControl()).toHaveAccessibleName("Filter by side: Club");
  expect((await findSideControl()).querySelector('[data-mark="side"]')).not.toBeNull();
  await waitFor(() => expect(button).toHaveFocus());
});

test("from the keyboard: Enter opens the list on the choice in force, arrows pick, and Escape closes it back on the button", async () => {
  const user = userEvent.setup();
  setSideChoice(SHOP);
  show(twoSides);
  const button = await findSideControl();
  act(() => button.focus());
  await user.keyboard("{Enter}");
  const shop = await screen.findByRole("radio", { name: "Shop" });
  await waitFor(() => expect(shop).toHaveFocus());
  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("radio", { name: "Club" })).toHaveFocus();
  expect(screen.getByRole("radio", { name: "Club" })).toBeChecked();
  expect(stored()).toBe(CLUB);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await waitFor(() => expect(button).toHaveFocus());
  expect(button).toHaveAccessibleName("Filter by side: Club");
});

test("each side's views follow it a step in, named with their side, and Not assigned is offered when a connection serves no side", async () => {
  const user = userEvent.setup();
  show({ ...business([{ project: SHOP, name: "Shop" }], { unassigned: true }), "GET views": () => [view("V-1", "Orders", SHOP)] });
  expect(await sideChoices(user)).toEqual(["All", "Personal", "Shop", "Orders", "Not assigned"]);
  await user.click(await findSideControl());
  expect(screen.getByRole("radio", { name: "Shop: Orders" }).closest("label")).toHaveAttribute("data-side-option", "view:V-1");
  await user.click(screen.getByRole("radio", { name: "Shop: Orders" }));
  await user.click(screen.getByRole("button", { name: "Done" }));
  expect(await findSideControl()).toHaveAccessibleName("Filter by side: Shop: Orders");
  await pickSide(user, "Not assigned");
  expect(stored()).toBe("unassigned");
  expect(await findSideControl()).toHaveAccessibleName("Filter by side: Not assigned");
});

function Counting(props: { counts: Record<string, number> }) {
  useSideCounts((choice: SideChoice) => props.counts[choice] ?? 0);
  return null;
}

/** A screen that counts, which a button takes away (as when another screen, which counts nothing, opens). */
function CountingScreen(props: { counts: Record<string, number> }) {
  const [on, setOn] = useState(true);
  return (
    <>
      {on && <Counting counts={props.counts} />}
      <button type="button" onClick={() => setOn(false)}>
        Leave the screen
      </button>
    </>
  );
}

test("each choice says how many wait under it on the screen showing, in words for a screen reader, and none when the screen counts nothing", async () => {
  const user = userEvent.setup();
  show(
    twoSides,
    <>
      <SideControl />
      <CountingScreen counts={{ all: 12, [PERSONAL]: 0, [SHOP]: 3, [CLUB]: 9 }} />
    </>,
  );
  await user.click(await findSideControl());
  expect(await screen.findByRole("radio", { name: "All, 12 waiting" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Shop, 3 waiting" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Club, 9 waiting" })).toBeInTheDocument();
  // A choice with nothing waiting has no number.
  expect(screen.getByRole("radio", { name: "Personal" })).toBeInTheDocument();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  // The screen goes: the numbers go with it.
  await user.click(screen.getByRole("button", { name: "Leave the screen" }));
  await user.click(await findSideControl());
  expect(await screen.findByRole("radio", { name: "All" })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: "Shop" })).toBeInTheDocument();
});

test("a long side name is whole on hover, in the button's own name and in the list", async () => {
  const user = userEvent.setup();
  setSideChoice(SHOP);
  show(business([{ project: SHOP, name: LONG }]));
  const button = await findSideControl();
  expect(button).toHaveAccessibleName(`Filter by side: ${LONG}`);
  expect(button.querySelector("[data-side-current]")).toHaveTextContent(LONG);
  // Where the box is too narrow for it the name is cut on screen, so the whole of it is on hover.
  expect(button.closest("[data-side-control]")).toHaveAttribute("title", LONG);
  expect(await sideChoices(user)).toContain(LONG);
});

test("another part of a screen can open the list (the Schedule's +N more beside its key to the sides' colors)", async () => {
  show(twoSides);
  await findSideControl();
  act(() => void openSideControl());
  expect(await screen.findByRole("dialog", { name: "Choose a side" })).toBeInTheDocument();
});

test("the control holds its place, and names no pick, until the views are read, so a remembered view never changes under a click", async () => {
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => (release = resolve));
  setSideChoice("view:V-1");
  show({ ...twoSides, "GET views": async () => { await held; return [view("V-1", "Orders", SHOP)]; } });
  await waitFor(() => expect(document.querySelector("[data-side-pending]")).not.toBeNull());
  expect(screen.queryByRole("button", { name: /^Filter by side/ })).toBeNull();
  release();
  expect(await findSideControl()).toHaveAccessibleName("Filter by side: Shop: Orders");
  expect(document.querySelector("[data-side-pending]")).toBeNull();
});
