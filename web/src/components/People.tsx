// People (design 7.13, 7.14): everyone the workspace works with, as the same table with a detail pane that Projects is: Name,
// Role (who they are, beside a side of work), Open items, Waiting on them (how long the longest has waited, a warning pill) and
// Last contact, with the row's menu at the end. A row, Enter on it or its name opens the detail
// pane beside the table (over it when the priority columns would not fit, a drawer on a narrower window); the name's link is
// the person's page for a new tab. Adding and editing happen in a drawer, so the table
// stays in view and the new row appears beside the form. Organizations are kept here too, since a person works for one.
import { useRestoredRow } from "../lib/origin-place";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useHeld } from "../lib/address";
import { api, type S } from "../lib/api";
import { useAgo } from "../lib/ago";
import { day } from "../lib/dates";
import { relationToYou, whoTheyAre } from "../lib/people-who";
import { onSides, useSideFilter, useSides } from "../lib/sides";
import { viewHref, recordView } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button, ButtonLink, MenuTriggerButton } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { FormField } from "../ui/FormField";
import { ListDetail } from "../ui/ListDetail";
import { Pill } from "../ui/Pill";
import { RecordsTable, type TableColumn } from "../ui/RecordsTable";
import { InRowActions } from "../ui/rowContext";
import { PersonAvatar } from "./PersonAvatar";
import { filterBarShown, matchesTyped, textFilterShown } from "../lib/filterbar";
import { MenuButton } from "../ui/MenuButton";
import { SearchField } from "../ui/SearchField";
import { useSideSlot } from "../lib/marks";
import { FilteredEmpty } from "../ui/FilteredEmpty";
import { ListState } from "../ui/ListState";
import { AddedLine, useAddedWords, useSeen, useSeenList } from "./AddedBy";
import { Organizations } from "./Organizations";
import { Teams } from "./Teams";
import styles from "./People.module.css";
import { PastePeopleDrawer } from "./PastePeople";
import { PersonDrawer, heldReach } from "./PersonForm";
import { PersonLookLine } from "./PersonLookLine";
import { RecordConversation } from "./RecordConversation";
import { RowMenu } from "./RowMenu";
import { usePersonMenu } from "./PersonMenu";
import { useSamePerson } from "./SamePerson";

import { PageHeader } from "../ui/PageHeader";
import { Select } from "../ui/Select";
import { Actions } from "../ui/Actions";
import { DefinitionList, Definition } from "../ui/DefinitionList";
/** The organization filter's choices besides one on file: everyone, and people with none. */
const ALL = "";
const NONE = "\u0001none";


export function People() {
  const { t, tn } = useWords();
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const orgs = useQuery({ queryKey: ["organizations"], queryFn: api.organizations });
  // With no side beside Personal a person is said by who they are to you: no role or organization. The companies you deal with are
  // listed under them all the same.
  const { justMe, personal, sides } = useSides();
  // With a side beside Personal the list can be narrowed to one side; a person on no known side shows under every choice.
  const side = useSideFilter();
  const [adding, setAdding] = useState(false);
  const [addingOrg, setAddingOrg] = useState(false);
  const [pasting, setPasting] = useState(false);
  const [typed, setTyped] = useHeld("q", "");
  const [editing, setEditing] = useState<S["PersonView"] | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const [org, setOrg] = useHeld<string>("org", ALL);
  const all = [...(people.data ?? [])]
    .filter((p) => !p.unlisted && (p.is_pm || onSides(p.sides, side.choice)))
    .sort((a, b) => (a.is_pm === b.is_pm ? a.name.localeCompare(b.name) : a.is_pm ? -1 : 1));
  const rows = all.filter((p) => (org === ALL || (org === NONE ? !p.org : p.org === org)) && matchesTyped(typed, p.name, p.aliases.join(" ")));
  const selected = all.find((p) => p.id === chosen) ?? null;
  const isNew = useSeenList(rows);
  useRestoredRow(all.map((p) => p.id), setChosen);
  const who = (p: S["PersonView"]) => whoTheyAre(p, personal, sides, t);

  const same = useSamePerson((kept) => setChosen(kept.id));
  const menu = usePersonMenu(setEditing, undefined, same.open);

  const tags = (p: S["PersonView"]) => (
    <>
      {p.is_pm && <Pill tone="neutral">{t("setup.you")}</Pill>}
      {isNew(p) && <Pill tone="ok">{t("people.new")}</Pill>}
      {p.status === "left" && <Pill tone="neutral">{t("setup.left")}</Pill>}
      {p.track_only && <Pill tone="neutral">{t("people.watching")}</Pill>}
    </>
  );
  const reach = (p: S["PersonView"]) => Object.entries(heldReach(p.how_to_reach)).flatMap(([kind, values]) => values.map((value) => `${kind}: ${value}`));
  const slotOf = useSideSlot();
  const ago = useAgo();
  // The columns of the table at a glance: who they are, what is open with them, who has kept the person waiting and when they last spoke.
  // A column no one has anything in is not drawn.
  const sidesOf = (p: S["PersonView"]) => (justMe || p.is_pm ? "" : sides.filter((s) => p.sides?.includes(s.project)).map((s) => s.name).join(", "));
  const columns: TableColumn<S["PersonView"]>[] = [
    { id: "role", header: justMe ? t("people.col.who") : t("people.col.role"), rank: 1, core: true, weight: 3, cell: (p) => who(p) },
    { id: "side", header: t("field.side"), rank: 1, cell: sidesOf },
    { id: "open", header: t("people.col.open"), rank: 1, core: true, numeric: true, cell: (p) => p.open_items },
    {
      id: "waiting",
      header: t("people.col.waiting"),
      rank: 1,
      core: true,
      weight: 2,
      cell: (p) =>
        p.waiting_on_them > 0 ? (
          <Pill tone="warn" title={tn("people.waiting_on", p.waiting_on_them)}>
            {p.waiting_days != null ? tn("people.waiting_days", p.waiting_days) : tn("people.waiting_on", p.waiting_on_them)}
          </Pill>
        ) : (
          ""
        ),
    },
    { id: "last", header: t("people.col.last"), rank: 2, whole: true, cell: (p) => (p.last_contact ? ago(p.last_contact) : "") },
  ];
  const orgFilterShown = !justMe && (orgs.data ?? []).length > 1 && filterBarShown(all.length, org !== ALL);
  const filter = orgFilterShown ? (
    <FormField id="people-org" label={t("people.filter_org")} labelHidden className={styles.orgFilter} data-size="content">
      <Select id="people-org" value={org} onChange={(e) => setOrg(e.target.value)}>
        <option value={ALL}>{t("people.all_orgs")}</option>
        {(orgs.data ?? []).map((o) => (
          <option key={o.id} value={o.id}>
            {o.name}
          </option>
        ))}
        <option value={NONE}>{t("people.no_org")}</option>
      </Select>
    </FormField>
  ) : null;
  // What the page holds, said once under the title: how many people and how many organizations.
  const summary = people.data && !people.isError ? [tn("people.count", people.data.filter((p) => !p.unlisted).length), orgs.data && !orgs.isError && (!justMe || orgs.data.length > 0) ? tn("orgs.count", orgs.data.length) : ""].filter(Boolean).join(", ") : undefined;

  return (
    <section className="panel-section" aria-labelledby="people-title">
      <PageHeader
        id="people-title"
        title={t("setup.people")}
        subtitle={summary}
        reserveSubtitle={people.isPending}
        filters={filter}
        actions={
          justMe ? (
            <Button onClick={() => setPasting(true)}>{t("people.paste.open")}</Button>
          ) : undefined
        }
        primary={
          justMe ? (
            <Button variant="primary" onClick={() => setAdding(true)}>
              {t("setup.add_person")}
            </Button>
          ) : (
            <MenuButton
              placement="bottom end"
              groups={[
                {
                  id: "add",
                  entries: [
                    { id: "person", label: t("people.add_person"), run: () => setAdding(true) },
                    { id: "paste", label: t("people.paste.open"), run: () => setPasting(true) },
                    { id: "organization", label: t("people.add_organization"), run: () => setAddingOrg(true) },
                  ],
                },
              ]}
              trigger={<MenuTriggerButton variant="primary" icon="plus">{t("people.add")}</MenuTriggerButton>}
            />
          )
        }
      />
      <PersonLookLine />
      <ListDetail
        title={selected?.name ?? ""}
        detailKey={selected?.id}
        onClose={() => setChosen(null)}
        detail={selected ? <PersonDetail person={selected} side={sidesOf(selected)} justMe={justMe} tags={tags(selected)} reach={reach(selected)} onEdit={() => setEditing(selected)} /> : null}
      >
        <ListState query={people} failed={t("people.load_failed")} rows={4} shape="table">
          {() =>
            all.length === 0 ? (
              side.choice !== "all" ? (
                <FilteredEmpty text={t("sides.empty.people", { side: side.named })} label={t("sides.empty.show_all")} onClear={() => side.set("all")} />
              ) : (
                <EmptyState text={t(justMe ? "setup.no_people.just_me" : "setup.no_people")} action={{ label: t("setup.add_person"), onClick: () => setAdding(true) }} />
              )
            ) : (
              <>
                {textFilterShown(all.length) && <SearchField id="people-filter" label={t("people.filter_text")} value={typed} onChange={setTyped} />}
                {rows.length === 0 ? (
                  <FilteredEmpty text={t("people.none_here")} onClear={() => { setOrg(ALL); setTyped(""); }} />
                ) : (
                  <RecordsTable
                    label={t("setup.people")}
                    name={{
                      header: t("people.col.name"),
                      title: (p) => p.name,
                      cell: (p) => (
                        <>
                          <span className={styles.who}>
                            <PersonAvatar name={p.name} slot={slotOf((p.sides ?? [])[0])} size="md" />
                            <a href={viewHref(recordView("person", p.id))}>
                              {p.name}
                            </a>
                            {tags(p)}
                          </span>
                          <AddedLine person={p} />
                        </>
                      ),
                    }}
                    columns={columns}
                    groups={[{ id: "people", title: t("setup.people"), rows }]}
                    rowKey={(p) => p.id}
                    reset={`${org}|${typed}`}
                    selected={chosen}
                    onSelect={(p) => setChosen(p.id)}
                    actionsHeader={t("people.col.actions")}
                    actions={(p) => (
                      <InRowActions.Provider value={true}>
                        <RowMenu label={p.name} actions={menu(p)} />
                      </InRowActions.Provider>
                    )}
                  />
                )}
              </>
            )
          }
        </ListState>
      </ListDetail>
      {!people.isError && <Organizations adding={addingOrg} onAddClose={() => setAddingOrg(false)} />}
      {!people.isError && <Teams />}
      {adding && <PersonDrawer onClose={() => setAdding(false)} onSaved={(id) => setChosen(id)} />}
      {pasting && <PastePeopleDrawer onClose={() => setPasting(false)} />}
      {same.dialog}
      {editing && <PersonDrawer person={editing} onClose={() => setEditing(null)} />}
    </section>
  );
}

/** "1 thing waiting on them for 44 days"; with several, "3 things waiting on them · the longest for 44 days". */
function waitingWords(p: S["PersonView"], tn: (key: string, n: number, vars?: Record<string, string | number>) => string): string {
  if (p.waiting_days == null) return tn("people.waiting_on", p.waiting_on_them);
  if (p.waiting_on_them === 1) return tn("people.waiting_one_for", p.waiting_days);
  return [tn("people.waiting_on", p.waiting_on_them), tn("people.waiting_longest", p.waiting_days)].join(" · ");
}

function PersonDetail(props: { person: S["PersonView"]; side: string; justMe: boolean; tags: React.ReactNode; reach: string[]; onEdit: () => void }) {
  const { t, tn } = useWords();
  const p = props.person;
  const added = useAddedWords()(p);
  useSeen(p);
  const fact = (label: string, value: React.ReactNode) =>
    value ? (
      <Definition>
        <dt>{label}</dt>
        <dd>{value}</dd>
      </Definition>
    ) : null;
  return (
    <>
      <Actions align="end">{props.tags}</Actions>
      <DefinitionList>
        {fact(t("people.col.relation"), p.relation && relationToYou(p.relation, t))}
        {!props.justMe && fact(t("people.col.role"), p.role)}
        {!props.justMe && fact(t("people.col.org"), p.org_name)}
        {fact(t("field.side"), props.side)}
        {fact(t("setup.first_name"), p.first_name)}
        {fact(t("setup.aliases"), p.aliases.join(", "))}
        {fact(t("people.col.reach"), props.reach.length ? props.reach.map((line) => <div key={line}>{line}</div>) : null)}
        {fact(t("people.col.open"), p.open_items > 0 ? tn("people.open_with", p.open_items) : null)}
        {fact(t("people.col.waiting"), p.waiting_on_them > 0 ? waitingWords(p, tn) : null)}
        {fact(t("people.col.last"), p.last_contact ? day(p.last_contact) : null)}
        {fact(t("people.added_by.label"), added)}
      </DefinitionList>
      <Actions align="end">
        <ButtonLink href={viewHref(recordView("person", p.id))}>
          {t("records.open_page", { name: p.name })}
        </ButtonLink>
        <Button variant="primary" onClick={props.onEdit}>
          {t("setup.edit")}
        </Button>
      </Actions>
      <RecordConversation key={p.id} kind="person" id={p.id} />
    </>
  );
}
