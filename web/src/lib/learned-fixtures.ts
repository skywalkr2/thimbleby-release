// Records for the tests of the learning screens: something learned, a line under a card, a project and a person.
import type { S } from "./api";

export function learnedEntry(over: Partial<S["KnowledgeView"]> = {}): S["KnowledgeView"] {
  return {
    id: "LES-1",
    kind: "lesson",
    version: 3,
    text: "Interior files go to the editor before the printer.",
    status: "active",
    learned_from: "assistant",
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
  return { signal: "SIG-1", kind: "sent_back", changeset: "CS-1", refs: ["CS-1"], state: "learned", entry: learnedEntry(), ...over };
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
