// What an Activity line says a change did (design 7.14), in everyday words: a field by the sheet's phrase for it
// (`record.changed.<field>`), never by its name; a contact detail and a side in a sentence of their own.
import type { S } from "./api";
import { listOf } from "./briefing-words";
import type { useWords } from "./wording";

type Entry = S["ActivityEntry"];
type Words = Pick<ReturnType<typeof useWords>, "t" | "has">;

/** The words before and after the record's name: "You [put] Dana [on Personal]". */
export interface ActivityWords {
  before: string;
  after: string;
}

/** Stands for the record's name while a sentence is put together, so the name can be drawn as an element of its own. */
const NAME = "\u0001";

const around = (sentence: string): ActivityWords => {
  const [before, after = ""] = sentence.split(NAME);
  return { before: before.trim(), after: after.trimEnd() };
};

/** The phrase for a field a change wrote; one the sheet has none for (an add-on's own) is "the details". */
export function changedWords(field: string, { t, has }: Words): string {
  return has(`record.changed.${field}`) ? t(`record.changed.${field}`) : t("record.changed.other");
}

/** What the change was. An op with a word of its own (added, closed, asked) says that word; any other says every part of what
 * it changed. The making of a record is "added". */
export function activityWords(entry: Entry, words: Words): ActivityWords {
  const { t, has } = words;
  const op = entry.op.split("#")[0];
  const own = op !== "record.edit" && has(`record.op.${op}`) ? t(`record.op.${op}`) : null;
  if (entry.made && op === "question.add" && entry.unsent) return around(t("record.op.question.add.unsent"));
  if (entry.made) return around(own ?? t("record.op.added"));
  if (own) return around(own);
  const details = entry.details ?? [];
  const sides = (did: "put_on" | "taken_off") => listOf(details.filter((d) => d.did === did && d.side).map((d) => d.side!));
  const on = sides("put_on");
  const off = sides("taken_off");
  const side = on && off ? "moved" : on ? "put_on" : off ? "taken_off" : null;
  const reach = details.filter((d) => d.what).map((d) => t(`record.detail.${d.did}`, { what: t(`record.detail.${d.what}${d.many ? ".many" : ""}`) }));
  const fields = Array.from(new Set((entry.fields ?? []).map((f) => changedWords(f, words))));
  const said = [...reach, ...(fields.length ? [t("record.detail.changed", { what: listOf(fields) })] : [])];
  if (!said.length) return around(side ? t(`record.did.${side}`, { name: NAME, on, off }) : t("record.op.other"));
  return { before: t(reach.length ? "record.did_for" : "record.did_on", { what: listOf(said) }), after: side ? t(`record.did.${side}.also`, { on, off }) : "" };
}
