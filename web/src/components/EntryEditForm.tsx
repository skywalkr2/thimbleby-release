// Change the place, the repeat or the person's part in an entry the app keeps itself (design 5.1, 7.7): the same fields the
// add form has, with the entry's own values to begin with. One change with Undo; what was not touched is left as it was.
import { useId, useState } from "react";
import { api } from "../lib/api";
import { useFormSave } from "../lib/form-save";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { DateField } from "../ui/DateField";
import { FormField } from "../ui/FormField";
import { Select } from "../ui/Select";
import { Actions } from "../ui/Actions";
import { writtenDay } from "../lib/dates";

type Every = "" | "day" | "week" | "two_weeks" | "month";
type Role = "attend" | "run" | "brief_only";
export interface EntryFields {
  where?: string | null;
  repeat?: { every: Exclude<Every, "">; until?: string | null } | null;
  role?: Role | null;
  start?: string | null;
  title?: string | null;
  /** The dates of a repeating entry that were moved or called off on their own. */
  exceptions?: unknown[] | null;
}

export function EntryEditForm(props: { entry: string; version: number; fields: EntryFields; onClose: () => void }) {
  const { t } = useWords();
  const base = useId();
  const live = { where: props.fields.where ?? "", repeat: props.fields.repeat?.every ?? ("" as Every), stops: props.fields.repeat?.until ?? "", role: props.fields.role ?? null };
  const [where, setWhere] = useState(live.where);
  const [repeat, setRepeat] = useState<Every>(live.repeat);
  const [stops, setStops] = useState(live.stops);
  // An entry with no part stays so until the person picks one: the list shows "attend" as its first choice, not as a choice made.
  const [role, setRole] = useState<Role | null>(live.role);
  // The form saves against the version it opened on: a change made meanwhile is refused and said, never written over.
  const form = useFormSave({
    kind: "event",
    id: props.entry,
    version: props.version,
    live,
    typed: { where, repeat, stops, role },
    take: (now) => {
      if (now.where !== undefined) setWhere(now.where);
      if (now.repeat !== undefined) setRepeat(now.repeat);
      if (now.stops !== undefined) setStops(now.stops);
      if (now.role !== undefined) setRole(now.role);
    },
    close: props.onClose,
  });
  const first = writtenDay(props.fields.start ?? "");
  const stopsBad = repeat !== "" && stops !== "" && first !== "" && stops < first;
  // The dates moved or called off on their own belong to the repeat they were changed in: another one starts with none.
  const forgets = (props.fields.exceptions?.length ?? 0) > 0 && repeat !== live.repeat;
  const submit = () => {
    if (stopsBad) return;
    void form.save(
      (version) => api.editEvent(props.entry, { read_version: version, where: where.trim() || null, repeat: repeat || null, repeat_until: repeat && stops ? stops : null, role }),
      (result) => ({ message: t("meeting.edit.done", { title: props.fields.title ?? "" }), undo: result.changeset ? () => api.undo(result.changeset ?? "") : undefined }),
    );
  };
  return (
    <form
      className="answer-form"
      data-edit-entry={props.entry}
      aria-labelledby={`${base}-title`}
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") props.onClose();
      }}
    >
      <h3 id={`${base}-title`}>{t("meeting.edit.title")}</h3>
      <FormField id={`${base}-where`} label={t("meeting.where")}>
        <input id={`${base}-where`} type="text" autoFocus autoComplete="off" value={where} onChange={(e) => setWhere(e.target.value)} />
      </FormField>
      <FormField id={`${base}-repeat`} label={t("meeting.repeat")}>
        <Select id={`${base}-repeat`} value={repeat} onChange={(e) => setRepeat(e.target.value as Every)}>
          <option value="">{t("meeting.repeat.none")}</option>
          {(["day", "week", "two_weeks", "month"] as const).map((every) => (
            <option key={every} value={every}>
              {t(`meeting.repeat.${every}`)}
            </option>
          ))}
        </Select>
      </FormField>
      {forgets && (
        <p className="muted" role="status" data-repeat-forgets="">
          {t("meeting.repeat_forgets")}
        </p>
      )}
      {repeat !== "" && (
        <FormField id={`${base}-stops`} label={t("meeting.repeat_until")}>
          <DateField id={`${base}-stops`} value={stops} onChange={(e) => setStops(e.target.value)} />
        </FormField>
      )}
      {stopsBad && (
        <p className="problem-note" role="alert">
          {t("meeting.repeat_until_bad")}
        </p>
      )}
      <FormField id={`${base}-role`} label={t("meeting.role")}>
        <Select id={`${base}-role`} value={role ?? "attend"} onChange={(e) => setRole(e.target.value as Role)}>
          {(["attend", "run", "brief_only"] as const).map((r) => (
            <option key={r} value={r}>
              {t(`meeting.role.${r}`)}
            </option>
          ))}
        </Select>
      </FormField>
      {form.problem && (
        <p className="problem-note" role="alert">
          {form.problem}
        </p>
      )}
      <Actions align="end">
        <Button variant="quiet" onClick={props.onClose}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={form.saving || stopsBad} reason={form.saving ? t("text.saving") : undefined}>
          {t("meeting.edit.go")}
        </Button>
      </Actions>
    </form>
  );
}
