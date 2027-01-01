// What came of one correction (design 7.18), on the item it is about: the first words the person typed, then how it stands. While it is
// worked on the line says so, and what it waits for; then what it changed, by the same labels What changed uses, with Undo; that it
// changed nothing, and why; or what it asks, with the way to it. What was learned from it is drawn under it (`children`).
import { useRef, type ReactNode } from "react";
import type { S } from "../lib/api";
import { metaLine, opLabel, opWaits } from "../lib/change-words";
import { notAddedWords } from "../lib/not-added";
import { useReadable } from "../lib/readable";
import { useFieldLabel } from "../lib/records";
import { revealOrKeep } from "../lib/reveal";
import { shortTitle } from "../lib/title-dates";
import { recordView, toHash, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import styles from "./Learned.module.css";
import { useUndoAll } from "./UndoAll";

/** How many steps are named on the line; the rest are counted, and the change itself lists them all. */
const STEPS_NAMED = 4;

export function CorrectionLine(props: { told: S["CorrectionTold"]; children?: ReactNode }) {
  const { t, tn, has } = useWords();
  const readable = useReadable();
  const labelOf = useFieldLabel();
  const line = useRef<HTMLDivElement>(null);
  const { told } = props;
  const { ops = [], asks = [] } = told;
  const undo = useUndoAll(told.changeset);
  const applied = ops.filter((op) => op.status === "applied" && !(op.op === "question.add" && asks.some((q) => q.id === op.record?.id)));
  const refused = ops.filter((op) => op.status === "refused").map((op) => notAddedWords(op.not_added, t) ?? op.reason);
  const held = ops.filter(opWaits);
  const named = applied.slice(0, STEPS_NAMED);
  const more = applied.length - named.length;
  const said = shortTitle(told.said);

  const step = (op: S["OpView"]) => {
    // The line stands on the item itself, so only a step about something else names what it is about.
    const other = op.title && op.record?.id !== told.about.id ? shortTitle(op.title, op.meta.due) : "";
    return [opLabel(op, t, has), other, metaLine(op, t, labelOf)].filter(Boolean).join(" \u00b7 ");
  };
  const open = () => {
    if (!revealOrKeep("request", told.request)) window.location.hash = toHash("work/changed");
  };
  const takeBack = async () => {
    if (applied.length > 1) return undo.ask();
    // The button goes with the change it undid, so the cursor stays on the line.
    if (await undo.now()) line.current?.focus();
  };
  const sees = told.state === "stopped" || more > 0 || (told.state === "asks" && !asks.length);

  return (
    <div ref={line} tabIndex={-1} className={styles.line} data-correction={told.id} data-correction-state={told.state}>
      <p className={styles.said}>
        <span className={styles.label}>{t(told.pasted ? "corrected.pasted" : "corrected.said")}</span> <q>{said}</q>
      </p>
      <div role="status" className={styles.came}>
        {told.state === "working" && <p className={styles.said}>{t("corrected.working")}</p>}
        {told.state === "stopped" && <p className={styles.said}>{t("corrected.stopped")}</p>}
        {told.state === "undone" && <p className={styles.said}>{t("corrected.undone")}</p>}
        {told.state === "nothing" && <p className={styles.said}>{t("corrected.nothing")}</p>}
        {told.waiting && <p className={styles.hint}>{told.waiting}</p>}
        {told.why && <p className={styles.hint}>{readable(told.why)}</p>}
        {told.state !== "undone" && applied.length > 0 && (
          <>
            <p className={styles.label}>{t("corrected.changed")}</p>
            <ul className={styles.steps}>
              {named.map((op) => (
                <li key={op.index}>{step(op)}</li>
              ))}
              {more > 0 && <li>{tn("corrected.more", more)}</li>}
            </ul>
          </>
        )}
        {refused.filter(Boolean).map((why, at) => (
          <p key={at} className={styles.hint}>
            {t("corrected.not_done", { why: readable(why) })}
          </p>
        ))}
        {asks.map((q) => (
          <p key={q.id} className={styles.said}>
            <span className={styles.label}>{t("corrected.asks")}</span> <a href={viewHref(recordView("question", q.id))}>{q.title}</a>
          </p>
        ))}
        {told.state === "asks" && !asks.length && <p className={styles.said}>{tn("corrected.waits", held.length)}</p>}
      </div>
      {(applied.length > 0 || sees) && (
        <div className={styles.acts}>
          {applied.length > 0 && told.changeset && (
            <Button size="sm" aria-label={t("corrected.undo_named", { said })} onClick={() => void takeBack()}>
              {t("toast.undo")}
            </Button>
          )}
          {sees && (
            <Button size="sm" variant="quiet" onClick={open}>
              {t(told.state === "stopped" ? "corrected.see.stopped" : "corrected.see")}
            </Button>
          )}
        </div>
      )}
      {undo.dialog}
      {props.children}
    </div>
  );
}
