// The jobs and businesses on their page of Settings (design 7.9, "Your business"): each side of the person's work beside their
// own life by name, with Rename (an edit of its project) and Remove, which asks each time whether its projects and to-dos move to
// Personal or end with it, and whether its organization goes too (one change with Undo). Add a business and Add a job open a short
// form, so a side can be added here after setup as it is in setup, and a person with only their own life can add the first.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { api, ApiError, type S } from "../lib/api";
import { problemText } from "../lib/problem";
import { useToasts } from "../lib/toasts";
import { insideLines } from "../lib/work-lines";
import { useLoadFailure } from "../lib/load-failure";
import { useWords } from "../lib/wording";
import { SavedSide } from "./WalkthroughWork";
import { SideServedBy } from "./SideServedBy";
import { SideHours } from "./SideHours";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { Drawer } from "../ui/Drawer";
import { FormField } from "../ui/FormField";
import { LoadFailed } from "../ui/LoadFailed";
import { RowList } from "../ui/RowList";
import { Skeleton } from "../ui/Skeleton";
import { useConnection } from "../lib/connection";
import styles from "./BusinessSides.module.css";
import { refreshKinds, useWrite } from "../lib/write";

type Kind = "job" | "business";

export function BusinessSides() {
  const { t } = useWords();
  const client = useQueryClient();
  const state = useQuery({ queryKey: ["business"], queryFn: api.business });
  const failure = useLoadFailure(state);
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const [problem, setProblem] = useState("");
  const [adding, setAdding] = useState<Kind | null>(null);
  const offline = useConnection().offline;
  const sides = state.data?.sides ?? [];
  // Removing a side changes what is filed where: its projects, the to-dos and people on it, and the organization that went with it.
  const refresh = () => Promise.all([refreshKinds(client, ["project", "action", "person", "organization", "note"]), client.invalidateQueries({ queryKey: ["business"] })]);
  // A removed side's row leaves when the removal is answered; the reads that follow confirm it, however long they take.
  const gone = (project: string) =>
    client.setQueryData<S["BusinessState"]>(["business"], (view) => (view ? { ...view, sides: (view.sides ?? []).filter((side) => side.project !== project) } : view));
  return (
    <section aria-labelledby="business-sides">
      <div className={styles.top}>
        <p className="hint">{t(sides.length > 0 ? "settings.business.intro" : "settings.business.intro_none")}</p>
        <Actions>
          <Button variant="primary" icon="plus" disabled={state.isPending || offline} onClick={() => setAdding("business")}>
            {t("settings.business.add_business")}
          </Button>
          <Button disabled={state.isPending || offline} onClick={() => setAdding("job")}>
            {t("settings.business.add_job")}
          </Button>
        </Actions>
      </div>
      {state.isPending && !failure.failed && <Skeleton rows={3} />}
      {failure.failed && <LoadFailed message={t("settings.business.load_failed")} onRetry={() => void state.refetch()} />}
      {sides.length > 0 && (
        <>
          <h3 id="business-sides" className={styles.sides}>
            {t("settings.business.sides")}
          </h3>
          <RowList>
            {sides.map((side, position) => (
              <SavedSide
                key={side.project}
                side={side}
                position={position}
                inside={insideLines(projects.data ?? [], side.project, (name, jobs) => t("walkthrough.work.group_line", { name, jobs }))}
                onChanged={refresh}
                onGone={gone}
                onProblem={(err) => setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t))}
                onClear={() => setProblem("")}
                removal="ask"
                inMenu
              />
            ))}
          </RowList>
        </>
      )}
      {state.data && <SideHours state={state.data} />}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      {adding && <AddSide kind={adding} onClose={() => setAdding(null)} />}
    </section>
  );
}

/** The short form that adds one job or business: its name and, for a business, what it is. The toast's Undo takes it back out. */
function AddSide(props: { kind: Kind; onClose: () => void }) {
  const { t } = useWords();
  const write = useWrite();
  const { push } = useToasts();
  const id = useId();
  const [name, setName] = useState("");
  const [about, setAbout] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  // Once added, the mailboxes and calendars already connected are asked about: which of them serve it.
  const [added, setAdded] = useState<{ id: string; name: string } | null>(null);
  const client = useQueryClient();
  const business = props.kind === "business";
  const save = async () => {
    const wanted = name.trim();
    if (!wanted || busy) return;
    setBusy(true);
    setProblem("");
    try {
      const made = await write(() => api.addSide({ name: wanted, kind: props.kind, ...(business && about.trim() ? { summary: about.trim() } : {}) }));
      // A name that is already a side is that side: nothing was added, and the form says so.
      if (!made.created || !made.changeset) {
        setProblem(t("settings.business.exists", { name: made.name }));
        setBusy(false);
        return;
      }
      const changeset = made.changeset;
      push({
        message: t("settings.business.added", { name: wanted }),
        undo: async () => {
          await write(() => api.undo(changeset));
        },
      });
      // The sources as they are now: a list that is still loading is waited for, so the question is never skipped by being early.
      // A read that fails is not "no connections": the question opens, and says it couldn't read them, with Try again.
      const sources = await client.fetchQuery({ queryKey: ["watch"], queryFn: api.watchSources, staleTime: 5000 }).catch(() => null);
      if (sources === null || sources.some((s) => s.enabled && (s.reads ?? []).length > 0)) {
        setAdded({ id: made.project, name: wanted });
        setBusy(false);
        return;
      }
      props.onClose();
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
      setBusy(false);
    }
  };
  const form = `${id}-form`;
  if (added) {
    return (
      <Drawer
        open
        title={t("settings.business.served_title", { name: added.name })}
        onClose={props.onClose}
        footer={
          <Button variant="primary" onClick={props.onClose}>
            {t("settings.business.served_done")}
          </Button>
        }
      >
        <p className="hint">{t("settings.business.served_intro", { name: added.name })}</p>
        <SideServedBy side={added} />
      </Drawer>
    );
  }
  return (
    <Drawer
      open
      title={t(business ? "settings.business.add_title_business" : "settings.business.add_title_job")}
      dirty={!!name.trim() || !!about.trim()}
      onClose={props.onClose}
      footer={
        <>
          <Button variant="quiet" onClick={props.onClose}>
            {t("action.cancel")}
          </Button>
          <Button variant="primary" type="submit" form={form} disabled={!name.trim() || busy} reason={t("settings.business.add_name_missing")}>
            {t(business ? "settings.business.add_save_business" : "settings.business.add_save_job")}
          </Button>
        </>
      }
    >
      <form
        id={form}
        className="setup-form"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <FormField
          id={`${id}-name`}
          label={t(business ? "settings.business.add_name_business" : "settings.business.add_name_job")}
          hint={t(business ? "walkthrough.work.business_name_hint" : "walkthrough.work.job_name_hint")}
        >
          <input id={`${id}-name`} type="text" autoComplete="organization" value={name} onChange={(e) => setName(e.target.value)} />
        </FormField>
        {business && (
          <FormField id={`${id}-about`} label={t("settings.business.add_about")} hint={t("walkthrough.work.about_hint")} optional>
            <textarea id={`${id}-about`} rows={2} value={about} onChange={(e) => setAbout(e.target.value)} />
          </FormField>
        )}
        {problem && (
          <div className="problem-note" role="alert">
            <p>{problem}</p>
          </div>
        )}
      </form>
    </Drawer>
  );
}
