// What the assistant learned (design 7.18): the line under a correction's card. It is in use already, so the line says what
// was learned in plain words, the words it came from (marked when they came from outside) and where it applies, a list to
// pick from that changes it at once. "That's wrong" takes it out everywhere, with Undo. While the assistant is still
// learning the line says so.
import { useQuery } from "@tanstack/react-query";
import { useId, useMemo } from "react";
import { api, type S } from "../lib/api";
import { useKnowledgeActs } from "../lib/knowledge-acts";
import { reachWords } from "../lib/knowledge";
import { reachChoices, sideChoices, useReachNames, useReachWords, type ReachChoice } from "../lib/reach";
import { useReadable } from "../lib/readable";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import styles from "./Learned.module.css";
import { Select } from "../ui/Select";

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
  const said = entry.reach_side ? words(choices[0]) : reachWords(entry.applies_to, reach.names, wording);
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
            {words(c)}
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
  const own = entry.learned_from === "person";
  return (
    <p className={styles.evidence}>
      {t(own ? "learned.evidence.own" : "learned.evidence")} <q>{quote}</q>
      {!own && entry.trust === "untrusted" && (
        <>
          {" "}
          <span className="tag">{t("learned.from_outside")}</span>
        </>
      )}
    </p>
  );
}

/** What was learned, in use from now on. */
function InUseLine(props: { entry: Entry }) {
  const { t } = useWords();
  const { entry } = props;
  const readable = useReadable();
  const acts = useKnowledgeActs();
  return (
    <div className={styles.line} data-learned={entry.id}>
      <p className={styles.said}>
        <span className={styles.label}>{t("learned.label")}</span> {readable(entry.text)}
      </p>
      <Evidence entry={entry} />
      <div className={styles.acts}>
        <Reach entry={entry} />
        <Button size="sm" aria-label={t("knowledge.wrong_named", { text: readable(entry.text) })} onClick={() => void acts.wrong(entry)}>
          {t("knowledge.wrong")}
        </Button>
      </div>
    </div>
  );
}

/** A correction the assistant could learn nothing from: said on the row, so the person knows to expect the same mistake. */
function NothingLine() {
  const { t } = useWords();
  return (
    <p className="hint" data-learned-nothing="">
      {t("learned.nothing")}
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

/** What was learned from the corrections on a card: those about its changes (a send-back, a routed answer, a change
 * asked for) and those about its records. Nothing is drawn while there is nothing to show. */
export function LearnedLines(props: { changesets?: Array<string | null | undefined>; records?: string[] }) {
  const { t } = useWords();
  const learned = useLearned();
  const changesets = (props.changesets ?? []).filter((c): c is string => !!c);
  const records = props.records ?? [];
  const found = (learned.data?.lines ?? []).filter(
    (line) => (line.changeset && changesets.includes(line.changeset)) || records.some((r) => (line.refs ?? []).includes(r)),
  );
  if (!found.length) return null;
  return (
    <ul className={styles.lines} aria-label={t("learned.lines")}>
      {found.map((line) => (
        <li key={line.signal}>
          {line.state === "learning" ? (
            <LearningLine line={line} />
          ) : line.state === "nothing" ? (
            <NothingLine />
          ) : line.entry ? (
            <InUseLine entry={line.entry} />
          ) : null}
        </li>
      ))}
    </ul>
  );
}
