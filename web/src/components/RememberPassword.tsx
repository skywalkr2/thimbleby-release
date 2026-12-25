// "Remember a password or code" (design 6.7, 7.9): one form for all the places it opens from. The person says what it is for,
// and types the password or code, or picks its words out of something already kept. From then on the app treats it as one
// however a sentence words it. It is kept only in this form's own state until it is saved, and no message repeats it.
import { useId, useState, type ReactNode } from "react";
import { api, ApiError, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { pieces, pressed, runText, type Run } from "../lib/pick-words";
import { problemText } from "../lib/problem";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Drawer } from "../ui/Drawer";
import { FieldGroup, FormField } from "../ui/FormField";
import styles from "./RememberPassword.module.css";

/** The longest name and value the app keeps, the server's own limits. */
export const NAME_MAX = 80;
export const VALUE_MAX = 300;
/** How many words of a long text are offered at first; the rest come with a press. */
const WORDS_SHOWN = 150;

type PickedIn = NonNullable<S["PasswordKeepIn"]["record"]>;

/** What the form is about: a new one, one whose words are picked out of a fact, note or to-do, or another for one that is kept. */
export type Remember =
  | { how: "typed" }
  | { how: "picked"; record: PickedIn; texts: string[] }
  | { how: "change"; row: S["PasswordRow"] };

/** The kinds of record a password or a code can be picked out of. */
export const PICKED_FROM: ReadonlySet<string> = new Set(["fact", "note", "action"]);

/** The texts of a record one can be picked from, in the order its page shows them. */
export function textsOf(fields: Record<string, unknown>): string[] {
  const of = (value: unknown): string[] =>
    typeof value === "string"
      ? [value]
      : Array.isArray(value)
        ? value.flatMap((one) => (one !== null && typeof one === "object" ? of((one as { text?: unknown }).text) : of(one)))
        : [];
  return [...of(fields.text), ...of(fields.notes)].filter((text) => text.trim() !== "");
}

function WordPicker(props: { texts: string[]; run: Run | null; onRun: (run: Run | null) => void; labelledBy: string }) {
  const { t } = useWords();
  const [all, setAll] = useState(false);
  let left = all ? Infinity : WORDS_SHOWN;
  let hidden = 0;
  return (
    <div className={styles.picker}>
      {props.texts.map((text, at) => {
        const words = pieces(text);
        const shown = words.slice(0, Math.max(0, left));
        left -= shown.length;
        hidden += words.length - shown.length;
        if (shown.length === 0) return null;
        return (
          <div key={at} className={styles.words} role="group" aria-labelledby={props.labelledBy}>
            {shown.map((word, i) => {
              const on = props.run !== null && props.run.at === at && i >= props.run.from && i <= props.run.to;
              return (
                <button key={i} type="button" className={styles.word} aria-pressed={on} data-word="" onClick={() => props.onRun(pressed(props.run, at, i))}>
                  {word.text}
                </button>
              );
            })}
          </div>
        );
      })}
      {hidden > 0 && (
        <Button variant="quiet" size="sm" onClick={() => setAll(true)}>
          {t("passwords.more_words", { n: hidden })}
        </Button>
      )}
    </div>
  );
}

function RememberForm(props: { about: Remember; onClose: () => void; onDone?: () => void }) {
  const { t } = useWords();
  const act = useAct();
  const id = useId();
  const { about } = props;
  const [name, setName] = useState(about.how === "change" ? about.row.name.slice(0, NAME_MAX) : "");
  const [value, setValue] = useState("");
  const [run, setRun] = useState<Run | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const said = (about.how === "picked" ? (run ? runText(about.texts[run.at], run) : "") : value).trim();
  const label = name.trim();
  const reason = !label
    ? t("passwords.reason.name")
    : !said
      ? t(about.how === "picked" ? "passwords.reason.pick" : "passwords.reason.value")
      : said.length > VALUE_MAX
        ? t("passwords.reason.long", { max: VALUE_MAX })
        : undefined;
  const save = async () => {
    if (reason || busy) return;
    setBusy(true);
    setProblem("");
    const body: S["PasswordKeepIn"] = {
      name: label,
      value: said,
      ...(about.how === "picked" ? { record: about.record } : {}),
      ...(about.how === "change" ? { instead: { id: about.row.id, version: about.row.version } } : {}),
    };
    const made = await act(
      () => api.keepPassword(body),
      (result) => ({
        message: t(about.how === "change" ? "passwords.changed" : "passwords.saved", { name: label }),
        undo: () => api.undo(result.changeset),
      }),
      (err) => setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t)),
      { once: `passwords:${id}` },
    );
    setBusy(false);
    if (!made) return;
    props.onDone?.();
    props.onClose();
  };
  return (
    <Drawer
      open
      title={t(about.how === "change" ? "passwords.change_title" : "passwords.remember")}
      onClose={props.onClose}
      dirty={value !== "" || run !== null || (about.how !== "change" && label !== "")}
      footer={
        <>
          <Button variant="quiet" onClick={props.onClose}>
            {t("action.cancel")}
          </Button>
          <Button variant="primary" type="submit" form={`${id}-form`} disabled={!!reason} loading={busy} reason={reason}>
            {t("passwords.save")}
          </Button>
        </>
      }
    >
      <form
        id={`${id}-form`}
        className="answer-form"
        autoComplete="off"
        onSubmit={(e) => {
          e.preventDefault();
          // The form can open over another one, which must not be sent with it.
          e.stopPropagation();
          void save();
        }}
      >
        <p className={`hint ${styles.about}`}>{t(about.how === "change" ? "passwords.change_intro" : "passwords.dialog_intro")}</p>
        <FormField id={`${id}-name`} label={t("passwords.name")} hint={t("passwords.name_hint")}>
          <input
            id={`${id}-name`}
            type="text"
            autoFocus
            maxLength={NAME_MAX}
            placeholder={t("passwords.name_placeholder")}
            value={name}
            aria-describedby={`${id}-name-hint`}
            onChange={(e) => setName(e.target.value)}
          />
        </FormField>
        {about.how === "picked" ? (
          <FieldGroup label={<span id={`${id}-pick`}>{t("passwords.pick")}</span>}>
            <WordPicker texts={about.texts} run={run} onRun={setRun} labelledBy={`${id}-pick`} />
            <p className={styles.picked} role="status" data-picked="">
              {said ? t("passwords.picked", { value: said }) : t("passwords.pick_hint")}
            </p>
          </FieldGroup>
        ) : (
          <FormField id={`${id}-value`} label={t(about.how === "change" ? "passwords.new_value" : "passwords.value")} hint={t("passwords.value_hint")}>
            <input
              id={`${id}-value`}
              type="text"
              autoComplete="off"
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              maxLength={VALUE_MAX}
              value={value}
              aria-describedby={`${id}-value-hint`}
              onChange={(e) => setValue(e.target.value)}
            />
          </FormField>
        )}
        {problem && (
          <p className="problem-note" role="alert">
            {problem}
          </p>
        )}
      </form>
    </Drawer>
  );
}

/** Opens the form: `open` for what starts it, `form` to render once beside it. */
export function useRememberPassword(onDone?: () => void): { open: (about?: Remember) => void; form: ReactNode } {
  const [about, setAbout] = useState<Remember | null>(null);
  return {
    open: (next) => setAbout(next ?? { how: "typed" }),
    form: about ? <RememberForm about={about} onClose={() => setAbout(null)} onDone={onDone} /> : null,
  };
}

/** The action under the options of a box the person types a note or a to-do in. */
export function RememberPasswordButton() {
  const { t } = useWords();
  const remember = useRememberPassword();
  return (
    <>
      <Button type="button" variant="quiet" size="sm" className={styles.open} onClick={() => remember.open()} data-remember-password="">
        {t("passwords.remember")}
      </Button>
      {remember.form}
    </>
  );
}
