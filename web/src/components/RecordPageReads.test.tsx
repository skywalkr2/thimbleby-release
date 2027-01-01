import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import type { S } from "../lib/api";
import { day } from "../lib/dates";
import { person, project } from "../lib/records-fixtures";
import { fakeApi, renderApp } from "../test-utils";
import { RecordPage } from "./RecordPage";

// A record's page is read in words: no id while the names are still on their way, a map keyed by records said by their
// names, a to-do's own words with a date in them written as a day, and its fields called by the same plain labels as its form.

const field = (name: string, type: S["FieldView"]["type"], extra: Partial<S["FieldView"]> = {}): S["FieldView"] => ({
  name,
  description: "",
  type,
  required: false,
  editable: true,
  ...extra,
});

const page = (kind: string, id: string, name: string, details: S["RecordPageView"]["details"] = []): S["RecordPageView"] => ({
  kind,
  id,
  version: 2,
  name,
  details,
  open_actions: [],
  open_questions: [],
  completed_actions: [],
  fact_source: null,
  activity: [],
});

function serve(kind: string, id: string, fields: Record<string, unknown>, fieldViews: S["FieldView"][], shown: () => unknown, more: Record<string, () => unknown> = {}) {
  const k = encodeURIComponent(kind);
  fakeApi({
    [`GET record?kind=${k}&id=${id}`]: () => ({ kind, id, version: 3, fields: { id, ...fields }, long_text: [] }),
    [`GET kinds/${kind}`]: () => ({ kind, fields: fieldViews }),
    [`GET record-pages/${id}?kind=${k}`]: shown,
    "GET people": () => [person("PER-1", "Robin Sample"), person("PER-3", "Sam Okoro")],
    "GET projects": () => [project("PRJ-1", "Harbor")],
    "GET settings": () => ({ fingerprint: "fp", items: [] }),
    "GET lists": () => [],
    "GET organizations": () => [],
    "GET me": () => ({ person: "PER-1", full_name: "Robin Sample" }),
    [`GET plugin-actions?kind=${k}&id=${id}`]: () => [],
    [`GET task-kinds?kind=${k}&id=${id}`]: () => [],
    ...more,
  });
}

test("while a page's names are on their way it shows no id: not in its heading and not in its details", async () => {
  serve("person", "PER-3", { full_name: "Sam Okoro", org: "ORG-1", team: "TEAM-1" }, [field("full_name", "text"), field("org", "reference", { refers_to: "organization" })], () => new Promise(() => {}));
  renderApp(<RecordPage kind="person" id="PER-3" onBack={() => {}} />);
  await screen.findByRole("region", { name: "Details" });
  await waitFor(() => expect(document.querySelector("[data-skeleton]")).not.toBeNull());
  expect(document.body.textContent).not.toMatch(/\b[A-Z]{2,5}-\d+\b/);
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("");
});

test("a map keyed by records says each by its name, and an id the page can't name is not a label", async () => {
  // A project's page: a to-do's page hides the internal map, so the generic page is read through another kind.
  serve(
    "project",
    "PRJ-2",
    { name: "Send the index", told: { "PER-3": "2026-10-28", "PER-9": "2026-10-29" } },
    [field("name", "text"), field("told", "other")],
    () => page("project", "PRJ-2", "Send the index", [{ field: "told", value: "", type: "map", refs: [{ kind: "person", id: "PER-3", name: "Sam Okoro", removed: false }] }]),
  );
  renderApp(<RecordPage kind="project" id="PRJ-2" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await within(details).findByText(`Sam Okoro: ${day("2026-10-28")}`);
  expect(within(details).getByText("Who was told")).toBeInTheDocument();
  expect(details.textContent).not.toMatch(/PER[ -]\d/);
  expect(details.textContent).toContain(day("2026-10-29"));
});

test("a to-do's page writes a date in its words as a day, in the heading and the details", async () => {
  serve(
    "action",
    "ACT-2",
    { text: "Lend us the trailer on 2026-11-07", due: "2026-11-09", evidence: { quote: "Sam will lend us the trailer on 2026-11-07", source: "note" } },
    [field("text", "long_text"), field("evidence", "other")],
    () => page("action", "ACT-2", "Lend us the trailer on 2026-11-07"),
  );
  renderApp(<RecordPage kind="action" id="ACT-2" onBack={() => {}} />);
  expect(await screen.findByRole("heading", { level: 1, name: `Lend us the trailer on ${day("2026-11-07")}` })).toBeInTheDocument();
  const details = await screen.findByRole("region", { name: "Details" });
  // The to-do page's Due line writes the date as a day; its evidence quote is internal and not shown there.
  expect(details.textContent).toContain(`Due${day("2026-11-09")}`);
  expect(document.body.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
});

test("a promise's page says who it was promised to and who said it once, and the news reads without a capital after a comma", async () => {
  serve(
    "action",
    "ACT-3",
    { text: "Send the cover proofs", due: "2026-11-09", promised_to: ["PER-3"], basis: "said", said_by: "PER-3" },
    [field("text", "long_text"), field("promised_to", "other"), field("said_by", "other"), field("basis", "other")],
    () => page("action", "ACT-3", "Send the cover proofs"),
    {
        "GET promises/ACT-3": () => ({
          action: "ACT-3",
          version: 3,
          text: "Send the cover proofs",
          status: "open",
          quote: "I will send the cover proofs on Monday.",
          owners: [{ id: "PER-1", name: "Robin Sample" }],
          mine: true,
          promised_to: [{ id: "PER-3", name: "Sam Okoro" }],
          promised: true,
          due: "2026-11-09",
          due_words: null,
          due_check: false,
          basis: "said",
          said_by: "Sam Okoro",
          origin: null,
          news: [{ place: 0, on: "2026-11-02", text: "The cover proofs", delivered: true, credited: ["Robin Sample"], quote: null }],
        }),
      },
  );
  renderApp(<RecordPage kind="action" id="ACT-3" onBack={() => {}} />);
  const why = await screen.findByRole("region", { name: "Why this is here" });
  await waitFor(() => expect(why.querySelector('[data-promise="to"]')).toHaveTextContent("Sam Okoro"));
  // One "Promised to" and one "Said by" on the whole page; the basis does not repeat the speaker.
  expect(screen.getAllByText("Promised to")).toHaveLength(1);
  expect(screen.getAllByText("Said by")).toHaveLength(1);
  expect(document.querySelector('[data-promise="basis"]')?.textContent).not.toMatch(/Sam Okoro|said by/i);
  expect(document.body.textContent).not.toMatch(/delivered, [A-Z]/);
  expect(document.body.textContent).toContain("Delivered: The cover proofs.");
});
