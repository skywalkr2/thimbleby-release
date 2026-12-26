// One fact of a record page (a name, a note, a status, an owner) changed where it is said, through the shared in-place field:
// the edit sends this fact alone with the version that was read, and the toast offers Undo.
import { useState, type ReactNode } from "react";
import { api, ApiError, type S } from "../lib/api";
import { problemText } from "../lib/problem";
import { useAct } from "../lib/act";
import { initialValue, storedValue } from "../lib/record-edit";
import { staleWords, useOpenedVersion } from "../lib/opened-version";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { InPlaceField, type InPlaceChoice } from "../ui/InPlaceField";

/** The facts a record page changes in place, where the kind offers them; the rest stay in its Edit form. */
export const IN_PLACE_FIELDS = new Set<string>(["name", "notes", "status", "owner"]);
/** The record pages whose facts change in place. */
export const IN_PLACE_KINDS = new Set<string>(["organization", "team", "project"]);

/** Whether a field can be changed in place: a name or a note typed, a status picked, an owner picked from People. Anything else,
 *  and a fact with no value yet (an empty value is no row), stays in the Edit form. */
export function inPlace(kind: string, field: S["FieldView"], value: unknown): boolean {
  if (!IN_PLACE_KINDS.has(kind) || !IN_PLACE_FIELDS.has(field.name) || field.editable === false) return false;
  if (value === null || value === undefined || String(value).trim() === "") return false;
  if (field.name === "name" || field.name === "notes") return field.type === "text";
  if (field.name === "status") return field.type === "choice";
  return field.type === "reference" && field.refers_to === "person";
}

export function RecordFactInPlace(props: {
  kind: string;
  record: S["GenericRecordView"];
  field: S["FieldView"];
  label: string;
  shown: ReactNode;
  people: S["PersonView"][];
  projects: S["ProjectView"][];
  disabled?: boolean;
  startOpen?: boolean;
  onClose?: () => void;
}) {
  const { t } = useWords();
  const act = useAct();
  const { push } = useToasts();
  const [problem, setProblem] = useState("");
  // The save was refused because the record changed since the box opened: the box then says what the fact says now.
  const [stale, setStale] = useState<ReturnType<typeof staleWords> | null>(null);
  const { field, record } = props;
  const opened = useOpenedVersion(record.version, props.kind);
  const value = String(initialValue(field, record.fields[field.name]));
  const none: InPlaceChoice[] = field.required ? [] : [{ value: "", label: t("record.none") }];
  const choices: InPlaceChoice[] | undefined =
    field.type === "choice"
      ? [...none, ...(field.options ?? []).map((o) => ({ value: o, label: o }))]
      : field.type === "reference" && field.refers_to === "person"
        ? [...none, ...props.people.filter((p) => p.status !== "left" || p.id === value).map((p) => ({ value: p.id, label: p.name }))]
        : field.type === "reference" && field.refers_to === "project"
          ? [...none, ...props.projects.map((p) => ({ value: p.id, label: p.name }))]
          : undefined;
  return (
    <InPlaceField
      label={props.label}
      shown={props.shown}
      value={value}
      choices={choices}
      long={field.name === "notes" || field.name === "summary"}
      required={field.required || field.name === "name"}
      disabled={props.disabled}
      startOpen={props.startOpen}
      onClose={props.onClose}
      onOpen={() => {
        setStale(null);
        opened.open();
      }}
      problem={stale ? t(stale, { now: value || t("settings.empty") }) : problem}
      emptyText={t("record.name_missing", { field: props.label })}
      onSave={async (next) => {
        setProblem("");
        setStale(null);
        let shut = false;
        const done = await act(
          () => api.editRecord({ kind: props.kind, id: record.id, fields: { [field.name]: storedValue(field, next) }, read_version: opened.version }),
          (result) => ({
            message: t("record.in_place_saved", { label: props.label }),
            undo: async () => {
              return api.undo(result.changeset);
            },
          }),
          (err) => {
            if (opened.refused(err)) {
              // A list saves on the pick, so it closes on what the fact says now; a box keeps what was typed.
              if (choices) {
                shut = true;
                push({ message: t(staleWords(err, "in_place.changed")), tone: "warn" });
              } else setStale(staleWords(err, "in_place.changed_box"));
              return;
            }
            setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
          },
        );
        // The box stays open on what was typed: it takes the next press once the fact has been read again.
        if (done === undefined && !shut) await opened.caughtUp();
        return done !== undefined || shut;
      }}
    />
  );
}
