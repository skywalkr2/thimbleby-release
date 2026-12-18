import "@testing-library/jest-dom/vitest";
import { screen, within } from "@testing-library/react";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { project } from "../lib/records-fixtures";
import { RestartProvider } from "../lib/restart";
import { setSideChoice } from "../lib/sides";
import { forgetLine } from "../lib/today";
import { fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

// Steady page (design 7.7): an account that is not being read is the first line at risk and counts among the things that need
// the person; the gaps in setup are the last group, "Finish setting up", with how far setup is in its header, and are not counted;
// on a heavy day each group shows its first lines and a button for the rest, and the page ends with the count of open to-dos.

type Line = S["QueueLineView"];


const line = (kind: Line["kind"], over: Partial<Line> = {}): Line => ({ key: `${kind}:1`, group: "decide", kind, count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over });
const decision = (n: number, group: Line["group"] = "decide"): Line => line("decision", { key: `question:Q-${group}-${n}`, group, text: `Question ${group} ${n}?`, question: `Q-${group}-${n}`, });

const SIDE: S["SideView"] = { project: "PRJ-harbor", kind: "business", name: "Harborview", removable: false, filed: 0 };
const OTHER: S["SideView"] = { project: "PRJ-lantern", kind: "job", name: "Lantern Row", removable: false, filed: 0 };


function show(lines: Line[] | (() => Line[]), extra: Routes = {}) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const sides = [SIDE, OTHER];
  const onView = vi.fn();
  const onOpenGuide = vi.fn();
  fakeApi({
    "GET today/queue": () => (typeof lines === "function" ? lines() : lines),
    "GET changes": () => [],
    "GET followups": () => [],
    "GET plugin-today": () => [],
    "GET acts": () => ({ acts: [], next: null }),
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/todo": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET watch": () => [],
    "GET sign-ins": () => [{ name: "pack/account", label: "Example mail", status: "expired", ready: true, several: false, accounts: [], callback: "http://127.0.0.1/api/sign-ins/callback", allows: [] }],
    "GET status": () => statusFixture({}, { assistant: { last_run_at: "2026-10-20T08:00:00Z" } }),
    "GET runtime-config": () => ({ instance: null }),
    "GET setup/business": () => ({ business: true, name: SIDE.name, personal: "PRJ-personal", sides, chosen: null }),
    "GET projects": () => [project("PRJ-personal", "Personal"), ...sides.map((s) => project(s.project, s.name))],
    "GET views": () => [],
    "GET waiting": () => ({ changed: { total: 0, new: 0 }, handled: { total: 0, new: 0 }, followups: { total: 0, new: 0 }, open: { total: 0, new: 0 } }),
    ...extra,
  });
  const app = renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={onView} onAddSource={vi.fn()} onOpenGuide={onOpenGuide} onOpenRecord={vi.fn()} shortcuts={{ next: "j", previous: "k" }} />
    </RestartProvider>,
  );
  return { onView, onOpenGuide, client: app.client };
}


beforeEach(() => {
  window.localStorage.clear();
  setSideChoice("all");
});
afterEach(() => {
  vi.unstubAllGlobals();
  forgetLine();
});

// A 2 "Keep the page steady": new background results wait below the active item; focus and typing stay across an inbox update.
test("a result that arrives in the background does not move the row the person is on, and it waits below that row", async () => {
  const first = decision(1);
  const second = decision(2);
  let lines: Line[] = [first, second];
  const { client } = show(() => lines);
  const row = await screen.findByText(first.text as string);
  const button = within(row.closest("[data-queue-line]") as HTMLElement).getByRole("button", { name: "Answer" });
  button.focus();
  expect(document.activeElement).toBe(button);
  // A newer, more urgent decision arrives with an inbox update.
  const arrived = line("decision", { key: "question:Q-new", text: "Arrived while you were here?", question: "Q-new", since: "2000-01-01T00:00:00Z" });
  lines = [arrived, first, second];
  await client.invalidateQueries({ queryKey: ["today", "queue"] });
  // The new line waits behind a note; the row the person is on stays where it is, with focus on it.
  expect(await screen.findByText("1 new line")).toBeInTheDocument();
  expect(screen.queryByText("Arrived while you were here?")).toBeNull();
  expect(document.activeElement).toBe(button);
  expect(screen.getByText(first.text as string)).toBeInTheDocument();
});
