// A question that ended with nothing to read: why, and the way to ask it again. Shown wherever a question's answer would be.
import type { S } from "../lib/api";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";

/** The question's own state, for its mark: one that ended with nothing to read is never "Ready to review". */
export const askState = (item: Pick<S["AskView"], "answer" | "state" | "unanswered">): string =>
  item.unanswered ? "unanswered" : item.answer && (item.state === "review" || item.state === "done") ? "done" : item.state;

export function NoAnswer(props: { why: NonNullable<S["AskView"]["unanswered"]>; onAgain?: () => void; busy?: boolean }) {
  const { t } = useWords();
  return (
    <div className="ask-item" data-no-answer={props.why}>
      <p>{t(`ask.unanswered.${props.why}`)}</p>
      {props.onAgain && (
        <Actions>
          <Button onClick={props.onAgain} disabled={props.busy}>
            {t("ask.again")}
          </Button>
        </Actions>
      )}
    </div>
  );
}
