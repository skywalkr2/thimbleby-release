// An entry's and a note's "Edit details" (design 7.5), one editor like the to-do's: a drawer from the right with the words a person
// uses for each part (what, the day, when it starts and ends, where, which side or project, their part in it), never the record's own
// fields with their stored names and values. Cancel and Save are pinned at its foot; a save sends only what changed, as the person's
// own edit with Undo. A refusal because it changed since the editor opened keeps what was typed and says so.
import { useId, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ApiError, api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { addDays, inputOn, writtenDay } from "../lib/dates";
import { staleWords, useOpenedVersion } from "../lib/opened-version";
import { useSides } from "../lib/sides";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { DateField } from "../ui/DateField";
import { Drawer } from "../ui/Drawer";
import { FormField } from "../ui/FormField";
import { Select } from "../ui/Select";
import { endOf } from "./EventActs";
import { ProjectPicker } from "./ProjectPicker";
import { pastedNumber } from "../lib/deliveries";

type Role = "attend" | "run" | "brief_only";
type Record_ = S["GenericRecordView"];

const text = (value: unknown): string => (typeof value === "string" ? value : "");
/** The day and the time of day a stored start or end reads as ("2026-11-11T18:30:00" is Nov 11 at 18:30); a bare day has no time. One
 * stored with its distance from UTC, as a move writes it, is read on the person's own clock. */
export const splitMoment = (value: unknown): { day: string; time: string } => {
  const written = text(value);
  const stored = /T.*(?:Z|[+-]\d{2}:?\d{2})$/.test(written) ? inputOn(new Date(written)) : written;
  return { day: writtenDay(stored), time: stored.length > 10 ? stored.slice(11, 16) : "" };
};
/** A stored start or end from a day and a time of day: the day alone is an all-day entry. */
export const joinMoment = (day: string, time: string): string => (time ? `${day}T${time}:00` : day);

/** Saves an editor's fields against the version it opened on; `open` is for an editor that opens later than its screen. */
export function useSave(record: Record_, onClose: () => void) {
  const { t } = useWords();
  const act = useAct();
  const opened = useOpenedVersion(record.version, record.kind);
  const [stale, setStale] = useState<ReturnType<typeof staleWords> | null>(null);
  // A save is out, or was refused and the record is being read again: the editor takes no other press meanwhile.
  const [saving, setSaving] = useState(false);
  const save = async (fields: Record<string, unknown>, said: string, occurrence?: string) => {
    if (saving || Object.keys(fields).length === 0) return;
    setSaving(true);
    let done: unknown;
    try {
      done = await act(
        () => api.editRecord({ kind: record.kind, id: record.id, fields, read_version: opened.version, ...(occurrence ? { opened: occurrence } : {}) }),
        (result) => ({ message: said, undo: () => api.undo(result.changeset) }),
        (err) => {
          // Changed since the editor opened: what was typed stays, and the editor says why nothing was saved.
          if (opened.refused(err) || (err instanceof ApiError && err.status === 409)) setStale(staleWords(err, "entry.edit.stale"));
          else throw err;
        },
      );
      if (done === undefined) await opened.caughtUp();
    } finally {
      setSaving(false);
    }
    if (done) onClose();
  };
  const open = () => {
    setStale(null);
    opened.open();
  };
  return { save, saving, open, stale: stale !== null, note: stale ? <p className="problem-note" role="alert">{t(stale)}</p> : null };
}

/** The editor of a calendar entry the app keeps itself. */
export function EntryEditor(props: {
  record: Record_;
  onClose: () => void;
  /** For an entry that repeats: the date its page is about, when the rule had it. Its first one may be long over. */
  occurrence?: string;
}) {
  const { t } = useWords();
  const { justMe } = useSides();
  const id = useId();
  // What the editor opened on: a value a later read brings in is not one the person changed.
  const [f] = useState(props.record.fields);
  // What is typed over the shown date's day and time is about that date, and the others move with it.
  const [opened] = useState(props.occurrence);
  const first = splitMoment(opened ?? f.start);
  const last = splitMoment(opened ? endOf(opened, text(f.start), text(f.end)) : f.end);
  const [title, setTitle] = useState(text(f.title));
  const [on, setOn] = useState(first.day);
  const [at, setAt] = useState(first.time);
  const [until, setUntil] = useState(last.time);
  const [where, setWhere] = useState(text(f.where));
  const [project, setProject] = useState(text(f.project));
  const [role, setRole] = useState<Role>((text(f.role) as Role) || "attend");
  // A delivery's tracking number and carrier: the number is what the person pastes, the carrier is worked out from it unless picked.
  const kept = (f.delivery ?? {}) as Record<string, unknown>;
  const [tracking, setTracking] = useState(text(kept.tracking));
  const [carrier, setCarrier] = useState(text(kept.carrier));
  const carriers = useQuery({ queryKey: ["delivery-carriers"], queryFn: api.deliveryCarriers, enabled: !!f.delivery });
  // An entry with no part stays so until the person picks one: "attend" is the list's first choice, not a choice made.
  const [roleTouched, setRoleTouched] = useState(false);
  const { save, saving, note } = useSave(props.record, props.onClose);
  // An entry that runs past midnight ends on a later day than it starts; the editor keeps that many days between them, so its
  // end time of day may be earlier than its start and moving the day moves both.
  const daysBetween = first.day && last.day ? Math.max(0, Math.round((Date.parse(`${last.day}T12:00:00Z`) - Date.parse(`${first.day}T12:00:00Z`)) / 86_400_000)) : 0;
  const spanDays = last.time ? daysBetween : 0;
  // A delivery is a stretch of days, not something attended: it has no times of day and no part to play.
  const delivery = !!f.delivery;
  // The end as the form would write it: with times, that many days after the day; an all-day entry over several days keeps
  // its last day, moved with the first.
  const endFor = (day: string, start: string, stop: string): string | null =>
    !day ? null : start && stop ? joinMoment(addDays(day, spanDays), stop) : !start && !stop && last.day && !last.time ? addDays(day, daysBetween) : null;
  const endBad = until !== "" && at !== "" && spanDays === 0 && until <= at;
  const fields: Record<string, unknown> = {};
  if (title.trim() && title.trim() !== text(f.title)) fields.title = title.trim();
  // A save sends only what the person changed: each value the form would write is set against the one it opened with, so
  // opening and closing it changes nothing, whatever the stored value's shape.
  const nextStart = joinMoment(on, at);
  if (on && nextStart !== joinMoment(first.day, first.time)) fields.start = nextStart;
  const nextEnd = endFor(on, at, until);
  if (nextEnd !== endFor(first.day, first.time, last.time)) {
    fields.end = nextEnd;
    // An end is on the shown date's day, which only its start tells from the first one's.
    if (opened && on) fields.start = nextStart;
  }
  if (where.trim() !== text(f.where)) fields.where = where.trim() || null;
  if (project !== text(f.project)) fields.project = project || null;
  if (roleTouched && role !== text(f.role)) fields.role = role;
  if (!!f.delivery && (pastedNumber(tracking) !== pastedNumber(text(kept.tracking)) || carrier !== text(kept.carrier))) {
    fields.delivery = { ...((props.record.fields.delivery ?? {}) as Record<string, unknown>), tracking: pastedNumber(tracking) || null, carrier: carrier || null };
  }
  const changed = Object.keys(fields).length > 0;
  const reason = !title.trim() ? t("meeting.add_why_name") : !on ? t("meeting.add_why_day") : endBad ? t("meeting.add_why_times") : !changed ? t("open.edit.reason.unchanged") : undefined;
  const ready = !!title.trim() && !!on && !endBad && changed;
  return (
    <Drawer
      open
      title={t("entry.edit.title")}
      onClose={props.onClose}
      dirty={changed}
      footer={
        <>
          <Button variant="quiet" onClick={props.onClose}>
            {t("action.cancel")}
          </Button>
          <Button variant="primary" type="submit" form={`${id}-form`} disabled={!ready || saving} reason={reason}>
            {t("open.edit.save")}
          </Button>
        </>
      }
    >
      <form
        id={`${id}-form`}
        className="answer-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (ready) void save(fields, t("meeting.edit.done", { title: title.trim() }), fields.start === undefined ? undefined : opened);
        }}
      >
        <FormField id={`${id}-what`} label={t("meeting.what")}>
          <input id={`${id}-what`} type="text" autoFocus autoComplete="off" value={title} onChange={(e) => setTitle(e.target.value)} />
        </FormField>
        <div className="meeting-times">
          <FormField id={`${id}-day`} label={t("meeting.day")}>
            <DateField id={`${id}-day`} value={on} onChange={(e) => setOn(e.target.value)} />
          </FormField>
          {!delivery && (
            <>
          <FormField id={`${id}-time`} label={t("meeting.time")}>
            <DateField id={`${id}-time`} kind="time" value={at} placeholder={t("meeting.time_placeholder")} onChange={(e) => setAt(e.target.value)} />
          </FormField>
          <FormField id={`${id}-until`} label={t("meeting.until")}>
            <DateField id={`${id}-until`} kind="time" value={until} disabled={at === ""} placeholder={at === "" ? t("meeting.time_placeholder") : t("meeting.until_placeholder")} aria-invalid={endBad || undefined} onChange={(e) => setUntil(e.target.value)} />
          </FormField>
            </>
          )}
        </div>
        {opened && <p className="hint">{t("entry.edit.every_date")}</p>}
        {endBad && (
          <p className="problem-note" role="alert">
            {t("meeting.until_bad")}
          </p>
        )}
        <FormField id={`${id}-where`} label={t("meeting.where")}>
          <input id={`${id}-where`} type="text" autoComplete="off" value={where} onChange={(e) => setWhere(e.target.value)} />
        </FormField>
        {delivery && (
          <>
            <FormField id={`${id}-tracking`} label={t("record.delivery.tracking_label")}>
              <input id={`${id}-tracking`} type="text" autoComplete="off" spellCheck={false} value={tracking} onChange={(e) => setTracking(e.target.value)} />
            </FormField>
            <FormField id={`${id}-carrier`} label={t("record.delivery.carrier_label")}>
              <Select id={`${id}-carrier`} value={carrier} onChange={(e) => setCarrier(e.target.value)}>
                <option value="">{t("record.delivery.carrier_work_out")}</option>
                {[...new Set([...(carriers.data?.carriers ?? []), ...(text(kept.carrier) ? [text(kept.carrier)] : [])])].map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </Select>
            </FormField>
          </>
        )}
        {!justMe && <ProjectPicker label={t("open.edit.project")} value={project} empty={t("addtodo.no_project")} onChange={setProject} />}
        {!delivery && (
        <FormField id={`${id}-role`} label={t("meeting.role")}>
          <Select id={`${id}-role`} value={role} onChange={(e) => {
              setRole(e.target.value as Role);
              setRoleTouched(true);
            }}>
            {(["attend", "run", "brief_only"] as const).map((r) => (
              <option key={r} value={r}>
                {t(`meeting.role.${r}`)}
              </option>
            ))}
          </Select>
        </FormField>
        )}
        {note}
      </form>
    </Drawer>
  );
}

/** The editor of a note: its words, and where it belongs. */
export function NoteEditor(props: { record: Record_; onClose: () => void }) {
  const { t } = useWords();
  const { justMe } = useSides();
  const id = useId();
  const [f] = useState(props.record.fields);
  const [words, setWords] = useState(text(f.text));
  const [project, setProject] = useState(text(f.project));
  const { save, saving, note } = useSave(props.record, props.onClose);
  const fields: Record<string, unknown> = {};
  if (words.trim() && words.trim() !== text(f.text).trim()) fields.text = words.trim();
  if (project !== text(f.project)) fields.project = project || null;
  const changed = Object.keys(fields).length > 0;
  const reason = !words.trim() ? t("note.edit.reason.empty") : !changed ? t("open.edit.reason.unchanged") : undefined;
  return (
    <Drawer
      open
      title={t("note.edit.title")}
      onClose={props.onClose}
      dirty={changed}
      footer={
        <>
          <Button variant="quiet" onClick={props.onClose}>
            {t("action.cancel")}
          </Button>
          <Button variant="primary" type="submit" form={`${id}-form`} disabled={!words.trim() || !changed || saving} reason={reason}>
            {t("open.edit.save")}
          </Button>
        </>
      }
    >
      <form
        id={`${id}-form`}
        className="answer-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (words.trim() && changed) void save(fields, t("note.edit.saved"));
        }}
      >
        <FormField id={`${id}-text`} label={t("note.edit.text")}>
          <textarea id={`${id}-text`} rows={8} autoFocus value={words} onChange={(e) => setWords(e.target.value)} />
        </FormField>
        {!justMe && <ProjectPicker label={t("note.edit.where")} value={project} empty={t("addtodo.no_project")} onChange={setProject} />}
        {note}
      </form>
    </Drawer>
  );
}
