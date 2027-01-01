// "What's right instead?" (design 7.18): one box where something learned stood, after "That's wrong" took it out. It can be
// left alone. What is typed is kept at once as the person's own words. Words that would give power (send, pay, an account, an
// address) are read back first, with why and where they would apply, and used on the person's yes. Then what was said stands here.
import { useEffect, useRef, useState } from "react";
import type { S } from "../lib/api";
import { reachWords } from "../lib/knowledge";
import { useKnowledgeActs } from "../lib/knowledge-acts";
import { problemText } from "../lib/problem";
import { useReachNames } from "../lib/reach";
import { useReadable } from "../lib/readable";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { FormField } from "../ui/FormField";
import styles from "./RightInstead.module.css";

export function RightInstead(props: {
  entry: { id: string; kind?: string | null };
  /** The wording that was taken out. */
  text: string;
  /** What the person said instead, once kept. */
  said: S["KnowledgeView"] | null;
  /** Their words were kept, or (null) taken back. */
  onSaid: (entry: S["KnowledgeView"] | null) => void;
}) {
  const wording = useWords();
  const { t } = wording;
  const acts = useKnowledgeActs();
  const readable = useReadable();
  const reach = useReachNames();
  const [typed, setTyped] = useState("");
  const [check, setCheck] = useState<S["KnowledgeRightAnswer"] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // Put away: the box and the words read over go, and nothing is saved.
  const [away, setAway] = useState(false);
  const isWord = props.entry.kind === "glossary_entry";
  const place = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLInputElement>(null);
  const yes = useRef<HTMLButtonElement>(null);
  const words = typed.split(/\s+/).filter(Boolean).join(" ");
  // The button that was pressed went with the row, so the cursor goes on in its place, never to the top of the page.
  useEffect(() => {
    if (document.activeElement === null || document.activeElement === document.body) box.current?.focus();
  }, []);
  useEffect(() => {
    if (check) yes.current?.focus();
  }, [check]);
  const save = async (confirmed: boolean) => {
    if (!words || saving) return;
    setSaving(true);
    setProblem(null);
    const done = await acts.right(props.entry, words, confirmed, { failed: (err) => setProblem(problemText(err, t)), undone: () => props.onSaid(null) });
    setSaving(false);
    if (done?.entry) {
      setCheck(null);
      setTyped("");
      props.onSaid(done.entry);
      place.current?.focus();
    } else if (done) setCheck(done);
  };
  const putAway = () => {
    setAway(true);
    setCheck(null);
    setProblem(null);
    place.current?.focus();
  };
  if (props.said)
    return (
      <div ref={place} tabIndex={-1} className={styles.place} data-right-said="">
        <p className={styles.said}>{t("knowledge.right.said", { text: readable(props.said.text) })}</p>
        <p className="hint">{reachWords(props.said.applies_to, reach.names, wording, props.said)}</p>
      </div>
    );
  return (
    <div ref={place} tabIndex={-1} className={styles.place} data-right-instead={props.entry.id}>
      <p className="hint">{t("knowledge.right.stopped", { text: props.text })}</p>
      {away ? null : check ? (
        <div role="group" aria-label={t("knowledge.right.check")} className={styles.check}>
          <strong>{t("knowledge.right.check")}</strong>
          <p className={styles.said}>{t("knowledge.right.said", { text: words })}</p>
          <p className={styles.said}>{check.why}</p>
          <p className="hint">{t("knowledge.right.where", { where: reachWords(check.applies_to, reach.names, wording, check) })}</p>
          <div className={styles.buttons}>
            <Button ref={yes} size="sm" disabled={saving} onClick={() => void save(true)}>
              {t("knowledge.right.yes")}
            </Button>
            <Button size="sm" variant="quiet" disabled={saving} onClick={() => setCheck(null)}>
              {t("knowledge.right.change")}
            </Button>
            <Button size="sm" variant="quiet" disabled={saving} onClick={putAway}>
              {t("knowledge.right.leave")}
            </Button>
          </div>
        </div>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void save(false);
          }}
        >
          <FormField label={t(isWord ? "knowledge.right.label.word" : "knowledge.right.label")} hint={isWord ? t("knowledge.right.hint.word") : undefined} optional>
            {(id) => (
              <div className={styles.row}>
                <input ref={box} id={id} type="text" value={typed} maxLength={500} autoComplete="off" onChange={(e) => setTyped(e.target.value)} />
                <Button type="submit" size="sm" disabled={!words || saving} reason={!words ? t("knowledge.right.reason") : undefined}>
                  {t("knowledge.right.save")}
                </Button>
                <Button size="sm" variant="quiet" disabled={saving} onClick={putAway}>
                  {t("knowledge.right.leave")}
                </Button>
              </div>
            )}
          </FormField>
        </form>
      )}
      {problem && !away && (
        <p className="problem-note" role="alert">
          {t("knowledge.right.failed")} {problem}
        </p>
      )}
    </div>
  );
}
