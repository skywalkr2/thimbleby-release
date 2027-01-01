// A to-do's page changes its day, its owner and its side or project where they are said (design 7.5, 7.13): "Change" opens one box in place, and the
// change is saved the moment it is picked, with Undo on the toast. Only the part that changed is sent, with the version the page
// read, so a change made elsewhere is never written over. A to-do with more than one owner changes them in the editor.
import { useState, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { ownersAfter } from "../lib/open-items";
import { useOpenedVersion } from "../lib/opened-version";
import { plainTitle } from "../lib/title-dates";
import { useWords } from "../lib/wording";
import { ChangeButton } from "../ui/DefinitionList";
import { Select } from "../ui/Select";
import { DueEditor } from "./DueEditor";
import { usePlaceItem, useWrongSide, wrongSideChoices } from "./Filed";
import { placeOptions } from "./PlaceOptions";

type Todo = { id: string; text: string; version: number };

/** The "Change" of a to-do's day: opens the date box under it. */
export function ChangeTodoDue(props: { todo: Todo & { due: string | null } }) {
  const { t } = useWords();
  const [open, setOpen] = useState(false);
  return (
    <>
      {open ? (
        <DueEditor action={props.todo} onClose={() => setOpen(false)} />
      ) : (
        <ChangeButton label={t("open.chip.due_change", { text: plainTitle(props.todo.text) })} onClick={() => setOpen(true)} />
      )}
    </>
  );
}

/** The list a Change opened: picking saves, and Escape or leaving it puts Change back with nothing changed. */
function PickInPlace(props: { label: string; value: string; onPick: (to: string) => void; onClose: () => void; children: ReactNode }) {
  return (
    <div
      onKeyDown={(e) => {
        if (e.key !== "Escape") return;
        e.stopPropagation();
        props.onClose();
      }}
    >
      <Select aria-label={props.label} autoFocus value={props.value} onChange={(e) => props.onPick(e.target.value)} onBlur={props.onClose}>
        {props.children}
      </Select>
    </div>
  );
}

/** The "Change" of a to-do's owner: a list of the people, saved when one is picked. */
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
    <PickInPlace label={t("open.chip.owner_change", { text: plainTitle(props.todo.text) })} value={from} onPick={pick} onClose={() => setOpen(false)}>
      {!from && <option value="">{t("person.choose")}</option>}
      {props.people
        .filter((p) => p.status !== "left" || p.id === from)
        .map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
    </PickInPlace>
  ) : (
    <ChangeButton
      label={t("open.chip.owner_change", { text: plainTitle(props.todo.text) })}
      onClick={() => {
        opened.open();
        setOpen(true);
      }}
    />
  );
}

/** The "Change" of a to-do's side or project: a list of every side and its projects, saved when one is picked. Where the assistant
 * placed it with the rest of its message, the list also offers taking them all to another side. Nothing while there is one place. */
export function ChangeTodoPlace(props: { todo: Todo & { project: string }; projects: S["ProjectView"][]; filed: S["FiledView"] | null }) {
  const { t, tn } = useWords();
  const [open, setOpen] = useState(false);
  const opened = useOpenedVersion(props.todo.version, "action");
  const place = usePlaceItem();
  const wrongSide = useWrongSide();
  const { todo, projects, filed } = props;
  if (projects.length < 2) return null;
  const label = t("open.chip.place_change", { text: plainTitle(todo.text) });
  const together = filed ? wrongSideChoices(filed, tn, t).filter((c) => c.all) : [];
  const pick = (to: string) => {
    setOpen(false);
    const all = together.find((c) => c.key === to);
    const found = projects.find((p) => p.id === to);
    if (all) void wrongSide("action", todo.id, { version: opened.version }, all);
    else if (found) void place({ kind: "action", id: todo.id, project: todo.project }, opened, filed, { id: to, name: found.name });
  };
  if (!open) {
    return (
      <ChangeButton
        label={label}
        onClick={() => {
          opened.open();
          setOpen(true);
        }}
      />
    );
  }
  return (
    <PickInPlace label={label} value={todo.project} onPick={pick} onClose={() => setOpen(false)}>
      {placeOptions(projects, t)}
      {together.length > 0 && (
        <optgroup label={t("filed.with_message")}>
          {together.map((c) => (
            <option key={c.key} value={c.key}>
              {c.label}
            </option>
          ))}
        </optgroup>
      )}
    </PickInPlace>
  );
}
