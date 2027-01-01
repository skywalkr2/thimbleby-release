// The questions about people on Today (S-2094, design 7.7): one or two are plain rows; from three they stand under one row that says
// how many there are and opens them in place. Nothing is hidden from a count, a link, a side filter or an Undo by it.
import "@testing-library/jest-dom/vitest";
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { sendKeyTo } from "../lib/keys";
import { RestartProvider } from "../lib/restart";
import { reveal } from "../lib/reveal";
import { setSideChoice } from "../lib/sides";
import { fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

type Line = S["QueueLineView"];

const line = (kind: Line["kind"], over: Partial<Line>): Line => ({ key: kind, group: "decide", kind, count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over });
const asks = (n: number, over: Partial<Line> = {}) => line("whose", { key: `whose:who:${n}`, state: "new", subject: `Sender ${n}`, text: "Send the form back", ...over });
const pair = (n: number) => line("same_person", { key: `same:${n}`, state: "name", subject: `Entry ${n}`, other: `entry ${n}`, text: `Entry ${n}` });
const decision = (n: number) => line("decision", { key: `question:Q-${n}`, text: `Decision ${n}?`, question: `Q-${n}` });
const many = (n: number) => Array.from({ length: n }, (_, i) => asks(i + 1));

const SIDES: S["SideView"][] = [
  { project: "PRJ-a", kind: "business", name: "Hale Upholstery", removable: false, filed: 0 },
  { project: "PRJ-b", kind: "job", name: "Harbor Books", removable: false, filed: 0 },
];

function show(lines: Line[] | (() => Line[]), extra: Routes = {}) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const calls = fakeApi({
    "GET today/queue": () => (typeof lines === "function" ? lines() : lines),
    "GET changes": () => [],
    "GET followups": () => [],
    "GET plugin-today": () => [],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/todo": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET watch": () => [],
    "GET projects": () => [],
    "GET people": () => [],
    "GET status": () => statusFixture({}, { assistant: { last_run_at: "2026-10-20T08:00:00Z" } }),
    "GET runtime-config": () => ({ instance: null }),
    ...extra,
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={vi.fn()} />
    </RestartProvider>,
  );
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
  setSideChoice("all");
});

const fold = () => document.querySelector<HTMLElement>('[data-row-fold="questions"]');
const drawn = () => [...document.querySelectorAll<HTMLElement>("[data-queue-line]")].map((row) => row.dataset.lineKey);
const rowOf = (key: string) => document.querySelector<HTMLElement>(`[data-line-key="${key}"]`)!;
const words = (n: number) => (n === 1 ? "1 question about who people are and where they belong" : `${n} questions about who people are and where they belong`);

test("one or two questions about people are plain rows", async () => {
  show([asks(1), pair(1)]);
  await screen.findByText("Which side is Sender 1 on?");
  expect(drawn()).toEqual(["whose:who:1", "same:1"]);
  expect(fold()).toBeNull();
});

test("from three they are one closed row with how many there are, and a press opens each as a row of its own in place", async () => {
  const user = userEvent.setup();
  show([decision(1), asks(1), decision(2), asks(2), pair(1)]);
  await screen.findByText(words(3));
  expect(drawn()).toEqual(["question:Q-1", "question:Q-2"]);
  // It hides none of them from Today's own number.
  expect(document.querySelector("h1")!.parentElement!.textContent).toMatch(/\b5 things/);
  const button = within(fold()!).getByRole("button", { name: "Show all" });
  expect(button).toHaveAttribute("aria-expanded", "false");
  await user.click(button);
  // Together where the first of them stands, in the order they came; the others stay rows of their own.
  expect(drawn()).toEqual(["question:Q-1", "whose:who:1", "whose:who:2", "same:1", "question:Q-2"]);
  expect(within(screen.getByRole("list", { name: words(3) })).getAllByRole("listitem")).toHaveLength(3);
  await user.click(within(fold()!).getByRole("button", { name: "Hide" }));
  expect(drawn()).toEqual(["question:Q-1", "question:Q-2"]);
});

test("the group stays together while a question's menu is open, opened and used with the keyboard alone (S-2520)", async () => {
  const user = userEvent.setup();
  let lines = many(3);
  show(() => lines, {
    "POST suggestions/not-now": (body) => {
      lines = lines.filter((l) => l.key !== (body as { key: string }).key);
      return { signal: "SIG-1", until: "2026-10-29T00:00:00+00:00" };
    },
  });
  const all = await screen.findByRole("button", { name: "Show all" });
  act(() => all.focus());
  await user.keyboard("{Enter}");
  for (const [n, left] of [[1, 2], [2, 1]] as const) {
    act(() => within(rowOf(`whose:who:${n}`)).getByRole("button", { name: /More|menu/i }).focus());
    await user.keyboard("{Enter}");
    await screen.findByRole("menuitem", { name: "Not now" });
    await user.keyboard("{End}");
    while (document.activeElement?.textContent !== "Not now") await user.keyboard("{ArrowUp}");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(rowOf(`whose:who:${n}`)).toBeNull());
    expect(await screen.findByText(words(left))).toBeInTheDocument();
  }
});

test("the group stays open through the answers to its last question, the number goes down, and Undo brings one back into it", async () => {
  const user = userEvent.setup();
  let lines = [...many(3), decision(1)];
  let back: Line[] = [];
  show(() => lines, {
    "POST suggestions/not-now": (body) => {
      back = lines;
      lines = lines.filter((l) => l.key !== (body as { key: string }).key);
      return { signal: "SIG-1", until: "2026-10-29T00:00:00+00:00" };
    },
    "POST suggestions/not-now/SIG-1/undo": () => {
      lines = back;
      return { ok: "SIG-1" };
    },
  });
  await user.click(await screen.findByRole("button", { name: "Show all" }));
  const putOff = async (key: string) => {
    await user.click(within(rowOf(key)).getByRole("button", { name: /More|menu/i }));
    await user.click(await screen.findByRole("menuitem", { name: "Not now" }));
    await waitFor(() => expect(rowOf(key)).toBeNull());
  };
  await putOff("whose:who:1");
  expect(await screen.findByText(words(2))).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  expect(await screen.findByText(words(3))).toBeInTheDocument();
  expect(rowOf("whose:who:1")).toBeInTheDocument();
  for (const [n, left] of [[1, 2], [2, 1]] as const) {
    await putOff(`whose:who:${n}`);
    expect(await screen.findByText(words(left))).toBeInTheDocument();
    expect(rowOf("whose:who:3")).toBeInTheDocument();
  }
  await putOff("whose:who:3");
  expect(fold()).toBeNull();
  expect(drawn()).toEqual(["question:Q-1"]);
});

test("opened, it is still open when the page is loaded again in the same tab, and once none is left the next ones come closed", async () => {
  const user = userEvent.setup();
  show(many(4));
  await user.click(await screen.findByRole("button", { name: "Show all" }));
  // A reload takes the page away without the screen closing first, so what the tab keeps is still there.
  const kept = { ...window.sessionStorage };
  cleanup();
  for (const [key, value] of Object.entries(kept)) window.sessionStorage.setItem(key, value);
  show(many(4));
  expect(await screen.findByText("Which side is Sender 4 on?")).toBeInTheDocument();
  cleanup();
  show([decision(1)]);
  await screen.findByText("Decision 1?");
  cleanup();
  show(many(4));
  await screen.findByText(words(4));
  expect(drawn()).toEqual([]);
});

test("Today opens with the group closed, also when it was left open on the way to another screen (S-3240)", async () => {
  const user = userEvent.setup();
  show(many(4));
  await user.click(await screen.findByRole("button", { name: "Show all" }));
  expect(drawn()).toHaveLength(4);
  cleanup(); // another screen
  show(many(4));
  await screen.findByText(words(4));
  expect(drawn()).toEqual([]);
});

test("a link to a question in the closed group opens the group and the question", async () => {
  show([decision(1), ...many(4)], { "GET whose": () => ({ sides: [], questions: [] }) });
  await screen.findByText(words(4));
  await act(async () => void expect(reveal("line", "whose:who:3")).toBe(true));
  await waitFor(() => expect(rowOf("whose:who:3")).toBeInTheDocument());
  expect(drawn()).toHaveLength(5);
});

test("under one side's filter the group counts that side's questions only", async () => {
  const own = many(3).map((l) => ({ ...l, side: SIDES[0].project, side_name: SIDES[0].name }));
  const all = [...own, ...[4, 5].map((n) => asks(n, { side: SIDES[1].project, side_name: SIDES[1].name }))];
  setSideChoice(SIDES[0].project);
  show(all, { [`GET today/queue?side=${SIDES[0].project}`]: () => own, "GET setup/business": () => ({ business: true, name: SIDES[0].name, personal: "PRJ-personal", sides: SIDES, chosen: null }) });
  expect(await screen.findByText(words(3))).toBeInTheDocument();
});

test("the question that follows an answer stands in the open group in its place, never behind Show new", async () => {
  const user = userEvent.setup();
  const who = asks(9, { key: "whose:who:wren", state: "who", subject: "Wren Aldous" });
  let lines = [asks(1), who, asks(2)];
  show(() => lines, {
    "GET whose": () => ({ sides: [], questions: [{ key: "who:wren", about: "who", name: "Wren Aldous", address: "wren@quarry.example.com", person: null, person_name: null, forged: false, items: [{ kind: "action", id: "A-1", text: "Send the form back" }], candidates: [], pick: false }] }),
    "POST whose/answer": () => {
      lines = [asks(1), asks(2), asks(9, { key: "whose:side:P-1", state: "side", subject: "Wren Aldous", replaces: ["whose:who:wren"] })];
      return { changeset: "CS-1", count: 0, side: null, person_name: "Wren Aldous" };
    },
  });
  await user.click(await screen.findByRole("button", { name: "Show all" }));
  await user.click(within(rowOf("whose:who:wren")).getByRole("button", { name: "Answer" }));
  await user.click(await screen.findByRole("button", { name: "Add them" }));
  expect(await screen.findByText("Which side is Wren Aldous on?")).toBeInTheDocument();
  expect(drawn()).toEqual(["whose:who:1", "whose:side:P-1", "whose:who:2"]);
  expect(screen.getByText(words(3))).toBeInTheDocument();
});

test("on a heavy day the group is one row of its own, and opened it shows every question, none behind Show more", async () => {
  show([...many(24), ...Array.from({ length: 8 }, (_, n) => decision(n))]);
  await screen.findByText(words(24));
  expect(drawn()).toHaveLength(5);
  expect(screen.getByRole("button", { name: "Show 3 more" })).toBeInTheDocument();
  // Enter on the row, as the keyboard loop sends it.
  await act(async () => sendKeyTo(fold()!, "toggle"));
  expect(drawn()).toHaveLength(5 + 24);
  expect(screen.getByRole("button", { name: "Show 3 more" })).toBeInTheDocument();
});

test("the closed group carries the screen's one filled button when a question is the first decision", async () => {
  const user = userEvent.setup();
  show([...many(3), decision(1)]);
  await screen.findByText(words(3));
  const filled = () => [...document.querySelectorAll<HTMLElement>('[data-weight="filled"]')].map((b) => b.textContent);
  expect(filled()).toEqual(["Show all"]);
  await user.click(screen.getByRole("button", { name: "Show all" }));
  expect(filled()).toEqual(["Answer"]);
});
