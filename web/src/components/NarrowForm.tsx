// Narrowing what an entry or a rule applies to (design 7.18): only some projects, or every project except some. A rule
// that already applies to named projects can only be limited to those, never widened here.
import { useEffect, useId, useRef, useState } from "react";
import type { S } from "../lib/api";
import { useKnowledgeActs, type Target } from "../lib/knowledge-acts";
import { staleWords, useOpenedVersion } from "../lib/opened-version";
import { problemText } from "../lib/problem";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import styles from "./Knowledge.module.css";
import { CheckboxGroup } from "../ui/CheckboxGroup";

type Mode = "projects" | "workspace";

export function NarrowForm(props: {
  scope: S["Scope"];
  projects: S["ProjectView"][];
  onSave: (scope: S["Scope"]) => void;
  onCancel: () => void;
  /** Why the last save didn't happen, said in the form. */
  problem?: string | null;
  saving?: boolean;
}) {
  const { t } = useWords();
  const { scope } = props;
  const named = scope.scope === "projects";
  const [mode, setMode] = useState<Mode>(named || !(scope.except ?? []).length ? "projects" : "workspace");
  const [chosen, setChosen] = useState<string[]>(named ? [...(scope.projects ?? [])] : [...(scope.except ?? [])]);
  const group = useId();
  const first = useRef<HTMLInputElement>(null);
  useEffect(() => first.current?.focus(), []);
  // A rule limited to named projects can only be limited further, to some of those.
  const choices = named ? props.projects.filter((p) => (scope.projects ?? []).includes(p.id)) : props.projects;
  // What can be left out or picked follows what it applies to now: a project no longer offered is never saved unseen.
  const picked = chosen.filter((id) => choices.some((p) => p.id === id));
  if (named && mode === "workspace") {
    setMode("projects");
    setChosen([]);
  }
  const switchTo = (next: Mode) => {
    setMode(next);
    setChosen([]);
  };
  const toggle = (id: string) => setChosen((now) => (now.includes(id) ? now.filter((x) => x !== id) : [...now, id]));
  const save = () =>
    props.onSave({ ...scope, scope: mode, projects: mode === "projects" ? picked : [], except: mode === "workspace" ? picked : [] });
  const none = picked.length === 0;
  return (
    <CheckboxGroup legend={t("knowledge.narrow.title")} className={styles.narrow} onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.stopPropagation();
          props.onCancel();
        }
      }}>
      <label className={styles.choice}>
        <input ref={first} type="radio" name={group} checked={mode === "projects"} onChange={() => switchTo("projects")} />
        {t("knowledge.narrow.only")}
      </label>
      {!named && (
        <label className={styles.choice}>
          <input type="radio" name={group} checked={mode === "workspace"} onChange={() => switchTo("workspace")} />
          {t("knowledge.narrow.except")}
        </label>
      )}
      <ul className={styles.projects} aria-label={t("knowledge.narrow.projects")}>
        {choices.map((p) => (
          <li key={p.id}>
            <label className={styles.choice}>
              <input type="checkbox" checked={chosen.includes(p.id)} onChange={() => toggle(p.id)} />
              {p.name}
            </label>
          </li>
        ))}
      </ul>
      {props.problem && (
        <p className="problem-note" role="alert">
          {props.problem}
        </p>
      )}
      <div className={styles.buttons}>
        <Button variant="primary" size="sm" disabled={none || props.saving} reason={none ? t("knowledge.narrow.choose") : t("text.saving")} onClick={save}>
          {t("knowledge.narrow.save")}
        </Button>
        <Button size="sm" onClick={props.onCancel}>
          {t("action.cancel")}
        </Button>
      </div>
    </CheckboxGroup>
  );
}

/** The same form for something in use, saved as it is opened: it rests on the version the person opened it on, and stays open with what
 * they picked, saying why, when the same thing changed meanwhile. It closes when it was saved. */
export function LimitForm(props: { item: Target & { kind: string }; scope: S["Scope"]; projects: S["ProjectView"][]; onCancel: () => void; onSaved: () => void }) {
  const { t } = useWords();
  const acts = useKnowledgeActs();
  const opened = useOpenedVersion(props.item.version, props.item.kind);
  const [problem, setProblem] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const save = async (scope: S["Scope"]) => {
    if (saving) return;
    setSaving(true);
    setProblem(null);
    const done = await acts.narrow({ id: props.item.id, version: opened.version }, scope, false, (err) => setProblem(opened.refused(err) ? t(staleWords(err, "entry.edit.stale")) : problemText(err, t)));
    if (done === undefined) await opened.caughtUp();
    setSaving(false);
    if (done !== undefined) props.onSaved();
  };
  return <NarrowForm scope={props.scope} projects={props.projects} problem={problem} saving={saving} onCancel={props.onCancel} onSave={(scope) => void save(scope)} />;
}
