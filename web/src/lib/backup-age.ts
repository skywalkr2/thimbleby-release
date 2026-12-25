import type { S } from "./api";

const value = (items: S["SettingItem"][], key: string): unknown => items.find((i) => i.key === key)?.value;

/** How the backups the person keeps age out: the day the last backup made before `now` is replaced (a backup is made every
 * `every_hours` hours and the most any one place keeps is `keep`), and how many backups that is. The day is null when backups
 * are not made on a schedule, because nothing then says when the next ones come. The copies made just before a change have
 * their own share and no age: each stays until `before` newer ones made before a change replace it (0 when not known). */
export function backupsAgeOut(items: S["SettingItem"][], now: Date): { day: Date | null; count: number; before: number } | null {
  const every = Number(value(items, "storage.backups.every_hours"));
  const keep = Math.max(Number(value(items, "storage.backups.keep")) || 0, Number(value(items, "storage.backups.local_keep")) || 0);
  const before = Math.max(Number(value(items, "storage.backups.before_keep")) || 0, 0);
  if (!(keep > 0)) return null;
  if (value(items, "storage.backups.automatic") === false || !(every > 0)) return { day: null, count: keep, before };
  return { day: new Date(now.getTime() + Math.ceil((keep * every) / 24) * 24 * 3600 * 1000), count: keep, before };
}
