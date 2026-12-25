import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { person, project } from "../lib/records-fixtures";
import { fakeApi, renderApp } from "../test-utils";
import { RecordPage } from "./RecordPage";

// A to-do's page changes its day and its owner where they are said, with Undo, and sends only the part that changed (S-1391).

const ID = "ACT-6";
const STORED = "Send the headcount by 2026-11-04.";

const open: S["OpenActionView"] = {
  id: ID,
  version: 5,
  text: STORED,
  state: "open",
  owners: [{ person: "PER-1", name: "Robin Sample" }],
  due: "2026-11-04",
  project: "PRJ-1",
  project_name: "Harbor",
  parent_name: null,
  notes: null,
  since: "2026-10-01",
  on_hold: null,
  blocker: null,
  duplicate: null,
  origin: null,
  untouched_days: null,
  owner_question: null,
  to_send: false,
};

const KIND_FIELDS = ["text", "owners", "due", "status", "reply_owed", "reported_by", "due_words", "due_check", "source", "evidence", "basis"].map((name) => ({
  name,
  description: "",
  type: name === "owners" ? "other" : name === "due" ? "date" : "text",
  required: false,
  editable: true,
}));

function serve() {
  return fakeApi({
    "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }),
    [`GET record?kind=action&id=${ID}`]: () => ({
      kind: "action",
      id: ID,
      version: 5,
      fields: { id: ID, text: STORED, status: "open", due: "2026-11-04", owners: [{ person: "PER-1" }], project: "PRJ-1", source: "SRC-2", reply_owed: false },
      long_text: [],
    }),
    "GET kinds/action": () => ({ kind: "action", fields: KIND_FIELDS }),
    [`GET record-pages/${ID}?kind=action`]: () => ({ kind: "action", id: ID, version: 5, name: STORED, details: [], open_actions: [], open_questions: [], completed_actions: [], facts: [], fact_source: null, activity: [] }),
    "GET open-items": () => ({ actions: [open], questions: [], stale_days: 21 }),
    "GET people": () => [person("PER-1", "Robin Sample"), person("PER-2", "Sam Other")],
    "GET projects": () => [project("PRJ-1", "Harbor")],
    "GET settings": () => ({ fingerprint: "fp", items: [] }),
    "GET lists": () => [],
    "GET organizations": () => [],
    [`GET plugin-actions?kind=action&id=${ID}`]: () => [],
    [`GET task-kinds?kind=action&id=${ID}`]: () => [],
    "POST records/edit": () => ({ changeset: "CS-1" }),
  });
}


test("the day is changed where it is said: one box, saved when a whole day is read, with Undo, sending only the day", async () => {
  const user = userEvent.setup();
  const calls = serve();
  renderApp(<RecordPage kind="action" id={ID} onBack={() => {}} />);
  await user.click(await screen.findByRole("button", { name: /^Change the day of / }));
  expect(screen.queryByRole("dialog")).toBeNull();
  const due = await screen.findByLabelText(/^Change the day of /);
  await user.clear(due);
  await user.type(due, "2026-11-09");
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")).toBeDefined());
  expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({ kind: "action", id: ID, fields: { due: "2026-11-09", due_words: null, due_check: false }, read_version: 5 });
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/CS-1/undo")).toBeDefined());
});

test("the owner is changed where it is said, sending only the owners, with Undo", async () => {
  const user = userEvent.setup();
  const calls = serve();
  renderApp(<RecordPage kind="action" id={ID} onBack={() => {}} />);
  await user.click(await screen.findByRole("button", { name: /^Change who does / }));
  await user.click(await screen.findByRole("combobox", { name: /^Change who does / }));
  await user.click(await screen.findByRole("option", { name: "Sam Other" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")).toBeDefined());
  expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({ kind: "action", id: ID, fields: { owners: [{ person: "PER-2" }] }, read_version: 5 });
  expect(await screen.findByRole("button", { name: "Undo" })).toBeInTheDocument();
});
