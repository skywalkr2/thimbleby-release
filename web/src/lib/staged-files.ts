// Files and pictures the person added and that wait, listed, until they send (design 6.25, 6.32): Hand in and a record's
// conversation stage them the same way. Adding only lists a file; nothing is posted until the person sends. What the screen can
// already tell is said on the row (an empty file is refused at once). One piece, so the two never differ.
import { useCallback, useRef, useState } from "react";
import { useWords } from "./wording";

const SOUND_FILE = /^audio\/|\.(m4a|mp3|wav|ogg|oga|opus|webm|flac|aac)$/i;
const IMAGE_FILE = /^image\/|\.(png|jpe?g|gif|webp)$/i;

export type FileKind = "sound" | "picture" | "document";

/** A file the person added. It waits ("staged") until they send; then it shows what the server did with it. */
export type StagedRow<Status extends string = string> = {
  id: number;
  file: File;
  name: string;
  kind: FileKind;
  sent?: boolean;
  status: "staged" | "refused" | Status;
  reason?: string;
};

export const fileKindOf = (file: File): FileKind =>
  SOUND_FILE.test(file.type) || SOUND_FILE.test(file.name) ? "sound" : IMAGE_FILE.test(file.type) || IMAGE_FILE.test(file.name) ? "picture" : "document";

/** The staged rows of one box: `stage` lists files (an empty one is refused on its row), `setRow` records what happened to one,
 * `remove` takes a staged one back out, `clear` empties the list. */
export function useStagedFiles<Status extends string = never>() {
  const { t } = useWords();
  const [rows, setRows] = useState<StagedRow<Status>[]>([]);
  const next = useRef(0);
  const stage = useCallback(
    (files: File[]) => {
      setRows((previous) => [
        ...previous,
        ...files.map((file) => {
          const id = ++next.current;
          const row: StagedRow<Status> = { id, file, name: file.name, kind: fileKindOf(file), status: "staged" };
          return file.size === 0 ? { ...row, status: "refused" as const, reason: t("handin.file.empty") } : row;
        }),
      ]);
    },
    [t],
  );
  const setRow = useCallback((id: number, change: Partial<StagedRow<Status>>) => setRows((previous) => previous.map((row) => (row.id === id ? { ...row, ...change } : row))), []);
  const remove = useCallback((id: number) => setRows((previous) => previous.filter((row) => row.id !== id)), []);
  const clear = useCallback(() => setRows([]), []);
  return { rows, stage, setRow, remove, clear };
}
