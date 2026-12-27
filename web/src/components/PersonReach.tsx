// One kind of contact detail on a person's page (design 7.14): every address or number they have of it, each with Remove, and an
// Add that opens a small box in place. Both act at once as the person's own change with an Undo toast, through the person's edit,
// sending only the value added or taken away.
import { useRef, useState } from "react";
import { api } from "../lib/api";
import { problemText } from "../lib/problem";
import { useFocusAfterRender } from "../lib/focus-after-render";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { OnFile, onFile, saysOnFile, type OnFilePerson } from "./OnFile";
import { heldReach } from "./PersonForm";
import { AddressText } from "../ui/AddressText";
import styles from "./PersonReach.module.css";
import { useWrite } from "../lib/write";
import { undone } from "../lib/undo-outcome";

export function PersonReach(props: {
  person: string;
  name: string;
  /** The kind as the workspace spells it ("email"). */
  kind: string;
  /** Everything the person holds, as the record has it. */
  held: unknown;
  /** The box to type a new one is open as the row appears (the person chose Add… for this kind). */
  autoOpen?: boolean;
}) {
  const { t } = useWords();
  const write = useWrite();
  const { push } = useToasts();
  const focusAfterRender = useFocusAfterRender();
  const all = heldReach(props.held);
  const own = Object.entries(all).find(([k]) => k.trim().toLocaleLowerCase() === props.kind.trim().toLocaleLowerCase());
  const kindKey = own?.[0] ?? props.kind;
  const values = own?.[1] ?? [];
  const kindWord = props.kind.toLocaleLowerCase();
  const [adding, setAdding] = useState(props.autoOpen ?? false);
  const [text, setText] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  // Someone else has it: asked once, and "someone else who shares it" saves it for both.
  const [shares, setShares] = useState<OnFilePerson | undefined>();
  const opener = useRef<HTMLButtonElement>(null);

  // Only the one value is sent, as an add or a take-away the server applies to what it holds when the change lands, so a
  // page that has not caught up with an earlier change (another box's add a moment ago) never writes over it.
  const send = async (change: "reach_add" | "reach_remove", value: string, message: string, distinct = false) => {
    const undo = change === "reach_add" ? "reach_remove" : "reach_add";
    await write(() => api.editPerson(props.person, { [change]: { [kindKey]: [value] }, ...(distinct ? { distinct } : {}) }));
    push({
      message,
      undo: () => undone(write(() => api.editPerson(props.person, { [undo]: { [kindKey]: [value] } }))),
    });
  };

  const add = async (distinct = false) => {
    const value = text.trim();
    if (!value || busy) return;
    setBusy(true);
    setProblem("");
    try {
      await send("reach_add", value, t("toast.contact_added", { value, name: props.name }), distinct);
      setShares(undefined);
      setText("");
      setAdding(false);
    } catch (err) {
      const held = saysOnFile(err) ? onFile(await api.people().catch(() => []), "", [value], props.person) : undefined;
      setShares(held);
      if (!held) setProblem(problemText(err, t));
    }
    setBusy(false);
  };

  const remove = async (value: string) => {
    try {
      await send("reach_remove", value, t("toast.contact_removed", { value, name: props.name }));
    } catch (err) {
      setProblem(problemText(err, t));
    }
  };

  const id = `reach-add-${props.person}-${kindWord}`;
  return (
    <div className={styles.reach}>
      {values.map((value) => (
        <div key={value} className={styles.value}>
          <span><AddressText text={value} /></span>
          <Button variant="quiet" size="sm" className={styles.remove} aria-label={t("person.remove_value", { value })} onClick={() => void remove(value)}>
            {t("setup.remove")}
          </Button>
        </div>
      ))}
      {adding ? (
        <form
          className={styles.form}
          onSubmit={(e) => {
            e.preventDefault();
            void add();
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.stopPropagation();
              setAdding(false);
              focusAfterRender(() => opener.current);
            }
          }}
        >
          <label htmlFor={id} className="sr">
            {t("person.add_value_label", { kind: kindWord, name: props.name })}
          </label>
          <input id={id} autoFocus autoComplete="off" type={kindWord === "email" ? "email" : "text"} value={text} aria-invalid={problem ? true : undefined} onChange={(e) => {
              setText(e.target.value);
              setShares(undefined);
            }}
          />
          <Button variant="primary" size="sm" type="submit" disabled={!text.trim() || busy}>
            {t("person.add_value")}
          </Button>
          <Button size="sm" onClick={() => setAdding(false)}>
            {t("action.cancel")}
          </Button>
        </form>
      ) : (
        <Button ref={opener} variant="quiet" size="sm" icon="plus" className={styles.add} onClick={() => setAdding(true)}>
          {t(values.length > 0 ? "person.add_another" : "person.add_kind", { kind: kindWord })}
        </Button>
      )}
      {adding && shares && <OnFile found={shares} busy={busy} onElse={() => void add(true)} />}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
    </div>
  );
}
