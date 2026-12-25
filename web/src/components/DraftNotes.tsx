// What stands beside a draft for the person alone, never in it nor in what Copy takes: that a password or a code was left out of it,
// and which source the week's facts are missing (engine/secrets_kept.py, engine/brief_coverage.py).
import type { Coverage } from "../lib/briefing-words";
import { behindWords } from "../lib/briefing-words";
import { useWords } from "../lib/wording";

/** That a password, a code or an account number was left out of the draft beside it. */
export function LeftOutNote(props: {
  show: boolean | null | undefined;
  /** The draft came from a change the person can correct, so asking for it again is a way too. */
  again?: boolean;
}) {
  const { t } = useWords();
  if (!props.show) return null;
  return (
    <p className="hint" role="note" data-secret-left-out="">
      {t("draft.secret_left_out")}
      {props.again && ` ${t("draft.secret_left_out.again")}`}
    </p>
  );
}

/** Which source is behind and since when, beside words made from the week's facts. Gone once the source reads again. */
export function BehindNote(props: { coverage: Coverage | null | undefined }) {
  const { t, tn } = useWords();
  const words = behindWords(props.coverage ?? undefined, t, tn);
  if (!words) return null;
  return (
    <p className="hint" role="note" data-source-behind="">
      {words}
    </p>
  );
}
