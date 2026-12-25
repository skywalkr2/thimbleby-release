// Under an answer whose changes wait for the person: what is not done yet, by name. The assistant writes its answer before
// its changes are checked, so the answer can say something was done that waits; this line comes from the state of the
// changes, never from the answer's words, and goes when none of them waits.
import type { S } from "../lib/api";
import { shortTitle } from "../lib/title-dates";
import { useWords } from "../lib/wording";

export function StillWaiting(props: { ops: S["OpView"][] | null | undefined }) {
  const { t } = useWords();
  const waiting = (props.ops ?? []).filter((op) => op.status === "held");
  if (waiting.length === 0) return null;
  return (
    <p className="hint" data-still-waiting="">
      {t("answer.still_waiting", { what: waiting.map((op) => shortTitle(op.title, op.meta.due)).join("; ") })}
    </p>
  );
}
