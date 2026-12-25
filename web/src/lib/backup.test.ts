import type { S } from "./api";
import words from "../wording/en.json";
import { backupAge, backupState, backupText, backupTone, backupWord, folderName } from "./backup";

const t = (key: string, vars: Record<string, string | number> = {}) => `${key}${JSON.stringify(vars)}`;
const status = (age_hours: number | null): S["BackupStatus"] => ({
  configured: true,
  last_success: null,
  age_hours,
  needs_attention: false,
  last_error: null,
  encrypted: false,
  folder: "/mnt/drive/Backups",
  newest_hours: age_hours,
  newest_at: null,
  problem: null,
  key_pending: false,
  place_asked: false,
});

test("a backup's age is said in whole hours, singular for one, and in days from two days", () => {
  expect(backupAge(status(null), t)).toBeNull();
  expect(backupAge(status(0.2), t)).toBe("age.under_hour{}");
  expect(backupAge(status(1.4), t)).toBe('age.hours.one{"n":1}');
  expect(backupAge(status(3), t)).toBe('age.hours.other{"n":3}');
  expect(backupAge(status(100), t)).toBe('age.days{"n":4}');
});

test("a folder is its own name, whichever way its path is written", () => {
  expect(folderName("/mnt/drive/Backups")).toBe("Backups");
  expect(folderName("/mnt/drive/Backups/")).toBe("Backups");
  expect(folderName("C:\\Users\\Pat\\Cloud Drive\\Copies")).toBe("Copies");
  expect(folderName("Drive")).toBe("Drive");
});

const local = (over: Partial<S["BackupStatus"]> = {}): S["BackupStatus"] => ({ ...status(null), configured: false, folder: "", newest_hours: 3, ...over });

test("copies kept only on this computer say so, quietly, while fresh", () => {
  const b = local();
  expect(backupState(b)).toBe("unset");
  expect(backupTone(b)).toBe("neutral");
  expect(backupWord(backupState(b), (k) => k)).toBe("backup.word.unset");
  expect(backupText(b, t)).toMatch(/^backup\.local_only\{\} · backup\.ok/);
});

test("a folder off the computer is named by its own name", () => {
  expect(backupText(status(2), t)).toContain('backup.folder{"folder":"Backups"}');
  expect(backupTone(status(2))).toBe("ok");
});

test("a failed or three-day-old copy is a warning whether or not a folder is chosen", () => {
  const failed = local({ needs_attention: true, last_error: "no space" as never });
  expect([backupState(failed), backupTone(failed), backupText(failed, t)]).toEqual(["failed", "danger", "backup.failed{}"]);
  const old = local({ needs_attention: true, newest_hours: 72 });
  expect([backupState(old), backupTone(old)]).toEqual(["overdue", "warn"]);
  expect(backupText(old, t)).toContain("backup.overdue");
  const folderOld = { ...status(72), needs_attention: true };
  expect([backupState(folderOld), backupTone(folderOld)]).toEqual(["overdue", "warn"]);
});

test("only the folder missing is one state with one set of words: the folder by its name, a warning, never Backup failed", () => {
  const b = { ...status(null), needs_attention: true, last_error: "'Drive' isn't there", problem: "folder_missing", folder: "Drive", newest_hours: 3 };
  expect(backupState(b)).toBe("folder_missing");
  expect(backupTone(b)).toBe("warn");
  expect(backupWord(backupState(b), (k) => k)).toBe("backup.word.folder_missing");
  expect(backupText(b, t)).toBe('backup.folder_missing{"folder":"Drive"}');
  expect(backupText({ ...b, newest_hours: null }, t)).toBe('backup.folder_missing.none{"folder":"Drive"}');
});

test("a copy never made on this computer is its own warning, not a copy that doesn't exist described as fine", () => {
  const b = local({ needs_attention: true, problem: "never", newest_hours: null });
  expect(backupState(b)).toBe("never");
  expect(backupText(b, t)).toBe("backup.local_never{}");
});

test("a copy off this computer says whether it is locked, so one with no key is never taken for a protected one", () => {
  const off = { ...status(2), last_success: "2026-12-12T10:00:00+00:00" };
  expect(backupText(off, t)).toContain("backup.not_locked");
  expect(backupText({ ...off, encrypted: true }, t)).toContain("backup.encrypted");
  expect(backupText({ ...off, encrypted: true }, t)).not.toContain("backup.not_locked");
});

test("a key made at setup that waits to be saved is its own state, said the same on every screen", () => {
  const b = { ...status(null), needs_attention: true, last_error: "waiting", key_pending: true };
  expect(backupState(b)).toBe("key_pending");
  expect(backupTone(b)).toBe("warn");
  expect(backupText(b, t)).toBe("backup.key_pending{}");
  expect(backupWord(backupState(b), (k) => k)).toBe("backup.word.key_pending");
});

test("a workspace opened at a new place waits for an answer, said the same on every screen", () => {
  const b = { ...status(null), needs_attention: true, last_error: "waiting", place_asked: true };
  expect(backupState(b)).toBe("place_asked");
  expect(backupTone(b)).toBe("warn");
  expect(backupText(b, t)).toBe("backup.place_asked{}");
  expect(backupWord(backupState(b), (k) => k)).toBe("backup.word.place_asked");
});

test("a newest copy whose settings can't be used says that, as something to do", () => {
  const b: S["BackupStatus"] = { ...status(3), problem: "settings", needs_attention: true };
  expect(backupState(b)).toBe("settings");
  expect(backupTone(b)).toBe("warn");
  expect(backupWord(backupState(b), t)).toBe("backup.word.settings{}");
  expect(backupText(b, t)).toContain("backup.settings");
});

test("every problem the engine names is the one the word, the text and the tone tell (S-2433)", () => {
  const said = (over: Partial<S["BackupStatus"]>) => {
    const b = { ...status(30), needs_attention: true, ...over };
    return [backupState(b), backupTone(b), backupText({ ...b, encrypted: false }, t).split(" · ")[0]];
  };
  // A last try that failed on a copy that is long overdue is overdue: that is what the engine says and Today tells.
  expect(said({ problem: "overdue", last_error: "no space", age_hours: 100 })).toEqual(["overdue", "warn", 'backup.overdue{"age":"age.days{\\"n\\":4}"}']);
  expect(said({ problem: "smaller" })).toEqual(["smaller", "warn", 'backup.smaller{"age":"age.hours.other{\\"n\\":30}"}']);
  expect(said({ problem: "failed", last_error: "no space" })).toEqual(["failed", "danger", "backup.failed{}"]);
  // One of several places has never had a copy, after a try that failed: still no backup there, never "failed".
  expect(said({ problem: "never", last_error: "no space", age_hours: null })).toEqual(["never", "warn", "backup.never{}"]);
  expect(said({ problem: "settings" })[0]).toBe("settings");
  expect(said({ problem: "folder_missing", last_error: "gone" }).slice(0, 2)).toEqual(["folder_missing", "warn"]);
});

test("the same holds for the copies kept on this computer only (S-2433)", () => {
  const old = local({ needs_attention: true, problem: "overdue", newest_hours: 100, last_error: null });
  expect([backupState(old), backupTone(old)]).toEqual(["overdue", "warn"]);
  const failed = local({ needs_attention: true, problem: "failed", last_error: "no space" });
  expect([backupState(failed), backupTone(failed), backupText(failed, t)]).toEqual(["failed", "danger", "backup.failed{}"]);
  const unreadable = local({ needs_attention: true, problem: "never", newest_hours: null, last_error: "settings" });
  expect([backupState(unreadable), backupTone(unreadable), backupText(unreadable, t)]).toEqual(["never", "warn", "backup.local_never{}"]);
});

test("every state has its word in the wording sheet", () => {
  for (const state of ["unset", "place_asked", "key_pending", "never", "failed", "overdue", "smaller", "settings", "folder_missing", "ok"]) expect(words).toHaveProperty([`backup.word.${state}`]);
  expect(words).toHaveProperty(["backup.smaller"]);
});
