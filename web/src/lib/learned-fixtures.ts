// Records for the tests of the learning screens: something learned, a line under a card, a project and a person.
import type { S } from "./api";

export function learnedEntry(over: Partial<S["KnowledgeView"]> = {}): S["KnowledgeView"] {
  return {
    id: "LES-1",
    kind: "lesson",
    version: 3,
    text: "Interior files go to the editor before the printer.",
    status: "active",
    learned_from: "assistant", quotes_you: false,
    trust: "trusted",
    learned_at: "2026-10-09T14:00:00Z",
    applies_to: { task_kinds: ["notes"], projects: ["PRJ-1"], scope: "projects" },
    evidence: { quote: "go to the editor first", signal: "SIG-1" },
    activated: "correction",
    id_patterns: [],
    used: 0,
    given: 0,
    handling: false,
    messages: 0,
    ...over,
  };
}

export function learnedLine(over: Partial<S["LearnedLine"]> = {}): S["LearnedLine"] {
  return { signal: "SIG-1", kind: "sent_back", changeset: "CS-1", refs: ["CS-1"], state: "learned", entry: learnedEntry(), earlier: false, still_changed: false, ...over };
}

/** One step of what a correction did: the date of the to-do it is about was moved. */
export function opOf(index: number, over: Partial<S["OpView"]> = {}): S["OpView"] {
  return { index, op: "action.move", status: "applied", title: "Send the sponsor letters", record: { kind: "action", id: "ACT-1" }, meta: { owners: [], due: "2026-10-16" }, ...over } as S["OpView"];
}

/** What came of a correction of the to-do ACT-1: it moved its date. */
export function told(over: Partial<S["CorrectionTold"]> = {}): S["CorrectionTold"] {
  return { id: "REQ-1", about: { kind: "action", id: "ACT-1" }, said: "It goes out a week later", pasted: false, at: "2026-10-09T14:00:00Z", request: "REQ-1", state: "changed", changeset: "CS-4", ops: [opOf(0)], asks: [], ...over };
}

export function project(id: string, name: string, extra: Partial<S["ProjectView"]> = {}): S["ProjectView"] {
  return {
    id,
    version: 1,
    no_end: false,
    side: false,
    name,
    group: null,
    language: "en-US",
    language_own: false,
    role: "run",
    completed: false,
    open_actions: 0,
    open_questions: 0,
    overdue_actions: 0,
    status_disagrees: false,
    target_passed: false,
    owner: null,
    owner_name: null,
    phase: null,
    spent_usd: 0,
    status: null,
    summary: null,
    target: null,
    ...extra,
  };
}

export function person(id: string, name: string): S["PersonView"] {
  return { id, version: 1, name, aliases: [], is_pm: false, open_items: 0, waiting_on_them: 0, role: null, status: "active", track_only: false };
}
