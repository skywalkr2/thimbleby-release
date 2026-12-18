// The two fields of the person panel that are a choice rather than free text (design 7.12). Who they are to you is a list of the
// usual relations, with Other for the person's own words; a relation saved before as free text still shows, as Other with its words.
// A role stays typed, with the roles already used by people on the sides in view offered beside it to pick from.
import { useState } from "react";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { FormField } from "../ui/FormField";
import { Select } from "../ui/Select";
import styles from "./PersonForm.module.css";

/** The usual relations, in the order they are offered; each is a wording key `person.relation.<name>` and is kept as that word. */
export const RELATIONS = ["family", "friend", "partner", "colleague", "neighbor", "doctor"] as const;
const OTHER = "\u0001other";

export function RelationField(props: { id: string; label: string; hint?: string; value: string; onChange: (v: string) => void }) {
  const { t } = useWords();
  const word = (r: (typeof RELATIONS)[number]) => t(`person.relation.${r}`).toLocaleLowerCase();
  const known = RELATIONS.find((r) => word(r) === props.value.trim().toLocaleLowerCase());
  // Other is chosen by the person, or is what a relation in words of its own already is.
  const [chosenOther, setChosenOther] = useState(false);
  const other = chosenOther || (props.value.trim() !== "" && !known);
  return (
    <FormField id={props.id} label={props.label} hint={props.hint}>
      <Select
        id={props.id}
        value={other ? OTHER : known ? word(known) : ""}
        onChange={(e) => {
          if (e.target.value === OTHER) {
            setChosenOther(true);
            if (known) props.onChange("");
          } else {
            setChosenOther(false);
            props.onChange(e.target.value);
          }
        }}
      >
        <option value="">{t("person.relation.none")}</option>
        {RELATIONS.map((r) => (
          <option key={r} value={word(r)}>
            {t(`person.relation.${r}`)}
          </option>
        ))}
        <option value={OTHER}>{t("person.relation.other")}</option>
      </Select>
      {other && (
        <input
          id={`${props.id}-words`}
          type="text"
          value={props.value}
          aria-label={t("person.relation.other_label")}
          autoComplete="off"
          onChange={(e) => props.onChange(e.target.value)}
        />
      )}
    </FormField>
  );
}

export function RoleField(props: { id: string; label: string; hint?: string; value: string; onChange: (v: string) => void; used: string[] }) {
  const { t } = useWords();
  return (
    <FormField id={props.id} label={props.label} hint={props.hint}>
      <input id={props.id} type="text" value={props.value} autoComplete="off" aria-describedby={props.hint ? `${props.id}-hint` : undefined} onChange={(e) => props.onChange(e.target.value)} />
      {props.used.length > 0 && (
        <Select aria-label={t("person.role.used")} value="" onChange={(e) => e.target.value && props.onChange(e.target.value)}>
          <option value="">{t("person.role.used_none")}</option>
          {props.used.map((r) => (
            <option key={r} value={r}>
              {r}
            </option>
          ))}
        </Select>
      )}
    </FormField>
  );
}

/** The distinct words of a full name, in order, as the first names it offers. */
export const nameWords = (full: string): string[] => [...new Set(full.split(/\s+/).map((w) => w.replace(/^[,.;]+|[,.;]+$/g, "")).filter(Boolean))];

/** The first name, picked from the words of the full name. Empty uses the first word in greetings; Another… is typed text, and a saved
 *  first name that is not one of the words shows as Another… with its words. */
export function FirstNameField(props: { id: string; label: string; hint?: string; fullName: string; value: string; onChange: (v: string) => void }) {
  const { t } = useWords();
  const words = nameWords(props.fullName);
  const [chosenOther, setChosenOther] = useState(false);
  const typed = props.value.trim();
  const other = chosenOther || (typed !== "" && !words.includes(typed));
  return (
    <FormField id={props.id} label={props.label} hint={props.hint}>
      <Select
        id={props.id}
        value={other ? OTHER : typed}
        onChange={(e) => {
          if (e.target.value === OTHER) {
            setChosenOther(true);
            if (words.includes(typed)) props.onChange("");
          } else {
            setChosenOther(false);
            props.onChange(e.target.value);
          }
        }}
      >
        <option value="">{t("person.first_name.default")}</option>
        {words.map((w) => (
          <option key={w} value={w}>
            {w}
          </option>
        ))}
        <option value={OTHER}>{t("person.first_name.other")}</option>
      </Select>
      {other && (
        <input
          id={`${props.id}-words`}
          type="text"
          value={props.value}
          aria-label={t("person.first_name.other_label")}
          autoComplete="off"
          onChange={(e) => props.onChange(e.target.value)}
        />
      )}
    </FormField>
  );
}

/** Other names, one box each with Remove beside every box after the first and Add another below, as email and phone have. */
export function NamesField(props: { id: string; label: string; hint?: string; values: string[]; onChange: (v: string[]) => void }) {
  const { t } = useWords();
  const values = props.values.length > 0 ? props.values : [""];
  return (
    <div className={styles.reach}>
      {values.map((value, i) => (
        <div key={i} className={styles.reachRow}>
          <FormField id={`${props.id}-${i}`} label={i === 0 ? props.label : t("person.alias_n", { n: i + 1 })} hint={i === 0 ? props.hint : undefined}>
            <input
              id={`${props.id}-${i}`}
              type="text"
              value={value}
              autoComplete="off"
              aria-describedby={i === 0 && props.hint ? `${props.id}-${i}-hint` : undefined}
              onChange={(e) => props.onChange(values.map((x, j) => (j === i ? e.target.value : x)))}
            />
          </FormField>
          {i > 0 && (
            <Button variant="quiet" size="sm" onClick={() => props.onChange(values.filter((_, j) => j !== i))}>
              {t("person.remove_alias_n", { n: i + 1 })}
            </Button>
          )}
        </div>
      ))}
      <Button variant="quiet" size="sm" className={styles.addAnother} onClick={() => props.onChange([...values, ""])}>
        {t("person.add_alias")}
      </Button>
    </div>
  );
}

/** The roles people already hold on the given sides (every person when none is given), each once, in alphabetical order. */
export function rolesUsed(people: readonly { role?: string | null; sides?: readonly string[] }[], sides: readonly string[]): string[] {
  const seen = new Map<string, string>();
  for (const p of people) {
    const role = (p.role ?? "").trim();
    if (!role) continue;
    if (sides.length > 0 && !(p.sides ?? []).some((s) => sides.includes(s))) continue;
    if (!seen.has(role.toLocaleLowerCase())) seen.set(role.toLocaleLowerCase(), role);
  }
  return [...seen.values()].sort((a, b) => a.localeCompare(b));
}
