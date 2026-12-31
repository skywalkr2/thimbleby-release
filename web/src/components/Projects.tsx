// Projects (design 7.13, 7.14): the portfolio as a table, with what the assistant filed under no project gathered above it
// and the finished ones under Completed at the end (kept, with their group, never removed). With sides, each side is a
// heading (a link to its page, never a row, with no Edit or Remove) and its projects sit under it; the counts are projects
// only (design 6.32). With none, the table is grouped by the configured grouping. A row, Enter on it or its name opens the
// detail pane beside the table (over it when the priority columns would not fit, a drawer on a narrower window); the name's
// link is the project's page for a new tab. Adding and editing happen in a drawer.
import { useRestoredRow } from "../lib/origin-place";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { Ago } from "../ui/Ago";
import { day } from "../lib/dates";
import { useTotal } from "../lib/money";
import { useSideFilter, useSides } from "../lib/sides";
import { useSideSlot } from "../lib/marks";
import { recordView, viewHref, type View } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button, ButtonLink } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { ListDetail } from "../ui/ListDetail";
import { MarkDot } from "../ui/MarkDot";
import { Pill } from "../ui/Pill";
import { RecordsTable, type TableColumn, type TableGroup } from "../ui/RecordsTable";
import { ListState } from "../ui/ListState";
import { ProjectDrawer } from "./ProjectForm";
import { RecordConversation } from "./RecordConversation";
import { RecordPage } from "./RecordPage";
import { RowMenu, type MenuAction } from "./RowMenu";
import { SafeText } from "./SafeText";
import { Unfiled } from "./Unfiled";
import { Views } from "./Views";
import { InRowActions } from "../ui/rowContext";
import { ProjectStatusMark } from "./ProjectStatusMark";
import { statusDisagrees } from "../lib/project-health";
import styles from "./Projects.module.css";

import { PageHeader } from "../ui/PageHeader";
import { Actions } from "../ui/Actions";
import { DefinitionList, Definition } from "../ui/DefinitionList";
import { undone } from "../lib/undo-outcome";
type Project = S["ProjectView"];

/** The projects in groups: each configured group in turn, those with none, and last the finished ones. A project inside
 * another that is also listed follows it right away, whatever group it has itself; what is inside that follows in turn. */
const byName = (a: Project, b: Project) => a.name.localeCompare(b.name);

/** The projects of a set in reading order: a project inside another that is also in the set follows it right away. */
function nest(set: Project[]): Project[] {
  const ids = new Set(set.map((p) => p.id));
  const inside = (parent: string) => set.filter((p) => p.parent === parent).sort(byName);
  const walk = (p: Project, seen: Set<string>): Project[] => (seen.has(p.id) ? [] : [p, ...inside(p.id).flatMap((c) => walk(c, new Set([...seen, p.id])))]);
  // A project listed with the one it is inside is not a top row of its own (a cycle keeps every project listed once).
  const listed = set.filter((p) => !p.parent || !ids.has(p.parent) || p.parent === p.id).sort(byName).flatMap((p) => walk(p, new Set()));
  const shown = new Set(listed.map((p) => p.id));
  return [...listed, ...set.filter((p) => !shown.has(p.id)).sort(byName)];
}

/** The projects under their sides (design 6.32): a side is the heading of its group, never a row, in the order the workspace
 * lists the sides; projects on no side follow, and the finished ones are last under Completed. */
export function groupBySide(projects: Project[], labels: { loose: string; completed: string }, order: string[] = []): TableGroup<Project>[] {
  // Personal and the sides first, in the person's own order (the order the header's Filter by side lists them in).
  const at = (id: string) => (order.indexOf(id) < 0 ? order.length : order.indexOf(id));
  const sides = projects.filter((p) => p.side).sort((a, b) => at(a.id) - at(b.id));
  const byId = new Map(projects.map((p) => [p.id, p]));
  const sideOf = (p: Project, seen: Set<string> = new Set()): string | null => {
    const parent = p.parent ? byId.get(p.parent) : undefined;
    if (!parent || seen.has(p.id)) return null;
    return parent.side ? parent.id : sideOf(parent, new Set([...seen, p.id]));
  };
  const live = projects.filter((p) => !p.side && !p.completed);
  const groups: TableGroup<Project>[] = sides.map((s) => ({ id: `side:${s.id}`, title: s.name, rows: nest(live.filter((p) => sideOf(p) === s.id)) }));
  const rest = nest(live.filter((p) => !sideOf(p)));
  if (rest.length) groups.push({ id: "loose", title: labels.loose, rows: rest });
  const done = projects.filter((p) => !p.side && p.completed).sort(byName);
  if (done.length) groups.push({ id: "completed", title: labels.completed, rows: done });
  return groups;
}

export function groupProjects(projects: Project[], labels: { none: string; open: string; completed: string }): TableGroup<Project>[] {
  const live = projects.filter((p) => !p.completed);
  const liveById = new Map(live.map((p) => [p.id, p]));
  // A project is in the group of the top project it is inside (a cycle stops at the first project seen twice).
  const top = (p: Project, seen: Set<string> = new Set()): Project => {
    const parent = p.parent ? liveById.get(p.parent) : undefined;
    return parent && !seen.has(p.id) ? top(parent, new Set([...seen, p.id])) : p;
  };
  const groupOf = (p: Project) => top(p).group ?? null;
  const named = [...new Set(live.map(groupOf).filter((g): g is string => !!g))].sort((a, b) => a.localeCompare(b));
  const groups: TableGroup<Project>[] = named.map((g) => ({ id: `group:${g}`, title: g, rows: nest(live.filter((p) => groupOf(p) === g)) }));
  const rest = nest(live.filter((p) => !groupOf(p)));
  if (rest.length) groups.push({ id: "open", title: named.length ? labels.none : labels.open, rows: rest });
  const done = projects.filter((p) => p.completed).sort(byName);
  if (done.length) groups.push({ id: "completed", title: labels.completed, rows: done });
  return groups;
}


/** The screen for the address of the project list: for a person with nothing beside their own life, who has no projects to
 * list, the page of that life (where its areas and anything still to be filed are); for everyone else, the projects. */
export function ProjectsOrPersonal(props: { onBack: () => void; backView?: View; backLabel?: string }) {
  const { justMe, personal } = useSides();
  const business = useQuery({ queryKey: ["business"], queryFn: api.business });
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  // The list's own page draws its title and Add button while it loads and says so when it could not.
  if (business.isPending || projects.isPending) return <Projects />;
  if (justMe && personal) return <RecordPage key={`project:${personal}`} kind="project" id={personal} onBack={props.onBack} backView={props.backView} backLabel={props.backLabel} />;
  return <Projects />;
}

export function Projects() {
  const { t, tn } = useWords();
  const act = useAct();
  const total = useTotal();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Project | null>(null);
  // The side a project is being added inside, from the button beside the side's name.
  const [addingIn, setAddingIn] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const all = projects.data ?? [];
  const selected = all.find((p) => p.id === chosen) ?? null;
  useRestoredRow(all.map((p) => p.id), setChosen);
  // A side is a group: it is no project to list, count, pick or edit here, so what is inside it is looked up among projects.
  const real = all.filter((p) => !p.side);
  const sides = new Map(all.filter((p) => p.side).map((p) => [p.id, p]));
  const sideOrder = useSideFilter().options.map((o) => o.id);
  const slotOf = useSideSlot();
  const byId = new Map(real.map((p) => [p.id, p]));
  // Every project inside another, however deep.
  const inside = (p: Project, seen: ReadonlySet<string> = new Set([p.id])): Project[] =>
    real.filter((c) => c.parent === p.id && !seen.has(c.id)).flatMap((c) => [c, ...inside(c, new Set([...seen, c.id]))]);
  // What a heading's projects hold that is still to do, all of them together (a finished one holds nothing open).
  const openIn = (rows: Project[]) => rows.reduce((n, p) => n + p.open_actions, 0);

  const menu = (p: Project): MenuAction[] => [
    { id: "edit", label: t("setup.edit"), run: () => setEditing(p) },
    {
      id: "remove", danger: true,
      label: t("setup.remove"),
      run: () =>
        void act(
          () => api.removeProject(p.id),
          () => ({ message: t("toast.removed", { name: p.name }), undo: () => undone(api.restoreProject(p.id)) }),
        ),
    },
  ];

  // Projects at a glance: the stage, the target day and when it was last updated come first. A health column is for a pack
  // that provides one; the core has none.
  const columns: TableColumn<Project>[] = [
    { id: "status", header: t("setup.status"), rank: 1, core: true, weight: 2, cell: (p) =>
        p.status ? (
          <span className={styles.status} title={p.status}>
            <Pill tone={p.status_tone ?? "neutral"} className={styles.statusPill}>{p.status}</Pill>
            <ProjectStatusMark project={p} />
          </span>
        ) : (
          ""
        ),
    },
    { id: "stage", header: t("projects.col.stage"), rank: 1, cell: (p) => p.phase ?? "" },
    { id: "target", header: t("projects.col.target"), rank: 1, core: true, whole: true, cell: (p) => (p.target ? day(p.target) : "") },
    { id: "updated", header: t("projects.col.updated"), rank: 2, weight: 1.5, whole: true, cell: (p) => <Ago iso={p.last_change} /> },
    { id: "group", header: t("projects.col.group"), rank: 2, whole: true, cell: (p) => p.group ?? "" },
    { id: "owner", header: t("setup.owner"), rank: 2, core: true, whole: true, cell: (p) => p.owner_name ?? "" },
    { id: "actions", header: t("projects.col.actions"), rank: 1, core: true, numeric: true, cell: (p) => (p.open_actions > 0 ? p.open_actions : "") },
    { id: "questions", header: t("projects.col.questions"), rank: 3, numeric: true, cell: (p) => (p.open_questions > 0 ? p.open_questions : "") },
  ];
  // How deep a project sits inside the ones listed with it, for the indent.
  const depth = (p: Project, seen: Set<string> = new Set()): number => {
    const parent = p.parent && !p.completed ? byId.get(p.parent) : undefined;
    return parent && !parent.completed && !seen.has(p.id) ? 1 + depth(parent, new Set([...seen, p.id])) : 0;
  };

  return (
    <section className="panel-section" aria-labelledby="projects-title">
      <PageHeader
        id="projects-title"
        title={t("setup.projects")}
        primary={
          <Button variant="primary" onClick={() => setAdding(true)}>
            {t("setup.add_project")}
          </Button>
        }
      />
      <ListDetail
        title={selected?.name ?? ""}
        detailKey={selected?.id}
        onClose={() => setChosen(null)}
        detail={selected ? <ProjectDetail project={selected} parent={selected.parent ? byId.get(selected.parent) : undefined} total={total} onEdit={() => setEditing(selected)} /> : null}
      >
        <Unfiled />
        <ListState query={projects} failed={t("projects.load_failed")} shape="table" rows={6}>
          {() =>
            all.length === 0 ? (
              <EmptyState text={t("setup.no_projects")} action={{ label: t("setup.add_project"), onClick: () => setAdding(true) }} />
            ) : (
            <>
              <RecordsTable
                label={t("setup.projects")}
                name={{
                  header: t("projects.col.name"),
                  title: (p) => p.name,
                  cell: (p) => (
                    <span className={styles.inside} data-depth={depth(p)} style={{ "--depth": depth(p) } as React.CSSProperties}>
                      <a className={styles.name} href={viewHref(recordView("project", p.id))}>
                        {p.name}
                      </a>
                      {p.completed && p.group && <div className="hint">{t("projects.was_in", { group: p.group })}</div>}
                      {inside(p).length > 0 && openIn(inside(p)) > 0 && <div className="hint" data-open-inside="">{tn("projects.open_inside", openIn(inside(p)))}</div>}
                      {p.parent && byId.get(p.parent) && <div className="hint">{t("setup.inside_of", { name: byId.get(p.parent)!.name })}</div>}
                    </span>
                  ),
                }}
                columns={columns}
                groups={
                  sides.size > 0
                    ? groupBySide(all, { loose: t("projects.group.loose"), completed: t("projects.group.completed") }, sideOrder)
                    : groupProjects(real, { none: t("projects.group.none"), open: t("projects.group.open"), completed: t("projects.group.completed") })
                }
                groupHead={(g) => {
                  const side = g.id.startsWith("side:") ? sides.get(g.id.slice(5)) : undefined;
                  // A name too long for the cell ends in an ellipsis, with the whole name as the title.
                  const slot = side ? slotOf(side.id) : null;
                  const open = side ? side.open_actions + openIn(g.rows) : 0;
                  return side ? {
                    title: (
                      <>
                        {slot !== null && <span className={styles.sideDot}><MarkDot kind="side" slot={slot} /></span>}
                        <a className={styles.sideName} href={viewHref(recordView("project", side.id))} title={side.name}>
                          {side.name}
                        </a>
                      </>
                    ),
                    after: (
                      <>
                        {g.rows.length === 0 && <span className="hint" data-group-empty="">{t("projects.group.empty")}</span>}
                        {open > 0 && <span className="hint" data-group-open="">{tn("projects.open_actions", open)}</span>}
                        <Button variant="quiet" size="sm" data-add-project-in={side.id} aria-label={t("projects.add_in", { side: side.name })} onClick={() => setAddingIn(side.id)}>
                          {t("project.add_title")}
                        </Button>
                      </>
                    ),
                  } : undefined;
                }}
                rowKey={(p) => p.id}
                selected={chosen}
                onSelect={(p) => setChosen(p.id)}
                actionsHeader={t("people.col.actions")}
                lead={(p) =>
                  statusDisagrees(p) ? (
                    <InRowActions.Provider value={true}>
                      <Button size="sm" variant="primary" onClick={() => setEditing(p)} aria-label={`${t("project.health.update")}: ${p.name}`}>
                        {t("project.health.update")}
                      </Button>
                    </InRowActions.Provider>
                  ) : null
                }
                actions={(p) => (
                  <InRowActions.Provider value={true}>
                    <RowMenu label={p.name} actions={menu(p)} />
                  </InRowActions.Provider>
                )}
              />
              {real.length > 0 && <p className="hint">{tn("projects.count", real.length)}</p>}
            </>
            )
          }
        </ListState>
      </ListDetail>
      {!projects.isError && <Views />}
      {adding && <ProjectDrawer onClose={() => setAdding(false)} onSaved={(id) => setChosen(id)} />}
      {editing && <ProjectDrawer project={editing} onClose={() => setEditing(null)} />}
      {addingIn && <ProjectDrawer inside={addingIn} onClose={() => setAddingIn(null)} onSaved={(id) => setChosen(id)} />}
    </section>
  );
}

function ProjectDetail(props: { project: Project; parent?: Project; total: (n: number) => string; onEdit: () => void }) {
  const { t, tn } = useWords();
  const p = props.project;
  const notes = useQuery({ queryKey: ["notes"], queryFn: api.notes });
  const mine = (notes.data ?? []).filter((n) => n.project === p.id);
  const fact = (label: string, value: React.ReactNode) =>
    value ? (
      <Definition>
        <dt>{label}</dt>
        <dd>{value}</dd>
      </Definition>
    ) : null;
  return (
    <>
      <Actions align="end">
        {p.completed && <Pill tone="ok">{t("projects.group.completed")}</Pill>}
        {p.status && !p.completed && <Pill tone={p.status_tone ?? "neutral"}>{p.status}</Pill>}
        <ProjectStatusMark project={p} />
      </Actions>
      {p.summary && <SafeText text={p.summary} />}
      <DefinitionList>
        {fact(t("setup.group"), p.group)}
        {fact(t("setup.phase"), p.phase)}
        {fact(t("setup.priority"), p.priority)}
        {fact(t("projects.col.target"), p.target ? day(p.target) : null)}
        {fact(t("setup.owner"), p.owner_name)}
        {fact(t("setup.inside"), props.parent?.name)}
        {fact(t("setup.my_role"), p.role !== "run" ? t(`role.${p.role}`) : null)}
        {fact(t("setup.budget"), p.budget_usd != null ? t("projects.budget_spent", { budget: props.total(p.budget_usd), spent: props.total(p.spent_usd) }) : null)}
        {fact(t("projects.col.actions"), p.open_actions > 0 ? tn("projects.open_actions", p.open_actions) : null)}
        {fact(t("projects.col.questions"), p.open_questions > 0 ? tn("projects.open_questions", p.open_questions) : null)}
        {fact(t("projects.col.changed"), p.last_change ? <Ago iso={p.last_change} /> : null)}
      </DefinitionList>
      {mine.length > 0 && (
        <section aria-label={t("projects.notes")}>
          <h3 className="what">{t("projects.notes")}</h3>
          <ul className="notes">
            {mine.map((n) => (
              <li key={n.id}>
                <SafeText asWritten={n.trust !== "untrusted"} text={n.text} />
              </li>
            ))}
          </ul>
        </section>
      )}
      <Actions align="end">
        <ButtonLink href={viewHref(recordView("project", p.id))}>
          {t("records.open_page", { name: p.name })}
        </ButtonLink>
        <Button variant="primary" onClick={props.onEdit}>
          {statusDisagrees(p) ? t("project.health.update") : t("setup.edit")}
        </Button>
      </Actions>
      <RecordConversation key={p.id} kind="project" id={p.id} />
    </>
  );
}
