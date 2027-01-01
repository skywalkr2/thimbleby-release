import type { S } from "./api";
import { DANGER, TINT, tablesOf, toHtml, toTsv, type TableWords } from "./followup-table";

/** Made-up addresses are built from this, so no address is written out whole. */
const WEB = "https" + "://";

const words: TableWords = {
  project: "Project",
  action: "To-do",
  question: "Question",
  due: "Due",
  asked: "First asked",
  link: "Link",
  update: "Your update",
  answer: "Your answer",
  notSent: "Not sent yet",
  noLink: "—",
  overdue: (d) => `${d} · overdue`,
  side: (name) => `${name}: not in a project`,
  due_day: (iso) => `D(${iso})`,
  asked_day: (iso) => `A(${iso})`,
};

const action = (id: string, text: string, due: string | null, extra: Partial<S["FollowupAction"]> = {}): S["FollowupAction"] => ({
  id,
  text,
  due,
  project_name: "Book",
  links: [],
  told: null, to_send: true,
  told_days: null,
  followed_up: null,
  on_hold: null,
  chase_due: false, chases: 0,
  origin: null,
  ...extra,
});
const question = (id: string, title: string, sent: string | null, extra: Partial<S["FollowupQuestion"]> = {}): S["FollowupQuestion"] => ({
  id,
  title,
  text: "",
  links: [],
  kind: "question",
  status: "open",
  project_name: "Book",
  sent,
  waiting_days: null,
  chase_due: false, chases: 0,
  about: null,
  options: [],
  ...extra,
});
/** An item with its words as they go out: its own, unless the test gives others. */
const out = <T extends { project_name?: string | null; side_name?: string | null; links?: S["Link"][]; outgoing?: S["FollowupOutgoing"] | null }>(item: T, text: string): T => ({
  ...item,
  outgoing: item.outgoing ?? { text, project_name: item.project_name ?? "", side_name: item.side_name ?? null, links: item.links ?? [] },
});
const section = (actions: S["FollowupAction"][], questions: S["FollowupQuestion"][]): S["FollowupSection"] => ({
  person: "PER-2",
  name: "Robin Sample",
  is_pm: false,
  questions: questions.map((q) => out(q, q.title)),
  actions: actions.map((a) => out(a, a.text)),
  message: "",
  to_send: actions.length + questions.length,
});

const TODAY = "2026-10-16";

test("actions go by due date with the overdue first and undated last; questions by first asked with not sent yet last", () => {
  const found = tablesOf(
    section(
      [action("A3", "No date", null), action("A2", "Later", "2026-10-23"), action("A1", "Late", "2026-10-14")],
      [question("Q2", "New one", null), question("Q1", "Old one", "2026-10-10")],
    ),
    words,
    TODAY,
  );
  expect(found.map((t) => t.kind)).toEqual(["actions", "questions"]);
  expect(found[0].columns).toEqual(["Project", "To-do", "Due", "Link", "Your update"]);
  expect(found[1].columns).toEqual(["Project", "Question", "First asked", "Link", "Your answer"]);
  expect(found[0].rows.map((r) => r[1].text)).toEqual(["Late", "Later", "No date"]);
  expect(found[0].rows.map((r) => r[2].text)).toEqual(["D(2026-10-14) · overdue", "D(2026-10-23)", ""]);
  expect(found[0].rows[0][2].overdue).toBe(true);
  expect(found[0].rows[1][2].overdue).toBe(false);
  expect(found[1].rows.map((r) => [r[1].text, r[2].text])).toEqual([
    ["Old one", "A(2026-10-10)"],
    ["New one", "Not sent yet"],
  ]);
});

test("only what the message holds is in the tables: told actions and sent questions are left out, and an empty kind has no table", () => {
  const found = tablesOf(section([action("A1", "Told", "2026-10-20", { told: "2026-10-01", to_send: false })], [question("Q1", "Sent", "2026-10-01", { status: "sent" })]), words, TODAY);
  expect(found).toEqual([]);
});

test("an item filed on a side and in no project names the side as not in a project, never as a project", () => {
  const found = tablesOf(
    section([action("A1", "One", null, { project_name: "", side_name: "Orchard Press" })], [question("Q1", "Which?", "2026-10-10", { project_name: "", side_name: "Orchard Press" })]),
    words,
    TODAY,
  );
  expect(found[0].rows[0][0].text).toBe("Orchard Press: not in a project");
  expect(found[1].rows[0][0].text).toBe("Orchard Press: not in a project");
});

test("the project is on every row and the fill-in column is last, widest, tinted in the HTML and holds nothing", () => {
  const found = tablesOf(section([action("A1", "One", null), action("A2", "Two", null, { project_name: "Other" })], []), words, TODAY);
  expect(found[0].rows.map((r) => r[0].text)).toEqual(["Book", "Other"]);
  expect(found[0].fill).toBe(4);
  expect(found[0].rows.every((r) => r[4].text === "")).toBe(true);
  const html = toHtml(found, words);
  expect(html).toContain(`background:${TINT};width:38%;">Your update</th>`);
  expect(html.match(new RegExp(`background:${TINT};width:38%;"></td>`, "g"))).toHaveLength(2);
  // No title row, no caption, no instructions and no merged cells.
  expect(html).not.toMatch(/caption|colspan|rowspan|<h\d/);
});

test("overdue is in words and in a danger colour in the HTML; a page is its name there and its full address for a spreadsheet", () => {
  const links = [{ label: "Book page", url: `${WEB}example.com/book` }];
  const found = tablesOf(section([action("A1", "Late", "2026-10-14", { links }), action("A2", "Plain", "2026-10-30")], [question("Q1", "Asked", "2026-10-10", { links })]), words, TODAY);
  const html = toHtml(found, words);
  expect(html).toContain(`color:${DANGER};font-weight:bold;">D(2026-10-14) · overdue</td>`);
  expect(html).toContain(`<a href="${WEB}example.com/book">Book page</a>`);
  expect(html).toContain("<td");
  const sheet = toTsv(found, words);
  expect(sheet.split("\n")[0]).toBe("Project\tTo-do\tDue\tLink\tYour update");
  expect(sheet).toContain(`Book\tLate\tD(2026-10-14) · overdue\t${WEB}example.com/book\t`);
  expect(sheet).toContain("Book\tPlain\tD(2026-10-30)\t—\t");
  expect(sheet).not.toContain("Book page");
  // Two tables are told apart by a blank line, and every row ends with the empty fill-in cell.
  expect(sheet.split("\n\n")).toHaveLength(2);
  expect(sheet.split("\n").filter((l) => l && !l.startsWith("Project")).every((l) => l.endsWith("\t"))).toBe(true);
});

test("a link that isn't a web address is never made one, and text with tabs or line breaks stays in its cell", () => {
  const found = tablesOf(section([action("A1", "Line one\nLine\ttwo <b>", null, { links: [{ label: "Odd", url: "javascript:alert(1)" }], project_name: "A & B" })], []), words, TODAY);
  const html = toHtml(found, words);
  expect(html).not.toContain("javascript:");
  expect(html).toContain("Odd");
  expect(html).toContain("A &amp; B");
  expect(html).toContain("Line one\nLine\ttwo &lt;b&gt;");
  const sheet = toTsv(found, words);
  expect(sheet).toContain("A & B\tLine one Line two <b>\t\t—\t");
});

describe("a person with only their own life", () => {
  it("has tables with no column for where an item is filed, and the fill-in column still last", () => {
    const own: TableWords = { ...words, project: null };
    const tables = tablesOf(section([action("A1", "Call the plumber", "2026-10-30", { side_name: "Personal", project_name: "" })], [question("Q1", "Which week?", "2026-10-20")]), own, "2026-10-29");
    expect(tables.map((t) => t.columns)).toEqual([
      ["To-do", "Due", "Link", "Your update"],
      ["Question", "First asked", "Link", "Your answer"],
    ]);
    for (const table of tables) {
      expect(table.fill).toBe(table.columns.length - 1);
      for (const row of table.rows) expect(row).toHaveLength(table.columns.length);
    }
    const text = toTsv(tables, own) + toHtml(tables, own);
    expect(text).not.toMatch(/not in a project|Project/);
  });
});

test("the tables hold the words that go out, never the item's own, which may hold a code", () => {
  const kept = { text: "Set the alarm with 4471", project_name: "Studio 4471", links: [{ label: "Door 4471", url: `${WEB}files.example.com/4471` }] };
  const outgoing = { text: "Set the alarm with [left out]", project_name: "Studio [left out]", links: [{ label: "Door [left out]", url: "[left out]" }] };
  const tables = tablesOf(section([action("A1", kept.text, null, { ...kept, outgoing })], [question("Q1", "Is it still 4471?", null, { ...kept, outgoing: { ...outgoing, text: "Is it still [left out]?" } })]), words, TODAY);
  const copied = toHtml(tables, words) + toTsv(tables, words);
  expect(copied).not.toContain("4471");
  expect(copied).toContain("Set the alarm with [left out]");
  expect(copied).toContain("Is it still [left out]?");
  // One filed on a side alone says the side's name as it goes out, and none when there is none to go out.
  const aside = { text: "Lock up", project_name: "", links: [] };
  const filed = (side_name?: string) => toTsv(tablesOf(section([action("A3", "Lock up", null, { side_name: "Shop 4471", outgoing: { ...aside, side_name } })], []), words, TODAY), words);
  expect(filed("Shop [left out]")).toContain(words.side("Shop [left out]"));
  expect(filed()).not.toContain("4471");
  // An item the message doesn't hold is in no table either.
  expect(tablesOf({ ...section([], []), actions: [action("A2", "Set it to 4471", null)] }, words, TODAY)).toEqual([]);
});
