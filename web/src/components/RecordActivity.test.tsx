import "@testing-library/jest-dom/vitest";
import { screen } from "@testing-library/react";
import type { S } from "../lib/api";
import { fakeApi, renderApp } from "../test-utils";
import { RecordActivity } from "./RecordActivity";

// A screen reader is never told "0 items are open here" (UI/UX review S10): a to-do's own page holds the to-do, and a page with
// nothing open says nothing of a count.

const page = (over: Partial<S["RecordPageView"]> = {}) =>
  ({ kind: "action", id: "ACT-1", name: "Tidy the style sheet", open_actions: [], open_questions: [], completed_actions: [], earlier_occurrences: [], activity: [], facts: [], ...over }) as unknown as S["RecordPageView"];

const count = () => document.querySelector(".sr");

test("a to-do's own page says no count of items open", async () => {
  fakeApi({});
  renderApp(<RecordActivity page={page()} self />);
  expect(screen.queryByText(/items? (is|are) open here/)).toBeNull();
  expect(count()).toBeNull();
});

test("a page with nothing open says no count either", () => {
  fakeApi({});
  renderApp(<RecordActivity page={page()} />);
  expect(screen.queryByText(/items? (is|are) open here/)).toBeNull();
});

test("a change names every field it changed, in one entry", () => {
  fakeApi({});
  const change = (fields: string[], at: string) => ({ at, kind: "action", id: "ACT-1", name: "Tidy the style sheet", op: "record.edit#0", fields, actor: "pm", by_assistant: false });
  renderApp(<RecordActivity page={page({ activity: [change(["owners", "due"], "2026-10-12T09:00:20Z"), change(["text"], "2026-10-12T09:00:05Z")] as never })} self />);
  expect(screen.getByText(/changed who does it and the due date on/i)).toBeInTheDocument();
  expect(document.querySelectorAll("[data-activity] li")).toHaveLength(2);
});

test("a question to someone is one they were asked only once it was sent; until then it was written and waits for the person to send (S-2673)", () => {
  fakeApi({});
  const question = (id: string, title: string, unsent: "waits" | null) => ({ id, title, to: "PER-2", to_name: "Casey Moor", status: unsent ? "open" : "sent", unsent });
  const made = (id: string, name: string, unsent: "waits" | null) => ({ at: "2026-10-12T09:00:20Z", kind: "question", id, name, op: "question.add#0", fields: [], made: "added", actor: "assistant", by_assistant: true, unsent });
  renderApp(
    <RecordActivity
      page={page({
        kind: "person",
        name: "Casey Moor",
        open_questions: [question("Q-1", "Which paper?", "waits"), question("Q-2", "Which color?", null)] as never,
        activity: [made("Q-1", "Which paper?", "waits"), made("Q-2", "Which color?", null)] as never,
      })}
    />,
  );
  const row = (title: string) => screen.getByRole("link", { name: title }).closest("li")!;
  expect(row("Which paper?")).toHaveTextContent("for Casey Moor, waits in Follow-ups for you to send");
  expect(row("Which color?")).toHaveTextContent("asked of Casey Moor");
  const history = [...document.querySelectorAll("[data-activity] li")].map((li) => li.textContent);
  expect(history.find((h) => h!.includes("Which paper?"))).toContain("Helper wrote the question Which paper?");
  expect(history.find((h) => h!.includes("Which color?"))).toContain("Helper asked Which color?");
});

const said = (over: Partial<S["ActivityEntry"]>) => {
  const entry = { at: "2026-10-12T09:00:20Z", kind: "person", id: "PER-2", name: "Casey Moor", op: "record.edit#0", fields: [], actor: "assistant", by_assistant: true, ...over };
  const { container, unmount } = renderApp(<RecordActivity page={page({ kind: "person", activity: [entry] as never })} show={["activity"]} />);
  const line = container.querySelector("[data-activity-entry]")!;
  expect(line.querySelector("strong")!.textContent).toBe(entry.name);
  // The time is no part of the sentence.
  const text = line.textContent!.replace(/\s*\d{1,2}:\d{2}.*$/, "");
  unmount();
  return text;
};

test("what was made from mail the person sent says the assistant made it from their email (S-2838)", () => {
  fakeApi({});
  expect(said({ kind: "action", name: "Book the hall", op: "action.add#0", made: "added", from_yours: "email" })).toBe("Helper added Book the hall from your email");
  expect(said({ kind: "action", name: "Book the hall", op: "action.news#0", fields: ["news"] })).toBe("Helper added the latest news to Book the hall");
});

test("a side and a contact detail are said in everyday words, alone and together with what else changed (S-2838)", () => {
  fakeApi({});
  const on = { did: "put_on" as const, side: "Personal", many: false };
  const off = { did: "taken_off" as const, side: "Work", many: false };
  const email = { did: "added" as const, what: "email" as const, many: false };
  expect(said({ details: [on] })).toBe("Helper put Casey Moor on Personal");
  expect(said({ details: [off] })).toBe("Helper took Casey Moor off Work");
  expect(said({ details: [on, off] })).toBe("Helper moved Casey Moor from Work to Personal");
  expect(said({ details: [email], actor: "pm", by_assistant: false })).toBe("You added an email address for Casey Moor");
  expect(said({ details: [email, on], fields: ["role"] })).toBe("Helper added an email address and changed the role for Casey Moor, and put them on Personal");
  expect(said({ fields: ["memberships", "how_to_reach"] })).toBe("Helper changed their part on each side and the contact details on Casey Moor");
  // An add-on's own field has no words of the app's: its name is never shown.
  expect(said({ fields: ["crate_code"] })).toBe("Helper changed the details on Casey Moor");
});
