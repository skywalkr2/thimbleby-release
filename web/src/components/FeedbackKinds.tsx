// "Send feedback" from the Help menu is one entry; this is where the person says what kind. Each choice opens the form that
// kind already has: something the assistant missed, something that isn't working (offered only where a report address is
// set), or an idea or a comment.
import { useId } from "react";
import { Heading } from "react-aria-components";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { ModalPanel, DialogFooter } from "./ModalPanel";
import { useAnythingToMiss, useMissedOne } from "./MissedOne";
import styles from "./FeedbackKinds.module.css";

export function FeedbackKinds(props: { onClose: () => void; onComment: () => void; onProblem?: () => void }) {
  const { t } = useWords();
  const titleId = useId();
  const missed = useMissedOne();
  const anythingMissed = useAnythingToMiss();
  // The kind's own form opens once this one has gone, so focus is never held by two dialogs.
  const choose = (open: () => void) => () => {
    props.onClose();
    window.setTimeout(open, 0);
  };
  return (
    <ModalPanel titleId={titleId} onClose={props.onClose}>
      <Heading slot="title" id={titleId}>
        {t("feedback.kind.title")}
      </Heading>
      <p className="hint">{t("feedback.kind.ask")}</p>
      <ul className={styles.kinds}>
        <li>
          <Button onClick={choose(props.onComment)}>{t("feedback.kind.comment")}</Button>
        </li>
        {props.onProblem && (
          <li>
            <Button onClick={choose(props.onProblem)}>{t("feedback.kind.problem")}</Button>
          </li>
        )}
        {anythingMissed && (
          <li>
            <Button onClick={choose(missed)}>{t("feedback.kind.missed")}</Button>
          </li>
        )}
      </ul>
      <DialogFooter>
        <Button variant="quiet" onClick={props.onClose}>
          {t("action.close")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  );
}
