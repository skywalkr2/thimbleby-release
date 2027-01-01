// Follow-ups grouped by side, then by project (design 7.5, 7.13): the same open questions and to-dos as the groups by person,
// one line per project under the side it is on; choosing it shows that project's items in the detail, with who each is with
// and where it stands. An item filed on a side and in no project of it is "Not in a project" under that side's heading; an item on no side has a heading of its own, "No side". With one group
// only, its items show in place. An item's button goes to that person's group, where Copy, Mark sent and Record reply are.
import { useRef } from "react";
import type { S } from "../lib/api";
import { isDueSoon } from "../lib/due-soon";
import { TitleText } from "../ui/TitleText";
import { useRowKeys } from "../lib/keys";
import { useListChoice, type ListChoice } from "../lib/list-choice";
import { cut, cutGroups, usePages } from "../lib/pages";
import { useSideFilter, type Side } from "../lib/sides";
import { todayOn } from "../lib/dates";
import { dueState } from "../lib/due-state";
import { useWords } from "../lib/wording";
import { EmptyState } from "../ui/EmptyState";
import { ListDetail } from "../ui/ListDetail";
import { OriginLink } from "./Origin";
import { Paged } from "../ui/Pager";
import { RowList } from "../ui/RowList";
import { ItemList, Item } from "../ui/ItemList";
import { ExpandableRow } from "../ui/Row";
type Section = S["FollowupSection"];

interface Item {
  id: string;
  title: string;
  /** Who it is with: the person's id and name. */
  person: string;
  name: string;
  /** Where it stands, from the sheet. */
  state: string;
  kind: "question" | "action";
  /** For a to-do that is overdue or due soon: its date in words. */
  when?: string;
  origin?: S["FollowupQuestion"]["origin"];
}

/** The side an item is on and where on it: the side's id and name (none for an item on no side), and the project's name
 * (none for an item filed on the side itself, or on nothing). */
interface Place {
  side: Side | null;
  sideName: string;
  project: string;
}

type Words = ReturnType<typeof useWords>;

function waiting(days: number | null, chase: boolean, w: Words): string {
  if (days === null) return w.t("followups.by_project.to_send");
  return w.tn(chase ? "followups.waiting_pill.chase" : "followups.waiting_pill", days);
}

function itemsOf(section: Section, names: Map<Side, string>, w: Words): Array<[Place, Item]> {
  const base = { person: section.person, name: section.name };
  const out: Array<[Place, Item]> = [];
  const place = (project: string | null | undefined, side: string | null | undefined, sideName: string | null | undefined): Place => ({
    side: side ?? null,
    sideName: (side ? names.get(side) : undefined) ?? sideName ?? "",
    project: project ?? "",
  });
  for (const q of section.questions) {
    const state = q.status === "sent" ? waiting(q.waiting_days ?? 0, q.chase_due, w) : waiting(null, false, w);
    out.push([place(q.project_name, q.side, q.side_name), { ...base, id: q.id, title: q.title, state, kind: "question", origin: q.origin }]);
  }
  for (const q of section.later ?? []) {
    out.push([place(q.project_name, q.side, q.side_name), { ...base, id: q.id, title: q.title, state: w.t("followups.by_project.later"), kind: "question", origin: q.origin }]);
  }
  for (const a of section.later_actions ?? []) {
    out.push([place(a.project_name, a.side, a.side_name), { ...base, id: a.id, title: a.text, state: w.t("followups.by_project.later"), kind: "action", origin: a.origin }]);
  }
  for (const a of section.actions) {
    // The same state as its row in the person's group: paused, to send, or waiting (a promise of theirs was never sent).
    const state = a.on_hold
      ? w.t("hold.pill", { what: a.on_hold })
      : a.to_send
        ? waiting(null, false, w)
        : a.told_days === null
          ? w.t("followups.filter.waiting")
          : waiting(a.told_days, a.chase_due, w);
    const when = isDueSoon(a) ? dueState(a.due, a.due_check, todayOn(new Date()), w.t) : undefined;
    out.push([place(a.project_name, a.side, a.side_name), { ...base, id: a.id, title: a.text, state, kind: "action", when, origin: a.origin }]);
  }
  return out;
}

/** One project line: its name (or where an item with no project is filed) and the items under it. */
export interface Group {
  key: string;
  title: string;
  /** The project's name; empty for what is filed in none. */
  project: string;
  items: Item[];
}

/** The items of one side, as project lines. */
export interface SideGroup {
  /** The side's id and name; empty for what is on no side. */
  side: Side | null;
  name: string;
  groups: Group[];
}

/** The sides in the person's order (Personal, then each other side), what is on no side last; within a side the projects by
 * name and what is in none of them last, and within a project by person. */
export function groupBySide(sections: Section[], sideOrder: Array<{ id: Side; name: string }>, w: Words): SideGroup[] {
  const names = new Map(sideOrder.map((s) => [s.id, s.name] as const));
  const sides = new Map<string, { place: Place; projects: Map<string, Item[]> }>();
  for (const s of sections) {
    // Follow-ups lists other people only: the person's own to-dos are one row that opens them (design 7.5).
    if (s.is_pm) continue;
    for (const [place, item] of itemsOf(s, names, w)) {
      const at = sides.get(place.side ?? "") ?? { place, projects: new Map<string, Item[]>() };
      at.projects.set(place.project, [...(at.projects.get(place.project) ?? []), item]);
      sides.set(place.side ?? "", at);
    }
  }
  // With no project anywhere the project level says nothing ("Not in a project" on every card): each side is the line itself.
  const noProjects = [...sides.values()].every((at) => [...at.projects.keys()].every((project) => project === ""));
  const order = [...sideOrder.map((s) => s.id as string), ""];
  const rank = (id: string) => (order.includes(id) ? order.indexOf(id) : order.length - 1);
  return [...sides.entries()]
    .sort(([a], [b]) => rank(a) - rank(b))
    .map(([id, { place, projects }]) => ({
      side: place.side,
      name: place.sideName,
      groups: [...projects.entries()]
        .sort(([a], [b]) => (a === "" ? 1 : b === "" ? -1 : a.localeCompare(b)))
        .map(([project, items]) => ({
          key: `${id}|${project}`,
          // The side is the heading above the group (when there are several), so the group is not worded with it again.
          project,
          title: project || (noProjects ? place.sideName || w.t("followups.by_project.no_side") : w.t("followups.by_project.unplaced")),
          items: [...items].sort((a, b) => a.name.localeCompare(b.name) || a.title.localeCompare(b.title)),
        })),
    }));
}


export function FollowUpsByProject(props: { /** What to say when no section holds an item. */ empty: string; sections: Section[]; everything?: Section[]; /** What was chosen (the tab): another choice starts at the first page. */ reset?: string; compact: boolean; beside?: boolean; onOpenPerson: (person: string) => void }) {
  const words = useWords();
  const { t } = words;
  const filter = useSideFilter();
  const bySide = groupBySide(props.sections, filter.options, words);
  const groups = bySide.flatMap((s) => s.groups);
  const noProjects = groups.every((g) => !g.project);
  // What is due soon on any tab, by the same project lines: each project's detail opens with it.
  const soonOnly = (props.everything ?? props.sections).map((s) => ({ ...s, questions: [], later: [], later_actions: [], actions: s.actions.filter(isDueSoon) }));
  const soon = new Map(groupBySide(soonOnly, filter.options, words).flatMap((s) => s.groups).map((g) => [g.key, g.items] as const));
  const soonOf = (g: Group) => (soon.get(g.key) ?? []).filter((item) => !g.items.some((i) => i.id === item.id));
  const keys = groups.map((g) => g.key);
  const pages = usePages({ keys, reset: props.reset });
  const choice = useListChoice({ keys: cut(keys, pages), beside: !!props.beside });
  const selected = groups.find((g) => g.key === choice.chosen) ?? null;
  if (groups.length === 0) return <EmptyState text={props.empty} />;
  // With one group there is nothing to choose between: its items are shown where the list would be.
  if (groups.length === 1) {
    const only = groups[0];
    return (
      <div className="in-place" data-in-place="">
        <h2 id="followups-group-title">{only.title}</h2>
        <ProjectItems group={only} soon={soonOf(only)} onOpenPerson={props.onOpenPerson} />
      </div>
    );
  }
  return (
    <ListDetail
      title={selected ? selected.title : ""}
      onClose={choice.close}
      detailKey={selected?.key}
      detail={selected ? <ProjectItems group={selected} soon={soonOf(selected)} onOpenPerson={props.onOpenPerson} /> : null}
    >
      <Paged by={pages} label={t("followups.title")}>
      {cutGroups(bySide.map((s) => ({ side: s.side, name: s.name, rows: s.groups })), pages).map((s) => {
        // With several sides each has a heading; what is on no side has its own, so it is never read as the side above it.
        const heading = bySide.length > 1 && !noProjects ? s.name || t("followups.by_project.no_side") : "";
        return (
          <section key={s.side ?? "none"} className="by-side" aria-labelledby={heading ? `by-side-${s.side ?? "none"}` : undefined}>
            {heading && <h2 id={`by-side-${s.side ?? "none"}`}>{heading}</h2>}
            <RowList as="ol" aria-label={heading ? undefined : t("followups.by_project.list")} aria-labelledby={heading ? `by-side-${s.side ?? "none"}` : undefined}>
              {s.rows.map((g) => (
                <ProjectLine key={g.key} group={g} choice={choice} />
              ))}
            </RowList>
          </section>
        );
      })}
      </Paged>
    </ListDetail>
  );
}

function ProjectLine(props: { group: Group; choice: ListChoice }) {
  const { tn } = useWords();
  const { choice, group } = props;
  const ref = useRef<HTMLLIElement>(null);
  useRowKeys(ref, { toggle: () => choice.enter(group.key) });
  return (
    <ExpandableRow
      ref={ref}
      aria-label={group.title}
      data-project-group={group.key}
      {...choice.rowProps(group.key)}
      title={group.title}
      meta={tn("followups.by_project.count", group.items.length)}
      expand={{ expanded: choice.chosen === group.key, inert: choice.chosen === group.key, onToggle: () => choice.choose(group.key) }}
    />
  );
}

/** A project's items, each with who it is with and the button that goes to that person's group. What is due soon on another tab
 * comes first, under its own heading, with the same button. */
function ProjectItems(props: { group: Group; soon: Item[]; onOpenPerson: (person: string) => void }) {
  const { t, tn } = useWords();
  const pages = usePages({ total: props.group.items.length, name: null });
  // One anatomy for every line: the words, then who it is with (their name opens their messages) and where it stands.
  const row = (item: Item, soon: boolean) => (
    <Item single key={item.id}>
      <div>
        <div className="title"><TitleText text={item.title} /></div>
        <div className="meta">
          <button type="button" className="link-button" aria-label={t("followups.by_project.open_named", { name: item.name })} onClick={() => props.onOpenPerson(item.person)}>
            {item.name}
          </button>
          {[t(item.kind === "question" ? "followups.question" : "followups.by_project.to_do"), soon ? item.when : "", item.state].filter(Boolean).map((part) => ` · ${part}`)}
        </div>
        <OriginLink origin={item.origin} />
      </div>
    </Item>
  );
  return (
    <>
      {props.soon.length > 0 && (
        <section data-due-soon="" aria-labelledby="followups-soon-title">
          <h3 id="followups-soon-title">{tn("followups.due_soon.title", props.soon.length)}</h3>
          <ItemList>{props.soon.map((item) => row(item, true))}</ItemList>
        </section>
      )}
      <Paged by={pages} label={props.group.title}>
        <ItemList>{cut(props.group.items, pages).map((item) => row(item, false))}</ItemList>
      </Paged>
    </>
  );
}
