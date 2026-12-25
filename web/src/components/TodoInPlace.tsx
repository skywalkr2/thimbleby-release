// A to-do's page changes its day and its owner where they are said (design 7.5, 7.13): "Change" opens one box in place, and the
// change is saved the moment it is picked, with Undo on the toast. Only the part that changed is sent, with the version the page
// read, so a change made elsewhere is never written over. A to-do with more than one owner changes them in the editor.
import { useState } from "react";
import { api } from "../lib/api";
import { useAct } from "../lib/act";
import { ownersAfter } from "../lib/open-items";
import { useOpenedVersion } from "../lib/opened-version";
import { plainTitle } from "../lib/title-dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Select } from "../ui/Select";
import { DueEditor } from "./DueEditor";

type Todo = { id: string; text: string; version: number };

/** The "Change" beside a to-do's day: opens the date box under it. */
export function ChangeTodoDue(props: { todo: Todo & { due: string | null } }) {
  const { t } = useWords();
  const [open, setOpen] = useState(false);
  return (
    <>
      {open ? (
        <DueEditor action={props.todo} onClose={() => setOpen(false)} />
      ) : (
        <Button variant="quiet" size="sm" aria-label={t("open.chip.due_change", { text: plainTitle(props.todo.text) })} onClick={() => setOpen(true)}>
          {t("record.change")}
        </Button>
      )}
    </>
  );
}

/** The "Change" beside a to-do's owner: a list of the people, saved when one is picked. */
export function ChangeTodoOwner(props: { todo: Todo; owners: Array<{ person: string; team?: string }>; people: Array<{ id: string; name: string; status?: string }> }) {
  const { t } = useWords();
  const act = useAct();
  const [open, setOpen] = useState(false);
  const opened = useOpenedVersion(props.todo.version, "action");
  if (props.owners.length > 1) return null;
  const from = props.owners[0]?.person ?? "";
  const pick = (to: string) => {
    setOpen(false);
    if (!to || to === from) return;
    const after = from ? ownersAfter(props.owners as Parameters<typeof ownersAfter>[0], from, to) : [{ person: to }];
    void act(
      () => api.editRecord({ kind: "action", id: props.todo.id, fields: { owners: after }, read_version: opened.version }),
      (result) => ({
        message: t("record.owner_saved", { text: plainTitle(props.todo.text), name: props.people.find((p) => p.id === to)?.name ?? "" }),
        undo: async () => {
          return api.undo(result.changeset);
        },
      }),
      undefined,
      { once: `owner-chip:${props.todo.id}:${to}`, key: `todo:${props.todo.id}`, changed: opened.changed },
    );
  };
  return open ? (
    <Select aria-label={t("open.chip.owner_change", { text: plainTitle(props.todo.text) })} autoFocus value={from} onChange={(e) => pick(e.target.value)}>
      {!from && <option value="">{t("person.choose")}</option>}
      {props.people
        .filter((p) => p.status !== "left" || p.id === from)
        .map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
    </Select>
  ) : (
    <Button
      variant="quiet"
      size="sm"
      aria-label={t("open.chip.owner_change", { text: plainTitle(props.todo.text) })}
      onClick={() => {
        opened.open();
        setOpen(true);
      }}
    >
      {t("record.change")}
    </Button>
  );
}
