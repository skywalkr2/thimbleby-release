// The words of the Today lines that ask a question about a held item or about what to check after something moved (design 7.6,
// 7.7). The title is the item as a question with the item named in quotes; the primary button names what it does, and the
// other answer is as specific, so nobody has to read the title again to know what they are agreeing to.
import type { S } from "./api";
import { addDays, clockDay, clockTime, day, dayWithYear, wallWhen, writtenTime } from "./dates";
import { reachSentences } from "./rule-reach";
import { draftsNotes, notesWords } from "./drop-notes";
import { answerTitle, fullTitle, shortTitle } from "./title-dates";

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

/** The kinds of day that are often years away: a question about one always says its year, this year's too. */
const YEARS_AWAY = new Set(["renewal", "expiry", "warranty"]);

/** The day a question about a found date names. */
export function factDay(kind: string | null | undefined, value: string | null | undefined): string {
  return kind && YEARS_AWAY.has(kind) ? dayWithYear(value) : day(value);
}

/** What happens on a day, in the assistant's few words, and then the day once: "Your library card ends today", "Renew your library card by
 * Thu, Jan 7". Words that already lead into the day take no second "on". */
export function plainDay(what: string, due: string, now: string, t: T): string {
  const said = what.replace(new RegExp(`\\s(?:${t("queue.dated.plain.on")})$`, "iu"), "");
  if (due === now || due === addDays(now, 1)) return t(due === now ? "queue.dated.plain.today" : "queue.dated.plain.tomorrow", { what: said });
  return t(leadsToDay(said, t) ? "queue.dated.plain.led" : "queue.dated.plain.day", { what: said, date: day(due) });
}

/** Whether words already lead into a day ("Renew your library card by"), as what the person has to do does. */
const leadsToDay = (what: string, t: T) => new RegExp(`\\s(?:${t("queue.dated.plain.leads")})$`, "iu").test(what);

/** What a day asks of the person, under its plain words: nothing, something, or no word when the line says it already. */
export function dayTodo(line: { asks?: string | null; state?: string | null; plain?: string | null }, t: T): string | undefined {
  if (line.asks === "use") return t(line.state === "bill" ? "queue.dated.todo.check" : "queue.dated.todo.use");
  return line.asks === "act" && line.plain && !leadsToDay(line.plain, t) ? t(line.state === "expiry" ? "queue.dated.todo.act.expiry" : "queue.dated.todo.act") : undefined;
}

/** A text without a bracketed item, order or booking number, which says nothing to a person reading a list. */
export function withoutNumbers(text: string): string {
  return text.replace(/\s*\([^()]*\d{6,}[^()]*\)/gu, "");
}

/** A day found in a message, as the question or as what yes does: what is due and to whom, or the message it is in. Its own sentence, which can be
 * a line of an invoice, only when nothing says where it came from. */
function factDate(held: S["HeldAsk"], part: "q" | "will", t: T): string {
  const how = held.from_name && held.amount ? ".amount" : held.from_title ? (held.from_name ? ".from" : ".title") : "";
  const item = part === "q" ? answerTitle(held.item) : shortTitle(held.item);
  const said = { item, date: factDay(held.day, held.value), kind: factKind(held, t), amount: held.amount ?? "", from: held.from_name ?? "", title: answerTitle(held.from_title ?? "") };
  return t(`queue.held.${part}.fact_date${how}`, said);
}

/** What yes does for a detail about a saved person: the value saved, for whom and on which side, in one sentence. */
function personEffect(held: S["HeldAsk"], t: T): string {
  const values = { value: held.value ?? "", kind: held.detail_kind ?? "", name: held.item, side: held.side_name ?? "" };
  return t(`queue.held.will.${held.ask}${held.side_name ? "" : "_plain"}`, values);
}

/** A stored value as words: a day or a moment as it is read everywhere in the app, never as it is stored. */
export function spoken(value: unknown): string {
  const text = String(value ?? "");
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(text)) return `${day(clockDay(text))}, ${clockTime(text)}`;
  return /^\d{4}-\d{2}-\d{2}$/.test(text) ? day(text) : text;
}

/** A value longer than this isn't said in the question or on a button: it is shown whole where the question says what yes does. */
const SAID_WHOLE = 48;

/** What a step has beside its own words: the sentences that name one more value than every step of its kind has. */
const FULLER: Record<string, Partial<Record<"q" | "k" | "will", "value" | "from_value" | "to_name" | "until">>> = {
  set: { will: "from_value" },
  set_long: { will: "from_value" },
  clear: { will: "from_value" },
  relearn: { will: "from_value" },
  relearn_check: { will: "from_value" },
  event_add: { q: "value", will: "value" },
  event_move: { k: "from_value", will: "from_value" },
  event_end: { will: "from_value" },
  event_cancel: { q: "value" },
  delivery_tracking: { q: "from_value", k: "from_value", will: "from_value" },
  delivery_order: { q: "from_value", k: "from_value", will: "from_value" },
  delivery_carrier: { q: "from_value", k: "from_value", will: "from_value" },
  series_add: { q: "value" },
  action_add: { will: "to_name" },
  unhold: { will: "value" },
  tie: { will: "from_value" },
  repeat: { q: "value" },
  question_add: { q: "to_name", will: "to_name" },
  away: { q: "until", will: "until" },
  stage: { k: "from_value", will: "from_value" },
};

/** The words of any other step that waits: one sentence for the question, one for each answer and one for what yes does, by
 * the kind of step, with the item and the values it would change named. */
function stepWords(held: S["HeldAsk"], part: "q" | "a" | "k" | "will", t: T): string {
  // Several changes to one project in one question: what a yes does is each of them, said one after the other.
  if (held.step === "standing" && part === "will") return newsLines(held, t).join(" ");
  // News of a parcel can change its day, its number and its state at once: the question asks the first, and what a yes does is all of them.
  if (part === "will" && held.comes_with?.length) return [{ ...held, comes_with: [] }, ...held.comes_with].map((each) => stepWords(each, "will", t)).join(" ");
  const long = held.step === "set" && Math.max((held.value ?? "").length, (held.from_value ?? "").length) > SAID_WHOLE;
  const step = long ? "set_long" : (held.step ?? "other");
  const fuller = part === "a" ? undefined : FULLER[step]?.[part];
  const field = held.field ?? "";
  const named = t(`queue.held.field.${field}`);
  const words = (value: string | null | undefined) => {
    if (step === "stance" && value) return t(`stance.${value}`);
    if (value === "True" || value === "False") return t(value === "True" ? "queue.held.on" : "queue.held.off");
    // A value kept as a short code ("on_hold") reads as words.
    return /^[a-z]+([_-][a-z]+)+$/.test(value ?? "") ? (value ?? "").replace(/[_-]/g, " ") : spoken(value);
  };
  // What a word means, and what a lesson would say, is the whole of what is asked, so it is never cut.
  const item = step === "learn" || step === "relearn" || step === "relearn_check" ? fullTitle(held.item) : part === "q" ? answerTitle(held.item) : shortTitle(held.item);
  // A new project says which side it would go on, or that it would be on none yet; one kept by a person with one side says neither.
  const onSide = step !== "project_add" || held.side_name == null || (part !== "q" && part !== "will") ? "" : held.side_name ? ".on" : part === "will" ? ".no_side" : "";
  return t(`queue.held.${part}.step.${step}${onSide || (fuller && held[fuller] ? ".full" : "")}`, {
    item,
    side: held.side_name ?? "",
    field: named === `queue.held.field.${field}` ? field.replace(/_/g, " ") : named,
    value: words(held.value),
    from: words(held.from_value),
    until: words(held.until),
    name: held.to_name ?? "",
  });
}

/** What a yes to news of a project does, a sentence for each change it makes. */
export function newsLines(held: S["HeldAsk"], t: T): string[] {
  return [held, ...(held.comes_with ?? [])].map((each) => stepWords({ ...each, step: "set", comes_with: [] }, "will", t));
}

/** The kinds of record with a page where the person can change what the question is about. */
const OPENS = new Set(["action", "question", "event", "project", "person", "note", "fact", "decision"]);

/** The item a held question is about, when it can be opened to change it: never for a rule question, whose answers are about
 * the rule itself. */
export function heldItem(held: S["HeldAsk"]): { kind: string; id: string } | null {
  if (!held.record || held.ask === "contradiction" || held.ask === "typed_rule") return null;
  const kind = held.record_kind ?? "action";
  return OPENS.has(kind) ? { kind, id: held.record } : null;
}

/** A held line's title: the item as a question, named in quotes and by all its words, since they are what the person decides on
 * (design 7.6, 7.7). */
export function heldTitle(held: S["HeldAsk"], t: T): string {
  const item = answerTitle(held.item);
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
      return factDate(held, "q", t);
    case "organization":
      return t("queue.held.q.organization", { item });
    case "project_side":
      return t("queue.held.q.project_side", { item });
    case "contact":
      return t("queue.held.q.contact", { kind: held.detail_kind ?? "", name: held.item });
    case "relation":
      return t("queue.held.q.relation", { name: held.item });
    case "sender":
      return t("queue.held.q.sender", { name: held.item });
    case "person":
      return t("queue.held.q.person", { name: held.item });
    case "typed_rule":
      return t("queue.held.q.typed_rule", { item: held.item });
    case "step":
      return stepWords(held, "q", t);
    default:
      return item;
  }
}

/** What happens if the person says yes to a held decision, in one sentence naming the item: the same words on Today's line, in
 * the inspector, in a batch and wherever else the decision is shown (design 7.6). */
export function heldEffect(held: S["HeldAsk"], t: T, tn: Tn): string {
  return `${whatYesDoes(held, t, tn)}${dayPassed(held, t)}`;
}

const dayPassed = (held: S["HeldAsk"], t: T) => (held.day_passed ? ` ${t("queue.held.day_passed", { date: day(held.day_passed) })}` : "");

/** The same under the question itself, which has just named the item: "Yes: It is marked done and leaves your open list." The item is
 * said again only where "it" could mean something else. */
export function heldYes(held: S["HeldAsk"], t: T, tn: Tn): string {
  return t("queue.held.yes", { effect: `${underTheQuestion(held, t, tn) ?? whatYesDoes(held, t, tn)}${dayPassed(held, t)}` });
}

function underTheQuestion(held: S["HeldAsk"], t: T, tn: Tn): string | null {
  const from = held.from_value ?? "";
  const notes = notesWords(held.drop_notes, "before", { t, tn });
  switch (held.ask) {
    case "close":
      return t("queue.held.yes.close");
    case "date": {
      const date = held.value ? day(held.value) : "";
      return from ? t("queue.held.yes.date_from", { from: day(from), date }) : t("queue.held.yes.date", { date });
    }
    case "owner":
      return from ? t("queue.held.yes.owner_from", { from, name: held.to_name ?? "" }) : t("queue.held.yes.owner", { name: held.to_name ?? "" });
    case "drop":
      return notes ? t("queue.held.yes.drop_tell", { notes }) : t("queue.held.yes.drop");
    case "move":
      return t("queue.held.yes.move", { when: moveWhen(held, t) });
    case "part":
      return t("queue.held.yes.part");
    case "ending":
      return [t("queue.held.yes.ending", { who: endingWho(held, t) }), notes && t("queue.held.will.ending_off", { notes })].filter(Boolean).join(" ");
    case "effort":
      return t("queue.held.yes.effort", { time: effortTime(held, t) });
    default:
      return null;
  }
}

function whatYesDoes(held: S["HeldAsk"], t: T, tn: Tn): string {
  const item = shortTitle(held.item);
  const from = held.from_value ?? "";
  const notes = notesWords(held.drop_notes, "before", { t, tn });
  switch (held.ask) {
    case "date":
      return held.from_value ? t("queue.held.will.date_from", { item, from: day(held.from_value), date: held.value ? day(held.value) : "" }) : t("queue.held.will.date", { item, date: held.value ? day(held.value) : "" });
    case "owner":
      return from ? t("queue.held.will.owner_from", { item, from, name: held.to_name ?? "" }) : t("queue.held.will.owner", { item, name: held.to_name ?? "" });
    case "routing":
      return from ? t("queue.held.will.routing_from", { item, from, name: held.to_name ?? "" }) : t("queue.held.will.routing", { item, name: held.to_name ?? "" });
    case "drop":
      return notes ? t("queue.held.will.drop_tell", { item, notes }) : t("queue.held.will.drop", { item });
    case "move":
      return t("queue.held.will.move", { item, when: moveWhen(held, t) });
    case "part":
      return t("queue.held.will.part", { item });
    case "ending":
      return [t("queue.held.will.ending", { item, who: endingWho(held, t) }), notes && t("queue.held.will.ending_off", { notes })].filter(Boolean).join(" ");
    case "effort":
      return t("queue.held.will.effort", { item, time: effortTime(held, t) });
    case "remind":
      return t("queue.held.will.remind", { item, when: held.value ? wallWhen(held.value) : "" });
    case "contradiction":
      return t("queue.held.will.contradiction", { item });
    case "fact_date":
      return factDate(held, "will", t);
    case "organization":
      return t("queue.held.will.organization", { item });
    case "project_side":
      return t("queue.held.will.project_side", { item });
    case "contact":
    case "relation":
    case "sender":
      return personEffect(held, t);
    case "person":
      return t("queue.held.will.person", { name: held.item });
    case "typed_rule":
      return [t("queue.held.will.typed_rule", { item: held.item }), ...reachSentences(held, t)].join(" ");
    case "step":
      return stepWords(held, "will", t);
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
      // A drop of something that reached people who have an address is the one path that also drafts a note to them.
      return { primary: t(draftsNotes(held.drop_notes) ? "queue.held.a.drop_tell" : "queue.held.a.drop"), other: t("queue.held.k.drop") };
    case "move":
      return { primary: t("queue.held.a.move", { when: moveWhen(held, t) }), other: held.from_value ? t("queue.held.k.date", { date: day(held.from_value) }) : t("queue.held.k.move") };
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
    case "project_side":
      return { primary: "", other: t("queue.held.k.step.project_add") };
    case "contact":
    case "relation":
    case "sender":
    case "person":
    case "typed_rule":
      return { primary: t(`queue.held.a.${held.ask}`), other: t(`queue.held.k.${held.ask}`) };
    case "step":
      return { primary: stepWords(held, "a", t), other: stepWords(held, "k", t) };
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

/** Who a message is from, as a line names them: the name, with the address beside it when nobody known has that address, since
 * whoever writes chooses the name and a colleague's name proves nothing. */
export function senderShown(name: string | null | undefined, address: string | null | undefined, t: T): string {
  const said = (name ?? "").trim();
  const from = (address ?? "").trim();
  if (!from || said.toLowerCase().includes(from.toLowerCase())) return said;
  return said ? t("sender.with_address", { name: said, address: from }) : from;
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
  // What the app did by itself is called by what it did.
  if (title.kind === "own") return title.topic || t("queue.title.task");
  const who = titleWho(title, t);
  const sentToNobody = !title.person_name && !title.sender;
  const sent = () => (sentToNobody ? t("queue.title.email_sent_to_nobody") : title.others ? t("queue.title.email_sent_more", { who, n: title.others }) : t("queue.title.email_sent", { who }));
  const head = title.kind === "email_sent" ? sent() : t(`queue.title.${title.kind}`, { who });
  // With no topic worth showing, the title is the kind and who it came from, never a cut-off sentence.
  return title.topic ? t("queue.title.with_topic", { head, topic: title.topic }) : head;
}

/** Who a title is from: the known person, else the sender with their address beside the name. */
export function titleWho(title: S["ItemTitle"], t: T): string {
  return title.person_name ?? (senderShown(title.sender, title.sender_address, t) || t("queue.title.someone"));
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
