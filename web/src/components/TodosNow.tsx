// The person's own to-dos for today past the first few lines of Today (design 7.7): listed under the one line that holds them, each
// with its own Done, and the choices every such to-do has in its menu. Each acts at once and has Undo.
import { useRef } from "react";
import { type S } from "../lib/api";
import { clockTime, day } from "../lib/dates";
import { useNotNow } from "../lib/not-now";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Item, ItemList } from "../ui/ItemList";
import { DoneButton } from "./DoneWays";
import { usePromiseChoices } from "./PromiseLine";
import { RowMenu } from "./RowMenu";

type Line = S["QueueLineView"];

/** Why a to-do is for today, for the grey line under its words: that it is due, with the time when it has one, or who says it
 * can't wait. */
export function todoNowWords(line: Line, t: ReturnType<typeof useWords>["t"]): string {
  if (line.state === "urgent") {
    if (line.person_you) return t("queue.todo_now.you_said");
    const name = line.person_name ?? line.sender;
    return name ? t("queue.todo_now.says", { name }) : t("queue.todo_now.message_says");
  }
  return line.at ? t("brief.card.due_today_at", { time: clockTime(line.at) }) : t("queue.todo_now.due");
}

export function TodosNow(props: { line: Line }) {
  const { t } = useWords();
  return (
    <ItemList aria-label={t("queue.todo_now.list")}>
      {(props.line.parts ?? []).map((part) => (
        <TodoNow key={part.key} line={part} />
      ))}
    </ItemList>
  );
}

function TodoNow({ line }: { line: Line }) {
  const { t } = useWords();
  const ref = useRef<HTMLLIElement>(null);
  const choices = usePromiseChoices(line, () => ref.current?.focus());
  const notNow = useNotNow();
  const text = line.text ?? "";
  const later = { id: "not-now", label: t("queue.notnow"), run: () => notNow(line.key, (put) => (put.until ? t("queue.backup.not_now_back", { day: day(put.until) }) : t("queue.notnow.done"))) };
  return (
    <Item ref={ref} tabIndex={-1} data-todo-now={line.actions?.[0]}>
      <div>
        <div>{text}</div>
        <div className="meta">{todoNowWords(line, t)}</div>
      </div>
      <Actions>
        {choices.primary && (
          <DoneButton size="sm" variant="primary" aria-label={t("today.todo.done_named", { text })} onClick={choices.primary.run}>
            {choices.primary.label}
          </DoneButton>
        )}
        <RowMenu label={text} actions={[...choices.menu, later]} />
      </Actions>
      {choices.form}
    </Item>
  );
}
