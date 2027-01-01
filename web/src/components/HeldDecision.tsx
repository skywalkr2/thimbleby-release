// One presentation for a decision the assistant holds for the person (design 7.6), read from the top like a short note: the question
// (above it, or drawn here for one of several), one quiet line of the words it rests on and where they came from (with the original,
// opened in place), what a yes does, what in it is a reason to look first, and the answers. No part has a label of its own. A held person, action, date, ending or organization, a project the assistant found and a draft it offered
// are all shown by this; a place that shows less says so by `part` (a Today line shows the question and the first answer),
// never by drawing its own copy. The receipt and Undo come from the answers' own run (`useAct`), the same everywhere.
import { useState, type ReactNode, type Ref } from "react";
import type { S } from "../lib/api";
import type { HeldAnswers } from "../lib/held-answers";
import { typedText } from "../lib/own-words";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Definition, DefinitionList } from "../ui/DefinitionList";
import { NoteBox } from "./NoteBox";
import styles from "./HeldDetail.module.css";
import { SourceReader } from "../ui/SourceReader";

export interface DecisionAnswer {
  id: string;
  label: string;
  run: () => void;
  /** The one filled button; the others are plain. */
  primary?: boolean;
  /** Not an answer but a way to look or to add something (open the item, add a note): it stands after the answers, unframed. */
  aside?: boolean;
  ref?: Ref<HTMLButtonElement>;
}

export interface DecisionProps {
  /** The question, for the region's name (the heading above it says it on screen, unless `asks` draws it here). */
  label: string;
  /** The question is said here, as this heading: for one of several in a list, where nothing above it asks it. */
  asks?: "h4" | "h5" | "h6";
  /** What happens if the person says yes, in one sentence. */
  effect?: string;
  /** What happens if nobody answers: it waits, and nothing changes. */
  unanswered?: string;
  /** A rule that isn't just the whole of what the person typed: their words, the rule that would be saved, and the difference. */
  rule?: { typed: string; saved: string; added: string[]; leftOut: string[] };
  /** Who would be told, in bold where it leads: only for a drop of something that reached people. */
  told?: string;
  /** The exact words it rests on, and who said them. */
  quote?: string | null;
  /** When several messages made the same proposal and it is shown once: the words each rests on (the first is `quote`). */
  quotes?: string[];
  /** The words to show in the original when none are said here: each choice says its own. */
  find?: string;
  /** What the one answer covers, each with its own box, above what the answer does. */
  choices?: ReactNode;
  /** How many messages made it; more than one says that the one answer applies to every copy. */
  copies?: number;
  reporter?: string | null;
  /** Where it came from, in words, and the saved original to open beside the words. */
  from?: string;
  source?: string | null;
  /** What it contradicts (a rule that clashes with rules in force). */
  against?: string[];
  /** Why it waits, and until when. */
  why?: string | null;
  answers: DecisionAnswer[];
  /** `full` is everything; `line` is the question's one-sentence effect and the answers only, for a place with little room. */
  part?: "full" | "line";
  /** Under the answers: a note box, a form to narrow a rule, the read-back of what it would change. */
  children?: ReactNode;
  /** Words for the original's toggle; a draft offer says "request" where a held change says "original". */
  viewLabel?: string;
  hideLabel?: string;
}

/** A rule question's words: null for any other question. */
export const ruleWords = (held: S["HeldAsk"]): DecisionProps["rule"] =>
  held.ask === "typed_rule" && held.typed ? { typed: held.typed, saved: held.item, added: held.added ?? [], leftOut: held.left_out ?? [] } : undefined;

/** What the person typed beside the rule that would be saved, with the difference named. */
export function RuleWords(props: { rule: NonNullable<DecisionProps["rule"]> }) {
  const { t } = useWords();
  const { typed, saved, added, leftOut } = props.rule;
  const differs = [
    ...added.map((words) => t("queue.held.rule.added", { words })),
    ...leftOut.map((words) => t("queue.held.rule.left_out", { words })),
  ];
  return (
    <>
      <Definition>
        <dt>{t("queue.held.rule.typed")}</dt>
        <dd data-typed="">{t("queue.held.quote", { quote: typed })}</dd>
      </Definition>
      <Definition>
        <dt>{t("queue.held.rule.saved")}</dt>
        <dd data-saved="">{t("queue.held.quote", { quote: saved })}</dd>
        {differs.map((line) => (
          <dd key={line} data-difference="">
            {line}
          </dd>
        ))}
      </Definition>
    </>
  );
}

/** The words of a rule, to write over before it is saved. */
export function RewordRule(props: { words: string; answers: HeldAnswers }) {
  const { t } = useWords();
  return <NoteBox initial={typedText(props.words)} label={t("queue.held.rule.label")} explain={t("queue.held.rule.hint")} sends={[{ label: t("queue.held.rule.save"), run: ({ text }) => props.answers.saveWords(text) }]} onClose={props.answers.closeWords} />;
}

/** How many characters of the words are said on the line when the original opens from it; the whole of them is in the original. */
const WORDS_SHOWN = 200;

function cutWords(words: string, whole: boolean): string {
  if (whole || words.length <= WORDS_SHOWN) return words;
  const cut = words.slice(0, WORDS_SHOWN);
  return `${cut.slice(0, cut.lastIndexOf(" ") > 0 ? cut.lastIndexOf(" ") : WORDS_SHOWN)}…`;
}

export function HeldDecision(props: DecisionProps) {
  const { t, tn } = useWords();
  const [showSource, setShowSource] = useState(false);
  const said = (props.quotes ?? []).length > 1 ? props.quotes! : props.quote ? [props.quote] : [];
  const full = props.part !== "line";
  const Asks = props.asks;
  const inOriginal = props.quote ?? props.find;
  const canView = Boolean(props.source && inOriginal);
  const view = showSource ? (props.hideLabel ?? t("op.hide_source")) : (props.viewLabel ?? t("op.show_source"));
  // The writer of a message is named where it came from, so only someone else it quotes is named with the words.
  const reporter = props.reporter && !props.from?.includes(props.reporter) ? props.reporter : null;
  const button = (a: DecisionAnswer) => (
    <Button ref={a.ref} key={a.id} size="sm" variant={a.primary ? (Asks ? "tonal" : "primary") : a.aside ? "quiet" : "secondary"} onClick={a.run}>
      {a.label}
    </Button>
  );
  return (
    <section className={styles.held} aria-label={props.label} data-held-decision="">
      {Asks && (
        <Asks className={styles.asks} data-held-question="">
          {props.label}
        </Asks>
      )}
      {full && (said.length > 0 || props.from) && (
        <div className={styles.said} data-held-words="">
          {said.map((quote, n) => {
            const words = cutWords(quote, !canView);
            return <p key={quote}>{n === 0 && reporter ? t("queue.held.words_by", { name: reporter, quote: words }) : t("queue.held.quote", { quote: words })}</p>;
          })}
          {props.from && <p>{props.from}</p>}
          {canView && (
            <button type="button" className="link-button" aria-expanded={showSource} aria-label={Asks ? `${view}: ${props.label}` : undefined} onClick={() => setShowSource(!showSource)}>
              {view}
            </button>
          )}
        </div>
      )}
      {full && showSource && props.source && inOriginal && <SourceReader id={props.source} quote={inOriginal} />}
      {full && props.rule && (
        <DefinitionList>
          <RuleWords rule={props.rule} />
        </DefinitionList>
      )}
      {full && props.told && (
        <p>
          <strong>{props.told}</strong>
        </p>
      )}
      {full && (props.against ?? []).length > 0 && <p>{t("queue.held.detail.against", { rules: (props.against ?? []).join("; ") })}</p>}
      {props.choices}
      {props.effect && <p data-effect="">{props.effect}</p>}
      {full && props.why && <p data-why="">{props.why}</p>}
      {full && (props.copies ?? 0) > 1 && <p data-copies="">{tn("queue.held.copies", props.copies ?? 0)}</p>}
      {full && props.unanswered && (
        <p className={styles.quiet} data-unanswered="">
          {props.unanswered}
        </p>
      )}
      <div className={styles.answers}>
        {[...props.answers.filter((a) => !a.aside), ...props.answers.filter((a) => a.aside)].map(button)}
      </div>
      {props.children}
    </section>
  );
}
