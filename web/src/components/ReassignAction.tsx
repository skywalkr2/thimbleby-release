// Reassigning an action from its row (design 6.9, 7.5): "Reassign…" asks who (a list of people, the cursor in it) and
// acts at once with Undo. On a to-do that has several owners it first asks whose part is changing, so the others stay.
// The change is the person's own edit of the owners, so it is a correction the assistant learns from.
import { useOneEditor } from "../lib/one-editor";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { ownersAfter } from "../lib/open-items";
import { useOpenedVersion } from "../lib/opened-version";
import { useWords } from "../lib/wording";
import { PersonPicker } from "./PersonPicker";
import type { MenuAction } from "./RowMenu";
import { Button } from "../ui/Button";
import { WhosePart } from "./WhosePart";
import { Actions } from "../ui/Actions";
type Target = { id: string; version: number; owners: S["OpenActionView"]["owners"] };

/** The picker and its Undo, for a place that shows the form itself (Today's suggested escalation); the menu entry below
 * wraps it. `from` is the owner being replaced: the first one when the action has just one. */
export function ReassignForm(props: { action: Target; from?: string; onDone?: () => void; onCancel?: () => void; label?: string; /** False where the form is only shown, not opened by the person: the list then doesn't take the cursor. */ autoFocus?: boolean }) {
  const { t } = useWords();
  const act = useAct();
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const id = useId();
  const box = useRef<HTMLDivElement>(null);
  const { action } = props;
  const opened = useOpenedVersion(action.version, "action");
  const [from, setFrom] = useState(props.from ?? (action.owners.length === 1 ? action.owners[0].person : ""));
  // The person picked before anyone's part was: kept on the form, and saved once the part is chosen.
  const [waiting, setWaiting] = useState("");
  const takesCursor = props.autoFocus ?? true;
  useEffect(() => {
    if (takesCursor) box.current?.querySelector<HTMLElement>("[data-ui=select]")?.focus();
  }, [takesCursor]);
  const nameOf = (person: string) => people.data?.find((p) => p.id === person)?.name ?? "";
  const choose = async (to: string, part: string) => {
    const asks = !part && action.owners.length > 0;
    setWaiting(asks ? to : "");
    if (!to || asks) return;
    const name = nameOf(to);
    const owners = action.owners.length === 0 ? [{ person: to }] : ownersAfter(action.owners, part, to);
    const done = await act(
      () => api.editRecord({ kind: "action", id: action.id, fields: { owners }, read_version: opened.version }),
      (result) => ({ message: t("open.reassigned", { name }), undo: () => api.undo(result.changeset) }),
      undefined,
      { once: `reassign:${action.id}:${to}`, key: `todo:${action.id}`, changed: opened.changed },
    );
    if (done) props.onDone?.();
  };
  return (
    <div className="answer-form" ref={box} onKeyDown={(e) => e.key === "Escape" && props.onCancel?.()}>
      {action.owners.length > 1 && !props.from && (
        <WhosePart
          id={`${id}-from`}
          owners={action.owners}
          value={from}
          onChange={(part) => {
            setFrom(part);
            if (part && waiting) void choose(waiting, part);
          }}
          ask={waiting ? t("open.reassign.whose", { name: nameOf(waiting) }) : null}
        />
      )}
      <PersonPicker
        label={props.label ?? t("open.reassign.to")}
        value={waiting}
        suggested={[]}
        people={(people.data ?? []).filter((p) => p.status !== "left")}
        onChange={(to) => void choose(to, from)}
      />
      {props.onCancel && (
        <Actions align="end">
          <Button variant="quiet" onClick={props.onCancel}>
            {t("action.cancel")}
          </Button>
        </Actions>
      )}
    </div>
  );
}

/** The row menu's "Reassign…" entry, and the form it opens. `onClosed` runs when the form goes, so the row can take focus
 * back. */
export function useReassign(action: Target, onClosed?: () => void, from?: string): { entry: MenuAction; form: ReactNode } {
  const { t } = useWords();
  const [open, setOpen] = useOneEditor(`${action.id}:reassign`);
  const close = () => {
    setOpen(false);
    onClosed?.();
  };
  const entry: MenuAction = { id: "reassign", label: t("open.reassign"), run: () => setOpen(true) };
  const form = open ? <ReassignForm action={action} from={from} onDone={close} onCancel={close} /> : null;
  return { entry, form };
}
