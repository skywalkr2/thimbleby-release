// The list of files and pictures that wait to be sent, or were just sent, each with what became of it (design 6.25, 6.32). Used by Hand in
// and a record's conversation. A file that waits says what kind it is and that it waits, and can be taken back out; one that was
// sent says what happened to it, in the words the screen gives for each result.
import type { StagedRow } from "../lib/staged-files";
import { useWords } from "../lib/wording";
import { Button } from "./Button";

export function StagedFileList<Status extends string>(props: {
  rows: StagedRow<Status>[];
  /** The list's name, for a screen reader. */
  label: string;
  /** What a file that waits is waiting for, e.g. "Waits for Hand in". */
  waits: string;
  /** What became of a file that was sent (any status but staged and refused). */
  result: (row: StagedRow<Status>) => string;
  onRemove: (id: number) => void;
  /** Whether a file is on its way and so can't be taken back out. */
  going?: (row: StagedRow<Status>) => boolean;
}) {
  const { t } = useWords();
  if (props.rows.length === 0) return null;
  return (
    <ul aria-label={props.label}>
      {props.rows.map((row) => (
        <li key={row.id}>
          <span>{row.name}</span>
          {" · "}
          <span>
            {row.status === "staged"
              ? `${t(`handin.file.kind.${row.kind}`)} · ${props.waits}`
              : row.status === "refused"
                ? t("handin.file.refused", { reason: row.reason ?? "" })
                : props.result(row)}
          </span>
          {row.reason && row.status !== "refused" && <span>{row.reason}</span>}
          {row.status === "staged" && !props.going?.(row) && (
            <Button type="button" variant="quiet" onClick={() => props.onRemove(row.id)}>
              {t("handin.file.remove", { name: row.name })}
            </Button>
          )}
        </li>
      ))}
    </ul>
  );
}
