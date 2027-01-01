// The words a change's steps are told in, shared by every place that shows what the assistant did: a step by its label, whether it
// waits for the person, and what an Undo says it took back.
import type { S } from "./api";
import { day } from "./dates";
import { spoken } from "./queue-words";

type T = (key: string, vars?: Record<string, string | number>) => string;
type TN = (key: string, n: number, vars?: Record<string, string | number>) => string;

/** Whether an item of a change waits for the person: held for their yes, or asked about on Today. */
export const opWaits = (o: S["OpView"]): boolean => o.status === "held" || o.ask?.status === "open";

/** What the assistant did, in words; a filed note also says where it went. */
export function opLabel(op: S["OpView"], t: T, has: (key: string) => boolean, alone = false): string {
  // Before it is decided an op is only what would happen ("Would close a to-do"); done is said once it is.
  const word = op.status === "held" && has(`op.would.${op.op}`) ? "op.would" : "op";
  if (op.op === "note") {
    if (op.meta.project) return t(`${word}.note.under`, { project: op.meta.project });
    // With nothing beside Personal, "not in a project" says nothing: a note is simply filed in Personal.
    return op.meta.side_name ? t(`${word}.note.${alone ? "in_personal" : "in_side"}`, { side: op.meta.side_name }) : t(`${word}.note.none`);
  }
  // An entry of what was learned that the person brought back into use says so; any other edit says what it changed on its row.
  if (op.op === "record.edit" && op.meta.edited?.includes("kept_at")) return t("changes.record_edit_used");
  if (op.op === "question.add" && op.meta.unsent && word === "op") return t("op.question.add.unsent");
  // A look at who the person deals with that added nobody asks about whoever may be someone on file.
  if (op.op === "person.offer" && word === "op" && !op.record) return t("changed.person_offer.asked");
  return t(`${word}.${op.op}`);
}

/** What is worth saying of a step beside its label: whose it is, its day, its project and what was set. */
export function metaLine(op: S["OpView"], t: T, labelOf: (name: string) => string): string {
  const bits: string[] = [];
  const m = op.meta;
  if (m.owners?.length) bits.push(m.owners.join(", "));
  if (m.to_send) bits.push(t("action.to_send"));
  if (m.to) bits.push(t("op.meta.to", { name: m.to }));
  // A question that would only be made once the person says yes has nothing to send yet.
  if (m.unsent && op.status !== "held") bits.push(t(`op.meta.unsent.${m.unsent}`));
  if (m.due) bits.push(t("op.meta.due", { date: day(m.due) }));
  // A project shows only when the item has one: no chip says "not in a project".
  if (op.op !== "note" && m.project) bits.push(m.project);
  if (m.field) bits.push(t("op.meta.set", { field: labelOf(m.field), value: spoken(m.value) }));
  // The fields of a person's own edit, by their labels (one brought back into use says itself in its row's heading and lists none).
  if (op.op === "record.edit" && m.edited?.length && !m.edited.includes("kept_at")) bits.push(t("op.meta.edited", { fields: m.edited.map(labelOf).join(", ") }));
  if (m.said_by && m.as_of) bits.push(day(m.as_of));
  if (m.role) bits.push(t("op.meta.role", { role: t(`role.${m.role}`) }));
  if (m.stance) bits.push(t("op.meta.stance", { stance: t(`stance.${m.stance}`) }));
  return bits.join(" · ");
}

/** What an Undo says it did: everything, nothing, or everything but what changed since. */
export function undoMessage(report: S["UndoReport"], t: T, tn: TN): string {
  const restored = report.restored.length;
  const skipped = report.skipped.length;
  if (!restored && !skipped) return t("toast.nothing_undone");
  return skipped ? t("toast.undo_partial", { skipped: tn("toast.skipped", skipped) }) : t("toast.undone_items");
}
