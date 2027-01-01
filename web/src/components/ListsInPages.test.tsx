// Every list that grows with use comes in pages (design 7.5): one screen after another is given more rows than a page holds and walked
// from its first page to its last. Each row is on one page and in its place, and a page never holds more than the setting says.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import type { S } from "../lib/api";
import { addDays, todayOn } from "../lib/dates";
import { org, person, project } from "../lib/records-fixtures";
import { revealOrKeep } from "../lib/reveal";
import { fakeSettings, settingItem } from "../lib/settings-fixtures";
import { besidePane, fakeApi, renderApp, type Routes } from "../test-utils";
import { Files } from "./Files";
import { FollowUps } from "./FollowUps";
import { Handled } from "./Handled";
import { HandledFiled } from "./HandledFiled";
import { AssistantCloses } from "./HandledClosed";
import { Knowledge } from "./Knowledge";
import { Notes } from "./Notes";
import { OpenItems } from "./OpenItems";
import { People } from "./People";
import { Projects } from "./Projects";
import { WhatChanged } from "./WhatChanged";

const PAGE = 5;
const HELD = 12;
const numbers = Array.from({ length: HELD }, (_, i) => String(i + 1).padStart(2, "0"));
const many = <T,>(make: (n: string, at: number) => T): T[] => numbers.map(make);
const names = numbers.map((n) => `Row ${n}`);

const AT = "2026-10-09T14:00:00Z";
const today = todayOn(new Date());

beforeEach(() => {
  besidePane();
  window.localStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

/** What the page shows of the made-up rows, in order, each once however often its name is said in the row. */
function rowsIn(part: HTMLElement): string[] {
  const found: string[] = part.textContent?.match(/Row \d\d/g) ?? [];
  return found.filter((name, i) => found.indexOf(name) === i);
}

/** Walks the list whose foot is named, from its first page to its last, and back one. */
async function walk(list: string) {
  const user = userEvent.setup();
  const foot = await screen.findByRole("navigation", { name: `Pages of ${list}` });
  const part = () => foot.previousElementSibling as HTMLElement;
  expect(part()).toHaveAttribute("data-paged");
  const seen: string[] = [];
  for (const [page, rows] of [[1, 5], [2, 5], [3, 2]]) {
    expect(within(foot).getByText(`Page ${page} of 3`)).toBeInTheDocument();
    await waitFor(() => expect(rowsIn(part())).toHaveLength(rows));
    seen.push(...rowsIn(part()));
    if (page < 3) await user.click(within(foot).getByRole("button", { name: "Next page" }));
  }
  expect(seen).toEqual(names);
  expect(within(foot).getByRole("button", { name: "Next page" })).toBeDisabled();
  await user.click(within(foot).getByRole("button", { name: "Previous page" }));
  await waitFor(() => expect(rowsIn(part())).toEqual(names.slice(5, 10)));
}

function open(screenOf: ReactNode, routes: Routes) {
  fakeApi({
    "GET projects": () => [],
    "GET people": () => [],
    "GET organizations": () => [],
    "GET teams": () => [],
    "GET plugin-actions": () => [],
    "GET notes": () => [],
    "GET followups": () => [],
    "GET acts": () => [],
    "GET questions/dropped": () => [],
    ...routes,
  });
  renderApp(screenOf, {}, { listRows: PAGE });
}

test("Files comes in pages", async () => {
  open(<Files />, {
    "GET files": () =>
      many((n) => ({ id: `FILE-${n}`, version: 1, name: `Row ${n}`, media_type: "text/plain", size: 1, file_kind: "attachment", kind_label: "Attachment", project: null, meta: {}, origin: "upload", replaces: null, added_at: AT, data_level: "internal" }) as S["FileView"]),
  });
  await walk("Files");
});

test("Notes comes in pages, and the count under it is of every note", async () => {
  open(<Notes />, { "GET notes": () => many((n) => ({ id: `N-${n}`, text: `Row ${n}`, project: null, project_name: null, side_name: null, created_at: AT, trust: "trusted" }) as S["NoteView"]) });
  await walk("Notes");
  expect(screen.getByText("12 notes")).toBeInTheDocument();
});

test("People comes in pages", async () => {
  open(<People />, { "GET people": () => many((n) => person(`P-${n}`, `Row ${n}`)) });
  await walk("People");
});

test("Companies and organizations come in pages of their own, apart from the people above them", async () => {
  open(<People />, { "GET people": () => [person("P-1", "Ana Person")], "GET organizations": () => many((n) => org(`ORG-${n}`, `Row ${n}`)) });
  await walk("Organizations");
});

test("Teams comes in pages of its own", async () => {
  open(<People />, { "GET people": () => [person("P-1", "Ana Person")], "GET teams": () => many((n) => ({ id: `T-${n}`, name: `Row ${n}`, people: [] })) });
  await walk("Teams");
});

test("Projects comes in pages, and its group's count is of every project", async () => {
  open(<Projects />, { "GET projects": () => many((n) => project(`PRJ-${n}`, `Row ${n}`)), "GET unfiled": () => ({ count: 0, items: [] }) });
  await walk("Projects");
  expect(screen.getByText("12 projects")).toBeInTheDocument();
});

const question = (n: string, status: string, over: Partial<S["FollowupQuestion"]> = {}): S["FollowupQuestion"] => ({ id: `Q-${n}`, title: `Row ${n}`, text: "", links: [], kind: "question", status, sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [], ...over }) as S["FollowupQuestion"];

test("Follow-ups comes in pages, and its tab counts everything it holds", async () => {
  open(<FollowUps />, { "GET followups": () => many((n) => ({ person: `PER-${n}`, name: `Row ${n}`, is_pm: false, questions: [question(n, "open")], actions: [], message: "Hello", to_send: 1 }) as S["FollowupSection"]) });
  await walk("Follow-ups");
  expect(screen.getByRole("button", { name: /^To send/ })).toHaveTextContent("12");
});

test("a link to a person whose place in Follow-ups is on a later page opens that page, with the person chosen", async () => {
  revealOrKeep("person", "PER-09");
  open(<FollowUps />, { "GET followups": () => many((n) => ({ person: `PER-${n}`, name: `Row ${n}`, is_pm: false, questions: [question(n, "open")], actions: [], message: "Hello", to_send: 1 }) as S["FollowupSection"]) });
  expect(await screen.findByText("Page 2 of 3")).toBeInTheDocument();
  expect(await screen.findByRole("complementary")).toHaveTextContent("Row 09");
});

test("a link to a change on a later page of Changes opens that page, with the change chosen", async () => {
  revealOrKeep("request", "R-09");
  const at = (n: number) => new Date(Date.now() - n * 60_000).toISOString();
  open(<WhatChanged />, {
    "GET changes": () => many((n, i) => ({ id: `R-${n}`, version: 1, dismissed: false, stage_task: false, first_go: false, refused: false, state: "done", waiting: null, created_at: at(i), note: null, source: null, source_title: `Row ${n}`, changeset: null }) as unknown as S["ChangeItem"]),
  });
  expect(await screen.findByText("Page 2 of 3")).toBeInTheDocument();
  expect(await screen.findByRole("complementary")).toHaveTextContent("Row 09");
});

test("what was dropped from Follow-ups comes in pages", async () => {
  open(<FollowUps />, { "GET questions/dropped": () => many((n) => ({ id: `Q-${n}`, title: `Row ${n}`, text: "", to: "PER-2", to_name: "Robin Sample", reason: null, dropped_at: AT, projects: [], origin: null }) as S["DroppedQuestionView"]) });
  await userEvent.click(await screen.findByRole("button", { name: /^Dropped/ }));
  await walk("Dropped questions");
});

test("the Done tab of To-dos comes in pages", async () => {
  open(<OpenItems />, {
    "GET open-items": () => ({ actions: [], questions: [], stale_days: 21 }),
    "GET open-items/done": () => ({
      actions: many((n, at) => ({ id: `A-${n}`, version: 1, text: `Row ${n}`, closed_at: `${addDays(today, -at)}T10:00:00+00:00`, day: addDays(today, -at), closed_by: "you", done_by: [], reported_by: null, reason: null, source_kind: null, notice: null, source_by: null, source_day: null, origin: null, project: null, project_name: null, side_name: null, side: null, views: [] })),
      days: 30,
    }),
  });
  await userEvent.click(await screen.findByRole("button", { name: "Done" }));
  await walk("Done");
});

test("what the assistant did comes in pages that run through its days", async () => {
  const row = (n: string) => ({ id: n, changeset: `CS-${n}`, title: `Row ${n}`, sentence: "", source: "Inbox", source_id: "m", side: null, at: AT, done_at: AT, steps: 1, came: "in", standing: "done" }) as unknown as S["HandledWorkRow"];
  const rows = many(row);
  open(<Handled />, {
    "GET handled/work": () => ({ query: "", kept_days: 30, counts: { set_aside: 0, read: 0, work: 12 }, days: [{ day: "2026-10-11", count: 7, items: rows.slice(0, 7) }, { day: "2026-10-09", count: 5, items: rows.slice(7) }], unread: [] }),
  });
  await walk("What Helper did");
});

test("where things were filed comes in pages", async () => {
  open(<HandledFiled sideId={null} />, { "GET handled/filed": () => ({ items: many((n) => ({ kind: "action", id: `ACT-${n}`, version: 1, title: `Row ${n}`, how: "filed", at: AT, where: "The shop", side: "PRJ-2", others: [], again: false })) }) });
  await userEvent.click(await screen.findByText("Where things were filed: 12 items"));
  await walk("Where things were filed");
});

test("what was closed without being seen comes in pages", async () => {
  const closes = many((n) => ({ ref: `changeset:CS-${n}:1`, kind: "assistant", how: "closed", title: `Row ${n}`, when: AT, why: "It went out.", record: { kind: "action", id: `ACT-${n}` }, item: "action" }));
  open(<AssistantCloses />, { "GET silent-closes": () => ({ count: 12, closes, measure: { days: 28, since: AT, until: AT, total: 12, silent: 12, by_person: 0, approved: 0, rate: 1, kinds: [] } }) });
  await walk("Closed without you seeing");
});

const WORKSPACE: S["Scope"] = { scope: "workspace", task_kinds: [], records: [], filter: {}, projects: [], people: [], except: [] };
const learned = (n: string, at: number, over: Partial<S["KnowledgeView"]> = {}): S["KnowledgeView"] =>
  ({ id: `LES-${n}`, kind: "lesson", version: 1, text: `Row ${n}`, status: "active", learned_from: "person", quotes_you: true, trust: "trusted", learned_at: new Date(Date.now() - (at + 1) * 3_600_000).toISOString(), applies_to: WORKSPACE, id_patterns: [], used: 0, given: 0, messages: 0, handling: false, ...over }) as S["KnowledgeView"];
const knows = (entries: S["KnowledgeView"][], plain: string[] = []) => {
  fakeSettings([settingItem("language.known_terms", { type: "list", value: plain })], {
    "GET knowledge": () => entries,
    "GET knowledge/rules": () => [],
    "GET knowledge/rules/review": () => ({ days: 90, flagged: [], moved: 0 }),
    "GET knowledge/documents": () => [],
    "GET projects": () => [],
    "GET people": () => [],
  });
  renderApp(<Knowledge onOpenReview={() => undefined} />, {}, { listRows: PAGE });
};

test("what was learned comes in pages, and so does what is no longer used", async () => {
  knows([...many((n, at) => learned(n, at)), ...many((n, at) => learned(`R${n}`, at, { text: `Row ${n}`, status: "retired" }))]);
  await walk("What Helper follows");
  await userEvent.click(screen.getByText("Not in use"));
  await walk("Not in use");
});

test("the words that were learned come in pages, and so do the words never asked about", async () => {
  knows(
    many((n, at) => learned(n, at, { id: `GLOSS-${n}`, kind: "glossary_entry", term: `Row ${n}`, meaning: "a word", text: `Row ${n}: a word` })),
    numbers.map((n) => `Row ${n}`),
  );
  await walk("Words and what they mean");
  await walk("Words Helper never asks about");
});
