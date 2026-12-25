// Adding a to-do by hand (design 6.32): the words, the day in plain words (said back under the field), who does it (a
// list of people, the person by default), the project (a list, optional) and how it repeats (said back, as in the edit
// form). It opens as a drawer with the cursor in the words, and acts at once as the person's own, with Undo on the toast.
// Words that aren't clear keep nothing.
import { useId, useState, type ReactNode } from "react";
import { api } from "../lib/api";
import { useAct } from "../lib/act";
import { TODO_TEXT_MAX } from "../lib/todo-limits";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Drawer } from "../ui/Drawer";
import { FormField } from "../ui/FormField";
import { useTodoFields } from "./TodoFields";
import styles from "./AddTodo.module.css";
import { undoInOrder } from "../lib/undo-outcome";

function AddTodoForm(props: { onClose: () => void; text?: string; owner?: string; project?: string; when?: string }) {
  const { t } = useWords();
  const act = useAct();
  const id = useId();
  const [text, setText] = useState(props.text ?? "");
  const fields = useTodoFields({ owner: props.owner, project: props.project, when: props.when });
  const words = text.trim();
  const over = words.length - TODO_TEXT_MAX;
  const ready = !!words && over <= 0 && !!fields.owner && fields.repeatOk;
  // Why Add waits, beside it: the first thing missing.
  const reason = !words ? t("addtodo.reason.text") : over > 0 ? t("addtodo.reason.shorten") : !fields.repeatOk ? t("repeat.unclear") : undefined;
  const save = async () => {
    if (!ready) return;
    if (fields.dayUnclear()) return;
    const body = { text: words, owners: [fields.owner], ...fields.extra() };
    const made = await act(
      () => api.addTodo(body),
      (result) => ({
        message: t("addtodo.saved", { text: words }),
        undo: () => undoInOrder([...result.changesets].reverse().map((changeset) => () => api.undo(changeset))),
      }),
      undefined,
      // The same to-do pressed twice (Enter twice, a double click on Add) is made once.
      { once: `add-todo:${JSON.stringify(body)}` },
    );
    if (made) props.onClose();
  };
  return (
    <Drawer
      open
      title={t("addtodo.title")}
      onClose={props.onClose}
      dirty={!!words || fields.dirty}
      footer={
        <>
          <Button variant="quiet" onClick={props.onClose}>
            {t("action.cancel")}
          </Button>
          <Button variant="primary" type="submit" form={`${id}-form`} disabled={!ready} reason={reason}>
            {t("addtodo.save")}
          </Button>
        </>
      }
    >
      <form
        id={`${id}-form`}
        className="answer-form"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <FormField
          id={`${id}-text`}
          label={t("addtodo.text")}
          hint={over > 0 ? <span className={styles.over}>{t("addtodo.too_long", { n: over, max: TODO_TEXT_MAX })}</span> : words.length > TODO_TEXT_MAX * 0.8 ? t("addtodo.count", { n: words.length, max: TODO_TEXT_MAX }) : undefined}
        >
          <input
            id={`${id}-text`}
            type="text"
            autoFocus
            value={text}
            aria-invalid={over > 0 || undefined}
            aria-describedby={over > 0 || words.length > TODO_TEXT_MAX * 0.8 ? `${id}-text-hint` : undefined}
            onChange={(e) => setText(e.target.value)}
          />
        </FormField>
        {fields.main}
        <details className="more-options" data-add-more="">
          <summary>{t("addtodo.more")}</summary>
          {fields.more}
        </details>
      </form>
    </Drawer>
  );
}

/** Opens the add-a-to-do form: `open` for the button that starts it (with the words already typed, when it has some, and the
 * person who does it, when the page it starts from is about someone, and the project, when it is about one), `form` to render once beside it. */
export function useAddTodo(): { open: (words?: string, owner?: string, project?: string, when?: string) => void; form: ReactNode } {
  const [shown, setShown] = useState<{ text: string; owner?: string; project?: string; when?: string } | null>(null);
  return {
    open: (words, owner, project, when) =>
      setShown({ text: typeof words === "string" ? words : "", owner: typeof owner === "string" ? owner : undefined, project: typeof project === "string" ? project : undefined, when: typeof when === "string" ? when : undefined }),
    form: shown ? <AddTodoForm text={shown.text} owner={shown.owner} project={shown.project} when={shown.when} onClose={() => setShown(null)} /> : null,
  };
}
