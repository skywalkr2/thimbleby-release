// Who a message goes to, changed before it goes (design 6.12, 7.4): each person or address on a line of its own, with To or Copy where
// that is a choice and a button that drops them; people on file with an email address are picked from a list, and the address of
// someone not on file is typed. Shared by a draft's edit form and by Forward.
import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import type { ActRecipient } from "../lib/acts";
import { api, type S } from "../lib/api";
import { senderShown } from "../lib/queue-words";
import { useWords } from "../lib/wording";
import { AddressText } from "../ui/AddressText";
import { Button } from "../ui/Button";
import { FormField } from "../ui/FormField";
import { Select } from "../ui/Select";
import { PersonPicker } from "./PersonPicker";
import styles from "./WhoPicker.module.css";

/** One recipient as the form holds them: a person on file, or an address alone. */
export interface Who {
  person: string | null;
  name: string;
  address: string;
  role: "to" | "cc";
  /** Someone the draft went to already: they keep the address it had. */
  held?: boolean;
}

/** The recipients a draft has now, as the form holds them. */
export const whoIn = (recipients: ActRecipient[]): Who[] =>
  recipients.map((r) => ({ person: r.person ?? null, name: r.name, address: r.address, role: r.role, held: true }));

/** What the server is asked for: someone picked goes to their email address on file, and one the draft had stays as it was. */
export const recipientsIn = (who: Who[]): S["ActRecipientIn"][] =>
  who.map((w) => ({
    ...(w.person ? { person: w.person, ...(w.held ? { address: w.address } : { kind: "email" }) } : { address: w.address }),
    role: w.role,
    called_out: false,
    from_text: false,
  }));

const keyOf = (w: Who) => w.person ?? w.address.toLowerCase();
export const sameWho = (a: Who[], b: Who[]): boolean => a.length === b.length && a.every((w, i) => keyOf(w) === keyOf(b[i]) && w.address === b[i].address && w.role === b[i].role);

/** One address and nothing else, near enough to say so before the server does. */
const isAddress = (text: string) => /^[^\s@,;<>"]+@[^\s@,;<>"]+\.[^\s@,;<>".]+$/.test(text);

export function WhoPicker(props: { label: string; value: Who[]; onChange: (who: Who[]) => void; roles?: boolean; autoFocus?: boolean; onUnfinished: (unfinished: boolean) => void }) {
  const { t } = useWords();
  const id = useId();
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const [typed, setTyped] = useState("");
  const [refused, tellRefused] = useState(false);
  /** Words in the address box that aren't an address: the form waits, so they are never left out without a word. */
  const setRefused = (on: boolean) => {
    tellRefused(on);
    props.onUnfinished(on);
  };
  const [said, setSaid] = useState("");
  const { value } = props;
  const has = (w: Who) => value.some((v) => keyOf(v) === keyOf(w) || (w.address !== "" && v.address.toLowerCase() === w.address.toLowerCase()));
  const reachable = (people.data ?? []).filter((p) => !p.is_pm && (p.how_to_reach?.email ?? []).length > 0);
  const free = reachable.filter((p) => !value.some((v) => v.person === p.id));
  const shown = (w: Who) => senderShown(w.name, w.address, t);

  const add = (w: Who) => {
    if (has(w)) return setSaid(t("outgoing.who.already", { name: w.name }));
    props.onChange([...value, w]);
    setSaid(t("outgoing.who.added", { name: w.name }));
  };
  const pick = (person: string) => {
    const found = reachable.find((p) => p.id === person);
    if (found) add({ person, name: found.name, address: found.how_to_reach?.email?.[0] ?? "", role: "to" });
  };
  const addTyped = () => {
    const address = typed.trim();
    if (!address) return setRefused(false);
    if (!isAddress(address)) return setRefused(true);
    setRefused(false);
    setTyped("");
    // An address someone on file has is that person, so the line says their name.
    const known = reachable.find((p) => p.how_to_reach?.email?.[0]?.toLowerCase() === address.toLowerCase());
    add(known ? { person: known.id, name: known.name, address, role: "to" } : { person: null, name: address, address, role: "to" });
  };
  const drop = (w: Who) => {
    props.onChange(value.filter((v) => v !== w));
    setSaid(t("outgoing.who.removed", { name: w.name }));
    document.getElementById(`${id}-address`)?.focus();
  };

  return (
    <div className={styles.who}>
      {/* Words over the lines in a form that holds more than who it goes to; the list is named by them for a screen reader. */}
      {props.roles && (
        <p className={styles.label} aria-hidden="true">
          {t("outgoing.section.who")}
        </p>
      )}
      {value.length > 0 && (
        <ul className={styles.list} aria-label={t("outgoing.section.who")}>
          {value.map((w) => (
            <li key={keyOf(w)} className={styles.line} data-who-line={w.address}>
              <span className={styles.name}><AddressText text={shown(w)} /></span>
              <span className={styles.controls}>
                {props.roles && (
                  <Select aria-label={t("outgoing.who.role", { name: w.name })} value={w.role} onChange={(e) => props.onChange(value.map((v) => (v === w ? { ...v, role: e.target.value === "cc" ? "cc" : "to" } : v)))}>
                    <option value="to">{t("outgoing.role.to")}</option>
                    <option value="cc">{t("outgoing.role.cc")}</option>
                  </Select>
                )}
                <Button variant="quiet" size="sm" aria-label={t("outgoing.who.remove_named", { name: w.name })} onClick={() => drop(w)}>
                  {t("outgoing.who.remove")}
                </Button>
              </span>
            </li>
          ))}
        </ul>
      )}
      <PersonPicker label={props.label} value="" onChange={pick} suggested={[]} people={free} noAdd autoFocus={props.autoFocus} />
      <FormField id={`${id}-address`} label={t("outgoing.who.address")} hint={refused ? <span role="alert">{t("outgoing.who.not_address")}</span> : undefined}>
        {(field) => (
          <input
            id={field}
            aria-invalid={refused || undefined}
            aria-describedby={refused ? `${field}-hint` : undefined}
            type="text"
            inputMode="email"
            autoComplete="off"
            value={typed}
            onChange={(e) => {
              setTyped(e.target.value);
              setRefused(false);
            }}
            onKeyDown={(e) => {
              // Enter adds the address and never submits the form around it.
              if (e.key !== "Enter") return;
              e.preventDefault();
              addTyped();
            }}
            onBlur={addTyped}
          />
        )}
      </FormField>
      <p className="sr" role="status">
        {said}
      </p>
    </div>
  );
}
