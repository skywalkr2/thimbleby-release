// The jobs and businesses on their page of Settings (design 7.9, "Your business"): each side of the person's work beside their
// own life by name, with Rename (an edit of its project) and Remove, which asks each time whether its projects and to-dos move to
// Personal or end with it, and whether its organization goes too (one change with Undo). Add a business and Add a job open a short
// form, so a side can be added here after setup as it is in setup, and a person with only their own life can add the first.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState, type MouseEvent } from "react";
import { api, ApiError, type S } from "../lib/api";
import { problemText } from "../lib/problem";
import { useToasts } from "../lib/toasts";
import { insideLines } from "../lib/work-lines";
import { useLoadFailure } from "../lib/load-failure";
import { settingsView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { SavedSide } from "./WalkthroughWork";
import { SideServedBy } from "./SideServedBy";
import { SideHoursPicker, sideHours } from "./SideHours";
import { Button } from "../ui/Button";
import { Drawer } from "../ui/Drawer";
import { FormField } from "../ui/FormField";
import { LoadFailed } from "../ui/LoadFailed";
import { Row } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { SegmentedControl } from "../ui/SegmentedControl";
import { Skeleton } from "../ui/Skeleton";
import { useConnection } from "../lib/connection";
import styles from "./BusinessSides.module.css";
import { refreshKinds, useWrite } from "../lib/write";

type Kind = "job" | "business";


export function BusinessSides(props: { /** Opens Your day, where the working and quiet hours the sides' choices go by are set. */ onOpenDay?: (e: MouseEvent) => void } = {}) {
  const { t } = useWords();
  const client = useQueryClient();
  const state = useQuery({ queryKey: ["business"], queryFn: api.business });
  const failure = useLoadFailure(state);
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const [problem, setProblem] = useState("");
  const [adding, setAdding] = useState(false);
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
        <p className="hint" data-hours-intro="">
          {t("settings.hours.intro")} {t("settings.hours.where")}{" "}
          <a href={viewHref(settingsView("today"))} onClick={props.onOpenDay} data-set-link="today">
            {t("settings.hours.where_link")}
          </a>
        </p>
        <Button variant="primary" icon="plus" disabled={state.isPending || offline} onClick={() => setAdding(true)}>
          {t("settings.business.add")}
        </Button>
      </div>
      {state.isPending && !failure.failed && <Skeleton rows={3} />}
      {failure.failed && <LoadFailed message={t("settings.business.load_failed")} onRetry={() => void state.refetch()} />}
      {state.data && (
        <>
          <h3 id="business-sides" className={styles.sides}>
            {t("settings.business.sides")}
          </h3>
          <RowList>
            {state.data.personal && (
              <Row
                data-side={state.data.personal}
                loop={false}
                title={state.data.personal_name ?? t("sides.filter.personal")}
                meta={t("settings.business.personal_kind")}
                actions={<SideHoursPicker id={state.data.personal} name={state.data.personal_name ?? t("sides.filter.personal")} hours={sideHours(state.data, state.data.personal)} onProblem={setProblem} />}
              />
            )}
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
                extra={<SideHoursPicker id={side.project} name={side.name} hours={sideHours(state.data!, side.project)} onProblem={setProblem} />}
              />
            ))}
          </RowList>
        </>
      )}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      {adding && <AddSide onClose={() => setAdding(false)} />}
    </section>
  );
}

/** The short form that adds one job or business: its name and, for a business, what it is. The toast's Undo takes it back out. */
function AddSide(props: { onClose: () => void }) {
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
  // A business is the first choice: it is what most people with more than their own life add.
  const [kind, setKind] = useState<Kind>("business");
  const business = kind === "business";
  const save = async () => {
    const wanted = name.trim();
    if (!wanted || busy) return;
    setBusy(true);
    setProblem("");
    try {
      const made = await write(() => api.addSide({ name: wanted, kind, ...(business && about.trim() ? { summary: about.trim() } : {}) }));
      // A name that is already a side is that side: nothing was added, and the form says so.
      if (!made.created || !made.changeset) {
        setProblem(t("settings.business.exists", { name: made.name }));
        setBusy(false);
        return;
      }
      const changeset = made.changeset;
      push({
        message: t("settings.business.added", { name: wanted }),
        undo: () => write(() => api.undo(changeset)),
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
      title={t("settings.business.add_title")}
      dirty={!!name.trim() || !!about.trim()}
      onClose={props.onClose}
      footer={
        <>
          <Button variant="quiet" onClick={props.onClose}>
            {t("action.cancel")}
          </Button>
          <Button variant="primary" type="submit" form={form} disabled={!name.trim() || busy} reason={t("settings.business.add_name_missing")}>
            {t("settings.business.add_save")}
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
        <FormField label={t("settings.business.add_kind")} id={`${id}-kind`}>
          <SegmentedControl<Kind>
            label={t("settings.business.add_kind")}
            value={kind}
            onChange={setKind}
            options={[
              { value: "business", label: t("walkthrough.work.kind.business") },
              { value: "job", label: t("walkthrough.work.kind.job") },
            ]}
          />
        </FormField>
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
