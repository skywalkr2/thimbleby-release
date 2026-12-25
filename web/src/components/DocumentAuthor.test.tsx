import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, Refuse, renderApp } from "../test-utils";
import { DocumentAuthorAnswers, KeptDocuments } from "./DocumentAuthor";
import { DecisionRow } from "./FollowUps";

const QUESTION = {
  id: "Q-1",
  title: 'Did you write "plan.docx", saved by "Quillon Marsh"?',
  options: [
    { id: "mine", name: "I wrote it" },
    { id: "theirs", name: "Someone else did" },
  ],
};

const kept = (over: Partial<S["DocumentAuthorView"]>): S["DocumentAuthorView"] => ({ id: "DAUT-1", name: "", files: [], mine: true, answered_at: "2030-03-04T09:00:00+00:00", ...over });

const routes = (calls: ReturnType<typeof fakeApi>) => calls.filter((c) => c.route.startsWith("POST")).map((c) => c.route);

test.each([
  ["I wrote it", "mine", 0, "Kept: you wrote it."],
  ["I wrote it", "mine", 2, "Kept: you wrote it. 2 changes that were waiting went in."],
  ["Someone else did", "theirs", 0, "Kept: someone else wrote it."],
])("%s is the answer at one press, says what went in, and can be undone", async (label, who, letIn, message) => {
  const user = userEvent.setup();
  const calls = fakeApi({
    [`POST documents/answer/Q-1/${who}`]: () => ({ question: "Q-1", let_in: letIn }),
    "POST documents/answer/Q-1/undo": () => ({ ok: "Q-1" }),
  });
  renderApp(<DocumentAuthorAnswers question={QUESTION} />);
  expect(screen.queryByRole("textbox")).toBeNull();
  await user.click(screen.getByRole("button", { name: label }));
  expect(await screen.findByText(message)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(routes(calls)).toEqual([`POST documents/answer/Q-1/${who}`, "POST documents/answer/Q-1/undo"]));
});

test("the question's row on Today shows its two answers and no box to type in", () => {
  fakeApi({});
  const question = { ...QUESTION, kind: "decision", status: "open", about: "document_author", text: "The file doesn't say who wrote it.", links: [], origin: null } as unknown as S["FollowupQuestion"];
  renderApp(<DecisionRow question={question} reveal={0} />);
  expect(within(screen.getByRole("group", { name: QUESTION.title })).getAllByRole("button").map((b) => b.textContent)).toEqual(["I wrote it", "Someone else did"]);
  expect(screen.queryByRole("textbox")).toBeNull();
});

test("an answer the server refuses is said, never shown as kept", async () => {
  const user = userEvent.setup();
  fakeApi({ "POST documents/answer/Q-1/mine": () => new Refuse(409, "That question was answered already.") });
  renderApp(<DocumentAuthorAnswers question={QUESTION} />);
  await user.click(screen.getByRole("button", { name: "I wrote it" }));
  expect(await screen.findByText(/That question was answered already\./)).toBeInTheDocument();
  expect(screen.queryByText("Kept: you wrote it.")).toBeNull();
});

test("Knowledge lists each answer in plain words, and Remove takes one away with Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET knowledge/documents": () => [
      kept({ name: "Quillon Marsh" }),
      kept({ id: "DAUT-2", name: "Office Templates", mine: false }),
      kept({ id: "DAUT-3", files: ["plan.pdf"] }),
      kept({ id: "DAUT-4", files: ["a.pdf", "b.pdf", "c.pdf"], mine: false }),
    ],
    "POST knowledge/documents/DAUT-1/remove": () => ({ ok: "DAUT-1" }),
    "POST knowledge/documents/DAUT-1/put-back": () => ({ ok: "DAUT-1" }),
  });
  const acted = vi.fn();
  renderApp(<KeptDocuments onActed={acted} />);
  expect(await screen.findByRole("heading", { name: "Who wrote your documents" })).toBeInTheDocument();
  for (const said of [
    "You wrote earlier files saved by \u201cQuillon Marsh\u201d",
    "Files saved by \u201cOffice Templates\u201d are someone else's",
    "You wrote \u201cplan.pdf\u201d",
    "Someone else wrote \u201ca.pdf\u201d and 2 more files",
  ])
    expect(screen.getByText(said)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Remove: You wrote earlier files saved by \u201cQuillon Marsh\u201d" }));
  expect(await screen.findByText("Removed. You will be asked again.")).toBeInTheDocument();
  expect(acted).toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(routes(calls)).toEqual(["POST knowledge/documents/DAUT-1/remove", "POST knowledge/documents/DAUT-1/put-back"]));
});

test("with nothing answered yet, Knowledge says nothing about documents", async () => {
  const calls = fakeApi({ "GET knowledge/documents": () => [] });
  renderApp(<KeptDocuments onActed={() => {}} />);
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(screen.queryByRole("heading")).toBeNull();
});
