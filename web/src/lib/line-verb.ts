// The one verb a line of Today starts with. A line whose title starts with its own verb ("Send 3 questions to Ana") has none before
// it; any other gets one ("Decide", "Check", "Look over"). It is settled here, by the kind of line and its state, and never by
// reading the words, so a line can't say two verbs and a new kind can't be drawn before its own answer is written down.
import type { S } from "./api";
import { noReset } from "./dates";

type Line = S["QueueLineView"];

/** The verbs that can stand before a title (`queue.type.<verb>` in the wording sheet). */
export type LineVerb = "decide" | "answer" | "check" | "look_over";

type Settled = LineVerb | null | ((line: Line) => LineVerb | null);

/** The held questions that ask whether something is so ("Is 'X' still open?"): the person decides. Every other asks to do one
 * thing, and starts with it ("Drop 'X'?"). */
const ASKS_WHETHER: ReadonlySet<string> = new Set(["ending", "effort", "fact_date", "organization", "sender", "project_side"]);
const STEP_ASKS_WHETHER: ReadonlySet<string> = new Set(["guests", "series_add", "series_link", "still_open", "mark_sent", "away", "away_gone", "role_run", "role_design", "role_watch", "fact", "works_for"]);
const HELD_ASKS: ReadonlySet<string> = new Set(["close", "date", "owner", "routing", "drop", "move", "part", "remind", "contradiction", "contact", "relation", "person", "typed_rule"]);

/** The verb before a held question, by what it asks. One whose title is the item's own words is the person's to decide. */
export function heldVerb(held: S["HeldAsk"] | null | undefined): LineVerb | null {
  if (!held) return "decide";
  if (held.ask === "step") return STEP_ASKS_WHETHER.has(held.step ?? "") ? "decide" : null;
  return HELD_ASKS.has(held.ask) && !ASKS_WHETHER.has(held.ask) ? null : "decide";
}

/** What a review line counted, by the kinds of thing the assistant did. */
export const REVIEW_KINDS = ["actions_added", "actions_closed", "questions", "notes", "recorded", "people", "projects", "drafts"] as const;

export function reviewParts(line: Line) {
  const kinds = REVIEW_KINDS.filter((k) => ((line.outcome ?? {})[k] ?? 0) > 0);
  const done = kinds.reduce((n, k) => n + ((line.outcome ?? {})[k] ?? 0), 0);
  const refusedOnly = done === 0 && kinds.length === 0 && ((line.outcome ?? {}).refused ?? 0) > 0 && !((line.outcome ?? {}).held ?? 0);
  return { kinds, done, refusedOnly };
}

/** Whether something in a batch waits for the person's answer: the line's title is then that ("Decide on 3 things"). */
const asks = (line: Line) => ((line.outcome ?? {}).held ?? 0) > 0;
/** Whether a review line's title is what one thing was, or what couldn't be added, rather than "Look over" and a count. */
const saysWhatWasDone = (line: Line) => reviewParts(line).refusedOnly || (line.count === 1 && !!line.subject);

/** Whether the title of a line about a day says what to do by it ("Meet the deadline: ..."): the day asks it of the person, by the
 * assistant's reading. A bill and a warranty are only ever checked, which holds also when nobody said. */
export function dayAsks(line: Pick<Line, "state" | "asks">): boolean {
  if (!["deadline", "renewal", "expiry", "warranty", "bill"].includes(line.state ?? "")) return false;
  return line.asks === "act" || (!line.asks && (line.state === "bill" || line.state === "warranty"));
}

/** What each kind's title is: null when it starts with its own verb (a to-do's own words say what to do, so they count), else the
 * verb before it. Every kind is here; the type check fails while one is missing. */
const VERBS: Record<Line["kind"], Settled> = {
  // What the person decides on or answers.
  decision: (line) => (line.state === "unread" ? null : "decide"), // what couldn't be read: the title says to look for it
  question: "decide",
  who_is: null,
  owner: null,
  held: (line) => heldVerb(line.held),
  endings: null,
  draft_offer: (line) => (line.state === "drafted" ? "look_over" : null),
  same_person: "decide",
  whose: "decide",
  side_needed: null, // what was asked for, in the words of a thing to do
  person_side: "decide",
  tie: null,
  todo_now: null, // the to-do's own words say what to do
  same: "decide",
  guests: "decide",
  attention: "decide",
  sent_check: "decide",
  invitation: null,
  called_off: (line) => (line.state === "mail" ? "decide" : null),
  called_off_todos: null,
  project_ending: null,
  no_effect: null,
  terms: null,
  answer: null,
  // Work the assistant waits to start.
  go: null,
  first_go: null,
  catch_up_go: null,
  intake_go: null,
  older_read: null,
  // What the assistant did, found or suggests.
  review: (line) => (!asks(line) && saysWhatWasDone(line) ? "look_over" : null),
  intake_review: (line) => (asks(line) ? null : "look_over"),
  batches: null,
  batch_item: "look_over",
  since_yesterday: null,
  rule_review: null,
  people_offers: null,
  unfiled: (line) => (line.state === "which_side" ? "decide" : null),
  area: null,
  work_draft: null,
  moved: "check",
  needs_date: null,
  pattern: null,
  stale: (line) => (line.count > 1 ? "look_over" : null),
  meeting_prep: null,
  meeting_capture: null,
  // To-dos and their days: the title is the to-do's own words, or what to do about it.
  overdue: null,
  reminder: null,
  reminder_digest: "look_over",
  date_reminder: (line) => (line.plain || dayAsks(line) ? null : "check"),
  promise: (line) => ((line.replies ?? 0) > 0 ? "decide" : line.person && line.stance === "report_to" ? "check" : null),
  quiet_promise: null,
  capacity: null,
  clash: "check",
  // What to send or follow up on.
  send: null,
  sends: null,
  nudge: null,
  escalate: null,
  reply: null,
  // Work that stopped, and what holds it.
  refused: (line) => (line.state === "no_person" && line.count > 1 ? null : "check"),
  failed: null,
  restart: null,
  stuck: null,
  handover: null,
  offline: null,
  limit: "check",
  paused: (line) => (line.hold_cause || noReset(line.until) ? "check" : null),
  borrow: null,
  failing_step: null,
  slow_work: null,
  ended: null,
  forget_unfinished: null,
  extractor: (line) => (line.subject ? null : "check"),
  source_unread: (line) => (["offline", "throttled", "quiet"].includes(line.problem_kind ?? "") || (line.problem_kind === "old_data" && !!line.days_old) ? "check" : null),
  source_older_copy: "check",
  source_gone: "check",
  // Accounts, add-ons and the app itself.
  no_account: (line) => (line.group === "risk" ? "check" : null),
  account_check: null,
  account_move: null,
  switch_failed: null,
  model_watch: (line) => (line.state === "price" ? "check" : null),
  model_moved: "check",
  pack_tier: "decide",
  credential: null,
  identity: "decide",
  work_access: null,
  cost_gap: null,
  cost_read_failed: "check",
  sent_folder: null,
  folder_rename: null,
  backup: null,
  restore: (line) => (line.state === "pending" || line.state === "restored" ? null : "check"),
  update: "decide",
  updated: "look_over",
  addon_off: null,
  addon_update: null,
};

/** The verb that stands before this line's title; null when the title starts with its own. */
export function lineVerb(line: Line): LineVerb | null {
  const verb = VERBS[line.kind];
  return typeof verb === "function" ? verb(line) : (verb ?? null);
}
