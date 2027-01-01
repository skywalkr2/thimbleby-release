// What came of a correction and what the assistant learned from it (design 7.18). On the item itself each correction is a line: its
// first words, then that it is being worked on or what it waits for, and then what it changed, with Undo, that it changed nothing and
// why, or what it asks. What was learned stands under its own correction, or on its own under the card of a change. It is in use already, so the line says what
// was learned in plain words, the words it came from (marked when they came from outside) and where it applies, a list to
// pick from that changes it at once. "That's wrong" takes it out everywhere, with Undo. While the assistant is still
// learning the line says so.
import { useQuery } from "@tanstack/react-query";
import { useId, useMemo, useState } from "react";
import { api, type S } from "../lib/api";
import { useAfterWrong } from "../lib/after-wrong";
import { useKnowledgeActs } from "../lib/knowledge-acts";
import { monthDay } from "../lib/dates";
import { mailWords, reachWords } from "../lib/knowledge";
import { fromSomebodyElse } from "../lib/outside-mark";
import { reachChoices, sideChoices, useReachNames, useReachWords, type ReachChoice } from "../lib/reach";
import { useReadable } from "../lib/readable";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import styles from "./Learned.module.css";
import { Select } from "../ui/Select";
import { CorrectionLine } from "./CorrectionLine";
import { RightInstead } from "./RightInstead";

type Entry = S["KnowledgeView"];

/** A project's name for a line of words; a project that is gone reads as "a project". */
export function useProjectNames(): (id: string) => string {
  const { t } = useWords();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const names = new Map((projects.data ?? []).map((p) => [p.id, p.name]));
  return (id) => names.get(id) ?? t("reach.unknown_project");
}

export function useLearned() {
  return useQuery({ queryKey: ["learned"], queryFn: api.learned });
}

/** Where an entry applies, as a list to pick from: a wider choice takes hold at once, with Undo. */
function Reach(props: { entry: Entry }) {
  const wording = useWords();
  const { t } = wording;
  const id = useId();
  const saidId = `${id}-said`;
  const acts = useKnowledgeActs();
  const words = useReachWords(useProjectNames());
  const reach = useReachNames();
  const { entry } = props;
  // What was learned on one side reaches that side only, unless the person picks every side.
  const choices = useMemo(
    () => (entry.reach_side ? sideChoices(entry.applies_to, entry.reach_side_name ?? "") : reachChoices(entry.applies_to)),
    [entry.applies_to, entry.reach_side, entry.reach_side_name],
  );
  // Whose mail it is for stands with every reach: picking where it applies doesn't change it.
  const mail = mailWords(entry, wording);
  const said = entry.reach_side ? [mail, words(choices[0])].filter(Boolean).join(" \u00b7 ") : reachWords(entry.applies_to, reach.names, wording, entry);
  const change = (chosen: ReachChoice["id"]) => {
    const picked = choices.find((c) => c.id === chosen);
    if (picked && chosen !== "current") void acts.narrow(entry, picked.scope, chosen === "every-side");
  };
  return (
    <span className={styles.reach}>
      <label htmlFor={id}>{t("learned.applies_to")}</label>
      <Select id={id} value="current" aria-describedby={saidId} onChange={(e) => change(e.target.value as ReachChoice["id"])}>
        {choices.map((c) => (
          <option key={c.id} value={c.id}>
            {mail && c.id === "current" ? said : [mail, words(c)].filter(Boolean).join(" \u00b7 ")}
          </option>
        ))}
      </Select>
      <span id={saidId} className={styles.reachSaid} data-reach-said="">
        {said}
      </span>
    </span>
  );
}

/** The words an entry was learned from: the person's own are quoted as theirs, and words that came from a message are marked
 * as the message's, not theirs. */
function Evidence(props: { entry: Entry }) {
  const { t } = useWords();
  const { entry } = props;
  const quote = entry.evidence?.quote;
  if (!quote) return null;
  const own = entry.quotes_you ?? false;
  return (
    <p className={styles.evidence}>
      {t(own ? "learned.evidence.own" : "learned.evidence")} <q>{quote}</q>
      {!own && fromSomebodyElse(entry) && (
        <>
          {" "}
          <span className="tag">{t("learned.from_outside")}</span>
        </>
      )}
    </p>
  );
}

/** What was learned, in use from now on. */
function InUseLine(props: { entry: Entry; earlier: string | null; onWrong: () => void }) {
  const { t } = useWords();
  const { entry } = props;
  const readable = useReadable();
  return (
    <div className={styles.line} data-learned={entry.id}>
      <p className={styles.said}>
        <span className={styles.label}>{props.earlier ? t("learned.label.earlier", { day: monthDay(props.earlier) }) : t("learned.label")}</span> {readable(entry.text)}
      </p>
      <Evidence entry={entry} />
      <div className={styles.acts}>
        <Reach entry={entry} />
        <Button size="sm" aria-label={t("knowledge.wrong_named", { text: readable(entry.text) })} onClick={props.onWrong}>
          {t("knowledge.wrong")}
        </Button>
      </div>
    </div>
  );
}

/** A correction the assistant could learn nothing from: said on the row, so the person knows it is about later to-dos only. */
function NothingLine(props: { changed: boolean }) {
  const { t } = useWords();
  return (
    <p className={`hint ${styles.hint}`} data-learned-nothing="">
      {t(props.changed ? "learned.nothing.changed" : "learned.nothing")}
    </p>
  );
}

function LearningLine(props: { line: S["LearnedLine"] }) {
  const { t } = useWords();
  return (
    <div className={styles.line} role="status">
      <p className={styles.said}>{t("learned.learning")}</p>
      {props.line.waiting && <p className={styles.hint}>{props.line.waiting}</p>}
    </div>
  );
}

/** What was learned, or in its place the box that asks what is right instead of it. */
function LearnedPlace(props: { line: S["LearnedLine"]; after: ReturnType<typeof useAfterWrong<Entry>>; readable: (text: string) => string; onWrong: () => void }) {
  const { after } = props;
  const entry = props.line.entry!;
  const place = after.places.find((p) => p.item.id === entry.id);
  if (place && place.shows !== "item") return <RightInstead entry={entry} text={props.readable(entry.text)} said={place.said} onSaid={(said) => after.said(entry, said)} />;
  return (
    <InUseLine
      entry={entry}
      earlier={props.line.earlier ? (props.line.at ?? null) : null}
      onWrong={() => {
        props.onWrong();
        void after.wrong(entry);
      }}
    />
  );
}

/** The corrections there is nothing left to do about, and how long a row in a list still tells of one. */
const SETTLED = new Set<S["CorrectionTold"]["state"]>(["changed", "undone", "nothing"]);
const ROW_KEEPS_MS = 86_400_000;

/** The corrections of a card's records, newest first, each with what came of it and what was learned from it, then what else was
 * learned about them or from the card's changes (a send-back, a routed answer, a change asked for). Nothing is drawn while there is
 * nothing to show. A row in a list keeps a correction that is over for a day, so the list stays short; the item's own `page` keeps it
 * for as long as it is told at all. */
export function LearnedLines(props: { changesets?: Array<string | null | undefined>; records?: string[]; page?: boolean }) {
  const { t } = useWords();
  const learned = useLearned();
  const changesets = (props.changesets ?? []).filter((c): c is string => !!c);
  const records = props.records ?? [];
  const readable = useReadable();
  const entries = useMemo(() => (learned.data?.lines ?? []).flatMap((line) => (line.state === "learned" && line.entry ? [line.entry] : [])), [learned.data]);
  const after = useAfterWrong(entries);
  // The line something was taken out of leaves the list; it stays here for what the person says instead.
  const [asked, setAsked] = useState<S["LearnedLine"][]>([]);
  const lines = learned.data?.lines ?? [];
  const open = after.places.filter((p) => p.shows !== "item");
  const held = asked.filter((line) => open.some((p) => p.item.id === line.entry?.id) && !lines.some((l) => l.signal === line.signal));
  const about = (learned.data?.corrections ?? []).filter((c) => records.includes(c.about.id));
  const told = props.page ? about : about.filter((c) => !SETTLED.has(c.state) || Date.now() - Date.parse(c.at) < ROW_KEEPS_MS);
  const past = new Set(about.filter((c) => !told.includes(c)).map((c) => c.id));
  const found = [...lines, ...held].filter(
    (line) => !(line.under && past.has(line.under)) && ((line.changeset && changesets.includes(line.changeset)) || records.some((r) => (line.refs ?? []).includes(r))),
  );
  if (!found.length && !told.length) return null;
  const taught = (line: S["LearnedLine"]) =>
    line.state === "learning" ? (
      <LearningLine key={line.signal} line={line} />
    ) : line.state === "nothing" ? (
      <NothingLine key={line.signal} changed={line.still_changed} />
    ) : line.entry ? (
      <LearnedPlace key={line.entry.id} line={line} after={after} readable={readable} onWrong={() => setAsked((now) => [...now.filter((l) => l.signal !== line.signal), line])} />
    ) : null;
  const under = new Set(told.map((c) => c.id));
  return (
    <ul className={styles.lines} aria-label={t(told.length ? "corrected.lines" : "learned.lines")}>
      {told.map((c) => (
        <li key={c.id}>
          <CorrectionLine told={c}>{found.filter((line) => line.under === c.id).map(taught)}</CorrectionLine>
        </li>
      ))}
      {found
        .filter((line) => !line.under || !under.has(line.under))
        .map((line) => (
          <li key={line.signal}>{taught(line)}</li>
        ))}
    </ul>
  );
}
