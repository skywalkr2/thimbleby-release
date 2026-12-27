// An action on hold waits for something outside the person's control and is never due, overdue or chased. "Pause"
// asks what it waits for (the first field has the cursor) and acts at once with Undo; "Take off hold" does too.
import { useOneEditor } from "../lib/one-editor";
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { addDays, day, todayOn } from "../lib/dates";
import { revealOrKeep } from "../lib/reveal";
import { plain } from "../lib/read";
import { shortTitle } from "../lib/title-dates";
import { toHash, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import type { MenuAction } from "./RowMenu";
import { Pill } from "../ui/Pill";
import { Button } from "../ui/Button";
import { Select } from "../ui/Select";
import { DateField } from "../ui/DateField";
import { Actions } from "../ui/Actions";
import { clearIfUnchanged } from "../lib/clear-if-unchanged";
import { undone } from "../lib/undo-outcome";
type Blocker = NonNullable<S["TodoView"]["blocker"]>;

/** What an action can be blocked on, for the picker: people, the other open to-dos and the questions still open or waiting
 * for an answer. Never typed; a hold with only words leaves it empty. */
function useBlockers(except: string, enabled: boolean) {
  const people = useQuery({ queryKey: ["people"], queryFn: api.people, enabled });
  const followups = useQuery({ queryKey: ["followups"], queryFn: api.followups, enabled });
  const actions = new Map<string, string>();
  const questions = new Map<string, string>();
  for (const section of followups.data ?? []) {
    for (const a of section.actions) if (a.id !== except) actions.set(a.id, a.text);
    for (const q of [...section.questions, ...(section.later ?? [])]) questions.set(q.id, q.title);
  }
  return { people: people.data ?? [], actions: [...actions], questions: [...questions] };
}

/** The row menu's entry for an action, and the small form it opens to ask what the action waits for: words, or a person, a
 * to-do or a question picked from a list. */
export function useHold(action: { id: string; on_hold?: string | null; blocker?: Blocker | null; repeat?: unknown }): { entry: MenuAction; form: ReactNode } {
  const { t } = useWords();
  const act = useAct();
  const [asking, setAsking] = useOneEditor(`${action.id}:hold`);
  const [what, setWhat] = useState("");
  const [on, setOn] = useState("");
  // The day it comes back on its own, after today; empty for a hold with no day.
  const [until, setUntil] = useState("");
  // A chore that repeats isn't waiting on anyone: it is paused until a day or a time of year, said in words.
  const repeats = !!action.repeat;
  const options = useBlockers(action.id, asking);
  const label = (id: string) =>
    options.people.find((p) => p.id === id)?.name ?? options.actions.find(([a]) => a === id)?.[1] ?? options.questions.find(([q]) => q === id)?.[1] ?? "";
  const put = async () => {
    const waiting = what.trim();
    if (!waiting && !on) return;
    const named = waiting || label(on);
    const done = await act(
      () => api.putOnHold(action.id, waiting, on || null, until || null),
      (result) => ({
        message: t("toast.put_on_hold", { what: named }),
        undo: () => undone(api.restoreHold(action.id, result.previous ?? null)),
      }),
    );
    if (done) {
      setAsking(false);
      clearIfUnchanged(setWhat, what);
      setOn((now) => (now === on ? "" : now));
      setUntil((now) => (now === until ? "" : now));
    }
  };
  const release = () =>
    void act(
      () => api.takeOffHold(action.id),
      (result) => ({ message: t("toast.taken_off_hold"), undo: () => undone(api.restoreHold(action.id, result.previous ?? null)) }),
    );
  // An action whose blocker is over still carries the hold until it is taken off, so the menu offers that.
  const held = !!action.on_hold || (!!action.blocker && action.blocker.state !== "waiting");
  const entry: MenuAction = held
    ? { id: "take-off-hold", label: t("hold.take_off"), run: release }
    : { id: "put-on-hold", label: t("hold.put"), run: () => setAsking(true) };
  const form = asking ? (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        void put();
      }}
    >
      <label className="hint" htmlFor={`hold-${action.id}`}>
        {t(repeats ? "hold.label_repeat" : "hold.label")}
      </label>
      <input
        id={`hold-${action.id}`}
        type="text"
        autoFocus
        value={what}
        onChange={(e) => setWhat(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape") setAsking(false);
        }}
      />
      {!repeats && (
        <>
      <label className="hint" htmlFor={`hold-on-${action.id}`}>
        {t("hold.on_label")}
      </label>
      <Select id={`hold-on-${action.id}`} value={on} onChange={(e) => setOn(e.target.value)}>
        <option value="">{t("hold.on_none")}</option>
        {options.people.length > 0 && (
          <optgroup label={t("hold.on_people")}>
            {options.people.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </optgroup>
        )}
        {options.actions.length > 0 && (
          <optgroup label={t("hold.on_actions")}>
            {options.actions.map(([id, text]) => (
              <option key={id} value={id}>
                {shortTitle(text)}
              </option>
            ))}
          </optgroup>
        )}
        {options.questions.length > 0 && (
          <optgroup label={t("hold.on_questions")}>
            {options.questions.map(([id, title]) => (
              <option key={id} value={id}>
                {plain(title)}
              </option>
            ))}
          </optgroup>
        )}
      </Select>
        </>
      )}
      <label className="hint" htmlFor={`hold-until-${action.id}`}>
        {t("hold.until_label")}
      </label>
      <DateField id={`hold-until-${action.id}`} min={addDays(todayOn(new Date()), 1)} value={until} onChange={(e) => setUntil(e.target.value)} />
      <Actions align="end">
        <Button variant="quiet" onClick={() => setAsking(false)}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={!what.trim() && !on}>
          {t("hold.put")}
        </Button>
      </Actions>
    </form>
  ) : null;
  return { entry, form };
}

const LETTER = "\\p{L}\\p{N}";

/** The one known person whose full name is in the words, as it is written: the longest such name, and only when no one
 * else has the same name. A first name alone or a likeness matches nobody, so a link is never to the wrong person. */
export function namedPerson(words: string, people: Array<{ id: string; name: string }>): { id: string; start: number; end: number } | null {
  const byName = new Map<string, string[]>();
  for (const p of people) byName.set(p.name, [...(byName.get(p.name) ?? []), p.id]);
  const names = [...byName.keys()].filter((n) => n.trim()).sort((a, b) => b.length - a.length);
  for (const name of names) {
    const found = new RegExp(`(?<![${LETTER}])${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![${LETTER}])`, "u").exec(words);
    if (!found) continue;
    const ids = byName.get(name)!;
    if (ids.length !== 1) return null;
    return { id: ids[0], start: found.index, end: found.index + name.length };
  }
  return null;
}

/** "Paused: what it waits for", with the date it was due before it went on hold in its tooltip. A person named in the
 * words is a link to their group in Follow-ups, where what they owe is. */
export function HoldPill(props: { what: string; due?: string | null }) {
  const { t } = useWords();
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const who = namedPerson(props.what, people.data ?? []);
  const open = (event: React.MouseEvent) => {
    if (!who) return;
    event.preventDefault();
    event.stopPropagation();
    // Follow-ups opens on the person's group; when it is already showing it does so at once.
    if (!revealOrKeep("person", who.id)) window.location.hash = toHash("work/followups");
  };
  const what = who ? (
    <>
      {props.what.slice(0, who.start)}
      <a href={viewHref("work/followups")} onClick={open}>
        {props.what.slice(who.start, who.end)}
      </a>
      {props.what.slice(who.end)}
    </>
  ) : (
    props.what
  );
  const [before, after] = t("hold.pill", { what: "\u0001" }).split("\u0001");
  return (
    <Pill tone="warn" wraps className="pill-gap" title={props.due ? t("hold.was_due", { date: day(props.due) }) : undefined}>
      {before}
      {what}
      {after}
    </Pill>
  );
}

/** A name that is a link to what it names: a person's group in Follow-ups, an action's or a question's own page. */
function BlockerName(props: { blocker: Blocker }) {
  const { blocker } = props;
  if (blocker.kind === "person") {
    const open = (event: React.MouseEvent) => {
      event.preventDefault();
      event.stopPropagation();
      if (!revealOrKeep("person", blocker.id)) window.location.hash = toHash("work/followups");
    };
    return (
      <a href={viewHref("work/followups")} onClick={open}>
        {blocker.name}
      </a>
    );
  }
  return <a href={viewHref(`records/${blocker.kind}/${blocker.id}` as never)}>{blocker.name}</a>;
}

/** Fills the one {placeholder} of a wording line with a node, so a name inside a sentence can be a link. */
function around(line: string, mark: string, inner: ReactNode): ReactNode {
  const [before, after] = line.split(mark);
  return (
    <>
      {before}
      {inner}
      {after}
    </>
  );
}

/** What a to-do or a follow-up waits on, in the words the design gives it: "Blocked, waiting on <person or action>",
 * "Waits on: <question> (<who>, sent <date>)", then "Unblocked: <who> answered <date>" once it is over; a hold with only
 * words is "Paused: …". */
export function HoldNote(props: { on_hold?: string | null; blocker?: Blocker | null; due?: string | null }) {
  const { t } = useWords();
  const { blocker } = props;
  if (blocker && blocker.state === "waiting") {
    const title = props.due ? t("hold.was_due", { date: day(props.due) }) : undefined;
    const mark = "\u0001";
    if (blocker.kind === "question") {
      const key = blocker.sent
        ? "hold.waits_on_question"
        : blocker.who
          ? "hold.waits_on_question_unsent"
          : "hold.waits_on_question_nobody";
      const line = t(key, { question: mark, who: blocker.who ?? "", date: blocker.sent ? day(blocker.sent) : "" });
      return (
        <Pill tone="warn" wraps className="pill-gap" title={title}>
          {around(line, mark, <BlockerName blocker={blocker} />)}
        </Pill>
      );
    }
    return (
      <Pill tone="warn" wraps className="pill-gap" title={title}>
        {around(t("hold.blocked", { what: mark }), mark, <BlockerName blocker={blocker} />)}
      </Pill>
    );
  }
  if (blocker) {
    const line =
      blocker.kind === "question"
        ? blocker.answered
          ? t("hold.unblocked_answered", { who: blocker.who ?? blocker.name, date: day(blocker.answered) })
          : t("hold.unblocked_answered_undated", { who: blocker.who ?? blocker.name })
        : t("hold.unblocked_done", { what: blocker.name });
    return (
      <Pill tone="need" wraps className="pill-gap">
        {line}
      </Pill>
    );
  }
  return props.on_hold ? <HoldPill what={props.on_hold} due={props.due} /> : null;
}
