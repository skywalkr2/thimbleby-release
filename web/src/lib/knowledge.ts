// What the Knowledge screen shows of an entry or a rule (design 7.18): one shape for both, and the plain words for where it
// came from, what it reaches and how much it was used. No text is built here that the wording sheet could say.
import { daysSince } from "./ago";
import type { S } from "./api";
import { fromSomebodyElse } from "./outside-mark";
import type { useWords } from "./wording";

type T = ReturnType<typeof useWords>;

export const KINDS = ["rule", "lesson", "glossary_entry", "routing_entry", "style_note"] as const;
export type Kind = (typeof KINDS)[number];
export type Status = S["KnowledgeView"]["status"];

/** The plain-word groups of what is in use. `other` holds what nothing says a group for, so nothing is put in a wrong one. */
export const GROUPS = ["filed", "who", "write", "facts", "other"] as const;
export type Group = (typeof GROUPS)[number];

/** An entry or a rule, in one shape. */
export interface Item {
  id: string;
  kind: Kind;
  version: number;
  text: string;
  status: Status;
  learnedFrom: S["KnowledgeView"]["learned_from"] | S["RuleView"]["learned_from"];
  untrusted: boolean;
  scope: S["Scope"];
  used: number;
  given: number;
  lastUsed: string | null;
  learnedAt: string;
  /** A code check enforces the rule, so it holds whether or not anything triggers it. */
  enforced: boolean;
  origin: S["Origin"] | null;
  /** What a rule is about: op kinds or fields. Empty for an entry. */
  constrains: string[];
  /** A glossary entry's word and what it means; empty for the others. */
  term: string;
  meaning: string;
  /** How it came into use on its own (the person's note, a correction, something that came in); null for one they chose to use. */
  activated: S["KnowledgeView"]["activated"] | null;
  /** In how many different messages it was seen. */
  messages: number;
  /** Why the assistant doesn't use it, for one that was set aside; empty when nothing says. */
  asideFor?: string;
  /** It was in use at some time, so it can be used again; one set aside as it was learned never was. */
  wasUsed: boolean;
  /** A lesson that says what to do with things (which mail is work), not only what is so. */
  handling?: boolean;
  /** Whose mail it is only for (a name or an address), or that it is only for the conversation it was learned in. */
  mail?: Mail;
}

/** The mail an entry is limited to; neither set for any mail. */
export interface Mail {
  only_mail_from?: string | null;
  only_conversation?: boolean | null;
}

/** Every entry and rule as items, newest first. */
export function itemsOf(entries: S["KnowledgeView"][], rules: S["RuleView"][]): Item[] {
  const found: Item[] = [
    ...entries.map((e) => ({
      id: e.id,
      kind: e.kind,
      version: e.version,
      text: e.text,
      status: e.status,
      learnedFrom: e.learned_from,
      untrusted: fromSomebodyElse(e),
      scope: e.applies_to,
      used: e.used ?? 0,
      given: e.given ?? 0,
      lastUsed: e.last_used ?? null,
      learnedAt: e.learned_at,
      enforced: false,
      origin: e.origin ?? null,
      constrains: [],
      term: e.term ?? "",
      meaning: e.meaning ?? "",
      activated: e.activated ?? null,
      messages: e.messages ?? 0,
      asideFor: e.discard_reason ?? "",
      wasUsed: e.status === "active" || e.status === "retired" || !!e.activated || !!e.kept_at || (e.used ?? 0) > 0,
      handling: e.handling === true,
      mail: e,
    })),
    ...rules.map((r) => ({
      id: r.id,
      kind: "rule" as const,
      version: r.version,
      text: r.text || r.name,
      status: r.status,
      learnedFrom: r.learned_from,
      untrusted: r.trust === "untrusted",
      scope: r.applies_to,
      used: r.used ?? 0,
      given: r.given ?? 0,
      lastUsed: r.last_used ?? null,
      learnedAt: r.learned_at ?? "",
      enforced: r.enforced,
      origin: r.origin ?? null,
      constrains: r.constrains ?? [],
      term: "",
      meaning: "",
      activated: null,
      messages: 0,
      asideFor: r.discard_reason ?? "",
      wasUsed: r.status === "active" || r.status === "retired" || !!r.kept_at || (r.used ?? 0) > 0,
    })),
  ];
  // Nothing waits here: what the person has to answer is a question on Today, never an entry of this list.
  return found.filter((i) => i.status !== "proposed").sort((a, b) => (a.learnedAt === b.learnedAt ? b.id.localeCompare(a.id) : a.learnedAt < b.learnedAt ? 1 : -1));
}

/** Whether the assistant learned it: worked out from what came in or from a correction. What the person said in their own words, and
 * what came with the app, an add-on or a file, is followed but was not learned. */
export const isLearned = (item: Item): boolean =>
  (item.activated !== null && item.activated !== "person_note") || item.learnedFrom === "input" || item.learnedFrom === "assistant";

/** Which kind of work a rule or lesson is limited to decides its group; one place for all of it. */
const GROUP_OF_TASK: Record<string, Group> = {
  notes: "filed",
  "follow-on": "filed",
  "guess-fit": "filed",
  transcribe: "filed",
  reply: "write",
  "monday-message": "write",
  ask: "write",
  "meeting-prep": "write",
  "side-draft": "write",
  "offer-draft": "write",
  "action-work": "write",
};

/**
 * The group an item of what the assistant follows belongs to, in plain words:
 * - who does what: a routing entry; or anything about particular people, or a rule that constrains an owner;
 * - how to write for you: a style note; or anything limited to the work of writing (a reply, the Monday message, an
 *   answer, meeting preparation, work on a to-do); or a rule that constrains wording;
 * - how things are handled: anything limited to filing notes, turning a voice note into text or checking what a move
 *   changes; a lesson that says what to do with things; or any other standing rule;
 * - facts it knows: a lesson that says something about the work and is limited to nothing else;
 * - other: only when nothing above applies.
 */
export function groupOf(item: Pick<Item, "kind" | "scope" | "constrains" | "handling">): Group {
  if (item.kind === "routing_entry") return "who";
  if (item.kind === "style_note") return "write";
  for (const task of item.scope.task_kinds ?? []) if (task in GROUP_OF_TASK) return GROUP_OF_TASK[task];
  if (item.constrains.some((c) => /owner|assign|\bto\b|person|team/i.test(c))) return "who";
  if (item.constrains.some((c) => /title|text|message|wording|summary|question|reply/i.test(c))) return "write";
  if ((item.scope.people ?? []).length) return "who";
  if (item.kind === "rule" || item.handling) return "filed";
  return item.kind === "lesson" ? "facts" : "other";
}

/** Active and not used for `days` days (never used counts from when it was learned). Words are never stale. */
export function notUsedInAWhile(item: Item, now: Date, days: number | undefined): boolean {
  if (item.status !== "active" || item.kind === "glossary_entry" || days === undefined) return false;
  const since = item.lastUsed ?? item.learnedAt;
  if (!since) return false;
  return now.getTime() - new Date(since).getTime() > days * 86_400_000;
}

export interface Sections {
  /** Active and used lately, by group, in the order of GROUPS; a group with nothing is left out. */
  follows: { group: Group; items: Item[] }[];
  /** The person's words: active glossary entries. */
  words: Item[];
  /** Active but not used in a while. */
  idle: Item[];
  /** Retired. */
  retired: Item[];
  /** Never used, or said no to: set aside, and listed so it can be used again. */
  setAside: Item[];
}

/** Every item in the one section it belongs to; `items` is newest first and each section keeps that order. */
export function sectionsOf(items: Item[], now: Date, days: number | undefined): Sections {
  const words = items.filter((i) => i.status === "active" && i.kind === "glossary_entry");
  const idle = items.filter((i) => notUsedInAWhile(i, now, days));
  const lately = items.filter((i) => i.status === "active" && i.kind !== "glossary_entry" && !idle.includes(i));
  const follows = GROUPS.map((group) => ({ group, items: lately.filter((i) => groupOf(i) === group) })).filter((g) => g.items.length > 0);
  return {
    follows,
    words,
    idle,
    retired: items.filter((i) => i.status === "retired"),
    setAside: items.filter((i) => i.status === "discarded" || i.status === "expired"),
  };
}

/** "today", "yesterday", "3 days ago" or "2 months ago". */
export function agoWords(iso: string, now: Date, { t }: T): string {
  const days = daysSince(iso, now) ?? 0;
  if (days === 0) return t("knowledge.ago.today");
  if (days === 1) return t("knowledge.ago.yesterday");
  if (days < 60) return t("knowledge.ago.days", { n: days });
  return t("knowledge.ago.months", { n: Math.floor(days / 30) });
}

/** "Used 12 times · last 2 days ago", or "Never used". */
export function usedWords(item: Pick<Item, "used" | "lastUsed">, now: Date, words: T): string {
  if (item.used === 0) return words.t("knowledge.never_used");
  return words.tn("knowledge.used", item.used, { when: item.lastUsed ? agoWords(item.lastUsed, now, words) : words.t("knowledge.ago.unknown") });
}

const list = (names: string[]) => names.join(", ");

/** Whose mail an entry is only for, in words; empty for any mail. */
export function mailWords(mail: Mail | undefined, { t }: T): string {
  if (mail?.only_mail_from) return t("knowledge.reach.mail_from", { name: mail.only_mail_from });
  return mail?.only_conversation ? t("knowledge.reach.conversation") : "";
}

/** What an item reaches, in words: "All projects except Apollo, Borealis", "Only Apollo", plus the kinds of work and the
 * people it is limited to. */
export function reachWords(
  scope: S["Scope"],
  names: { projects: Map<string, string>; people: Map<string, string> },
  words: T,
  mail?: Mail,
): string {
  const { t, has } = words;
  const project = (id: string) => names.projects.get(id) ?? t("knowledge.reach.removed_project");
  const kept = mailWords(mail, words);
  const parts: string[] = kept ? [kept] : [];
  if (scope.scope === "projects") parts.push(t("knowledge.reach.only", { names: list((scope.projects ?? []).map(project)) }));
  else if ((scope.except ?? []).length) parts.push(t("knowledge.reach.except", { names: list((scope.except ?? []).map(project)) }));
  else if (!kept) parts.push(t("knowledge.reach.all"));
  if ((scope.task_kinds ?? []).length) {
    const work = (scope.task_kinds ?? []).map((k) =>
      has(`reach.kind.${k}`) ? t(`reach.kind.${k}`) : has(`task.${k}`) ? t(`task.${k}`) : t("task.other"),
    );
    parts.push(t("knowledge.reach.work", { names: list([...new Set(work)]) }));
  }
  if ((scope.people ?? []).length) {
    parts.push(t("knowledge.reach.people", { names: list((scope.people ?? []).map((p) => names.people.get(p) ?? t("knowledge.reach.removed_person"))) }));
  }
  if ((scope.records ?? []).length) parts.push(t("knowledge.reach.records"));
  return parts.join(" · ");
}

/** Where something was seen, in a few words: "Seen in 4 messages", "From your correction", "From your own note". */
export function seenWords(item: Pick<Item, "activated" | "messages">, { t, tn }: T): string {
  if (item.activated === "person_note") return t("learned.seen.note");
  if (item.activated === "correction") return t("learned.seen.correction");
  return item.messages > 0 ? tn("learned.seen.messages", item.messages) : "";
}

/** One line for a learning: what it means, then where it was seen. */
export function learnedLine(item: Pick<Item, "term" | "meaning" | "text" | "activated" | "messages">, words: T): string {
  const means = item.term && item.meaning && item.meaning !== item.term ? words.t("learned.means", { term: item.term, meaning: item.meaning }) : item.text;
  return [means, seenWords(item, words)].filter(Boolean).join(" · ");
}
