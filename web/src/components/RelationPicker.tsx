// How the person knows someone, picked from lists (design 7.9, 7.12): family, a partner, a friend, a neighbor or another tie said in
// the person's own words; a family tie then asks which relative. It reads and writes the person's `relation` in plain words
// ("my daughter", "friend"). A relation held as free text that matches no choice shows as Other with its words kept.
import { useState } from "react";
import { useWords } from "../lib/wording";
import { FormField } from "../ui/FormField";
import { Select } from "../ui/Select";
import styles from "./RelationPicker.module.css";

const KINDS = ["family", "partner", "friend", "neighbor"] as const;
const RELATIVES = ["mother", "father", "daughter", "son", "sister", "brother", "grandparent", "aunt", "uncle", "cousin"] as const;
type Words = (key: string, vars?: Record<string, string | number>) => string;
const OTHER = "other";
const squash = (s: string) => s.trim().replace(/\s+/g, " ").toLocaleLowerCase();

/** What a stored relation is, as the lists read it: a kind, for a family tie which relative, and the words of anything else. */
export function readRelation(value: string, t: Words): { kind: string; relative: string; text: string } {
  const held = squash(value);
  if (!held) return { kind: "", relative: "", text: "" };
  const bare = held.replace(/^(my|our) /, "");
  for (const k of KINDS) if (bare === t(`person.relation.${k}`).toLocaleLowerCase()) return { kind: k, relative: "", text: "" };
  const relative = RELATIVES.find((r) => held === `my ${t(`person.relation.how.${r}`).toLocaleLowerCase()}`);
  if (relative) return { kind: "family", relative, text: "" };
  return { kind: OTHER, relative: "", text: value };
}

/** The relation in plain words for a pick: "my daughter" for a relative, the kind's own word otherwise. */
export function writeRelation(kind: string, relative: string, text: string, t: Words): string {
  if (!kind) return "";
  if (kind === OTHER) return text;
  if (kind === "family" && relative) return `my ${t(`person.relation.how.${relative}`).toLocaleLowerCase()}`;
  return t(`person.relation.${kind}`).toLocaleLowerCase();
}

export function RelationPicker(props: { idPrefix: string; value: string; onChange: (value: string) => void }) {
  const { t } = useWords();
  const { idPrefix: ids } = props;
  const read = readRelation(props.value, t);
  // Other stays chosen once it was picked, or the value reads as Other, so the box stays while its words are cleared and retyped.
  const [chosenOther, setChosenOther] = useState(() => read.kind === OTHER);
  const kind = chosenOther ? OTHER : read.kind;
  const pickKind = (next: string) => {
    setChosenOther(next === OTHER);
    props.onChange(writeRelation(next, "", "", t));
  };
  return (
    <>
      <FormField id={`${ids}-relation`} label={t("side.people.relation")} className={styles.list}>
        <Select id={`${ids}-relation`} value={kind} onChange={(e) => pickKind(e.target.value)}>
          <option value="">{t("person.relation.none")}</option>
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {t(`person.relation.${k}`)}
            </option>
          ))}
          <option value={OTHER}>{t("person.relation.other")}</option>
        </Select>
      </FormField>
      {kind === "family" && (
        <FormField id={`${ids}-relative`} label={t("side.people.relation_how")} className={styles.list}>
          <Select id={`${ids}-relative`} value={read.relative} onChange={(e) => props.onChange(writeRelation("family", e.target.value, "", t))}>
            <option value="">{t("side.people.relation_how_none")}</option>
            {RELATIVES.map((r) => (
              <option key={r} value={r}>
                {t(`person.relation.how.${r}`)}
              </option>
            ))}
          </Select>
        </FormField>
      )}
      {kind === OTHER && (
        <FormField id={`${ids}-relation-words`} label={t("person.relation.other_label")} className={styles.box}>
          <input id={`${ids}-relation-words`} type="text" value={chosenOther ? props.value : read.text} maxLength={60} autoComplete="off" onChange={(e) => { setChosenOther(true); props.onChange(e.target.value); }} />
        </FormField>
      )}
    </>
  );
}
