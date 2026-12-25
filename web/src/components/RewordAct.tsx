// The person's own change to a draft (design 6.12, 7.4): each named part as an editable box, who a message goes to and which
// connected account sends it, saved as one change that clears any yes, so the draft needs a new one. The cursor starts in the first
// box. Only what changed is sent, so a person who only rewords never touches who it goes to.
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { QUOTED_PART, partLabel, type Act } from "../lib/acts";
import { api, type S } from "../lib/api";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { FormField } from "../ui/FormField";
import { Select } from "../ui/Select";
import { recipientsIn, sameWho, whoIn, WhoPicker } from "./WhoPicker";

export function RewordAct(props: { act: Act; busy: boolean; onSave: (changes: Omit<S["ActEditIn"], "read_version">) => void; onCancel: () => void }) {
  const { t, has } = useWords();
  const base = useId();
  const first = useRef<HTMLTextAreaElement & HTMLInputElement>(null);
  // The subject first, as a message reads, whatever order the parts came in.
  const names = Object.keys(props.act.parts)
    .filter((n) => n !== QUOTED_PART)
    .sort((a, b) => Number(b === "subject") - Number(a === "subject"));
  const [parts, setParts] = useState<Record<string, string>>(() => Object.fromEntries(names.map((n) => [n, props.act.parts[n]])));
  // After the click that opened the form has settled, so the browser's own focus change can't take it back.
  useEffect(() => {
    const timer = window.setTimeout(() => first.current?.focus(), 0);
    return () => window.clearTimeout(timer);
  }, []);
  const before = whoIn(props.act.recipients ?? []);
  const [who, setWho] = useState(before);
  const accounts = useQuery({ queryKey: ["act-accounts", props.act.id, props.act.version], queryFn: () => api.accountsForAct(props.act.id) });
  const now = props.act.account ?? "";
  const others = (accounts.data?.accounts ?? []).filter((a) => a.id !== now || props.act.channel === "copy");
  const [account, setAccount] = useState("");
  const [unfinished, setUnfinished] = useState(false);
  const reworded = names.some((n) => parts[n] !== props.act.parts[n]);
  const readdressed = !sameWho(who, before);
  const changed = reworded || readdressed || account !== "";
  const nobody = !who.some((w) => w.role === "to");
  return (
    <form
      className="answer-form"
      aria-label={t("outgoing.reword")}
      data-reword=""
      onSubmit={(e) => {
        e.preventDefault();
        if (!changed || nobody || unfinished) return;
        props.onSave({
          ...(reworded ? { parts } : {}),
          ...(readdressed ? { recipients: recipientsIn(who) } : {}),
          ...(account ? { account } : {}),
        });
      }}
    >
      {names.map((n, i) => (
        <FormField key={n} id={`${base}-${n}`} label={partLabel(n, t, has)}>
          {(id) => {
            const common = {
              id,
              ref: i === 0 ? first : undefined,
              value: parts[n],
              onChange: (e: { target: { value: string } }) => setParts({ ...parts, [n]: e.target.value }),
              onKeyDown: (e: KeyboardEvent<HTMLElement>) => {
                if (e.key === "Escape") {
                  e.stopPropagation();
                  props.onCancel();
                }
              },
            };
            // A subject is one line: a line break in it would be refused when the message is built.
            return n === "subject" ? <input type="text" {...common} /> : <textarea {...common} />;
          }}
        </FormField>
      ))}
      <WhoPicker label={t("outgoing.who.add")} value={who} onChange={setWho} onUnfinished={setUnfinished} roles />
      {others.length > 0 && (
        <FormField id={`${base}-account`} label={t("outgoing.send_from")}>
          {(id) => (
            <Select id={id} value={account} onChange={(e) => setAccount(e.target.value)}>
              <option value="">{props.act.channel === "copy" ? t("outgoing.send_from.copy") : (props.act.account_label ?? now)}</option>
              {others.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.label}
                </option>
              ))}
            </Select>
          )}
        </FormField>
      )}
      <Actions align="end">
        <Button variant="quiet" onClick={props.onCancel}>
          {t("action.cancel")}
        </Button>
        <Button type="submit" variant="primary" disabled={props.busy || !changed || nobody || unfinished} reason={nobody ? t("outgoing.who.nobody") : undefined}>
          {t("outgoing.reword.save")}
        </Button>
      </Actions>
    </form>
  );
}
