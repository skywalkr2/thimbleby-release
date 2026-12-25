import "@testing-library/jest-dom/vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { setSideChoice } from "../lib/sides";
import { project } from "../lib/records-fixtures";
import { Sidebar } from "../shell/Sidebar";
import { fakeApi, findSideControl, renderApp, sideChoices } from "../test-utils";
import { SideControl } from "../shell/SideControl";

// Long names of sides (design 6.32, 7.1): the header's "Filter by side" names the pick whole and lists every side by its full
// name with a dot of its own color (the key to the sides' colors on the screens); the menu holds no side at all, neither a dot nor
// a letter, with its labels or as the icon rail. Names are made up here.
const PERSONAL = "PRJ-personal";
const SIDES = [
  { project: "PRJ-a", kind: "job", name: "Harborview Community Support Partnership Incorporated" },
  { project: "PRJ-b", kind: "business", name: "Harbor Light Candle Works and Garden Supply Cooperative" },
  { project: "PRJ-c", kind: "business", name: "Northfield Mobile Bicycle Repair and Neighborhood Delivery Service" },
  { project: "PRJ-d", kind: "business", name: "Lantern Row Studio" },
];

const routes = () => ({
  "GET setup/business": () => ({ business: true, name: SIDES[0].name, personal: PERSONAL, sides: SIDES, chosen: null }),
  "GET projects": () => [project(PERSONAL, "Personal"), ...SIDES.map((s) => project(s.project, s.name))],
  "GET views": () => [],
  "GET waiting": () => ({ changed: { total: 0, sides: [] }, followups: { total: 0, sides: [] }, open: { total: 0, sides: [] }, handled: { total: 0, sides: [] } }),
  "GET panels": () => [],
  "GET today/queue": () => [],
  "GET plugin-today": () => [],
  "GET changes": () => [],
  "GET followups": () => [],
  "GET stages/requests": () => [],
  "GET stages/records": () => [],
  "GET stages/ready": () => [],
});

beforeEach(() => vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined })));
afterEach(() => {
  vi.unstubAllGlobals();
  document.documentElement.removeAttribute("data-narrow");
  window.localStorage.clear();
  setSideChoice("all");
});

test("Filter by side lists every side by its full name, each with a dot of its own colour, never the same one twice", async () => {
  const user = userEvent.setup();
  fakeApi(routes());
  renderApp(<SideControl />);
  expect(await sideChoices(user)).toEqual(["All", "Personal", ...SIDES.map((s) => s.name)]);
  await user.click(await findSideControl());
  const list = await screen.findByRole("radiogroup", { name: "Choose a side" });
  const marks = within(list)
    .getAllByRole("radio")
    .map((r) => r.closest("label")?.querySelector('[data-mark="side"]')?.getAttribute("data-color") ?? "")
    .filter(Boolean);
  // Personal and the four sides each have their own colour; the name stands beside it, so a colour is never the only sign.
  expect(marks).toHaveLength(5);
  expect(new Set(marks).size).toBe(5);
  await user.click(within(list).getByRole("radio", { name: SIDES[2].name }));
  await user.click(screen.getByRole("button", { name: "Done" }));
  expect(await findSideControl()).toHaveAccessibleName(`Filter by side: ${SIDES[2].name}`);
});

test.each([
  ["with its labels", true],
  ["as the icon rail", false],
])("the menu %s holds no side: no side's dot, no letter in a circle, and no group of sides", async (_how, expanded) => {
  fakeApi(routes());
  renderApp(<Sidebar current="today" expanded={expanded} onToggle={() => undefined} />);
  const nav = await screen.findByRole("navigation");
  await screen.findByRole("link", { name: "Projects" });
  expect(nav.querySelector('[data-mark="side"], [data-initial], [data-side-entry]')).toBeNull();
  for (const s of [...SIDES.map((x) => x.name), "Personal"]) expect(within(nav).queryByRole("link", { name: new RegExp(s) })).toBeNull();
  expect(within(nav).queryByRole("group", { name: "Your sides" })).toBeNull();
});
