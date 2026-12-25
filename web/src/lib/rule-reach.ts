// Where a rule applies, in words (design 6.7): the same ones in a rule's read-back and in the question that asks whether to save
// it, so the two never say it differently.
import type { S } from "./api";
import { readable, readableTail } from "./records";

type T = (key: string, vars?: Record<string, string | number>) => string;

/** What a rule's target names, as one line: the record types and fields, the filter, the projects, the people and the kinds of
 * work; or everything, when it names nothing. */
export function appliesWords(a: S["ReadBackApplies"], t: T, has: (key: string) => boolean, labelOf?: (field: string) => string): string {
  if (a.everywhere) return t("readback.applies.everywhere");
  const label = (field: string) => (labelOf ? labelOf(field) : has(`field.${field}`) ? t(`field.${field}`) : readable(field)).toLowerCase();
  const kind = (name: string, given: string) => (has(`record.kind.${name}`) ? t(`record.kind.${name}`) : given).toLowerCase();
  const task = (name: string) => (has(`task.${name}`) ? t(`task.${name}`) : readableTail(name).toLowerCase());
  const names = (key: string, list: Array<{ name: string }> | undefined) => (list && list.length > 0 ? t(key, { names: list.map((x) => x.name).join(", ") }) : "");
  return [
    (a.targets ?? []).map((x) => [kind(x.kind, x.kind_label), x.field ? label(x.field) : ""].filter(Boolean).join(" ")).join(", "),
    ...(a.filter ?? []).map((f) => t("readback.applies.filter", { field: label(f.field), value: f.value })),
    names("readback.applies.projects", a.projects),
    names("readback.applies.except", a.except),
    names("readback.applies.people", a.people),
    names("readback.applies.task_kinds", (a.task_kinds ?? []).map((name) => ({ name: task(name) }))),
  ]
    .filter(Boolean)
    .join(", ");
}

/** What the question about a rule says beside its own words: where it applies, what it stops questions about, and the check it
 * runs, each a sentence. */
export function reachSentences(held: S["HeldAsk"], t: T): string[] {
  const has = (key: string) => t(key) !== key;
  const where = held.applies && !held.applies.everywhere ? appliesWords(held.applies, t, has) : "";
  return [
    held.applies?.everywhere ? t("queue.held.rule.everywhere") : where && t("queue.held.rule.where", { where }),
    held.pauses ? t("readback.pauses.until", { title: held.pauses.title, until: held.pauses.until }) : "",
    held.check ? t("readback.check.holds", { name: readableTail(held.check) }) : "",
  ].filter(Boolean);
}
