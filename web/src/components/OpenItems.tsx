// To-dos and questions (design 7.5, 6.8, 6.9): every open to-do and every open question in one place each. The questions are
// two tabs: Questions for you (put to the person, waiting for their answer) and Asked by you (the ones they sent). A to-do row
// has its owners, due date, project (and the project that holds it), where it came from, and its state; a question row
// who it waits on and since when. Both are narrowed by project, person and state, each chosen from a list. A row's one
// primary act is the likeliest next step, and the rest are in its menu: edit, reassign, merge a near-duplicate, hold,
// drop, a note to the assistant. Every act is the person's own, at once, with Undo; the server records its signal.
import { useQuery } from "@tanstack/react-query";
import { useId, useRef, useState, type ReactNode } from "react";
import { hold, useHeld } from "../lib/address";
import { api } from "../lib/api";
import { useReadsFirst } from "../lib/live";
import { useReviewTime } from "../lib/review-time";
import { ActScope, useAct } from "../lib/act";
import { useIsNarrow, useMediaQuery } from "../lib/media";
import { PANE_QUERY } from "../lib/widths";
import { useListChoice, type ListChoice } from "../lib/list-choice";
import { clockDay, day, monthDay, todayOn } from "../lib/dates";
import { useRowKeys } from "../lib/keys";
import {
  ACTION_STATES,
  NO_FILTERS,
  QUESTION_STATES,
  actionsShown,
  forYou,
  dueToday,
  groupActions,
  questionsShown,
  takeFilters,
  type Filters,
  type OpenAction,
  type OpenQuestion,
  workCounts,
} from "../lib/open-items";
import { useSaid } from "../lib/repeat";
import { revealOrKeep } from "../lib/reveal";
import { openOnToday } from "./AnswerOnToday";
import { useAddOwnRequest } from "./HandIn";
import { useHandedToast, useWaitsForStart, type Waits } from "../lib/handed-toast";
import { AnswerKeptOpen } from "./PointedParts";
import { filterCanChange } from "../lib/filterbar";
import { onSide, useSideFilter, useSides, type SideChoice } from "../lib/sides";
import { useSideSlot } from "../lib/marks";
import { recordView, toHash, viewHref } from "../lib/views";
import { answerBody, saidIn, useOwnWords, type Said } from "../lib/own-words";
import { useWords } from "../lib/wording";
import { OwnWordsArea } from "./OwnWordsArea";
import { Pill } from "../ui/Pill";
import { Icon } from "../ui/Icon";
import { GroupLabel } from "../ui/GroupLabel";
import { SideMark } from "../ui/SideMark";
import { InlineAddTodo } from "./InlineAddTodo";
import { DoneList } from "./DoneList";
import { Row } from "../ui/Row";
import { OnlyFirstFilled } from "../ui/rowContext";
import { NotOnASide } from "./NotOnASide";
import { NoBreak } from "../ui/NoBreak";
import { UndoLink } from "../ui/UndoLink";
import { FilteredEmpty } from "../ui/FilteredEmpty";
import { ListState } from "../ui/ListState";
import { AskChooser } from "./AskChooser";
import { WaitsForAnswer } from "./WaitsForAnswer";
import { useSideCounts } from "../lib/side-counts";
import { useChangeThis, useNotMineToTrack, useQuestionMenu } from "./ChangeThis";
import { closeEditorOf, useOneEditor } from "../lib/one-editor";
import { DoneCheck, useDoneEntry } from "./DoneWays";
import { useDropAction } from "./DropAction";
import { useAddTodo } from "./AddTodo";
import { useEditAction } from "./EditAction";
import { Button } from "../ui/Button";
import { DueEditor } from "./DueEditor";
import { useStopRepeat } from "./StopRepeat";
import { NoteBox, useAnswered, useNoted } from "./NoteBox";
import { LearnedLines } from "./Learned";
import { HoldNote, useHold } from "./OnHold";
import styles from "./OpenItems.module.css";
import { OriginLink } from "./Origin";
import { useHandToAssistant } from "./HandToAssistant";
import { cut, cutGroups, usePages } from "../lib/pages";
import { usePlaceText } from "../lib/place";
import { NeedsADateLine } from "./NeedsADate";
import { useTickedRows, type KeptRows } from "../lib/ticked-rows";
import { useKeptCursor } from "../lib/kept-cursor";
import { ProjectTag } from "./ProjectTag";
import { ViewTags, useViewLabels } from "./ViewTags";
import { NotesTitle } from "./ActionNotes";
import { dateAndTime, useRemindMe } from "./ReminderLine";
import type { MenuAction } from "./RowMenu";
import { RowMenu } from "./RowMenu";
import { fullTitle, plainTitle } from "../lib/title-dates";
import { joinMeta, SIDE_PART } from "../lib/meta-join";

import { EmptyState } from "../ui/EmptyState";
import { FilterChip } from "../ui/FilterChip";
import { PageHeader } from "../ui/PageHeader";
import { Paged } from "../ui/Pager";
import { TabStrip } from "../ui/TabStrip";
import { RowList } from "../ui/RowList";
import { ListDetail } from "../ui/ListDetail";
import { NotShown } from "./NotShown";
import { RecordPage } from "./RecordPage";
import { undone } from "../lib/undo-outcome";
// "questions" holds what waits for the person's answer ("Questions for you"); "asked" the questions they sent ("Asked by you").
type Tab = "actions" | "questions" | "asked" | "done";

type T = (key: string, vars?: Record<string, string | number>) => string;
type TN = (key: string, n: number, vars?: Record<string, string | number>) => string;

/** The group of the to-dos that need a date, at the foot of the list. */
const UNDATED = "undated";

/** The rows this screen is drawn from, read first after a change while it is shown. */
const OWN_ROWS = ["open-items"];

export function OpenItems() {
  const { t, tn } = useWords();
  useReviewTime("open");
  // The cursor stays on the list when the row that has it is ticked, taken back or answered.
  const screen = useRef<HTMLElement>(null);
  useKeptCursor(screen, () => document.getElementById("open-title"));
  const items = useQuery({ queryKey: ["open-items"], queryFn: api.openItems });
  // A to-do the person adds here is read back before Today's lines and the other screens' reads.
  useReadsFirst(OWN_ROWS);
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const narrow = useIsNarrow();
  const [tab, setTab] = useHeld<Tab>("tab", "actions");
  // The Done tab reads its own list, only while it is open; a to-do ticked or reopened anywhere reads it again.
  const finished = useQuery({ queryKey: ["open-items", "done"], queryFn: api.doneItems, enabled: tab === "done" });
  const [filters, setFilters] = useHeldFilters();
  const ids = useId();
  const addTodo = useAddTodo();
  // With a side beside Personal, the list can be narrowed to one side; what is on no side shows under every choice.
  const side = useSideFilter();
  const actions = (items.data?.actions ?? []).filter((a) => onSide(a.side, side.picked, a.views, !!a.project_name));
  const everyQuestion = (items.data?.questions ?? []).filter((q) => onSide(q.side, side.picked, q.views, (q.projects ?? []).length > 0));
  const questions = everyQuestion.filter(forYou);
  const asked = everyQuestion.filter((q) => !forYou(q));
  // The question rows of the tab showing: put to the person on Questions for you, sent by them on Asked by you.
  const tabQuestions = tab === "asked" ? asked : questions;

  // What the open tab holds under a side choice: the header's "Filter by side" says it beside each choice.
  // A count beside a filter counts what the filters would show: the pills and the tabs say the number of rows the list holds under
  // the person, project and state chosen (a state belongs to its own tab, so the other tab leaves it out). Asked by you waits on
  // others, so it counts nothing there, as its tab has no number.
  const tabCount = (choice: SideChoice) =>
    tab === "done"
      ? (finished.data?.actions ?? []).filter((a) => onSide(a.side, choice, a.views, !!a.project_name)).length
      : tab === "actions"
        ? actionsShown(
            (items.data?.actions ?? []).filter((a) => onSide(a.side, choice, a.views, !!a.project_name)),
            filters,
          ).length
        : questionsShown(
            (items.data?.questions ?? []).filter((q) => forYou(q) && onSide(q.side, choice, q.views, (q.projects ?? []).length > 0)),
            filters,
          ).length;
  useSideCounts(tab === "asked" ? null : tabCount);
  // A tab's count is the number of rows the tab holds under the filters chosen (a state belongs to its own tab, so the other tab
  // leaves it out). What waits on the person is a named pair of its own: the line under the title says it after the rows (the menu's badge
  // is every row of the two counted tabs, To-dos and Questions for you; Asked by you waits on others and has no number).
  const mine = workCounts(actions, questions);
  const tabNumbers = {
    actions: actionsShown(actions, tab === "actions" ? filters : { ...filters, state: "" }).length,
    questions: questionsShown(questions, tab === "questions" ? filters : { ...filters, state: "" }).length,
  };
  const today = todayOn(new Date());
  // The rows of the open tab shown now, the same rows as the list below and the tab's number: the to-dos with no day are a group of
  // their own at the top of the list.
  const narrowed = actionsShown(actions, filters);
  // The to-dos just ticked stay in their place, dated or not, struck through, with Undo, until the person moves on (another tab or filter).
  const { kept, rows: actionRows, ticked, clear: clearTicked } = useTickedRows(actions, (a) => actionsShown([a], filters).length > 0 && onSide(a.side, side.picked, a.views, !!a.project_name));
  const needDate = narrowed.filter((a) => a.needs_date);
  const shownActions = narrowed.filter((a) => !a.needs_date);
  const shownQuestions = questionsShown(tabQuestions, filters);
  const total = tab === "done" ? 0 : tab === "actions" ? narrowed.length : shownQuestions.length;

  // "11 open · 6 overdue · 2 due today": the open count, then what is overdue and what is due today; a part that is 0 is left out, and
  // the parts do not add up to the open count (the menu's badge and the tab count every open to-do). On the questions tab, the
  // questions that wait on the person.
  const inGroup = (g: string) => groupActions(shownActions, today).find((x) => x.group === g)?.rows ?? [];
  // A day still to be checked that has passed stands under Today, and isn't due today.
  const [late, dueNow] = [inGroup("overdue").length, dueToday(inGroup("today"), today)];
  const parts =
    tab === "actions"
      ? [
          late > 0 && t("open.subtitle.overdue", { n: late }),
          dueNow > 0 && t("open.subtitle.today", { n: dueNow }),
        ].filter((x): x is string => !!x)
      : [];
  const askedText = tab === "questions" && mine.asked > 0 && mine.asked < total ? ` · ${tn("open.subtitle.asked", mine.asked)}` : "";
  const subtitle =
    total === 0 ? undefined : (
      <>
        <strong>{tn("open.subtitle", total)}</strong>
        {parts.length > 0 && <span data-open-parts="">{` · ${parts.join(" · ")}`}</span>}
        {askedText && <span data-asked-count="">{askedText}</span>}
      </>
    );

  const projectName = (id: string) => projects.data?.find((p) => p.id === id)?.name ?? actions.find((a) => a.project === id)?.project_name ?? id;
  const projectChoices = [...new Set(tab === "actions" ? actions.filter((a) => !a.side_name).map((a) => a.project).filter((p): p is string => !!p) : tabQuestions.flatMap((q) => q.projects ?? []))]
    .map((id) => ({ id, name: projectName(id) }))
    .sort((a, b) => a.name.localeCompare(b.name));
  const personChoices = [
    ...new Map((tab === "actions" ? actions.flatMap((a) => a.owners.map((o) => [o.person, o.name] as const)) : tabQuestions.map((q) => [q.to, q.to_name] as const))).entries(),
  ]
    .map(([id, name]) => ({ id, name }))
    .sort((a, b) => a.name.localeCompare(b.name));
  // With no side beside Personal the projects are the areas of the person's life, and a to-do with no owner is their own,
  // so neither "Project" nor "No owner" is offered to narrow by.
  const { justMe } = useSides();
  const states: readonly string[] = tab === "actions" ? ACTION_STATES.filter((s) => !(justMe && s === "no_owner")) : QUESTION_STATES;
  // A filter is drawn when it can change the list: the rows differ in what it narrows by, or it is on, so it can be cleared (in
  // place of a row count on To-dos). State offers the states the rows are in.
  const rowStates = new Set((tab === "actions" ? actions.map((a) => a.state) : tabQuestions.map((q) => q.state)) as string[]);
  const stateChoices = states.filter((s) => rowStates.has(s) || s === filters.state);
  const loaded = !items.isPending && !items.isError && actions.length + everyQuestion.length > 0 && tab !== "done";
  const showWho = loaded && filterCanChange(personChoices.length, filters.person !== "");
  const showState = loaded && filterCanChange(rowStates.size, filters.state !== "") && stateChoices.length > 0;
  const showProject = loaded && filterCanChange(projectChoices.length, filters.project !== "");
  // The side is the header's "Filter by side", for every screen: these filters, and Clear, are the list's own.
  const narrowedBy = [filters.person, filters.state, filters.project].filter(Boolean).length;

  // The to-dos that need a date are a group of their own at the top of the to-dos, and not in the list below it.
  const shown = tab === "actions" ? shownActions.length : shownQuestions.length;
  const set = (patch: Partial<Filters>) => {
    clearTicked();
    setFilters({ ...filters, ...patch });
  };
  const choose = (next: Tab) => {
    setTab(next);
    set({ state: "" });
  };
  const sections = groupActions(actionRows.filter((a) => !a.needs_date), today);
  const undated = actionRows.filter((a) => a.needs_date);
  // A to-do just ticked is still in the list, with its Undo, though nothing else may be: the list is empty only without one.
  const nothingOpen = actions.length + everyQuestion.length + ticked.length === 0;
  const nothingShown = shown + (tab === "actions" ? needDate.length + ticked.length : 0) === 0;
  // When the list itself says nothing matches and has its own button to clear, the header does not offer the same button beside it.
  const listSaysNothing =
    tab !== "done" && (nothingOpen || nothingShown) && items.data !== undefined;
  // The list | detail choice (design 7.13): where the screen holds both the first to-do is chosen as the list opens and its page shows beside the
  // list (where the pane has room); below that a row opens the to-do's own page. Questions have no page of their own to show, so that tab stays one column.
  const beside = useMediaQuery(PANE_QUERY);
  // Whether the pane would fit beside the list (as ListDetail measures it): only then is the first to-do chosen as the list opens. Where it
  // would overlay the list, nothing is chosen until the person chooses a row.
  const [room, setRoom] = useState(false);
  // While the fields for a new to-do are open their Add is the filled button, and the page beside the list draws its own as an outline.
  const [adding, setAdding] = useState(false);
  const doneRows = (finished.data?.actions ?? []).filter((a) => onSide(a.side, side.picked, a.views, !!a.project_name));
  // The rows as they are listed: the groups, then those that need a date at the foot. One page of them shows at a time, whichever tab it
  // is; a to-do just ticked keeps its place on its page.
  const tabKeys = tab === "actions" ? [...sections.flatMap((g) => g.rows), ...undated].map((a) => a.id) : (tab === "done" ? doneRows : shownQuestions).map((x) => x.id);
  const reset = `${tab}|${filters.person}|${filters.state}|${filters.project}`;
  const pages = usePages({ keys: tabKeys, reset, waiting: tab === "done" ? finished.data === undefined : items.data === undefined });
  const keys = tab === "questions" || tab === "asked" ? [] : cut(tabKeys, pages).filter((id) => tab === "done" || !kept.has(id));
  const choice = useListChoice({ keys, beside, wait: !room, reset: `${reset}|${side.picked}` });
  const chosenText = [...actions, ...(finished.data?.actions ?? [])].find((a) => a.id === choice.chosen)?.text;
  const rowChoice = beside ? choice : undefined;
  return (
    <section ref={screen} className="panel-section" aria-labelledby="open-title" data-open-items="">
      <ListDetail
        title={chosenText ? plainTitle(chosenText) : ""}
        detailKey={choice.chosen ?? undefined}
        titleHref={choice.chosen ? viewHref(recordView("action", choice.chosen)) : undefined}
        onClose={choice.close}
        onRoom={setRoom}
        column
        detail={choice.chosen && chosenText ? <OnlyFirstFilled.Provider value={adding}><RecordPage key={choice.chosen} kind="action" id={choice.chosen} embedded onBack={choice.close} /></OnlyFirstFilled.Provider> : null}
      >
      <div className={styles.page}>
      <PageHeader
        id="open-title"
        focusable
        title={t("open.title")}
        subtitle={subtitle}
        reserveSubtitle={items.isPending}
        tabs={
          <TabStrip
            label={t("open.tabs")}
            value={tab}
            onChange={choose}
            options={[
              { value: "actions", label: t("open.tab.actions"), count: items.data === undefined ? undefined : tabNumbers.actions },
              { value: "questions", label: t("open.tab.questions"), count: items.data === undefined ? undefined : tabNumbers.questions },
              // What the person asked waits on others: not a need of theirs, so this tab has no number (the menu's badge leaves it out too).
              { value: "asked", label: t("open.tab.asked") },
              // A count of finished things is not a need, so this tab has none.
              { value: "done", label: t("open.tab.done") },
            ]}
          />
        }
        filterSheet={{ shown: showWho || showState || showProject, active: narrowedBy }}
        filters={
          showWho || showState || showProject ? (
            <>
              {showWho && <Choice id={`${ids}-person`} label={t("open.filter.person")} value={filters.person} onChange={(v) => set({ person: v })} none={t("person.everyone")} options={personChoices.map((p) => [p.id, p.name])} />}
              {showState && (
                <FilterChip
                  label={t("open.filter.state")}
                  value={filters.state}
                  onChange={(v) => set({ state: v })}
                  options={[["", t("open.filter.any_state")], ...stateChoices.map((s) => [s, t(`open.${tab === "actions" ? "state" : "qstate"}.${s}`)] as const)]}
                />
              )}
              {showProject && <Choice id={`${ids}-project`} label={t(justMe ? "open.filter.area" : "open.filter.project")} value={filters.project} onChange={(v) => set({ project: v })} none={t(justMe ? "open.filter.all_areas" : "open.filter.all_projects")} options={projectChoices.map((p) => [p.id, p.name])} />}
              {narrowedBy > 0 && !listSaysNothing && (
                <Button variant="quiet" size="sm" data-clear-filters="" onClick={() => setFilters(NO_FILTERS)}>
                  {t("open.filter.clear")}
                </Button>
              )}
            </>
          ) : undefined
        }
      />
      {addTodo.form}
      <div className={styles.column} data-todo-column="">
      {tab === "done" ? (
        <ListState query={finished} failed={t("open.done.load_failed")} row={{ action: "menu", framed: true }}>
          {(data) => <DoneList rows={data.actions} days={data.days} pages={pages} choice={rowChoice} />}
        </ListState>
      ) : (
      <>
      <NotShown list="open-items" read={items.dataUpdatedAt} />
      <ListState query={items} failed={t("open.load_failed")} row={{ action: "menu", framed: true }}>
        {() =>
          nothingOpen ? (
            side.choice !== "all" ? (
              <FilteredEmpty card text={t("sides.empty.open", { side: side.named })} label={t("sides.empty.show_all")} onClear={() => side.set("all")} />
            ) : (
              // Nothing open: a brand moment, with the way to add the next thing (its one outlined action) and the way to see what was finished.
              <EmptyState
                card
                title={t("open.empty.title")}
                text={t("open.empty")}
                action={{ label: t("addtodo.open"), onClick: () => addTodo.open(), primary: true }}
                quietAction={{ label: t("open.empty.finished"), onClick: () => choose("done") }}
              />
            )
          ) : (
            <>
              {nothingShown ? (
                // A tab with nothing in it says so; "nothing matches" is only for rows the filters hid.
                (tab === "actions" ? actions.length : tabQuestions.length) === 0 ? (
                  <EmptyState text={t(`open.empty.${tab}`)} />
                ) : (
                  <FilteredEmpty card text={filters.state ? t(`open.none.${tab}.${filters.state}`) : t("open.none_match")} onClear={() => setFilters(NO_FILTERS)} />
                )
              ) : tab === "actions" ? (
                // With no row to list (every to-do waits for a date) what is left is the add row and one line, which are not a list.
                <Paged by={pages} label={t("open.tab.actions")}>
                  <RowList aria-label={sections.length > 0 ? t("open.list.actions") : undefined} role={sections.length > 0 ? undefined : "presentation"}>
                    <InlineAddTodo onForm={setAdding} />
                    {cutGroups([...sections, { group: UNDATED, rows: undated }], pages).map(({ group, rows, whole }) =>
                      group === UNDATED ? (
                        <NeedsADateLine key={group} rows={rows} every={undated} kept={kept} choice={rowChoice} />
                      ) : (
                        <TodoGroupRows key={group} group={group} rows={rows} every={whole.rows} inlineOrigin={narrow} kept={kept} choice={rowChoice} />
                      ),
                    )}
                  </RowList>
                </Paged>
              ) : shown === 0 ? null : (
                <Paged by={pages} label={t(`open.tab.${tab}`)}>
                  <RowList aria-label={t(tab === "asked" ? "open.list.asked" : "open.list.questions")}>
                    {cut(shownQuestions, pages).map((q) => (
                      <QuestionRow key={q.id} question={q} inlineOrigin={narrow} />
                    ))}
                  </RowList>
                </Paged>
              )}
            </>
          )
        }
      </ListState>
      </>
      )}
      </div>
      </div>
      </ListDetail>
    </section>
  );
}

/** One group of the to-dos: its label with the count of the whole group, then its rows on the page shown (a row just ticked stays where
 * it was). The label is a part of the list, not a row of it. */
function TodoGroupRows(props: { group: string; rows: OpenAction[]; every: readonly OpenAction[]; inlineOrigin: boolean; kept: KeptRows; choice?: ListChoice }) {
  const { t } = useWords();
  const id = useId();
  return (
    <>
      <li className={styles.groupItem}>
        <GroupLabel id={id} as="h3" count={props.every.filter((a) => !props.kept.has(a.id)).length} tone={props.group === "overdue" ? "danger" : "plain"} data-todo-group={props.group}>
          {t(`open.group.${props.group}`)}
        </GroupLabel>
      </li>
      {props.rows.map((a) => (
        <ActionRow key={a.id} action={a} inlineOrigin={props.inlineOrigin} choice={props.choice} kept={props.kept} />
      ))}
    </>
  );
}

/** The filters, kept in the address with the tab and the page. What another screen asked for as it sent the person here is taken first. */
function useHeldFilters(): [Filters, (next: Filters) => void] {
  useState(() => {
    const sent = takeFilters();
    if (Object.values(sent).some(Boolean)) hold(heldAs(sent));
  });
  const [person] = useHeld("person", "");
  const [project] = useHeld("project", "");
  const [state] = useHeld("state", "");
  return [{ ...NO_FILTERS, person, project, state: state as Filters["state"] }, (next) => hold(heldAs(next))];
}
const heldAs = (f: Filters) => ({ person: f.person, project: f.project, state: f.state });

function Choice(props: { id: string; label: string; value: string; onChange: (v: string) => void; none: string; options: Array<[string, string]> }) {
  // A filter with fewer than two real choices besides "all" changes nothing; one already set stays so the person can clear it.
  if (props.options.length < 2 && !props.value) return null;
  return <FilterChip label={props.label} value={props.value} onChange={props.onChange} options={[["", props.none], ...props.options]} />;
}

type ActionRowProps = { action: OpenAction; inlineOrigin: boolean; "data-needs-row"?: string; /** The row's one primary, in place of the one its state gives (the date picker of a to-do that needs a date). */ primary?: ReactNode; choice?: ListChoice; /** The list's to-dos just ticked (`useTickedRows`), which keep their row and its Undo; null for a list that keeps none, whose Undo is then in the message. */ kept: KeptRows | null };

/** One to-do's row: the circle finishes it, and a button stands at its end only for a step of its own (Pick an owner, Nudge). What is done to it goes one at a time, so a second press while the first is out is ignored. One just ticked is
 * drawn struck through, with its Undo. */
export function ActionRow(props: ActionRowProps) {
  if (props.kept?.has(props.action.id)) return <DoneRow action={props.action} onUndone={props.kept.undone} />;
  return (
    <ActScope.Provider value={`todo:${props.action.id}`}>
      <ActionRowBody {...props} />
    </ActScope.Provider>
  );
}

function ActionRowBody(props: ActionRowProps) {
  const { t, tn } = useWords();
  const place = usePlaceText();
  const act = useAct();
  const noted = useNoted();
  const a = props.action;
  const ref = useRef<HTMLLIElement & HTMLDivElement>(null);
  const focus = () => ref.current?.focus();
  const [noting, setNoting] = useOneEditor(`${a.id}:note`);
  const [asking, setAsking] = useOneEditor(`${a.id}:owner`);
  const [picking, setPicking] = useOneEditor(`${a.id}:due`);
  const hold = useHold(a);
  const drop = useDropAction(a, focus);
  const doneEntry = useDoneEntry();
  const hand = useHandToAssistant(a, focus);
  const notMine = useNotMineToTrack({ kind: "action", id: a.id }, a.origin);
  const edit = useEditAction(a, focus);
  const remind = useRemindMe(a.id, a.remind_at, focus);
  const stopRepeat = useStopRepeat(a);
  const said = useSaid();
  // The row reads done at once; a save that did not happen puts it back, with the failure named beside it.
  const done = async (note?: Said) => {
    props.kept?.press(a);
    const result = await save(note);
    if (result === undefined) props.kept?.undone(a.id);
    return result;
  };
  const save = (note?: Said) =>
    act(
      async () => {
        const result = await api.actionStatus(a.id, "done", note);
        props.kept?.done(a);
        return result;
      },
      (result) => ({ key: tickedToast(a.id), message: noted(t("toast.action_done_named", { text: plainTitle(a.text) }), result.request, result.questions_closed), undo: () => undone(api.actionStatus(a.id, "open")), undoInRow: props.kept !== null }),
      undefined,
      { fail: { id: a.id, what: plainTitle(a.text) } },
    );
  const twin = a.duplicate;
  const merge: MenuAction | null = twin
    ? {
        id: "merge",
        label: t("open.merge", { text: twin.text }),
        run: () =>
          void act(
            () => api.mergeActions(a.id, { other: twin.id, read_version: a.version, other_version: twin.version }),
            (result) => ({ message: t("open.merged", { text: twin.text }), undo: () => api.undo(result.changeset) }),
          ),
      }
    : null;
  const unowned = a.state === "no_owner";
  useRowKeys(ref, { primary: unowned ? () => setAsking(true) : () => void done(), toggle: props.choice ? () => props.choice?.enter(a.id) : undefined });
  // Escape closes the editor that is open on this row and hands the cursor back to it.
  const escape = (e: React.KeyboardEvent<HTMLElement>) => {
    if (e.key === "Escape" && closeEditorOf(a.id)) {
      e.stopPropagation();
      focus();
      return;
    }
    props.choice?.rowProps(a.id).onKeyDown(e);
  };
  // Beside the list the title shows the to-do in the pane (its link still goes to the page for a new tab or a modified click).
  const showHere = (e: React.MouseEvent) => {
    if (!props.choice || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    props.choice.choose(a.id);
  };
  // The menu's sections: what changes the to-do, then when it comes back, then taking it away (in red, last).
  const menu: MenuAction[] = [
    doneEntry(() => void done()),
    ...(unowned ? [] : [{ id: "note", label: t("note.add"), run: () => setNoting(true) } satisfies MenuAction]),
    edit.entry,
    ...(merge ? [merge] : []),
    ...(unowned || !hand.entry ? [] : [hand.entry]),
    ...notMine.entries,
  ];
  const timing: MenuAction[] = [...(unowned ? [] : [...remind.entries, hold.entry]), ...(stopRepeat ? [stopRepeat] : [])];
  const inViews = useViewLabels(a.views);
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  // A to-do waiting on someone else has Nudge when Follow-ups holds a drafted message that lists it; the same draft opens there.
  const followups = useQuery({ queryKey: ["followups"], queryFn: api.followups, enabled: a.needs_you === false && a.state !== "on_hold" });
  const nudgeTo = followups.data?.find((s) => !s.is_pm && s.nudge && !s.nudge.withheld && s.nudge.action_ids.includes(a.id))?.person;
  const nudge = () => {
    if (nudgeTo && !revealOrKeep("nudge", nudgeTo)) window.location.hash = toHash("work/followups");
  };
  const me = people.data?.find((p) => p.is_pm)?.id;
  const slot = useSideSlot()(a.side);
  // The side comes first in the grey line, as a dot and its name, when the person has more than one side and the list isn't
  // narrowed to one (design 7.12).
  const sideFilter = useSideFilter();
  const sideName = sideFilter.offered && sideFilter.picked === "all" && a.side ? (sideFilter.options.find((o) => o.id === a.side)?.name ?? "") : "";
  const today = todayOn(new Date());
  // The owners are named when one of them is somebody else; a to-do that is the person's own doesn't say so on every line.
  const others = a.owners.filter((o) => o.person !== me).map((o) => o.name);
  const dueWords = a.due
    ? a.due_check
      ? t("op.meta.due_check", { date: day(a.due) })
      : a.state === "overdue"
        ? t("open.due", { date: day(a.due) })
        : clockDay(a.due) === today
          ? t("open.due_today")
          : t("open.due", { date: day(a.due) })
    : null;
  const dueMark =
    dueWords && !a.due_check && a.state === "overdue" ? (
      <span key="d" className={styles.dueLate} data-due="late">
        <Icon name="alert" size={16} />
        <NoBreak>{dueWords}</NoBreak>
      </span>
    ) : dueWords && (a.due ? clockDay(a.due) : "") === today && !a.due_check ? (
      <strong key="d" className={styles.dueToday} data-due="today">
        <NoBreak>{dueWords}</NoBreak>
      </strong>
    ) : dueWords ? (
      <NoBreak key="d">{dueWords}</NoBreak>
    ) : null;
  const placeMark = place({ name: a.project_name, side: a.side_name, parent: a.parent_name }) ? (
    <span key="p" className={styles.placeMark}>
      <ProjectTag name={a.project_name} side={a.side_name} parent={a.parent_name} />
    </span>
  ) : null;
  // The day is a chip that changes in place (a day with a clock time is changed in the edit form); so is who does it, when it is someone
  // else: both are buttons on the grey line.
  const dueChip =
    dueMark && a.due && a.due.length === 10 && !a.due_check ? (
      <button key="d" type="button" className={styles.chip} aria-expanded={picking} aria-label={t("open.chip.due_change", { text: plainTitle(a.text) })} onClick={() => setPicking(!picking)}>
        {dueMark}
      </button>
    ) : (
      dueMark
    );
  const meta = joinMeta([
    dueChip,
    sideName && slot !== null && (
      <SideMark key={SIDE_PART} side={a.side} />
    ),
    others.length > 0 && (
      <button key="o" type="button" className={styles.chip} aria-label={t("open.chip.owner_change", { text: plainTitle(a.text) })} onClick={() => edit.entry.run?.()}>
        <NoBreak>{others.join(", ")}</NoBreak>
      </button>
    ),
    a.asked_who && <NoBreak key="w">{a.asked_who.part === "owner" ? a.asked_who.name : t("open.asked_who.for", { name: a.asked_who.name })}</NoBreak>,
    a.to_send && (
      <strong key="s" className={styles.toSend} data-to-send="">
        <NoBreak>{t("action.to_send")}</NoBreak>
      </strong>
    ),
    a.remind_at && t("today.todo.reminder", { when: dateAndTime(a.remind_at) }),
    a.repeat && (
      <span key="r" data-repeat="" title={said(a.repeat)}>
        {t("repeat.mark")}
      </span>
    ),
    placeMark,
    inViews.length > 0 && <ViewTags key="v" views={a.views} />,
    a.followed_up && <span key="f" data-followed-up="">{t("open.followed_up", { date: day(a.followed_up) })}</span>,
    a.on_hold || a.blocker ? <HoldNote key="h" on_hold={a.on_hold} blocker={a.blocker} due={a.due} /> : null,
  ]);
  // The title opens the to-do's own page.
  const title = (
    <NotesTitle notes={a.notes}>
      <a href={viewHref(recordView("action", a.id))} onClick={showHere}>{fullTitle(a.text, a.due)}</a>
    </NotesTitle>
  );
  return (
    <Row
      ref={ref}
      {...props.choice?.rowProps(a.id)}
      data-cursor-row={a.id}
      data-needs-row={props["data-needs-row"]}
      onKeyDown={escape}
      failedId={a.id}
      clamp={fullTitle(a.text, a.due)}
      phoneClamp
      state={a.state === "overdue" ? "danger" : undefined}
      className={a.state === "overdue" ? styles.overdueRow : undefined}
      lead={
        // Every to-do has its check; on one waiting for an owner the primary is the picker, so the check is not the row's primary.
        <DoneCheck text={plainTitle(a.text)} data-key={unowned || a.asked_who ? undefined : "primary"} onClick={() => void done()} />
      }
      pill={pillOf(a, t, tn)}
      title={title}
      meta={
        <>
          {meta}
          <OriginLink origin={a.origin} inline={props.inlineOrigin} />
        </>
      }
      primary={
        props.primary ? (
          props.primary
        ) : a.asked_who ? (
          <Button variant="primary" data-key="primary" aria-expanded={asking} aria-label={t("open.asked_who.answer", { name: a.asked_who.name })} onClick={() => setAsking(!asking)}>
            {t("open.asked_who.act")}
          </Button>
        ) : unowned && a.owner_question ? (
          <Button variant="primary" data-key="primary" aria-expanded={asking} onClick={() => setAsking(!asking)}>
            {t("queue.act.pick_owner")}
          </Button>
        ) : nudgeTo ? (
          <Button variant="primary" data-nudge="" onClick={nudge}>
            {t("open.nudge")}
          </Button>
        ) : undefined
      }
      menu={
        <RowMenu
          label={plainTitle(a.text)}
          actions={menu}
          groups={[
            { id: "timing", entries: timing },
            { id: "remove", entries: [drop.entry] },
          ]}
        />
      }
    >
      {picking && <DueEditor action={a} className={styles.pick} onClose={() => { setPicking(false); focus(); }} />}
      {asking && a.asked_who && <AskChooser ask={{ id: a.asked_who.question, about: "held-op", name: a.asked_who.name, options: a.asked_who.options }} />}
      {asking && !a.asked_who && a.owner_question && <AskChooser ask={{ id: a.owner_question, about: "owner", options: [], suggestion: null }} />}
      {noting && (
        <NoteBox
          sends={[{ label: t("followups.mark_done"), run: done }]}
          onClose={() => {
            setNoting(false);
            focus();
          }}
        />
      )}
      {edit.form}
      {hand.form}
      {remind.form}
      {hold.form}
      {drop.form}
      {hand.line}
      {props.choice?.chosen !== a.id && <NotOnASide kind="action" id={a.id} />}
      <GuessLine action={a} />
      {/* While the to-do is open beside the list, its page says this, and the row doesn't say it again. */}
      {props.choice?.chosen !== a.id && <LearnedLines records={[a.id]} />}
      {props.choice?.chosen !== a.id && <WaitsForAnswer record={a.id} />}
    </Row>
  );
}

/** A to-do whose owners were decided by what was learned for its kind of work, not for this item: who, and the day of the
 * correction it came from, with one click to take the guess back (the usual undo toast; nothing to confirm). */
function GuessLine(props: { action: OpenAction }) {
  const { t } = useWords();
  const act = useAct();
  const a = props.action;
  const guess = a.guess;
  if (!guess) return null;
  const who = a.owners.map((o) => o.name).join(", ");
  return (
    <p className="hint" data-guess="">
      {t("open.guess", { who, date: monthDay(guess.learned_on) })}
      {guess.can_take_back && (
        <>
          {" "}
          <Button
            size="sm"
            variant="quiet"
            data-guess-take-back=""
            aria-label={t("open.guess.take_back_named", { text: plainTitle(a.text) })}
            onClick={() =>
              void act(
                () => api.takeBackGuess(a.id),
                (done) => ({ message: t("toast.guess_taken_back"), undo: () => api.undo(done.changeset) }),
              )
            }
          >
            {t("open.guess.take_back")}
          </Button>
        </>
      )}
    </p>
  );
}

/** A to-do just ticked: it stays where it was, struck through, with when it was done and Undo, until the person moves on. */
/** The name of the message about one to-do's tick, so what comes after it takes its place. */
const tickedToast = (id: string) => `ticked:${id}`;

function DoneRow(props: { action: OpenAction; onUndone: (id: string) => void }) {
  const { t } = useWords();
  const act = useAct();
  const a = props.action;
  const undo = () =>
    void act(
      async () => {
        const result = await api.actionStatus(a.id, "open");
        props.onUndone(a.id);
        return result;
      },
      // In the place of the message that it was marked done, which no longer holds.
      () => ({ message: t("toast.undone"), key: tickedToast(a.id) }),
    );
  return (
    <Row
      data-done-row=""
      data-cursor-row={a.id}
      failedId={a.id}
      lead={<Icon name="check" size={18} />}
      title={<span className={styles.doneTitle}>{plainTitle(a.text)}</span>}
      meta={
        <>
          {t("open.done_just_now")} · <UndoLink data-cursor-start="" onClick={undo} aria-label={t("open.undo_named", { text: a.text })} />
        </>
      }
    />
  );
}

function pillOf(a: OpenAction, t: T, tn: TN): ReactNode {
  // Who a name in it is waits for the person's answer: that is what the row says, not that nobody has it.
  if (a.asked_who && a.state !== "on_hold") return <Pill tone="warn">{t("open.state.asked_who")}</Pill>;
  switch (a.state) {
    case "stale":
      // The state and its fact are one pill: how long it has gone untouched, never the same thing said twice on the row.
      return <Pill tone="warn">{a.untouched_days != null ? tn("open.untouched", a.untouched_days) : t("open.state.stale")}</Pill>;
    case "no_owner":
      return <Pill tone="warn">{t("open.state.no_owner")}</Pill>;
    case "on_hold":
      return <Pill tone="neutral">{t("open.state.on_hold")}</Pill>;
    default:
      return undefined;
  }
}

function QuestionRow(props: { question: OpenQuestion; inlineOrigin: boolean }) {
  const { t, tn } = useWords();
  const place = usePlaceText();
  const q = props.question;
  const ref = useRef<HTMLLIElement & HTMLDivElement>(null);
  const focus = () => ref.current?.focus();
  const menu = useQuestionMenu(q, { canMarkSent: q.state === "not_sent", onClosed: focus });
  const change = useChangeThis({ kind: q.kind === "decision" ? "decision" : "question", id: q.id }, focus);
  const notMine = useNotMineToTrack({ kind: "question", id: q.id }, q.origin);
  // An answer not judged yet: the question stays here, being read, or waiting to be read with its reason. Only a waiting
  // answer can be changed, in place.
  const unjudged = q.state === "reading" || q.state === "answer_waiting";
  const act = useAct();
  const answered = useAnswered();
  const [changing, setChanging] = useState(false);
  const again = useOwnWords();
  // A question to the person is answered in its row, and so is the reply to one they are waiting on; only a decision (which has
  // its own choices) is answered on Today, and a message not sent yet is sent in Follow-ups.
  const [writing, setWriting] = useState<"answer" | "reply" | null>(null);
  const words = useOwnWords();
  const addOwn = useAddOwnRequest();
  const waitsForStart = useWaitsForStart();
  const handedToast = useHandedToast();
  const inRow = (q.state === "yours" && q.kind !== "decision") || q.state === "waiting";
  const open = () => {
    if (unjudged) {
      if (q.state === "answer_waiting") setChanging(true);
      return;
    }
    if (inRow) {
      setWriting(q.state === "waiting" ? "reply" : "answer");
      return;
    }
    if (q.state === "yours") {
      openOnToday(q.id);
      return;
    }
    if (!revealOrKeep("person", q.to)) window.location.hash = toHash("work/followups");
  };
  const send = async () => {
    const text = words.box.text.trim();
    if (!text) return;
    if (writing === "answer") {
      const done = await act(
        () => api.answer(q.id, answerBody(saidIn(words.box))),
        (made) => answered(q.id, made, t("toast.answered")),
        undefined,
        // One press, one answer: a second press before the first is back would hand the same words in again.
        { once: `answer:${q.id}`, settle: true },
      );
      if (done) {
        setWriting(null);
        words.clear();
      }
      return;
    }
    let waits: Waits = false;
    const handed = await act(
      async () => {
        const made = await api.reply(q.id, text);
        waits = await waitsForStart();
        return made;
      },
      () => handedToast(waits, t("toast.reply_handed_in", { name: q.to_name.split(" ")[0] }), t("toast.handed_in_waiting")),
      undefined,
      { once: `reply:${q.id}`, settle: true },
    );
    if (handed) {
      addOwn(handed.request);
      setWriting(null);
      words.clear();
    }
  };
  useRowKeys(ref, { primary: open });
  const label = {
    yours: q.kind === "decision" ? "followups.answer_on_today" : "open.q.answer_here",
    reading: "open.q.change_answer",
    answer_waiting: "open.q.change_answer",
    waiting: "open.q.write_down",
    not_sent: "open.q.to_send",
    later: "open.q.to_send",
  }[q.state];
  const who =
    q.state === "reading"
      ? t("open.q.reading")
      : q.state === "answer_waiting"
        ? (q.answer_why ?? t("open.q.answer_waiting"))
        : q.state === "yours"
      ? t("open.q.on_you")
      : q.state === "waiting"
        ? t("open.q.waiting_on", { name: q.to_name })
        : q.state === "later"
          ? t(q.yours ? "open.q.held_yours" : "open.q.held", { name: q.to_name, date: q.held_until ? monthDay(q.held_until) : "" })
          : t("open.q.not_sent", { name: q.to_name });
  const inViews = useViewLabels(q.views);
  const meta = joinMeta([
    who,
    q.since && t("open.q.since", { date: monthDay(q.since) }),
    q.waiting_days != null && tn("open.q.days", q.waiting_days),
    q.chases > 0 && tn("open.q.chases", q.chases),
    place({ name: q.project_name, side: q.side_name }) && <ProjectTag key="p" name={q.project_name} side={q.side_name} />,
    inViews.length > 0 && <ViewTags key="v" views={q.views} />,
  ]);
  return (
    <Row
      ref={ref}
      data-cursor-row={q.id}
      pill={q.state === "waiting" || q.state === "yours" ? undefined : <Pill tone={unjudged ? "need" : "neutral"}>{t(`open.qstate.${q.state}`)}</Pill>}
      title={q.title}
      meta={
        <>
          {meta}
          <OriginLink origin={q.origin} inline={props.inlineOrigin} />
        </>
      }
      primary={
        q.state === "reading" ? undefined : (
          <Button variant="primary" data-key="primary" onClick={open}>
            {t(label)}
          </Button>
        )
      }
      menu={unjudged ? undefined : <RowMenu label={q.title} actions={[...menu.entries, change.entry, ...notMine.entries]} />}
    >
      {menu.form}
      {change.form}
      <NotOnASide kind="question" id={q.id} />
      <AnswerKeptOpen pointed={q.pointed} />
      {writing && (
        <form
          className="answer-form"
          onSubmit={(e) => {
            e.preventDefault();
            void send();
          }}
        >
          <label className="hint" htmlFor={`write-${q.id}`}>
            {writing === "reply" ? t("followups.reply_label", { name: q.to_name.split(" ")[0] }) : t("followups.answer_label")}
          </label>
          <OwnWordsArea
            id={`write-${q.id}`}
            className="short"
            autoFocus
            words={words}
            onKeyDown={(e) => {
              if (e.key === "Escape") setWriting(null);
            }}
          />
          <Button variant="primary" type="submit" disabled={!words.box.text.trim()}>
            {writing === "reply" ? t("open.q.save_reply") : t("open.q.send_answer")}
          </Button>
          <Button type="button" onClick={() => setWriting(null)}>
            {t("action.cancel")}
          </Button>
        </form>
      )}
      {changing && q.state === "answer_waiting" && (
        <form
          className="answer-form"
          onSubmit={(e) => {
            e.preventDefault();
            void act(
              () => api.answer(q.id, answerBody(saidIn(again.box))),
              (done) => answered(q.id, done, t("toast.answered")),
              undefined,
              { once: `answer:${q.id}`, settle: true },
            );
            setChanging(false);
            again.clear();
          }}
        >
          <label className="hint" htmlFor={`again-${q.id}`}>
            {t("followups.answer_label")}
          </label>
          <OwnWordsArea id={`again-${q.id}`} className="short" autoFocus words={again} />
          <Button variant="primary" type="submit" disabled={!again.box.text.trim()}>
            {t("followups.answer")}
          </Button>
          <Button type="button" onClick={() => setChanging(false)}>
            {t("open.q.keep_answer")}
          </Button>
        </form>
      )}
    </Row>
  );
}
