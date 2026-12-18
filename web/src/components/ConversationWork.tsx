// From a private discussion to work on one side (design 6.25, "From a private discussion to scoped work"). The step shows, before
// anything is made, the instruction (it starts as the person's own latest message, never the assistant's words, and they edit and
// confirm it), the originals that may go with it (saved inputs the discussion drew on that sit on that side, each ticked by the
// person), the ones that stay out (on another side; a title only when the person may see it there) and that every message and
// answer stays private. Confirming makes one piece of work bound to that side; the server checks each ticked original again.
// The discussion stays open. Nothing here calls an AI account until the work runs.
import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { api } from "../lib/api";
import { useAct } from "../lib/act";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { Drawer } from "../ui/Drawer";
import { FormField } from "../ui/FormField";
import { Skeleton } from "../ui/Skeleton";

export function ConversationWork(props: { kind: string; id: string; side: string; sideName: string; onClose: () => void }) {
  const { t } = useWords();
  const act = useAct();
  const base = useId();
  const step = useQuery({
    queryKey: ["conversation-work", props.kind, props.id, props.side],
    queryFn: () => api.workStep(props.kind, props.id, props.side),
    // What the person is editing is never replaced by a later read of the same step.
    staleTime: Infinity,
    gcTime: 0,
  });
  const [edited, setEdited] = useState<string | null>(null);
  const [ticked, setTicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const instruction = edited ?? step.data?.instruction ?? "";
  const title = t("conversation.work.title", { side: props.sideName });

  const make = async () => {
    if (busy || !instruction.trim()) return;
    setBusy(true);
    const made = await act(
      () => api.makeWork(props.kind, props.id, { side: props.side, instruction: instruction.trim(), originals: ticked }),
      (m) => ({ message: t("conversation.work.toast", { side: m.side_name }) }),
    );
    setBusy(false);
    if (made) props.onClose();
  };

  return (
    <Drawer
      open
      title={title}
      onClose={props.onClose}
      dirty={edited !== null || ticked.length > 0}
      footer={
        <>
          <Button variant="quiet" onClick={props.onClose}>
            {t("action.cancel")}
          </Button>
          <Button variant="primary" type="submit" form={`${base}-form`} disabled={busy || step.isPending || !instruction.trim()}>
            {t("conversation.work.go")}
          </Button>
        </>
      }
    >
      {step.isPending ? (
        <Skeleton rows={3} />
      ) : (
        <form
          id={`${base}-form`}
          data-conversation-work=""
          onSubmit={(e) => {
            e.preventDefault();
            void make();
          }}
        >
          <FormField id={`${base}-instruction`} label={t("conversation.work.instruction")}>
            <textarea id={`${base}-instruction`} autoFocus value={instruction} onChange={(e) => setEdited(e.target.value)} aria-describedby={`${base}-hint`} />
            <span id={`${base}-hint`} className="hint">
              {t("conversation.work.instruction_hint")}
            </span>
          </FormField>
          {step.data && step.data.goes.length > 0 ? (
            <CheckboxGroup legend={t("conversation.work.originals")} data-work-originals="">
              {step.data.goes.map((o) => (
                <label key={o.source} className="check-line">
                  <input
                    type="checkbox"
                    checked={ticked.includes(o.source)}
                    onChange={(e) => setTicked((now) => (e.target.checked ? [...now, o.source] : now.filter((s) => s !== o.source)))}
                  />
                  <span>
                    {o.title} <span className="hint">{t(`conversation.sources.origin.${o.origin}`)}{o.outside ? ` · ${t("conversation.work.outside")}` : ""}</span>
                  </span>
                </label>
              ))}
            </CheckboxGroup>
          ) : (
            <p className="hint">{t("conversation.work.originals_none")}</p>
          )}
          {step.data && step.data.stays_out.length > 0 && (
            <div data-work-stays-out="">
              <span className="what">{t("conversation.work.stays_out")}</span>
              <ul className="plain-list">
                {step.data.stays_out.map((o, i) => (
                  <li key={i}>{o.title ?? t("conversation.work.stays_untitled")}</li>
                ))}
              </ul>
            </div>
          )}
          <p className="hint" data-work-private="">
            {t("conversation.work.private")}
          </p>
        </form>
      )}
    </Drawer>
  );
}
