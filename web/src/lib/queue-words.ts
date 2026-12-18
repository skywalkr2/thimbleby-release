// The words of the Today lines that ask a question about a held item or about what to check after something moved (design 7.6,
// 7.7). The title is the item as a question with the item named in quotes; the primary button names what it does, and the
// other answer is as specific, so nobody has to read the title again to know what they are agreeing to.
import type { S } from "./api";
import { clockDay, clockTime, day, wallWhen, writtenTime } from "./dates";
import { shortTitle } from "./title-dates";

type T = (key: string, vars?: Record<string, string | number>) => string;
type Tn = (key: string, n: number, vars?: Record<string, string | number>) => string;

const first = (name: string | null | undefined) => (name ?? "").trim().split(/\s+/)[0] ?? "";

/** The owners of an ending in the words of a line: their names in the owner format, or "someone" when none is named. */
export function endingWho(held: S["HeldAsk"], t: T): string {
  const owners = held.owners ?? [];
  return owners.length > 0 ? owners.join(", ") : t("queue.held.e.someone");
}

/** The day a move is to: the day when it is known, else the words the input used for it ("next Tuesday"), without the word
 * that joined them to the sentence ("by October 30" reads as "October 30" after "to"). */
function moveWhen(held: S["HeldAsk"], t: T): string {
  if (held.value) return day(held.value);
  const words = (held.due_words ?? "").replace(/^(by|on|before|until|for|at)\s+/i, "").trim();
  return words || t("queue.held.e.new_date");
}

/** The minutes a held effort would set, as a length of time in words. */
function effortTime(held: S["HeldAsk"], t: T): string {
  const minutes = Number(held.value);
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const parts = [hours > 0 ? t(hours === 1 ? "time.hours.one" : "time.hours.other", { n: hours }) : "", rest > 0 || hours === 0 ? t(rest === 1 ? "time.minutes.one" : "time.minutes.other", { n: rest }) : ""];
  return parts.filter(Boolean).join(" ");
}

/** What kind of day a found date is, in a word: deadline, renewal, expiry, warranty or bill, else just "date". */
function factKind(held: S["HeldAsk"], t: T): string {
  const kinds = ["deadline", "renewal", "expiry", "warranty", "bill"];
  return t(`queue.held.fact_kind.${held.day && kinds.includes(held.day) ? held.day : "other"}`);
}

/** What yes does for a detail about a saved person: the value saved, for whom and on which side, in one sentence. */
function personEffect(held: S["HeldAsk"], t: T): string {
  const values = { value: held.value ?? "", kind: held.detail_kind ?? "", name: held.item, side: held.side_name ?? "" };
  return t(`queue.held.will.${held.ask}${held.side_name ? "" : "_plain"}`, values);
}

/** A held line's title: the item as a question, named in quotes (design 7.6). */
export function heldTitle(held: S["HeldAsk"], t: T): string {
  const item = shortTitle(held.item);
  switch (held.ask) {
    case "ending":
      return t("queue.held.e.ending", { who: endingWho(held, t), item });
    case "close":
      return t("queue.held.q.close", { item });
    case "date":
      return t("queue.held.q.date", { item, date: held.value ? day(held.value) : "" });
    case "owner":
      return t("queue.held.q.owner", { item, name: held.to_name ?? "" });
    case "routing":
      return t("queue.held.q.routing", { item, name: held.to_name ?? "" });
    case "drop":
      return t("queue.held.q.drop", { item });
    case "move":
      return t("queue.held.q.move", { item, when: moveWhen(held, t) });
    case "part":
      return t("queue.held.q.part", { item });
    case "effort":
      return t("queue.held.q.effort", { item, time: effortTime(held, t) });
    case "remind":
      return t("queue.held.q.remind", { item, day: held.day ? day(held.day) : "" });
    case "contradiction":
      return t("queue.held.q.contradiction", { item });
    case "fact_date":
      return t("queue.held.q.fact_date", { item, date: held.value ? day(held.value) : "", kind: factKind(held, t) });
    case "organization":
      return t("queue.held.q.organization", { item });
    case "contact":
      return t("queue.held.q.contact", { kind: held.detail_kind ?? "", name: held.item });
    case "relation":
      return t("queue.held.q.relation", { name: held.item });
    case "sender":
      return t("queue.held.q.sender", { name: held.item });
    default:
      return item;
  }
}

/** What happens if the person says yes to a held decision, in one sentence naming the item: the same words on Today's line, in
 * the inspector, in a batch and wherever else the decision is shown (design 7.6). */
export function heldEffect(held: S["HeldAsk"], t: T): string {
  const item = shortTitle(held.item);
  const from = held.from_value ?? "";
  switch (held.ask) {
    case "date":
      return held.from_value ? t("queue.held.will.date_from", { item, from: day(held.from_value), date: held.value ? day(held.value) : "" }) : t("queue.held.will.date", { item, date: held.value ? day(held.value) : "" });
    case "owner":
      return from ? t("queue.held.will.owner_from", { item, from, name: held.to_name ?? "" }) : t("queue.held.will.owner", { item, name: held.to_name ?? "" });
    case "routing":
      return from ? t("queue.held.will.routing_from", { item, from, name: held.to_name ?? "" }) : t("queue.held.will.routing", { item, name: held.to_name ?? "" });
    case "drop":
      return (held.told ?? []).length > 0 ? t("queue.held.will.drop_tell", { item, names: (held.told ?? []).join(", ") }) : t("queue.held.will.drop", { item });
    case "move":
      return t("queue.held.will.move", { item, when: moveWhen(held, t) });
    case "part":
      return t("queue.held.will.part", { item });
    case "ending":
      return t("queue.held.will.ending", { item, who: endingWho(held, t) });
    case "effort":
      return t("queue.held.will.effort", { item, time: effortTime(held, t) });
    case "remind":
      return t("queue.held.will.remind", { item, when: held.value ? wallWhen(held.value) : "" });
    case "contradiction":
      return t("queue.held.will.contradiction", { item });
    case "fact_date":
      return t("queue.held.will.fact_date", { item, date: held.value ? day(held.value) : "", kind: factKind(held, t) });
    case "organization":
      return t("queue.held.will.organization", { item });
    case "contact":
    case "relation":
    case "sender":
      return personEffect(held, t);
    default:
      return t("queue.held.will.close", { item });
  }
}

/** The two answers to a held line, each naming its result: the first applies the held change, the other leaves things as
 * they were. The line and the inspector use the same words. */
export function heldAnswers(held: S["HeldAsk"], t: T): { primary: string; other: string } {
  switch (held.ask) {
    case "ending":
      return { primary: t("queue.held.e.ending_done", { who: endingWho(held, t) }), other: t("queue.held.e.not_yet") };
    case "date":
      return {
        primary: t("queue.held.a.date", { date: held.value ? day(held.value) : "" }),
        other: held.from_value ? t("queue.held.k.date", { date: day(held.from_value) }) : t("queue.held.k.same"),
      };
    case "owner":
      return {
        primary: t("queue.held.a.owner", { name: first(held.to_name) }),
        other: held.from_value ? t("queue.held.k.owner", { name: first(held.from_value) }) : t("queue.held.k.same"),
      };
    case "routing":
      return {
        primary: t("queue.held.a.routing", { name: first(held.to_name) }),
        other: held.from_value ? t("queue.held.k.routing", { name: first(held.from_value) }) : t("queue.held.k.same"),
      };
    case "drop":
      // A drop of something that reached people is the one path that also tells them.
      return { primary: t(held.told && held.told.length > 0 ? "queue.held.a.drop_tell" : "queue.held.a.drop"), other: t("queue.held.k.drop") };
    case "move":
      return { primary: t("queue.held.a.move"), other: held.from_value ? t("queue.held.k.date", { date: day(held.from_value) }) : t("queue.held.k.move") };
    case "part":
      return { primary: t("queue.held.a.part"), other: t("queue.held.k.part") };
    case "effort":
      return { primary: t("queue.held.a.effort", { time: effortTime(held, t) }), other: held.from_value ? t("queue.held.k.effort", { time: effortTime({ ...held, value: held.from_value }, t) }) : t("queue.held.k.same") };
    case "remind":
      return { primary: t("queue.held.a.remind", { when: held.value ? wallWhen(held.value) : "" }), other: held.from_value ? t("queue.held.k.remind", { when: wallWhen(held.from_value) }) : t("queue.held.k.no_remind") };
    case "contradiction":
      return { primary: t("queue.held.a.contradiction"), other: t("queue.held.k.contradiction") };
    case "fact_date":
      return { primary: t("queue.held.a.fact_date"), other: t("queue.held.k.fact_date") };
    case "organization":
      return { primary: t("queue.held.a.organization"), other: "" };
    case "contact":
    case "relation":
    case "sender":
      return { primary: t(`queue.held.a.${held.ask}`), other: t(`queue.held.k.${held.ask}`) };
    default:
      return { primary: t("queue.held.a.close"), other: t("queue.held.k.close") };
  }
}

/** What the line says under its question: the words it rests on, and who said them. Nothing else; the rest is in the
 * inspector (design 7.6). */
export function heldMeta(held: S["HeldAsk"], t: T): string {
  return [held.quote ? t("queue.held.quote", { quote: held.quote }) : "", held.reporter ? t("queue.held.e.said_by", { name: held.reporter }) : ""].filter(Boolean).join(" · ");
}

/** Who a drop would leave out of the loop, in bold on the line's inspector where it leads: the names, then "were told on
 * Sat, Oct 10". Empty when nobody was told. */
export function heldTold(held: S["HeldAsk"], t: T): string {
  const told = held.told ?? [];
  if (held.ask !== "drop" || told.length === 0) return "";
  return held.told_on ? t("queue.held.told_on", { names: told.join(", "), date: day(held.told_on) }) : t("queue.held.told", { names: told.join(", ") });
}

/** "Print sync moved to Thu, Oct 22 · 2 things to check": the move's own name and the day it moved to, "moved earlier" when
 * the day is before where it was, since earlier moves are the risky ones. */
export function moveTitle(line: S["QueueLineView"], t: T, tn: Tn): string {
  const after = line.after_move;
  const checks = tn("queue.moved.checks", line.count);
  if (!after) return checks;
  const head = after.replaced
    ? t("queue.moved.replaced", { title: after.title })
    : t(after.earlier ? "queue.moved.earlier" : "queue.moved", { title: after.title, date: after.to ? day(after.to) : "" });
  return `${head} · ${checks}`;
}

/** What a single question came after, for its meta line: "because Print sync moved to Thu, Oct 22". */
export function afterMove(line: S["QueueLineView"], t: T): string {
  const after = line.after_move;
  if (!after) return "";
  return after.replaced
    ? t("queue.moved.because_replaced", { title: after.title })
    : t("queue.moved.because", { title: after.title, date: after.to ? day(after.to) : "" });
}

/** An item's title by the title rule ("Email from <person> · <topic>"), the same words on Today and in What changed;
 * nothing when the item has none. With no topic the title says so, never a piece of the input's first sentence. Work the
 * app started is named by its kind of task and what it is about ("Filing notes · Launch reading"); `has` tells which
 * kinds of task the wording sheet names, and the others read as the assistant's work; a kind with a `queue.title.task_what.<kind>`
 * entry is titled by what happened to its subject ("After 'Print sync' moved") rather than by the name of the run. */
export function titleWords(title: S["ItemTitle"] | null | undefined, t: T, has?: (key: string) => boolean): string {
  if (!title) return "";
  if (title.kind === "task") {
    const named = !title.task ? "" : has?.(`task.${title.task}`) === false ? t("task.other") : t(`task.${title.task}`);
    const head = named ? named.charAt(0).toUpperCase() + named.slice(1) : t("queue.title.task");
    const about = title.subject || title.topic;
    // A kind of task may be titled by what happened to its subject instead of by its own name ("After 'X' moved").
    const byWhat = title.task && about && has?.(`queue.title.task_what.${title.task}`) ? t(`queue.title.task_what.${title.task}`, { topic: about }) : "";
    return byWhat || (about ? t("queue.title.with_topic", { head, topic: about }) : head);
  }
  const who = title.person_name ?? title.sender ?? t("queue.title.someone");
  const head = t(`queue.title.${title.kind}`, { who });
  // With no topic worth showing, the title is the kind and who it came from, never a cut-off sentence.
  return title.topic ? t("queue.title.with_topic", { head, topic: title.topic }) : head;
}

/** The kept organizations a named one could be, each as an answer: "It's Harbor Works (Day Job, harbor.example.org)". */
export function heldOrganizationAnswers(held: S["HeldAsk"], t: T): Array<{ id: string; label: string }> {
  return (held.choices ?? []).map((c) => ({
    id: c.id,
    label: t(c.detail ? "queue.held.a.organization_same" : "queue.held.a.organization_same_plain", { name: c.name, detail: c.detail ?? "" }),
  }));
}

/** When a question or decision is needed by, at the precision it was given: a day, or a day with a time. */
export function neededBy(line: S["QueueLineView"], t: T): string | null {
  const when = line.needed_by;
  if (!when) return null;
  const at = writtenTime(when) ? `${day(clockDay(when))}, ${clockTime(when)}` : day(when);
  return t("queue.needed_by", { when: at });
}

/** What waits on this line, one clause each, named in its own row: work that waits on a decision, or time-bound work a stopped
 * assistant (stuck, held for a restart, the folder's handover) can't go ahead with until it is fixed. */
export function awaiting(line: { kind: string; blocks?: S["QueueBlock"][] }, t: T): string[] {
  const key = ["stuck", "restart", "handover"].includes(line.kind) ? "queue.blocks_stalled" : "queue.blocks";
  return (line.blocks ?? []).map((b) => t(key, { what: b.text }));
}
