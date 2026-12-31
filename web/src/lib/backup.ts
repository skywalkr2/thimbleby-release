// How the screens word the backup state (design 4.15, 7.1, 7.7): the same words in the status popover and Today's line.
import type { S } from "./api";

type T = (key: string, vars?: Record<string, string | number>) => string;

/** How long ago the last backup was, in words; null when none has succeeded. */
export function backupAge(b: { age_hours: number | null }, t: T): string | null {
  if (b.age_hours === null) return null;
  const h = b.age_hours;
  const hours = Math.floor(h);
  return h < 1 ? t("age.under_hour") : h < 48 ? t(`age.hours.${hours === 1 ? "one" : "other"}`, { n: hours }) : t("age.days", { n: Math.floor(h / 24) });
}

/** The age of the newest copy the status speaks of: the folder's own while one is chosen, else the newest kept on this computer. */
function copyAge(b: S["BackupStatus"]): number | null {
  return b.configured && b.problem !== "folder_missing" ? b.age_hours : (b.newest_hours ?? null);
}

export type BackupState = "unset" | "place_asked" | "key_pending" | "never" | "failed" | "overdue" | "smaller" | "settings" | "folder_missing" | "ok";

/** The problems the engine names (`engine/backup.py`). */
const NAMED: readonly BackupState[] = ["failed", "overdue", "never", "smaller", "settings", "folder_missing"];

/** The backup's one state ("unset" is the quiet one: copies kept on this computer only), named the same in the header chip, Today's line and
 * the popover. The problem the engine names is the state; it is worked out here only when it names none. */
export function backupState(b: S["BackupStatus"]): BackupState {
  if (b.place_asked) return "place_asked";
  if (b.key_pending) return "key_pending";
  const named = NAMED.find((p) => p === b.problem);
  if (named) return named;
  if (!b.configured) return b.needs_attention ? (b.last_error ? "failed" : "overdue") : "unset";
  if (b.age_hours === null) return b.last_error ? "failed" : "never";
  if (!b.needs_attention) return "ok";
  return b.last_error ? "failed" : "overdue";
}

/** What the state says, with the age of the newest copy the status speaks of. */
function stateText(state: BackupState, b: S["BackupStatus"], t: T): string {
  const age = backupAge({ age_hours: copyAge(b) }, t);
  const where = b.configured ? t("backup.folder", { folder: folderName(b.folder) }) : t("backup.local_only");
  switch (state) {
    case "place_asked":
    case "key_pending":
    case "failed":
      return t(`backup.${state}`);
    case "folder_missing":
      // One state with one set of words: the copy kept here is named, the folder is named by its label, never its path.
      return t(age === null ? "backup.folder_missing.none" : "backup.folder_missing", { folder: folderName(b.folder) });
    case "never":
      return t(b.configured ? "backup.never" : "backup.local_never");
    case "overdue":
    case "smaller":
    case "settings":
      return age === null ? t("backup.failed") : t(`backup.${state}`, { age });
    default:
      return age === null ? where : `${where} · ${t("backup.ok", { age })}`;
  }
}

/** The backup in one phrase: what it protects (this computer only, or the folder's name), then how it stands; one with a problem
 * says the problem instead. */
export function backupText(b: S["BackupStatus"], t: T): string {
  const state = backupState(b);
  const text = stateText(state, b, t);
  // A key made at setup that waits to be saved, or a workspace that was moved: the one thing to say, whatever else the last try found.
  if (state === "place_asked" || state === "key_pending") return text;
  // Copies off this computer say whether they are locked, so a copy with no key is never taken for a protected one.
  return b.encrypted ? `${text} · ${t("backup.encrypted")}` : b.configured && state !== "folder_missing" ? `${text} · ${t("backup.not_locked")}` : text;
}

/** The one word for a backup state (wording `backup.word.<state>`): "Backup failed", "Backup overdue". */
export function backupWord(state: BackupState | string, t: T): string {
  return t(`backup.word.${state}`);
}

/** How the backup stands, for the state mark: a danger when the last try failed, a warning for any other problem, fine when it is
 * recent, and quiet when none is set up. */
export function backupTone(b: S["BackupStatus"]): "ok" | "warn" | "danger" | "neutral" {
  const state = backupState(b);
  return state === "unset" ? "neutral" : state === "ok" ? "ok" : state === "failed" ? "danger" : "warn";
}

/** A folder by its own name, the last part of its path (a trailing separator ignored), for where a full path would crowd the page. */
export function folderName(path: string): string {
  const parts = path.split(/[\\/]+/).filter(Boolean);
  return parts[parts.length - 1] ?? path;
}

/** What to say once Back up now has answered: a copy that couldn't be made is never told of as finished. */
export function backupSaid(status: S["Status"], t: T): { message: string; tone?: "warn" } {
  const problem = status.backup.last_error;
  return problem ? { message: t("backups.now.failed", { problem }), tone: "warn" } : { message: t("toast.backup_ran") };
}
