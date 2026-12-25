// What a list couldn't show (design 7.5): one item the app can't read never hides the rest, so the list draws the others and
// says here which one is missing, with a way to open it and, for a to-do or a question, to remove it with Undo.
import { useQuery } from "@tanstack/react-query";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { dropToast } from "../lib/drop-notes";
import { recordView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";

type List = "followups" | "open-items" | "today/queue" | "brief";

/** `read` is when the list was read (`dataUpdatedAt`): what it left out is known from that read, so it is asked for after it. */
export function NotShown(props: { list: List; read: number }) {
  const { t, tn } = useWords();
  const act = useAct();
  const found = useQuery({ queryKey: ["left-out", props.list, props.read], queryFn: () => api.leftOut(props.list), enabled: props.read > 0, placeholderData: (before) => before });
  const items = found.data ?? [];
  if (items.length === 0) return null;
  const remove = (item: S["NotShownView"]) => {
    const reason = t("not_shown.remove_reason");
    if (item.kind === "action")
      void act(
        () => api.dropAction(item.id, reason),
        (done) => ({ ...dropToast(done, t("toast.action_dropped"), (said) => t("toast.action_dropped_note", { notes: said }), { t, tn }), undo: () => api.undo(done.changeset) }),
      );
    else
      void act(
        () => api.dropQuestion(item.id, reason),
        (done) => ({ message: t("toast.question_dropped"), undo: () => api.undo(done.changeset) }),
      );
  };
  return (
    <div className="problem-note" role="status" data-not-shown={props.list}>
      <p>{tn("not_shown.said", items.length)}</p>
      <ul>
        {items.map((item) => {
          const name = item.title || t("not_shown.untitled");
          return (
            <li key={`${item.kind}:${item.id}`} data-not-shown-item={item.id}>
              <span>{name}</span>
              <Actions>
                <a href={viewHref(recordView(item.kind, item.id))} aria-label={t("not_shown.open_named", { name })}>
                  {t("not_shown.open")}
                </a>
                {item.can_remove && (
                  <Button size="sm" variant="quiet" aria-label={t("not_shown.remove_named", { name })} onClick={() => remove(item)}>
                    {t("not_shown.remove")}
                  </Button>
                )}
              </Actions>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
