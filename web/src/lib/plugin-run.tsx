// Starting what a plugin offers, from any screen: a person action opens its review; a kind of AI work first shows where it goes and
// what it may cost, with the person's note when it needs one, and starts when they press Start. Render `review` once beside the
// buttons.
import { useCallback, useState } from "react";
import type { ActionTarget } from "../components/ActionReview";
import { useActionReview } from "../components/ActionReview";
import { restoreFocus } from "../components/ModalPanel";
import { TaskNote } from "../components/TaskNote";
import { api } from "./api";
import { useAct } from "./act";
import type { Offer } from "./plugin-actions";
import { useWords } from "./wording";

type Asking = { offer: Offer; target: ActionTarget; opener?: () => HTMLElement | null | undefined };

export function usePluginRun() {
  const { t } = useWords();
  const act = useAct();
  const { start, review } = useActionReview();
  const [asking, setAsking] = useState<Asking | null>(null);
  const startTask = useCallback(
    (offer: Offer, target: ActionTarget, note: string) =>
      act(
        () => api.startTask(offer.name, target, note),
        () => ({ message: t("task.started", { what: offer.label }) }),
      ),
    [act, t],
  );
  const run = useCallback(
    (offer: Offer, target: ActionTarget, returnTo?: () => HTMLElement | null | undefined) => {
      if (offer.is === "action") {
        start({ name: offer.name, label: offer.label, on: offer.on }, target, returnTo);
        return;
      }
      setAsking({ offer, target, opener: returnTo });
    },
    [start],
  );
  const close = () => {
    if (asking?.opener) restoreFocus(asking.opener);
    setAsking(null);
  };
  const ask = asking ? (
    <TaskNote
      label={asking.offer.label}
      task={asking.offer.name}
      about={asking.target}
      needsNote={!!asking.offer.needsNote}
      onCancel={close}
      onStart={(note) => {
        const { offer, target } = asking;
        setAsking(null);
        void startTask(offer, target, note);
      }}
    />
  ) : null;
  return {
    run,
    review: (
      <>
        {review}
        {ask}
      </>
    ),
  };
}
