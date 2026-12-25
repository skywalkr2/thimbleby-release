// The question of setup that asks what it is for (design 7.8): "Your own life is always included. Also keep track of:", then
// two tick boxes, A job and My own business, either or both, or neither for the person's own life alone, in one plain
// control with no frame. A job asks the employer's name and shows the notice about reading work mail; a business asks its
// name, what it is (one or two sentences, kept as the side's description, never a project) and which projects it has (one to
// a line, typed or pasted, each becoming a project inside it; either box may be left empty), then one
// optional, closed line, "Do some of these belong together?": a group name, and once it is named each job gets a tick box
// "in <group>". The group is a project inside the business and the ticked jobs are inside it; a group named with nothing
// ticked holds Continue back and says so, so a typed name is never lost without a word. "Add another business" repeats it.
// Each is a side of the person's work (design 6.32). Sides already saved are listed with their projects and groups, each
// with Rename (an edit of its project, never a second add) and Remove: in setup, while nothing is filed under it; on the
// business page of Settings always, asking each time whether its projects and to-dos move to Personal or end with it. It
// stays one counted step.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type ReactNode } from "react";
import { api, ApiError, type S } from "../lib/api";
import { dropToast, notesWords } from "../lib/drop-notes";
import { clearDrafts, useDraftState, useRestored } from "../lib/draft";
import { problemText } from "../lib/problem";
import { useToasts } from "../lib/toasts";
import { useSayKept } from "../lib/undo-kept";
import { useContinue, useHasContinueSlot } from "../lib/walkthrough-continue";
import { useWords } from "../lib/wording";
import { insideLines, sideSummary, workLines } from "../lib/work-lines";
import { Skeleton } from "../ui/Skeleton";
import { Button } from "../ui/Button";
import { LoadFailed } from "../ui/LoadFailed";
import { FormField } from "../ui/FormField";
import { FormBlock } from "../ui/FormBlock";
import { Actions } from "../ui/Actions";
import { RowList } from "../ui/RowList";
import { Row } from "../ui/Row";
import { Icon } from "../ui/Icon";
import { TickCard } from "./TickCard";
import styles from "./WalkthroughWork.module.css";
import { RowMenu } from "./RowMenu";
import { useConnection } from "../lib/connection";
import { undoInOrder, undone } from "../lib/undo-outcome";
type Side = S["SideView"];
/** A group of what a business works on: its name and which of the typed lines are in it. */
type Group = { name: string; picked: string[] };
type Draft = { key: number; name: string; about: string; lines: string; group: Group };
const noGroup = (): Group => ({ name: "", picked: [] });

/** The work question. In the walkthrough its Continue saves the answer and moves on (`useContinue`); in the setup list it
 * has a button of its own. */
export function WorkStep(props: { onContinue?: () => void; done?: boolean } = {}) {
  const { t } = useWords();
  const client = useQueryClient();
  const hasSlot = useHasContinueSlot();
  // In setup the question is the kind and the name; what a business does and its projects wait in a closed line.
  const inSetup = hasSlot;
  const state = useQuery({ queryKey: ["business"], queryFn: api.business });
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  // What is typed here is kept as a draft in this tab until it is saved, so a reload brings it back.
  const [jobOn, setJobOn] = useDraftState<boolean | null>("work", "job-on", null);
  const [businessOn, setBusinessOn] = useDraftState<boolean | null>("work", "business-on", null);
  const [jobName, setJobName] = useDraftState("work", "job-name", "");
  const [drafts, setDrafts] = useDraftState<Draft[]>("work", "businesses", []);
  const [more, setMore] = useDraftState<Record<string, string>>("work", "more", {});
  // What a saved business is, once the person has changed it; untouched, the box shows what is saved.
  const [moreAbout, setMoreAbout] = useDraftState<Record<string, string>>("work", "more-about", {});
  const [moreGroup, setMoreGroup] = useDraftState<Record<string, Group>>("work", "more-group", {});
  const restoredDraft = useRestored("work");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const counter = useRef(drafts.reduce((most, d) => Math.max(most, d.key), 0));
  const blank = (): Draft => ({ key: ++counter.current, name: "", about: "", lines: "", group: noGroup() });

  const answered = state.data?.chosen ?? null;
  const saved: Side[] = state.data?.sides ?? [];
  const savedJobs = saved.filter((s) => s.kind === "job");
  const savedBusinesses = saved.filter((s) => s.kind === "business");
  // A side that is saved keeps its box ticked: it stays until it is taken back out.
  const jobTicked = savedJobs.length > 0 || (jobOn ?? false);
  const businessTicked = savedBusinesses.length > 0 || (businessOn ?? false);
  const alone = !jobTicked && !businessTicked;
  const needJobName = jobTicked && savedJobs.length === 0;
  const named = drafts.filter((d) => d.name.trim() !== "");
  const unnamedWithLines = drafts.some((d) => d.name.trim() === "" && (workLines(d.lines).length > 0 || sideSummary(d.about) !== ""));
  const aboutChanged = (s: Side) => s.project in moreAbout && sideSummary(moreAbout[s.project]) !== (s.summary ?? "");
  const needBusinessName = businessTicked && savedBusinesses.length === 0 && named.length === 0;

  const hasNew =
    (needJobName && jobName.trim() !== "") ||
    (businessTicked && (named.length > 0 || savedBusinesses.some((s) => workLines(more[s.project] ?? "").length > 0 || aboutChanged(s))));
  // Nothing to save when the answer stands: Just me again, or nothing new under the sides there already are.
  const changed = alone ? saved.length === 0 && answered !== "me" : hasNew;
  // A group named with none of its jobs ticked would make nothing: Continue waits until one is ticked or the name is cleared.
  const emptyGroup = businessTicked
    ? [
        ...drafts.map((d) => ({ group: d.group, lines: workLines(d.lines) })),
        ...savedBusinesses.map((s) => ({ group: moreGroup[s.project] ?? noGroup(), lines: workLines(more[s.project] ?? "") })),
      ].find((x) => groupNeedsTick(x.group, x.lines))
    : undefined;
  const missing =
    needJobName && jobName.trim() === ""
      ? t("walkthrough.work.why_job")
      : needBusinessName || (businessTicked && unnamedWithLines)
        ? t("walkthrough.work.why")
        : emptyGroup
          ? t("walkthrough.work.group.why", { group: emptyGroup.group.name.replace(/\s+/g, " ").trim() })
          : "";

  const refresh = () =>
    Promise.all(["business", "setup", "projects", "people", "organizations"].map((key) => client.invalidateQueries({ queryKey: [key] })));
  // A change made at once that couldn't be saved names what went wrong and offers to run it again.
  const [retry, setRetry] = useState<(() => void) | null>(null);
  const sayProblem = (err: unknown, again?: () => void) => {
    setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    setRetry(again ? () => again : null);
  };

  /** The lines become projects inside the side, each by the project route; one the side already holds is left alone. A
   * group with a name and something ticked is a project inside the side too, and what is ticked goes inside it. */
  const addLines = async (side: string, text: string, group?: Group) => {
    const held = new Set((projects.data ?? []).filter((p) => p.parent === side).map((p) => p.name.toLowerCase()));
    const lines = workLines(text);
    const inside = new Set((group?.picked ?? []).filter((name) => lines.includes(name)).map((name) => name.toLowerCase()));
    const groupName = group?.name.replace(/\s+/g, " ").trim() ?? "";
    const parent = groupName && inside.size > 0 ? (await api.addProject({ name: groupName, parent: side })).id : side;
    for (const name of lines) {
      if (held.has(name.toLowerCase())) continue;
      await api.addProject({ name, parent: parent !== side && inside.has(name.toLowerCase()) ? parent : side });
    }
  };

  const save = async (): Promise<boolean> => {
    setBusy(true);
    setProblem("");
    try {
      if (alone) {
        await api.chooseWork({ choice: "me" });
      } else {
        if (needJobName && jobName.trim()) {
          await api.addSide({ name: jobName.trim(), kind: "job" });
          setJobName("");
        }
        if (businessTicked) {
          for (const draft of named) {
            const summary = sideSummary(draft.about);
            const made = await api.addSide({ name: draft.name.trim(), kind: "business", ...(summary ? { summary } : {}) });
            await addLines(made.project, draft.lines, draft.group);
            setDrafts((all) => all.filter((d) => d.key !== draft.key));
          }
          for (const side of savedBusinesses) {
            if (aboutChanged(side)) {
              await api.editProject(side.project, { summary: sideSummary(moreAbout[side.project]) || null, read_version: side.version });
              setMoreAbout((all) => Object.fromEntries(Object.entries(all).filter(([id]) => id !== side.project)));
            }
            const text = more[side.project] ?? "";
            if (workLines(text).length === 0) continue;
            await addLines(side.project, text, moreGroup[side.project]);
            setMore((all) => ({ ...all, [side.project]: "" }));
            setMoreGroup((all) => ({ ...all, [side.project]: noGroup() }));
          }
        }
      }
      await refresh();
      clearDrafts("work");
      if (!hasSlot && props.onContinue && !props.done) props.onContinue();
      return true;
    } catch (err) {
      sayProblem(err);
      await refresh();
      return false;
    } finally {
      setBusy(false);
    }
  };

  useContinue(hasSlot ? { run: async () => (changed ? save() : true), disabled: !!missing, why: missing } : null);

  if (!state.data) return state.isError ? <LoadFailed menu={false} message={t("welcome.failed")} onRetry={() => void state.refetch()} /> : <Skeleton rows={2} />;

  const toggleBusiness = (on: boolean) => {
    setBusinessOn(on);
    if (on && drafts.length === 0 && savedBusinesses.length === 0) setDrafts([blank()]);
  };
  const draftName = (key: number, name: string) => setDrafts((all) => all.map((d) => (d.key === key ? { ...d, name } : d)));
  const draftAbout = (key: number, about: string) => setDrafts((all) => all.map((d) => (d.key === key ? { ...d, about } : d)));
  const draftLines = (key: number, lines: string) => setDrafts((all) => all.map((d) => (d.key === key ? { ...d, lines } : d)));
  const draftGroup = (key: number, group: Group) => setDrafts((all) => all.map((d) => (d.key === key ? { ...d, group } : d)));
  const rows = savedBusinesses.length + drafts.length;

  /** What a saved business can still be given: its description and more projects, with the optional group. */
  const savedFields = (side: Side) => (
    <FormBlock data-more-for={side.project}>
      <FormField id={`work-about-${side.project}`} label={t("walkthrough.work.about", { name: side.name })}>
        <textarea
          id={`work-about-${side.project}`}
          rows={2}
          value={side.project in moreAbout ? moreAbout[side.project] : (side.summary ?? "")}
          aria-describedby="work-about-hint"
          onChange={(e) => setMoreAbout((all) => ({ ...all, [side.project]: e.target.value }))}
        />
        <p className="hint" id="work-about-hint">
          {t("walkthrough.work.about_hint")}
        </p>
      </FormField>
      <label htmlFor={`work-more-${side.project}`}>{t("walkthrough.work.more_works_on", { name: side.name })}</label>
      <textarea
        id={`work-more-${side.project}`}
        rows={3}
        value={more[side.project] ?? ""}
        aria-describedby={`work-more-${side.project}-hint`}
        onChange={(e) => setMore((all) => ({ ...all, [side.project]: e.target.value }))}
      />
      <p className="hint" id={`work-more-${side.project}-hint`}>
        {t("walkthrough.work.works_on_hint", { name: side.name })}
      </p>
      <GroupThem
        id={`work-more-${side.project}`}
        business={side.name}
        lines={workLines(more[side.project] ?? "")}
        group={moreGroup[side.project] ?? noGroup()}
        onChange={(group) => setMoreGroup((all) => ({ ...all, [side.project]: group }))}
      />
    </FormBlock>
  );


  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (changed && !missing) void save();
      }}
    >
      {restoredDraft && (
        <p className="hint" role="status" data-draft-restored="">
          {t("draft.restored")}
        </p>
      )}
      <FormBlock className="work-question" role="group" aria-labelledby="work-question" aria-describedby="work-always">
        <p className={styles.question} id="work-question">
          {t("walkthrough.work.question")}
        </p>
        <p className={styles.always} id="work-always">
          <Icon name="check" size={14} /> {t("walkthrough.work.always")}
        </p>
        <div role="group" aria-labelledby="work-also-title" aria-describedby="work-also-note" data-also="">
          <p className="what" id="work-also-title">
            {t("walkthrough.work.also")}
          </p>
          <div className={styles.cards}>
            <TickCard checked={jobTicked} disabled={savedJobs.length > 0} onChange={(on) => setJobOn(on)}>
              {t("walkthrough.work.choice.job")}
            </TickCard>
            <TickCard checked={businessTicked} disabled={savedBusinesses.length > 0} onChange={(on) => toggleBusiness(on)}>
              {t("walkthrough.work.choice.business")}
            </TickCard>
          </div>
          {alone ? (
            <p className="hint" id="work-also-note">
              {t("walkthrough.work.also_note")}
            </p>
          ) : (
            <span id="work-also-note" hidden />
          )}
        </div>
        {saved.length > 0 && <p className="hint">{t("walkthrough.work.stays")}</p>}
      </FormBlock>

      {saved.length > 0 && (
        <section aria-labelledby="work-added" data-added="">
          <h3 id="work-added">{t("walkthrough.work.added")}</h3>
          {saved.map((side, position) => (
            <div key={side.project} className="saved-side" data-saved-side={side.project}>
              <RowList>
                <SavedSide
                  side={side}
                  position={position}
                  inside={insideLines(projects.data ?? [], side.project, (name, jobs) => t("walkthrough.work.group_line", { name, jobs }))}
                  onChanged={refresh}
                  onProblem={sayProblem}
                  onClear={() => {
                    setProblem("");
                    setRetry(null);
                  }}
                />
              </RowList>
              {businessTicked && side.kind === "business" && <Optional folded={inSetup}>{savedFields(side)}</Optional>}
            </div>
          ))}
        </section>
      )}

      {needJobName && (
        <FormField id="work-job-name" label={t("walkthrough.work.job_name")} data-job="">
          <input
            id="work-job-name"
            type="text"
            value={jobName}
            autoComplete="organization"
            aria-describedby="work-job-name-hint"
            onChange={(e) => setJobName(e.target.value)}
          />
          <p className="hint" id="work-job-name-hint">
            {t("walkthrough.work.job_name_hint")}
          </p>
        </FormField>
      )}
      {jobTicked && (
        <p className="notice" role="note" data-notice="work-mail">
          {t("walkthrough.work.mail_notice")}
        </p>
      )}

      {businessTicked &&
        drafts.map((draft) => {
          const id = `work-business-${draft.key}`;
          const label = draft.name.trim();
          return (
            <FormBlock as="section" key={draft.key}  data-business-draft="" aria-labelledby={`${id}-title`}>
              <h3 id={`${id}-title`}>{label || t("walkthrough.work.new_business")}</h3>
              <FormField id={`${id}-name`} label={t("walkthrough.work.business_name")}>
                <input
                  id={`${id}-name`}
                  type="text"
                  value={draft.name}
                  autoComplete="organization"
                  aria-describedby={`${id}-name-hint`}
                  onChange={(e) => draftName(draft.key, e.target.value)}
                />
                <p className="hint" id={`${id}-name-hint`}>
                  {t("walkthrough.work.business_name_hint")}
                </p>
              </FormField>
              <Optional folded={inSetup}>
              <FormField id={`${id}-about`} label={label ? t("walkthrough.work.about", { name: label }) : t("walkthrough.work.about_unnamed")}>
                <textarea
                  id={`${id}-about`}
                  rows={2}
                  value={draft.about}
                  aria-describedby={`${id}-about-hint`}
                  onChange={(e) => draftAbout(draft.key, e.target.value)}
                />
                <p className="hint" id={`${id}-about-hint`}>
                  {t("walkthrough.work.about_hint")}
                </p>
              </FormField>
              <FormField id={`${id}-works-on`} label={label ? t("walkthrough.work.works_on", { name: label }) : t("walkthrough.work.works_on_unnamed")}>
                <textarea
                  id={`${id}-works-on`}
                  rows={4}
                  value={draft.lines}
                  aria-describedby={`${id}-works-on-hint`}
                  onChange={(e) => draftLines(draft.key, e.target.value)}
                />
                <p className="hint" id={`${id}-works-on-hint`}>
                  {label
                    ? t("walkthrough.work.works_on_hint", { name: label })
                    : t("walkthrough.work.works_on_hint_unnamed")}
                </p>
                <GroupThem
                  id={id}
                  business={label}
                  lines={workLines(draft.lines)}
                  group={draft.group}
                  onChange={(group) => draftGroup(draft.key, group)}
                />
              </FormField>
              </Optional>
              {rows > 1 && (
                <Actions align="end">
                  <Button variant="quiet" size="sm"
                    aria-label={label ? t("walkthrough.work.discard_named", { name: label }) : t("walkthrough.work.discard_unnamed")}
                    onClick={() => setDrafts((all) => all.filter((d) => d.key !== draft.key))}
                  >
                    {t("walkthrough.work.discard")}
                  </Button>
                </Actions>
              )}
            </FormBlock>
          );
        })}
      {businessTicked && (
        <Actions align="end">
          <Button onClick={() => setDrafts((all) => [...all, blank()])}>
            {t("walkthrough.work.add_business")}
          </Button>
        </Actions>
      )}

      {problem && (
        <div className="problem-note" role="alert">
          <p>{problem}</p>
          {retry && (
            <Button onClick={retry}>
              {t("action.try_again")}
            </Button>
          )}
        </div>
      )}
      {!hasSlot && (
        <Actions align="end">
          <Button type="submit" variant={props.done ? "secondary" : "primary"} disabled={busy || !changed || !!missing}>
            {t(props.onContinue && !props.done ? "welcome.workspace.save_continue" : "welcome.workspace.save")}
          </Button>
        </Actions>
      )}
    </form>
  );
}

/** What a business does and the projects it has: in setup a closed, optional line under its name, so the step stays one question;
 * elsewhere the fields stand open. */
function Optional(props: { folded: boolean; children: ReactNode }) {
  const { t } = useWords();
  if (!props.folded) return <>{props.children}</>;
  return (
    <details className="more-options" data-optional-fields="">
      <summary>{t("walkthrough.work.optional")}</summary>
      {props.children}
    </details>
  );
}

/** Whether a group has a name but none of the typed jobs ticked in it: it would make nothing. */
function groupNeedsTick(group: Group, lines: string[]): boolean {
  if (group.name.trim() === "") return false;
  const picked = new Set(group.picked.map((n) => n.toLowerCase()));
  return !lines.some((name) => picked.has(name.toLowerCase()));
}

/** The optional line under what a business works on: "Do some of these belong together? Give the group a name". It is
 * closed until opened and skipped otherwise; once the group is named, each job gets a tick box "in <group>", and a name
 * with at least one tick makes the group. */
function GroupThem(props: { id: string; business: string; lines: string[]; group: Group; onChange: (group: Group) => void }) {
  const { t } = useWords();
  const { group } = props;
  const name = group.name.replace(/\s+/g, " ").trim();
  const picked = new Set(group.picked.map((n) => n.toLowerCase()));
  const toggle = (job: string, on: boolean) =>
    props.onChange({ ...group, picked: on ? [...group.picked, job] : group.picked.filter((n) => n.toLowerCase() !== job.toLowerCase()) });
  return (
    <details className="more-options group-them" data-group="">
      <summary>{t("walkthrough.work.group.open")}</summary>
      <FormField id={`${props.id}-group-name`} label={t("walkthrough.work.group.name")}>
        <input
          id={`${props.id}-group-name`}
          type="text"
          value={group.name}
          autoComplete="off"
          aria-describedby={`${props.id}-group-name-hint`}
          onChange={(e) => props.onChange({ ...group, name: e.target.value })}
        />
        <p className="hint" id={`${props.id}-group-name-hint`}>
          {props.business ? t("walkthrough.work.group.name_hint_named", { name: props.business }) : t("walkthrough.work.group.name_hint")}
        </p>
      </FormField>
      {name !== "" &&
        (props.lines.length === 0 ? (
          <p className="hint">{t("walkthrough.work.group.none_listed")}</p>
        ) : (
          <>
            <ul className="plain-list group-picks" aria-label={t("walkthrough.work.group.pick", { group: name })}>
              {props.lines.map((job) => (
                <li key={job} className="group-pick">
                  <span>{job}</span>
                  <label className="check-line">
                    <input
                      type="checkbox"
                      aria-label={t("walkthrough.work.group.in_named", { name: job, group: name })}
                      checked={picked.has(job.toLowerCase())}
                      onChange={(e) => toggle(job, e.target.checked)}
                    />
                    <span>{t("walkthrough.work.group.in", { group: name })}</span>
                  </label>
                </li>
              ))}
            </ul>
            <p className="hint">{t("walkthrough.work.group.pick_hint", { group: name })}</p>
          </>
        ))}
    </details>
  );
}

/** A side already saved: its name and kind, what is inside it, Rename (an edit of its project) and, while setup is open and
 * nothing is filed under it, Remove. */
export function SavedSide(props: {
  side: Side;
  position: number;
  inside: string[];
  onChanged: () => Promise<unknown>;
  /** Said the moment the server answers that the side is removed, so its row leaves before the lists are read again. */
  onGone?: (project: string) => void;
  onProblem: (err: unknown, again?: () => void) => void;
  onClear: () => void;
  /** "setup": Remove at once while nothing is filed under the side, and asking what happens to what is filed when something
   * is. "ask": always asking what happens to its projects and to-dos. */
  removal?: "setup" | "ask";
  /** The page of Settings: Rename and Remove are in the row's menu (one place for a row's actions), the meta is one line
   * ("Job · 2 items"), and nothing can be changed while the app is offline. */
  inMenu?: boolean;
  /** Settings: a control kept in the row before its menu (when the assistant may add to Today for this side). */
  extra?: ReactNode;
}) {
  const { t, tn } = useWords();
  const offline = useConnection().offline;
  const { side } = props;
  const { push } = useToasts();
  const sayKept = useSayKept();
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(side.name);
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const client = useQueryClient();
  /** Opens or closes the question. Who gets a note is read again as it opens: someone may have been told since the page was read. */
  const askFirst = () => {
    if (!asking) void client.invalidateQueries({ queryKey: ["business"] });
    setAsking(!asking);
  };
  // The organization made for the side goes with it only when the person says so.
  const [withOrganization, setWithOrganization] = useState(false);
  const base = `work-side-${side.project}`;
  // Something filed under the side is never lost without the person saying where it goes.
  const ask = props.removal === "ask" || !side.removable;

  const rename = async () => {
    const next = name.trim();
    if (!next || next === side.name) {
      setRenaming(false);
      return;
    }
    setBusy(true);
    props.onClear();
    try {
      await api.editProject(side.project, { name: next, read_version: side.version });
      setRenaming(false);
      await props.onChanged();
    } catch (err) {
      props.onProblem(err, () => void rename());
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    setBusy(true);
    props.onClear();
    try {
      await api.removeSide(side.project);
      props.onGone?.(side.project);
      void props.onChanged().catch(() => undefined);
      // Taking a side back out acts at once; Undo brings it back with its projects, its kind and its place.
      push({
        message: t("walkthrough.work.removed", { name: side.name }),
        undo: async () => {
          const came = await undone(api.restoreSide(side.project, { kind: side.kind, position: props.position, hours: side.hours ?? null }));
          await props.onChanged();
          return came;
        },
      });
    } catch (err) {
      props.onProblem(err, () => void remove());
    } finally {
      setBusy(false);
    }
  };

  /** Removing with a choice: the projects and to-dos move to Personal or end with the side, as one change with Undo. */
  const removeWith = async (where: "personal" | "end") => {
    setBusy(true);
    props.onClear();
    try {
      const done = await api.removeSideWithWork(side.project, where, withOrganization ? "remove" : "keep");
      setAsking(false);
      props.onGone?.(side.project);
      void props.onChanged().catch(() => undefined);
      push({
        ...dropToast(
          done,
          t(where === "personal" ? "settings.business.removed_move" : "settings.business.removed_end", { name: side.name, personal: t("sides.filter.personal") }),
          (said) => t("settings.business.removed_end_note", { name: side.name, notes: said }),
          { t, tn },
        ),
        undo: async () => {
          // The one Undo also takes back the notes the ending drafted, while none has gone out, and the organization that
          // went with it (first, as it was removed last).
          const came = await undoInOrder([...(done.companions ?? []), done.changeset].map((one) => () => api.undo(one)));
          await props.onChanged();
          // A note the ending drafted that already went, or still can, is said once, in the shared Undo words.
          if ("kept" in came) sayKept({ kept: came.kept });
          return came;
        },
      });
    } catch (err) {
      props.onProblem(err, () => void removeWith(where));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Row
      data-side={side.project}
      data-kind={side.kind}
      aria-labelledby={`${base}-name`}
      loop={false}
      title={
        renaming ? (
            <FormField id={`${base}-rename`} label={t("walkthrough.work.rename_label", { name: side.name })}>
              <input
                id={`${base}-rename`}
                type="text"
                value={name}
                autoFocus
                autoComplete="organization"
                onChange={(e) => setName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    void rename();
                  } else if (e.key === "Escape") {
                    setName(side.name);
                    setRenaming(false);
                  }
                }}
              />
            </FormField>
        ) : (
          side.name
        )
      }
      titleId={renaming ? undefined : `${base}-name`}
      metaLines={props.inMenu ? [
        // What is under it, in one line: its projects, else what is filed, and "nothing" only when it has neither.
        [t(`walkthrough.work.kind.${side.kind}`), props.inside.length > 0 ? tn("walkthrough.work.projects_short", props.inside.length) : (side.filed ?? 0) > 0 ? tn("walkthrough.work.filed_short", side.filed ?? 0) : t("walkthrough.work.empty_short")].join(" · "),
        props.inside.length > 0 ? t("walkthrough.work.projects", { names: props.inside.join(", ") }) : null,
      ] : [
        t(`walkthrough.work.kind.${side.kind}`),
        props.inside.length > 0
          ? t("walkthrough.work.projects", { names: props.inside.join(", ") })
          : (side.filed ?? 0) === 0
            ? t("walkthrough.work.no_projects")
            : null,
        (side.filed ?? 0) > 0 ? tn("walkthrough.work.filed", side.filed ?? 0) : null,
      ]}
      menu={
        props.inMenu && !renaming ? (
          <RowMenu
            label={side.name}
            actions={[
              {
                id: "rename",
                label: t("walkthrough.work.rename"),
                disabled: offline,
                run: () => {
                  setName(side.name);
                  setRenaming(true);
                },
              },
              { id: "remove", danger: true, label: t("walkthrough.work.remove"), disabled: busy || offline, run: () => (ask ? askFirst() : void remove()) },
            ]}
          />
        ) : undefined
      }
      actions={
        <>
          {props.inMenu && !renaming ? props.extra ?? null : renaming ? (
            <>
              <Button variant="primary" size="sm" disabled={busy || !name.trim()} onClick={() => void rename()}>
                {t("walkthrough.work.rename_save")}
              </Button>
              <Button size="sm"
                onClick={() => {
                  setName(side.name);
                  setRenaming(false);
                }}
              >
                {t("walkthrough.work.rename_cancel")}
              </Button>
            </>
          ) : (
            <>
              <Button size="sm"
                aria-label={t("walkthrough.work.rename_named", { name: side.name })}
                onClick={() => {
                  setName(side.name);
                  setRenaming(true);
                }}
              >
                {t("walkthrough.work.rename")}
              </Button>
              <Button variant="quiet" size="sm"
                disabled={busy}
                aria-expanded={ask ? asking : undefined}
                aria-label={t("walkthrough.work.remove_named", { name: side.name })}
                onClick={() => (ask ? askFirst() : void remove())}
              >
                {t("walkthrough.work.remove")}
              </Button>
            </>
          )}
        </>
      }
    >
      {ask && asking && (
        <FormBlock role="group" aria-labelledby={`${base}-ask`} data-remove-ask="">
          <p id={`${base}-ask`}>{t("settings.business.remove_ask", { name: side.name })}</p>
          {side.drop_notes && <p className="hint">{t("settings.business.remove_notes", { notes: notesWords(side.drop_notes, "before", { t, tn }) })}</p>}
          {side.organization && (
            <label className="check-line">
              <input type="checkbox" checked={withOrganization} onChange={(e) => setWithOrganization(e.target.checked)} />
              <span>{t("settings.business.remove_org", { name: side.name })}</span>
            </label>
          )}
          <Actions align="end">
            <Button variant="quiet" disabled={busy} onClick={() => setAsking(false)}>
              {t("settings.business.remove_cancel")}
            </Button>
            <Button disabled={busy} onClick={() => void removeWith("end")}>
              {t("settings.business.remove_end")}
            </Button>
            <Button variant="primary" disabled={busy} onClick={() => void removeWith("personal")}>
              {t("settings.business.remove_move", { personal: t("sides.filter.personal") })}
            </Button>
          </Actions>
        </FormBlock>
      )}
    </Row>
  );
}
