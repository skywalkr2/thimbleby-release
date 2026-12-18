// One presentation for a decision the assistant holds for the person (design 7.6): the one place that says what will happen
// if they say yes, the words it rests on and where they came from (with the original, opened in place), why it waits, and
// the answers. A held person, action, date, ending or organization, a project the assistant found and a draft it offered
// are all shown by this; a place that shows less says so by `part` (a Today line shows the question and the first answer),
// never by drawing its own copy. The receipt and Undo come from the answers' own run (`useAct`), the same everywhere.
import { useState, type ReactNode, type Ref } from "react";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Definition, DefinitionList } from "../ui/DefinitionList";
import styles from "./HeldDetail.module.css";
import { SourceReader } from "../ui/SourceReader";

export interface DecisionAnswer {
  id: string;
  label: string;
  run: () => void;
  /** The one filled button; the others are plain. */
  primary?: boolean;
  ref?: Ref<HTMLButtonElement>;
}

export interface DecisionProps {
  /** The question, for the region's name (the heading above it says it on screen). */
  label: string;
  /** What happens if the person says yes, in one sentence. */
  effect?: string;
  /** Who would be told, in bold where it leads: only for a drop of something that reached people. */
  told?: string;
  /** The exact words it rests on, and who said them. */
  quote?: string | null;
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

export function HeldDecision(props: DecisionProps) {
  const { t } = useWords();
  const [showSource, setShowSource] = useState(false);
  const full = props.part !== "line";
  const canView = Boolean(props.source && props.quote);
  const toggle = (
    <button type="button" className="link-button" aria-expanded={showSource} onClick={() => setShowSource(!showSource)}>
      {showSource ? (props.hideLabel ?? t("op.hide_source")) : (props.viewLabel ?? t("op.show_source"))}
    </button>
  );
  return (
    <section className={styles.held} aria-label={props.label} data-held-decision="">
      <DefinitionList>
        {props.effect && (
          <Definition>
            <dt>{t("queue.held.detail.will")}</dt>
            <dd data-effect="">{props.effect}</dd>
          </Definition>
        )}
        {full && props.quote && (
          <Definition>
            <dt>{t("queue.held.detail.said")}</dt>
            <dd>
              {t("queue.held.quote", { quote: props.quote })}
              {props.reporter ? ` · ${t("queue.held.e.said_by", { name: props.reporter })}` : ""}
            </dd>
          </Definition>
        )}
        {full && props.told && (
          <Definition>
            <dd>
              <strong>{props.told}</strong>
            </dd>
          </Definition>
        )}
        {full && props.from && (
          <Definition>
            <dt>{t("queue.held.detail.source")}</dt>
            <dd>
              {props.from}
              {canView && <> {toggle}</>}
            </dd>
          </Definition>
        )}
        {full && !props.from && canView && (
          <Definition>
            <dd>{toggle}</dd>
          </Definition>
        )}
        {full && (props.against ?? []).length > 0 && (
          <Definition>
            <dt>{t("queue.held.detail.against")}</dt>
            <dd>{(props.against ?? []).join("; ")}</dd>
          </Definition>
        )}
        {full && props.why && (
          <Definition>
            <dt>{t("queue.held.detail.reason")}</dt>
            <dd>{props.why}</dd>
          </Definition>
        )}
      </DefinitionList>
      {full && showSource && props.source && props.quote && <SourceReader id={props.source} quote={props.quote} />}
      <div className={styles.answers}>
        {props.answers.map((a) => (
          <Button ref={a.ref} key={a.id} size="sm" variant={a.primary ? "primary" : "secondary"} onClick={a.run}>
            {a.label}
          </Button>
        ))}
      </div>
      {props.children}
    </section>
  );
}
