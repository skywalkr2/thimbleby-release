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

// One list (design 7.7): the lines are drawn in the engine's order, whatever their group, and each row keeps its type as a label.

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

test("Today draws one list in the engine's order, every row keeps its type, and a decision names the work that waits on it", async () => {
  const clash = line("clash", { key: "clash:1", group: "risk", text: "Standup", other: "Review", state: "overlap", due: "2026-10-19", at: "2026-10-19T10:00:00+00:00" });
  const noon = { ...decision(1), needed_by: "2026-10-19T12:00", blocks: [{ action: "A-1", text: "Reply to the printer" }] };
  const undated = { ...decision(2), text: "Pick the cover finish?" };
  const look = line("review", { key: "review:1", group: "review", count: 2, subject: "Notes to look over" });
  show([clash, noon, undated, look]);
  await screen.findByText(noon.text as string);
  const rows = Array.from(document.querySelectorAll("[data-queue-line]"));
  expect(rows.map((row) => row.getAttribute("data-queue-line"))).toEqual(["clash", "decision", "decision", "review"]);
  // One list, no section per group.
  expect(document.querySelectorAll("[data-queue-list]").length).toBe(1);
  expect(document.querySelector("[data-queue-group]")).toBeNull();
  expect(rows.map((row) => row.querySelector("[data-row-type]")?.textContent)).toEqual(["At risk", "Decide", "Decide", "Look over"]);
  // An undated line is ranked by a sort fallback only: its row says nothing about a day.
  expect(within(rows[2] as HTMLElement).queryByText(/due|today|needed by/i)).toBeNull();
  const decided = rows[1] as HTMLElement;
  expect(within(decided).getByText(/needed by/)).toBeInTheDocument();
  expect(within(decided).getByText(/Reply to the printer awaits this decision\./)).toBeInTheDocument();
});

test("a stopped line names the time-bound work it holds up, and with none known it names nothing and shows no day", async () => {
  const stuck = line("stuck", { key: "stuck", group: "decide", waiting_since: "2026-10-19T07:00:00Z", blocks: [{ action: "ACT-1", text: "Send the proofs", due: "2026-10-19T09:15:00+00:00" }] });
  const restart = line("restart", { key: "restart", group: "decide", count: 2 });
  show([stuck, restart]);
  expect(await screen.findByText(/Send the proofs can't go ahead until this is fixed\./)).toBeInTheDocument();
  const bare = (await screen.findAllByText(/restart/i)).map((el) => el.textContent ?? "").join(" ");
  expect(bare).not.toMatch(/due today|today/i);
  expect(screen.getAllByText(/can't go ahead/)).toHaveLength(1);
});
