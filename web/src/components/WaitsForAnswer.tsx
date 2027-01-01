// A change to a to-do that waits for the person's answer, said on the to-do itself: the same question as its line on Today, and the
// same answers opened in place. Both read the one list of lines, so an answer given in either place clears the other.
import { useState } from "react";
import { useQueue, type QueueLine } from "../lib/today";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { LineDetail } from "./TodayDetail";
import { useLineTitle } from "./TodayQueue";

/** Whether a line on Today asks about this record: its own question, one of several that one message asks together, or whether to
 * start the project it would go on. */
const asksAbout = (line: QueueLine, id: string): boolean =>
  line.held?.record === id || !!line.held?.todos?.includes(id) || (line.parts ?? []).some((part) => asksAbout(part, id));

export function WaitsForAnswer(props: { record: string }) {
  const queue = useQueue();
  const lines = (queue.data ?? []).filter((line) => asksAbout(line, props.record));
  return lines.map((line) => <Waiting key={line.key} line={line} />);
}

function Waiting(props: { line: QueueLine }) {
  const { t } = useWords();
  const title = useLineTitle()(props.line);
  const [open, setOpen] = useState(false);
  return (
    <div data-waits-for-answer={props.line.key}>
      <p className="hint">
        <strong>{title}</strong> {t("open.waits_answer")}{" "}
        <Button size="sm" aria-expanded={open} aria-label={t("open.waits_answer.named", { question: title })} onClick={() => setOpen(!open)}>
          {t(open ? "open.waits_answer.hide" : "open.waits_answer.act")}
        </Button>
      </p>
      {open && <LineDetail line={props.line} />}
    </div>
  );
}
