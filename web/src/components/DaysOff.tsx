// Days off on a team's page and time away on a person's page (design 5.1, 7.14): each period is a row with Edit and Remove,
// "Add" opens a form with date pickers (never typed dates) and the cursor in its first field, and a team also has its holiday
// calendar and the weekdays it works as lists to pick from. Every change is the person's own, at once, with Undo.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState } from "react";
import { api, ApiError, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { placeCursorNextFrame } from "../lib/cursor";
import { day, writtenDay } from "../lib/dates";
import { changedSince, staleWords, useOpenedVersion } from "../lib/opened-version";
import { problemText } from "../lib/problem";
import { useWords } from "../lib/wording";
import { refreshKinds } from "../lib/write";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { DateField } from "../ui/DateField";
import { FormField } from "../ui/FormField";
import { Row } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { Select } from "../ui/Select";
import { RowMenu } from "./RowMenu";

type Period = { start: string; end: string | null; label: string | null; open?: boolean };
const WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"] as const;

/** The fields these sections own: the page's ordinary details and form leave them to this section. */
export const DAYS_OFF_FIELDS = new Set(["away", "days_off", "working_days", "holiday_calendar"]);

function periodsOf(value: unknown): Period[] {
  if (!Array.isArray(value)) return [];
  return value.map((p) => ({ start: writtenDay(String(p.start ?? "")), end: p.end ? writtenDay(String(p.end)) : null, label: p.label ? String(p.label) : null, ...(p.open ? { open: true } : {}) }));
}

const same = (a: Period, b: Period) => a.start === b.start && a.end === b.end && a.label === b.label && !!a.open === !!b.open;
/** Where the period a form was opened on is in a list: itself, or the one that starts the same day when its rest was changed; -1 when it is gone. */
function placeOf(list: Period[], opened: Period, at: number): number {
  if (list[at] && same(list[at], opened)) return at;
  const itself = list.findIndex((p) => same(p, opened));
  return itself >= 0 ? itself : list.findIndex((p) => p.start === opened.start);
}
/** What the open form holds. It is kept here, not in the form, so that a list changed meanwhile never takes away what was typed. */
type Draft = { first: string; last: string; label: string; open: boolean };
type Editing = { on: { period: Period; at: number } | null; draft: Draft };

export function DaysOff(props: { kind: "person" | "team"; record: S["GenericRecordView"] }) {
  const { t } = useWords();
  const act = useAct();
  const client = useQueryClient();
  const { kind, record } = props;
  const field = kind === "team" ? "days_off" : "away";
  const periods = periodsOf(record.fields[field]);
  const [editing, setEditing] = useState<Editing | null>(null);
  // The form saves against the list it was opened on, and its version: a day off added or changed elsewhere since is refused and said.
  const opened = useOpenedVersion(record.version, kind);
  const [base, setBase] = useState({ version: record.version, periods });
  if (opened.version === record.version && base.version !== record.version) setBase({ version: record.version, periods });
  // Why the form's last save was not kept.
  const [problem, setProblem] = useState<string | null>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const kindView = useQuery({ queryKey: ["kind", "team"], queryFn: () => api.kindView("team"), enabled: kind === "team" });
  const calendars = kindView.data?.fields.find((f) => f.name === "holiday_calendar")?.options ?? [];
  const week = Array.isArray(record.fields.working_days) ? (record.fields.working_days as string[]) : [];
  const ids = useId();
  // What the form holds at this moment, read when a save answers.
  const typedNow = useRef("");
  typedNow.current = JSON.stringify(editing?.draft);

  // While a change is being saved the weekday boxes wait, and a second press of any control here sends nothing: two quick presses
  // never send the same change twice or leave a box showing what was not saved.
  const [saving, setSaving] = useState(false);
  /** Save fields of the record as the person's own change, at once, with Undo. What is picked on the page rests on what the page shows. */
  const save = async (fields: Record<string, unknown>, message: string, version = record.version, onError?: (err: unknown) => void) => {
    setSaving(true);
    try {
      const done = await act(
        () => api.editRecord({ kind, id: record.id, fields, read_version: version }),
        (result) => ({ message, undo: () => api.undo(result.changeset) }),
        onError,
        {
          // The same change pressed twice is sent once; another change is another save.
          once: `days-off:${record.id}:${JSON.stringify(fields)}`,
          changed: (err) => {
            if (!changedSince(err)) return undefined;
            void refreshKinds(client, [kind]);
            return err instanceof ApiError ? (err.own ? t("in_place.changed_own") : err.detail) : undefined;
          },
        },
      );
      if (done === undefined) await opened.caughtUp();
      return done;
    } finally {
      setSaving(false);
    }
  };
  const saveList = (next: Period[], message: string) => save({ [field]: next }, message);
  const edit = (period: Period | null, at: number) => {
    opened.open();
    setProblem(null);
    setEditing({ on: period ? { period, at } : null, draft: { first: period?.start ?? "", last: period?.end ?? "", label: period?.label ?? "", open: !!period?.open } });
  };
  /** Save what the form holds. Refused or failed, the form stays open with what was typed and says why. */
  const keep = async (q: Period) => {
    if (!editing || saving) return;
    setProblem(null);
    const typed = typedNow.current;
    const at = editing.on ? placeOf(base.periods, editing.on.period, editing.on.at) : -1;
    const next = at < 0 ? [...base.periods, q] : base.periods.map((o, n) => (n === at ? q : o));
    const done = await save({ [field]: next }, t(editing.on ? "daysoff.changed" : "daysoff.added"), opened.version, (err) => setProblem(opened.refused(err) ? t(staleWords(err, "entry.edit.stale")) : problemText(err, t)));
    if (!done) return;
    // What was typed while the save was out is not in it: the form stays open on it, resting on what was saved.
    if (typedNow.current === typed) return close();
    opened.saved();
    setEditing((now) => now && { ...now, on: { period: q, at: at < 0 ? next.length - 1 : at } });
  };
  const close = () => {
    setEditing(null);
    setProblem(null);
    placeCursorNextFrame(() => addButton.current?.focus());
  };
  const sayRange = (p: Period) =>
    p.open ? t("daysoff.open", { from: day(p.start) }) : p.end && p.end !== p.start ? t("daysoff.range", { from: day(p.start), to: day(p.end) }) : day(p.start);

  // The form shows under the period it changes, or, for a new one or one that is gone from the list, at the list's end.
  const under = editing?.on ? placeOf(periods, editing.on.period, editing.on.at) : -1;
  const form = editing && <PeriodForm draft={editing.draft} onChange={(draft) => setEditing((now) => now && { ...now, draft })} problem={problem} saving={saving} onSave={(q) => void keep(q)} onCancel={close} />;

  return (
    <section className="panel-section" aria-labelledby={`${ids}-title`} data-days-off="">
      <h3 id={`${ids}-title`}>{t(kind === "team" ? "daysoff.team.title" : "daysoff.person.title")}</h3>
      {periods.length === 0 && !editing && <p className="hint">{t(kind === "team" ? "daysoff.team.empty" : record.fields.team ? "daysoff.person.empty_team" : "daysoff.person.empty")}</p>}
      {periods.length > 0 && (
        <RowList aria-label={t(kind === "team" ? "daysoff.team.list" : "daysoff.person.list")}>
          {periods.map((p, i) => (
            <Row
              key={`${p.start}-${periods.slice(0, i).filter((o) => o.start === p.start).length}`}
              title={p.label ?? t(kind === "team" ? "daysoff.team.default" : "daysoff.person.default")}
              meta={sayRange(p)}
              primary={
                <Button variant="quiet" onClick={() => edit(p, i)}>
                  {t("daysoff.edit")}
                </Button>
              }
              menu={
                <RowMenu
                  label={`${p.label ?? ""} ${sayRange(p)}`.trim()}
                  actions={[{ id: "remove", label: t("daysoff.remove"), run: () => void saveList(periods.filter((_, n) => n !== i), t("daysoff.removed")) }]}
                />
              }
            >
              {under === i && form}
            </Row>
          ))}
        </RowList>
      )}
      {editing && under < 0 ? (
        form
      ) : (
        <Button ref={addButton} variant="quiet" icon="plus" onClick={() => edit(null, -1)}>
          {t(kind === "team" ? "daysoff.team.add" : "daysoff.person.add")}
        </Button>
      )}
      {kind === "team" && (
        <>
          <FormField id={`${ids}-calendar`} label={t("daysoff.calendar")} hint={t("daysoff.calendar.hint")}>
            <Select
              id={`${ids}-calendar`}
              aria-describedby={`${ids}-calendar-hint`}
              value={String(record.fields.holiday_calendar ?? "")}
              onChange={(e) => void save({ holiday_calendar: e.target.value || null }, t("daysoff.changed"))}
            >
              <option value="">{t("daysoff.calendar.workspace")}</option>
              {calendars.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </Select>
          </FormField>
          <CheckboxGroup legend={t("daysoff.week")} hint={t("daysoff.week.hint")}>
            {WEEKDAYS.map((w) => (
              <label key={w}>
                <input
                  type="checkbox"
                  checked={week.includes(w)}
                  disabled={saving}
                  onChange={(e) => {
                    const next = WEEKDAYS.filter((d) => (d === w ? e.target.checked : week.includes(d)));
                    void save({ working_days: next.length > 0 ? next : null }, t("daysoff.changed"));
                  }}
                />{" "}
                {t(`repeat.weekday.${w}`)}
              </label>
            ))}
          </CheckboxGroup>
        </>
      )}
    </section>
  );
}

function PeriodForm(props: { draft: Draft; onChange: (draft: Draft) => void; problem: string | null; saving: boolean; onSave: (p: Period) => void; onCancel: () => void }) {
  const { t } = useWords();
  const id = useId();
  // `open` is away with no return date yet: no last day, and the period runs on until one is given.
  const { first, last, label, open } = props.draft;
  const set = (part: Partial<Draft>) => props.onChange({ ...props.draft, ...part });
  const inOrder = open || !last || !first || last >= first;
  const ready = !!first && inOrder;
  return (
    <form
      className="answer-form"
      aria-label={t("daysoff.form")}
      onSubmit={(e) => {
        e.preventDefault();
        if (ready) props.onSave(open ? { start: first, end: null, label: label.trim() || null, open: true } : { start: first, end: last && last !== first ? last : null, label: label.trim() || null });
      }}
      onKeyDown={(e) => e.key === "Escape" && props.onCancel()}
    >
      <FormField id={`${id}-first`} label={t("daysoff.first")}>
        <DateField id={`${id}-first`} autoFocus value={first} onChange={(e) => set({ first: e.target.value })} />
      </FormField>
      <FormField id={`${id}-last`} label={t("daysoff.last")} optional hint={open ? t("daysoff.no_return.last") : inOrder ? t("daysoff.last.hint") : t("daysoff.order")}>
        <DateField id={`${id}-last`} aria-describedby={`${id}-last-hint`} min={first || undefined} value={open ? "" : last} disabled={open} onChange={(e) => set({ last: e.target.value })} />
      </FormField>
      <label>
        <input type="checkbox" checked={open} onChange={(e) => set({ open: e.target.checked })} /> {t("daysoff.no_return")}
      </label>
      <FormField id={`${id}-label`} label={t("daysoff.label")} optional hint={t("daysoff.label.hint")}>
        <input id={`${id}-label`} type="text" aria-describedby={`${id}-label-hint`} maxLength={80} value={label} onChange={(e) => set({ label: e.target.value })} />
      </FormField>
      {props.problem && (
        <p className="problem-note" role="alert">
          {props.problem}
        </p>
      )}
      <Actions align="end">
        <Button variant="quiet" onClick={props.onCancel}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={!ready || props.saving} reason={props.saving ? t("text.saving") : undefined}>
          {t("daysoff.save")}
        </Button>
      </Actions>
    </form>
  );
}
