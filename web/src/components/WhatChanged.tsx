// What changed (design 7.3, 7.7): the history, one row per thing handed in, with what the assistant did nested inside it.
// Nothing here is answered: what waits for the person is a line on Today, and a held item links to it.
import { useReviewTime } from "../lib/review-time";
import { clearDraft, draftKey, getDraft, setDraft } from "../lib/correction-draft";
import { useQuery } from "@tanstack/react-query";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { api, type S } from "../lib/api";
import { STAGE_WRITES, useAct } from "../lib/act";
import { dayAndTime, day, dayLong, monthDay, todayOn } from "../lib/dates";
import { accountsOf, drawn, groupChanges, RUNS_SHOWN, shownRuns, useTwinWindow, type ChangeGroup } from "../lib/change-groups";
import { useRowKeys } from "../lib/keys";
import { useFieldLabel } from "../lib/records";
import { useHeldAnswers } from "../lib/held-answers";
import { useChangeDetails } from "../lib/change-details";
import { heldEffect, heldTold, spoken, titleWords } from "../lib/queue-words";
import { whoseWords } from "../lib/outside-mark";
import { useMediaQuery } from "../lib/media";
import { PANE_QUERY } from "../lib/widths";
import { useListChoice, type ListChoice } from "../lib/list-choice";
import { CHANGES_ROW, CHANGES_VIEWS, keepView, keptView, type ChangesView } from "../lib/changes-place";
import { recallPlace, rememberPlace } from "../lib/review-place";
import { showRow, useReveal } from "../lib/reveal";
import { recordView, toHash, viewHref } from "../lib/views";
import { useEstimate, useSpent } from "../lib/money";
import { useSetAside } from "../lib/set-aside";
import { useLookedAt, useTabCounts, useWaiting, waitingUnder } from "../lib/waiting";
import { showInOutgoing } from "../lib/acts";
import { useActSaved } from "../lib/settings-save";
import { useTodayCount } from "../lib/today";
import { useFactLine } from "../lib/fact-line";
import { useReadable } from "../lib/readable";
import { fullTitle, shortTitle } from "../lib/title-dates";
import { useWords } from "../lib/wording";
import { Button, ButtonLink } from "../ui/Button";
import { ListDetail } from "../ui/ListDetail";
import { AskChooser } from "./AskChooser";
import { DefinitionList } from "../ui/DefinitionList";
import { RewordRule, ruleWords, RuleWords } from "./HeldDecision";
import { HeldForHours } from "./HeldForHours";
import { ProjectProposalRow } from "./NextSteps";
import { NoteBox } from "./NoteBox";
import { Because } from "./Because";
import { LearnedLines } from "./Learned";
import { useChangeThis, type ChangeKind } from "./ChangeThis";
import { BeforeNow } from "./BeforeNow";
import { PromiseWhy } from "./PromiseWhy";
import { inYourMail } from "./mail-link";
import { RowMenu, type MenuAction } from "./RowMenu";
import { SaidRecords } from "./SaidRecords";
import { DialogFooter, ModalPanel } from "./ModalPanel";
import { useSideCounts } from "../lib/side-counts";
import { onSide, useSideFilter, useSideOf, useSides } from "../lib/sides";
import { SourceReader } from "../ui/SourceReader";
import { useStageToday } from "./StageToday";
import { useOwnRequests } from "./HandIn";
import { FilteredEmpty } from "../ui/FilteredEmpty";
import { ListState } from "../ui/ListState";
import { Icon, type IconName } from "../ui/Icon";
import { Skeleton } from "../ui/Skeleton";
import { Pill, type PillTone } from "../ui/Pill";
import { StateMark, toneOfPill, withStatus } from "../ui/StateMark";
import { GroupLabel } from "../ui/GroupLabel";

import { EmptyState } from "../ui/EmptyState";
import { PageHeader } from "../ui/PageHeader";
import { TabStrip } from "../ui/TabStrip";
import { Actions } from "../ui/Actions";
import { NarrowRule } from "./NarrowRule";
import { ReadBack } from "./ReadBack";
import { RowList, DetailItem } from "../ui/RowList";
import { Fold } from "../ui/Fold";
import { ItemList, Item } from "../ui/ItemList";
import { ExpandableRow, RowItem } from "../ui/Row";
import { RowBody } from "../ui/RowBody";
import { DetailTop } from "../ui/DetailTop";
import { undone } from "../lib/undo-outcome";

type Filter = ChangesView;
const ATTENTION = new Set(["queued", "running", "review", "needs_you"]);

/** Still in progress, not yet seen, or holding something until the person answers. */
export function needsAttention(c: S["ChangeItem"]): boolean {
  if (c.state === "review" && c.review === "not_done") return false; // history: it was not done, and says so
  return ATTENTION.has(c.state) || !!c.changeset?.ops.some((o) => o.ask?.status === "open");
}

/** `compact` is for a narrow column on Today: the heading sits one level down. `onOpenGuide` opens the setup guide at a
 * step, for a stopped line whose way on is a step of the guide. */
export function WhatChanged(props: { compact?: boolean; onOpenGuide?: (step: string) => void }) {
  const { t, tn, has } = useWords();
  useReviewTime("changes", !props.compact);
  // What was done counts as looked at once this screen has shown it: nothing here waits for an approval.
  useLookedAt("changed", !props.compact);
  // The header's "Filter by side" says how many wait here under each choice.
  useSideCounts(useTabCounts("changed"));
  // The list is read again every time the screen opens, however fresh the cached one is: what that answer holds is what is already
  // there, so the first row is chosen from it, and what comes later waits behind "Show new". Until it answers, the cached list is
  // not drawn.
  const changes = useQuery({ queryKey: ["changes"], queryFn: api.changes, refetchOnMount: "always" });
  const opened = changes.isFetchedAfterMount;
  const data = opened ? changes.data : undefined;
  const shownQuery = { isPending: data === undefined && !changes.isError, isError: changes.isError, error: changes.error, data, errorUpdateCount: changes.errorUpdateCount, refetch: changes.refetch };
  // A quiet count of what was handled without the person, a link to the screen that lists it.
  const handledSide = useSideFilter().choice;
  const handled = useQuery({
    queryKey: ["handled", "counts", handledSide],
    queryFn: () => api.handledCounts(handledSide === "all" ? null : handledSide),
  });
  const handledCount = handled.data ? handled.data.set_aside + handled.data.read : 0;
  const own = useOwnRequests();
  const stageToday = useStageToday();
  // What waits for the person is on Today; this screen says how much, once, and links there.
  // The count is the one Today shows under the same side choice, so the line and the screen it opens agree.
  const waitingOnToday = useTodayCount(useSideFilter().picked);
  // The number the side menu shows on this screen, said in the same words, so the badge is a number the screen names too.
  const sideChoice = useSideFilter().choice;
  const newChanges = waitingUnder(useWaiting()?.changed, sideChoice);
  // The view is kept for the session: leaving What changed and coming back shows the same one.
  const [filter, setFilterState] = useState<Filter>(keptView);
  const setFilter = (view: Filter) => {
    keepView(view);
    setFilterState(view);
  };
  const [shown, setShown] = useState<Set<string> | null>(null);
  const [announce, setAnnounce] = useState("");
  // A Today line asking for an answer to be looked at: the row (by request) opens, whatever the filter.
  const [revealed, setRevealed] = useState<{ id: string; n: number } | null>(null);
  const latest = useRef(data);
  latest.current = data;
  const [picked, setPicked] = useState<{ id: string; n: number } | null>(null);
  const [wanted, setWanted] = useState<string | null>(null);
  // A row that stands in a run, or past the first few of its group, is drawn when something asks for it.
  const [openRuns, setOpenRuns] = useState<ReadonlySet<string>>(new Set());
  const [allOf, setAllOf] = useState<ReadonlySet<string>>(new Set());
  const groupsRef = useRef<ChangeGroup[]>([]);
  const drawItem = (id: string) => {
    for (const g of groupsRef.current) {
      for (const r of g.runs) {
        if (r.same.some((c) => c.id === id)) setOpenRuns((prev) => new Set([...prev, r.head.id]));
        if (r.head.id === id || r.same.some((c) => c.id === id) || r.twins.some((c) => c.id === id)) setAllOf((prev) => new Set([...prev, g.id]));
      }
    }
  };
  // A Today line for what a newly added source's intake found: the list narrows to that source's intake until it is cleared.
  const [intake, setIntake] = useState<string | null>(null);
  const watched = useQuery({ queryKey: ["watch"], queryFn: api.watchSources, enabled: intake !== null });
  useReveal("intake", (source) => {
    setFilter("all");
    setIntake(source);
    return true;
  });
  const openChangeset = (changeset: string): boolean => {
    const all = latest.current;
    const item = all?.find((c) => c.changeset?.id === changeset || (c.edits ?? []).some((e) => e.changeset?.id === changeset));
    if (!all || !item) return false;
    setFilter("all");
    drawItem(item.id);
    setShown((prev) => new Set([...(prev ?? all.map((c) => c.id)), item.id]));
    setRevealed({ id: item.id, n: Date.now() });
    // The change is chosen, so its detail shows it in full (once the list shows it).
    setPicked({ id: item.id, n: Date.now() });
    return true;
  };
  // A hand-in's own row, by its request: it opens once the list holds one (work still in progress has no row yet, so the answer is no
  // and the request is tried again as the list changes).
  useReveal("request", (request) => {
    const all = latest.current;
    const item = all?.find((c) => c.id === request || (c.edits ?? []).some((e) => e.id === request));
    if (!all || !item) return false;
    setFilter("all");
    drawItem(item.id);
    setShown((prev) => new Set([...(prev ?? all.map((c) => c.id)), item.id]));
    setRevealed({ id: item.id, n: Date.now() });
    setPicked({ id: item.id, n: Date.now() });
    return true;
  });
  useReveal("changeset", (changeset) => {
    // Opened from another screen before the list has loaded: it opens the row once it has.
    if (!latest.current) {
      setWanted(changeset);
      return true;
    }
    return openChangeset(changeset);
  });
  useEffect(() => {
    if (wanted && data) {
      openChangeset(wanted);
      setWanted(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wanted, data]);

  // Rows that arrive while the PM is reading wait behind "N new · Show" instead of moving the list,
  // except the PM's own hand-ins, which they expect to see.
  useEffect(() => {
    if (!data) return;
    const ids = data.flatMap((c) => [c.id, ...(c.edits ?? []).map((e) => e.id)]);
    setShown((prev) => {
      if (prev === null) return new Set(ids);
      const add = ids.filter((id) => !prev.has(id) && own.has(id));
      return add.length ? new Set([...prev, ...add]) : prev;
    });
  }, [data, own]);

  // A row of folded edits is shown while any of its edits was: a new edit joins it, it never makes the row vanish.
  const isShown = (c: S["ChangeItem"]) => !!shown && (shown.has(c.id) || (c.edits ?? []).some((e) => shown.has(e.id)));
  const waiting = useMemo(
    () => (data && shown ? data.filter((c) => !(shown.has(c.id) || (c.edits ?? []).some((e) => shown.has(e.id)))) : []),
    [data, shown],
  );
  useEffect(() => {
    if (waiting.length) setAnnounce(tn("changes.new_arrived", waiting.length));
  }, [waiting.length, tn]);

  // A run waiting for a go (a stage's, or the first one) is a line on Today, not history: it is counted in the line at the
  // top, and its plain request row would only offer a retry.
  const waitingGo = new Set(stageToday.waiting.map((w) => w.request.id));
  // The shared side filter narrows the rows: a change on no side shows under every choice.
  const side = useSideFilter();
  const sideOf = useSideOf();
  const rows = (data ?? []).filter(
    (c) =>
      (onSide(sideOf(c.project), side.choice) || (c.also_on ?? []).some((held) => onSide(held, side.choice))) &&
      (intake !== null ? c.intake === intake : isShown(c)) &&
      !waitingGo.has(c.id) &&
      !(c.first_go && !c.dismissed && c.state === "needs_you") &&
      (filter === "all" || (c.views ?? []).includes(filter)),
  );
  const filters: readonly Filter[] = CHANGES_VIEWS;
  // A list with nothing in it has nothing to hold still: what arrives shows at once, so the first results after a first go are
  // one list, never "5 new · Show" over an empty one.
  useEffect(() => {
    if (data && waiting.length > 0 && rows.length === 0) setShown(new Set(data.flatMap((c) => [c.id, ...(c.edits ?? []).map((e) => e.id)])));
  }, [data, waiting.length, rows.length]);

  // The list | detail choice (design 7.13): beside the list, where the pane has room, the newest change is chosen as the list opens; below 1024px the
  // detail is a drawer that opens when a change is chosen.
  const beside = useMediaQuery(PANE_QUERY) && !props.compact;
  // What needs the person first, then what is with the assistant, then the rest under the day it was handed in; rows that read the
  // same are one run, whose other rows come out on "Show more like this".
  const twinWindow = useTwinWindow();
  const groups = useMemo(
    () => groupChanges(rows, (c) => changeTitle(c, t, has), (c) => stateWord(c, waitsForGo(c)), twinWindow),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [JSON.stringify(rows), t, has, twinWindow],
  );
  groupsRef.current = groups;
  // The row the person is on stays drawn when a change to it moves it into a run or past the first rows of a group.
  const kept = useRef<string | null>(null);
  const runsDrawn = new Set(openRuns);
  const groupsDrawn = new Set(allOf);
  for (const g of groups) {
    g.runs.forEach((r, at) => {
      if (kept.current && r.same.some((c) => c.id === kept.current)) runsDrawn.add(r.head.id);
      if (kept.current && at >= RUNS_SHOWN && (r.head.id === kept.current || r.same.some((c) => c.id === kept.current))) groupsDrawn.add(g.id);
    });
  }
  const ordered = drawn(groups, runsDrawn, groupsDrawn);
  // A row asked for that the groups hold back (inside a run, or past the first few) is drawn once the groups are known.
  useEffect(() => {
    if (picked && !ordered.some((c) => c.id === picked.id)) drawItem(picked.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [picked, groups]);
  // No row is chosen on arrival where its detail would cover the list (until ListDetail says the pane has room beside it).
  const [room, setRoom] = useState(false);
  // Coming back from another screen starts on the change that was chosen: the one last kept, or its nearest neighbour still listed.
  const orderIds = ordered.map((c) => c.id);
  const choice = useListChoice({ keys: orderIds, beside, first: recallPlace([CHANGES_ROW], orderIds) ?? null, wait: !room, reset: `${filter}|${intake ?? ""}` });
  useEffect(() => {
    if (choice.chosen) rememberPlace(CHANGES_ROW, choice.chosen, orderIds);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [choice.chosen, orderIds.join("|")]);
  useEffect(() => {
    if (picked) choice.choose(picked.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [picked]);
  kept.current = choice.chosen;
  const selected = ordered.find((c) => c.id === choice.chosen) ?? null;
  const [want, setWant] = useState<(ChangeWant & { id: string }) | null>(null);
  useEffect(() => setWant(null), [choice.chosen]);
  const asked = (id: string) => (what: ChangeWant["what"]) => {
    setWant({ id, what, n: Date.now() });
    choice.choose(id);
  };

  return (
    <section className={props.compact ? "panel-section compact" : "panel-section"} aria-labelledby="changes-title">
      <PageHeader
        id="changes-title"
        level={props.compact ? 3 : 1}
        title={t("changes.title")}
        tabs={<TabStrip label={t("changes.filter")} value={filter} onChange={setFilter} options={filters.map((f) => ({ value: f, label: t(`changes.filter.${f}`) }))} />}
      />
      <p className="sr" aria-live="polite">
        {announce}
      </p>
      {((waitingOnToday !== null && waitingOnToday > 0) || handledCount > 0 || newChanges > 0) && (
        <p className="hint summary" data-changes-summary="">
          {newChanges > 0 && <span data-new-changes="">{tn("nav.count.changed", newChanges)}</span>}
          {waitingOnToday !== null && waitingOnToday > 0 && (
            <span data-waiting-on-today="">
              {tn("changes.waiting_on_today", waitingOnToday)} <ButtonLink variant="quiet" size="sm" href={viewHref("today")}>{t("changes.open_today")}</ButtonLink>
            </span>
          )}
          {handledCount > 0 && (
            <span data-handled-count="">
              <ButtonLink variant="quiet" size="sm" href={viewHref("work/handled")}>{t("changes.handled", { n: handledCount })}</ButtonLink>
            </span>
          )}
        </p>
      )}
      {!props.compact && <HeldForHours />}
      {intake !== null && (
        <p className="hint" data-intake-filter="">
          {t("changes.intake.title", { source: watched.data?.find((w) => w.id === intake)?.label ?? intake })}{" "}
          <Button onClick={() => setIntake(null)}>
            {t("changes.intake.show_all")}
          </Button>
        </p>
      )}
      {waiting.length > 0 && (
        <button
          type="button"
          className="newbar"
          onClick={() => setShown(new Set([...(shown ?? []), ...waiting.flatMap((c) => [c.id, ...(c.edits ?? []).map((e) => e.id)])]))}
        >
          {tn("changes.show_new", waiting.length)}
        </button>
      )}
      <ListState query={shownQuery} failed={t("changes.load_failed")}>
        {() =>
      rows.length === 0 ? (
        side.choice !== "all" && (data ?? []).length > 0 ? (
          <FilteredEmpty text={t("sides.empty.changes", { side: side.named })} label={t("sides.empty.show_all")} onClear={() => side.set("all")} />
        ) : filter !== "all" && (data ?? []).length > 0 ? (
          <EmptyState text={t(`changes.view_empty.${filter}`)} />
        ) : (
          <EmptyState text={t("changes.empty")} />
        )
      ) : (
        <ListDetail
          title={selected ? (folded(selected) ? editsTitle(selected, t, tn) : changeTitle(selected, t, has)) : ""}
          titleHref={selected?.mail_item && selected.source ? viewHref(recordView("source", selected.source)) : undefined}
          detailKey={selected?.id}
          onClose={choice.close}
          onRoom={setRoom}
          detail={
            selected && folded(selected) ? (
              <FoldedEditsPane item={selected} />
            ) : selected ? (
              <RowList as="ol" detail>
                <ChangeRow
                  key={selected.id}
                  item={selected}
                  pane
                  history
                  reveal={0}
                  want={want?.id === selected.id ? want : null}
                  onOpenGuide={props.onOpenGuide}
                />
              </RowList>
            ) : null
          }
        >
          <RowList as="ol">
            {groups.map((group) => (
              <ChangeGroupRows
                key={group.id}
                group={group}
                openRuns={runsDrawn}
                all={groupsDrawn.has(group.id)}
                onAll={() => setAllOf((prev) => new Set([...prev, group.id]))}
                onToggleRun={(id) => setOpenRuns((prev) => (prev.has(id) ? new Set([...prev].filter((x) => x !== id)) : new Set([...prev, id])))}
                row={(item, count, accounts) => (
                  <ChangeListRow
                    key={item.id}
                    item={item}
                    choice={choice}
                    count={count}
                    accounts={accounts}
                    inNeeds={group.kind === "needs"}
                    reveal={revealed?.id === item.id ? revealed.n : 0}
                    onWant={asked(item.id)}
                    onOpenGuide={props.onOpenGuide}
                    paneBeside={beside && room && choice.chosen === item.id}
                  />
                )}
              />
            ))}
          </RowList>
        </ListDetail>
      )
        }
      </ListState>
    </section>
  );
}

/** One group of the list: its label with the count, then its rows; a run of rows that read the same is its first row with the
 * number ("×5") and a button that draws the others. */
function ChangeGroupRows(props: {
  group: ChangeGroup;
  openRuns: ReadonlySet<string>;
  /** The group draws every run, not the first few. */
  all: boolean;
  onAll: () => void;
  onToggleRun: (id: string) => void;
  row: (item: S["ChangeItem"], count: number, accounts?: string[]) => React.ReactNode;
}) {
  const { t, tn } = useWords();
  const { group } = props;
  const label =
    group.kind === "needs"
      ? t("changes.group.needs")
      : group.day === todayOn(new Date())
        ? t("changes.group.today")
        : group.day === yesterdayOn()
          ? t("changes.group.yesterday")
          : dayLong(group.day ?? "");
  const total = group.runs.reduce((n, r) => n + 1 + r.same.length, 0);
  return (
    <>
      <li>
        <GroupLabel as="h3" count={total} tone={group.kind === "needs" ? "danger" : "plain"} data-changes-group={group.kind}>
          {label}
        </GroupLabel>
      </li>
      {shownRuns(group, props.all ? new Set([group.id]) : new Set()).map((run) => {
        const open = props.openRuns.has(run.head.id);
        return (
          <Fragment key={run.head.id}>
            {props.row(run.head, run.same.length + 1, accountsOf(run))}
            {open && run.same.map((item) => props.row(item, 1))}
            {run.same.length > 0 && (
              <RowItem>
                <Button variant="quiet" size="sm" aria-expanded={open} onClick={() => props.onToggleRun(run.head.id)}>
                  {open ? t("changes.run.fewer") : tn("changes.run.more", run.same.length)}
                </Button>
              </RowItem>
            )}
          </Fragment>
        );
      })}
      {!props.all && group.runs.length > shownRuns(group, new Set()).length && (
        <RowItem>
          <Button variant="quiet" size="sm" onClick={props.onAll}>
            {tn("changes.group.more", group.runs.length - shownRuns(group, new Set()).length)}
          </Button>
        </RowItem>
      )}
    </>
  );
}

/** The day before today, on the person's clock, as yyyy-mm-dd. */
function yesterdayOn(): string {
  const back = new Date();
  back.setDate(back.getDate() - 1);
  return todayOn(back);
}

const TONE: Record<S["ChangeItem"]["state"], PillTone> = {
  queued: "need",
  running: "need",
  review: "neutral",
  needs_you: "warn",
  done: "neutral",
  failed: "danger",
};

/** A run held back because its estimate is above the amount to confirm (stage tasks have their own go row). */
export function waitsForGo(c: S["ChangeItem"]): boolean {
  return c.approval === "required" && !c.stage_task && c.state === "needs_you" && !c.dismissed;
}

/** Whether `words` is the same sentence as `title`, ignoring case, spacing and closing punctuation. */
function saidAlready(words: string, title: string): boolean {
  const plain = (text: string) => text.toLowerCase().replace(/\s+/g, " ").replace(/[\s.!?…]+$/g, "").trim();
  return plain(words) === plain(title);
}

/** What a change is called: by the rule Today uses ("Email from <person> · <topic>"), never by the first line of what came in;
 * the stored title is only the way back when the rule has nothing to say. Once the assistant has done something with what the
 * person typed, their words are shown as their note and never as the title; until then (waiting, or stopped) they are all that
 * says what the change is. */
export function changeTitle(item: S["ChangeItem"], t: T, has: (key: string) => boolean): string {
  // The whole title: a row cuts it by its own width (two lines, then an ellipsis, the whole on hover), never by a count of characters.
  // Words the person typed whose first line is too long for a topic are titled by their own first words, not "Your note".
  const typed = (item.title?.kind === "note" || item.title?.kind === "question") && !item.title.topic ? shortTitle(item.source_title || firstLine(item.note)) : "";
  return fullTitle(typed || titleWords(item.title, t, has) || item.source_title || (item.changeset ? "" : firstLine(item.note)) || t("changes.untitled"));
}

/** What a change asks the screen to open in its detail: the note to send it back with, or the choice of another account. */
export interface ChangeWant {
  what: "sendback" | "choose";
  n: number;
}

/** The one primary action of a change and the rest in its menu, the same on its list row and in its detail. `startSendBack`
 * and `startChoosing` open the form each needs, wherever that is shown. */
function useChangeActions(item: S["ChangeItem"], hooks: { onOpenGuide?: (step: string) => void; startSendBack: () => void; startChoosing: () => void }) {
  const { t, tn, has } = useWords();
  const act = useAct();
  const actSaved = useActSaved();
  const { setAside: moveToFolder } = useSetAside();
  const gated = waitsForGo(item);
  const cs = item.changeset;
  const live = cs ? cs.ops.filter((o) => o.status === "applied" || o.status === "held") : [];
  const title = changeTitle(item, t, has);

  // Undo everything reverses many records at once, so it is the one undo that asks first.
  const [confirmingUndoAll, setConfirmingUndoAll] = useState(false);
  const undoAll = () =>
    cs &&
    act(
      () => api.undo(cs.id),
      (report) => ({ message: undoMessage(report, t, tn) }),
    );
  const undoAllDialog = confirmingUndoAll ? (
    <ModalPanel titleId={`undo-all-${item.id}`} onClose={() => setConfirmingUndoAll(false)}>
      <h2 id={`undo-all-${item.id}`}>{t("changes.undo_all_title")}</h2>
      <p>{t("changes.undo_all_text")}</p>
      <DialogFooter>
        <Button variant="quiet" onClick={() => setConfirmingUndoAll(false)}>
          {t("action.cancel")}
        </Button>
        <Button
          variant="primary"
          onClick={() => {
            setConfirmingUndoAll(false);
            void undoAll();
          }}
        >
          {t("changes.undo_all_go")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  ) : null;
  const retry = () => void act(() => api.retry(item.id), () => ({ message: t("toast.retrying") }));

  // A stop with a cause the screen can clear offers that one action in place of Try again, which could not work.
  const cause = item.state === "needs_you" || item.state === "failed" ? item.cause : null;
  const allowing = cause?.kind === "data_level" && cause.account && cause.level ? { account: cause.account, level: cause.level } : null;
  const naming = cause?.kind === "no_person" && hooks.onOpenGuide ? hooks.onOpenGuide : null;
  const levelWord = (level: string) => (has(`changes.level.${level}`) ? t(`changes.level.${level}`) : level);
  const allow = async () => {
    if (!allowing) return;
    await actSaved(
      () => api.allowData(item.id),
      (done) => done.saved,
      (done) => ({ message: t("toast.allowed_data", { account: done.account, level: levelWord(done.level) }) }),
    );
  };

  const dismiss = () =>
    void act(
      () => api.dismiss(item.id, item.version),
      (result) => ({ message: t("toast.dismissed"), undo: () => undone(api.undismiss(item.id, result.version)) }),
    );

  let primary: { label: string; run: () => void } | null = null;
  if (gated)
    primary = {
      label: t("changes.go"),
      run: () => void act(() => api.stageGo(item.id, item.version), () => ({ message: t("toast.go") }), undefined, STAGE_WRITES),
    };
  else if (allowing)
    primary = {
      label: item.source_title
        ? t("changes.allow_data.source", { account: allowing.account, level: levelWord(allowing.level), source: item.source_title })
        : t("changes.allow_data", { account: allowing.account, level: levelWord(allowing.level) }),
      run: () => void allow(),
    };
  else if (naming) primary = { label: t("changes.say_who"), run: () => naming("workspace") };
  else if (item.state === "needs_you" || item.state === "failed")
    primary = { label: t("action.try_again"), run: retry };

  const menu: MenuAction[] = [];
  const stopped = item.state === "needs_you" || item.state === "failed";
  // A stopped item: Try again is the one action; reading it, skipping it and another account are in its menu (the words of Today's line).
  if (stopped && !gated && !allowing && !naming) {
    menu.push({ id: "choose", label: t("changes.send_other"), run: hooks.startChoosing });
  }
  // What was done can be sent back whenever the person sees it is wrong; a change of their own is undone instead.
  const canSendBack = !!cs && !item.own && live.length + cs.ops.filter((o) => o.status === "refused").length > 0 && (item.state === "review" || item.state === "done");
  if (canSendBack) menu.push({ id: "sendback", label: t("changes.send_back"), run: hooks.startSendBack });
  if (stopped) menu.push({ id: "dismiss", label: t(gated || allowing || naming ? "changes.dismiss" : "queue.refused.skip"), run: dismiss });
  if (cs && live.length) menu.push({ id: "undoall", label: t("changes.undo_all"), run: () => setConfirmingUndoAll(true) });
  // The message the change was read from: the copy kept here, and the message itself in the person's mail.
  if (item.link) {
    if (item.source) menu.push({ id: "message", label: t("setaside.open"), run: () => (window.location.hash = toHash(recordView("source", item.source ?? ""))) });
    menu.push(...inYourMail(item.link, t));
  }
  if (item.mail_item) {
    const mail = { id: item.mail_item, title };
    menu.push({ id: "aside-sales", label: t("setaside.menu_sales"), run: () => void moveToFolder(mail, "sales") });
  }
  return { gated, cs, title, primary, menu, undoAllDialog, canSendBack };
}

/** What What changed offers on a row: it is the history, so nothing on the row is a button. The choice that would have been
 * its primary is the first entry of the row's menu, and the rest follow. Acting on the assistant's work is done where
 * the work is shown; Undo stays here, in each row's menu. */
function historyMenu(primary: { label: string; run: () => void } | null, menu: MenuAction[]): MenuAction[] {
  return primary ? [{ id: "first-choice", label: primary.label, run: primary.run }, ...menu] : menu;
}

/** The glyph in a row's leading slot for what the change came from, so an email and a calendar entry are not the same row. */
function kindIcon(kind: NonNullable<S["ChangeItem"]["title"]>["kind"] | undefined): IconName | null {
  switch (kind) {
    case "email":
    case "email_sent":
      return "inbox";
    case "calendar":
      return "calendar";
    case "note":
    case "pasted":
      return "book";
    case "answer":
    case "question":
      return "chat";
    default:
      return null;
  }
}

/** What a change's list row says under its title: the estimate while it waits for the go, else what was done. */
function useChangeSub(item: S["ChangeItem"]): string {
  const { t, tn } = useWords();
  const estimate = useEstimate();
  return waitsForGo(item) ? (estimate(item.estimate_usd) ?? t(`changes.sub.go_waiting${isQuestion(item) ? ".question" : ""}`, { when: dayAndTime(item.created_at) })) : subLine(item, t, tn);
}

/** Whether an item of a change waits for the person: held for their yes, or asked about on Today. */
const opWaits = (o: S["OpView"]): boolean => o.status === "held" || o.ask?.status === "open";

/** Whether a finished change still holds something that waits for the person. */
const waitsForYou = (item: S["ChangeItem"]): boolean => !item.dismissed && (item.changeset?.ops ?? []).some(opWaits);

/** Whether a row is what the person put to the assistant, which they asked and closed rather than handed in and dismissed. */
const isQuestion = (item: S["ChangeItem"]): boolean => item.title?.kind === "question";
/** A question the assistant answered: reading the answer is what takes it off Today, so nobody closed it. */
const wasAnswered = (item: S["ChangeItem"]): boolean => isQuestion(item) && !!item.changeset;

/** The word a row's state is written in: what happened, never an instruction. A finished change the person hasn't been shown yet
 * is "New". */
function stateWord(item: S["ChangeItem"], gated: boolean): string {
  if (item.dismissed) return wasAnswered(item) ? "changes.state.answered" : isQuestion(item) ? "changes.state.closed" : "changes.state.dismissed";
  if (gated) return "changes.state.cost_go";
  // A row with something in it still waiting for the person is not done, whatever else in it is.
  if (waitsForYou(item)) return "changes.state.needs_you";
  // Work the person took back is not done, whatever its request says.
  if (item.changeset?.status === "undone") return "changes.state.undone";
  if (item.changeset?.status === "partly_undone") return "changes.state.partly_undone";
  if (item.review === "not_done") return "changes.history.not_done";
  if (item.review === "filed") return "changes.history.filed";
  if (item.review === "new") return "changes.history.new";
  // Finished work reads as done: there is nothing in it for the person to approve.
  return item.state === "review" ? "changes.state.done" : `changes.state.${item.state}`;
}

/** One change as a line of the list (design 7.13): its state, its title, what was done in one line, its one primary and the
 * rest in the menu. Choosing it shows the whole change in the detail beside the list. */
/** Whether a row stands for several of the person's own edits of one item on one day. */
const folded = (item: S["ChangeItem"]): boolean => (item.edits ?? []).length > 1;

/** "You changed Pay the deposit 5 times", or "You added 5 people": the title of a row of folded changes. */
const editsTitle = (item: S["ChangeItem"], t: T, tn: TN): string =>
  item.fold === "people_added"
    ? tn("changes.you_added_people", (item.edits ?? []).length)
    : t("changes.you_changed", { name: shortTitle(item.edited ?? "") || t("changes.untitled"), n: (item.edits ?? []).length });

/** Whether a row on this project is on no side while one side's filter is on: it shows under every choice, and says so. */
function useEverySide(project: string | null | undefined): boolean {
  const side = useSideFilter();
  const sideOf = useSideOf();
  return side.choice !== "all" && sideOf(project) === null;
}

/** One row for the person's own edits of one item on one day; choosing it lists the edits in the detail, each a change of its own
 * with its own Undo. */
function FoldedListRow(props: { item: S["ChangeItem"]; choice: ListChoice; reveal: number }) {
  const { t, tn } = useWords();
  const { item, choice } = props;
  const ref = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (props.reveal) showRow(ref.current);
  }, [props.reveal]);
  useRowKeys(ref, { toggle: () => choice.enter(item.id) });
  const title = editsTitle(item, t, tn);
  const added = item.fold === "people_added";
  const everySide = useEverySide(item.project);
  return (
    <ExpandableRow
      ref={ref}
      aria-labelledby={`t-${item.id}`}
      {...choice.rowProps(item.id)}
      title={title}
      titleId={`t-${item.id}`}
      meta={[t(added ? "changes.people_added_sub" : "changes.edits_sub", { edits: tn("changes.edits", (item.edits ?? []).length), n: (item.edits ?? []).length, when: dayAndTime(item.created_at) }), everySide ? t("queue.every_side") : ""].filter(Boolean).join(" · ")}
      expand={{ expanded: choice.chosen === item.id, inert: choice.chosen === item.id, onToggle: () => choice.choose(item.id) }}
    />
  );
}

/** The list of edits a folded row stands for, newest first, each one as a change of its own. */
function FoldedEditsPane(props: { item: S["ChangeItem"] }) {
  const { t, tn } = useWords();
  const edits = props.item.edits ?? [];
  return (
    <RowList as="ol" detail>
      <DetailItem data-row="" tabIndex={-1}>
        <p className="hint">{props.item.fold === "people_added" ? t("changes.people_added_intro", { date: day(props.item.created_at) }) : t("changes.edits_intro", { edits: tn("changes.edits", edits.length), date: day(props.item.created_at) })}</p>
      </DetailItem>
      {edits.map((edit) => (
        <ChangeRow key={edit.id} item={edit} reveal={0} history />
      ))}
    </RowList>
  );
}

interface ChangeListRowProps {
  item: S["ChangeItem"];
  choice: ListChoice;
  reveal: number;
  /** How many rows read the same as this one (this one included): more than one draws "×N". */
  count: number;
  /** The accounts the row's change was read from, when it was read from more than one: the row names them all. */
  accounts?: string[];
  /** The group the row is in says it needs the person, so the row does not say it again. */
  inNeeds: boolean;
  onWant: (what: ChangeWant["what"]) => void;
  onOpenGuide?: (step: string) => void;
  /** The row's change is open in the detail beside the list, whose menu holds the same actions. */
  paneBeside?: boolean;
}

function ChangeListRow(props: ChangeListRowProps) {
  return folded(props.item) ? <FoldedListRow item={props.item} choice={props.choice} reveal={props.reveal} /> : <SingleChangeListRow {...props} />;
}

/** What a row says about its state: a dot and a word on every row, Done and Needs you among them, so no state is read from the
 * group the row sits in. */
function statusOf(item: S["ChangeItem"], gated: boolean, t: T): { tone: PillTone; word: string } {
  return { tone: waitsForYou(item) ? TONE.needs_you : TONE[item.state], word: t(stateWord(item, gated)) };
}

function SingleChangeListRow(props: ChangeListRowProps) {
  const { t } = useWords();
  const { item, choice } = props;
  const ref = useRef<HTMLLIElement>(null);
  const { gated, cs, title, primary, menu, undoAllDialog, canSendBack } = useChangeActions(item, {
    onOpenGuide: props.onOpenGuide,
    startSendBack: () => props.onWant("sendback"),
    startChoosing: () => props.onWant("choose"),
  });
  const sub = useChangeSub(item);
  // A title written "Kind from Sender · Subject" leads with what is distinct, the subject; the kind and the sender go to the meta.
  const { subject, lead } = leadWithSubject(title, withTopicJoin(t));
  // Under one side's filter, a change on no side says so, so it is never read as that side's.
  const everySide = useEverySide(item.project);
  const base = [lead ? `${lead} · ${sub}` : sub, everySide ? t("queue.every_side") : ""].filter(Boolean).join(" · ");
  const subLine = props.accounts && props.accounts.length > 1 ? `${base} · ${t("changes.twin", { accounts: props.accounts.join(", ") })}` : base;
  useEffect(() => {
    if (props.reveal) showRow(ref.current);
  }, [props.reveal]);
  useRowKeys(ref, {
    toggle: () => choice.enter(item.id),
    send_back: canSendBack ? () => props.onWant("sendback") : undefined,
  });
  return (
    <ExpandableRow
      ref={ref}
      aria-labelledby={`t-${item.id}`}
      data-changeset={cs?.id}
      {...choice.rowProps(item.id)}
      lead={kindIcon(item.title?.kind) ? <Icon name={kindIcon(item.title?.kind)!} size={18} /> : undefined}
      title={subject}
      clamp={subject}
      titleId={`t-${item.id}`}
      meta={withStatus(
        statusOf(item, gated, t),
        props.count > 1 ? (
          <>
            <strong>×{props.count}</strong> · {subLine}
          </>
        ) : (
          subLine
        ),
      )}
      expand={{ expanded: choice.chosen === item.id, inert: choice.chosen === item.id, onToggle: () => choice.choose(item.id) }}
      menu={
        <>
          {/* The chosen change's detail beside the list holds the same actions in its own menu, so its row draws no second one. */}
          {!props.paneBeside && <RowMenu label={title} actions={historyMenu(primary, menu)} />}
          {undoAllDialog}
        </>
      }
    >
      <OnTheRow item={item} />
    </ExpandableRow>
  );
}

/** What the wording puts between a title's head and its topic ("Email from Pat · Question"). */
function withTopicJoin(t: T): string {
  const filled = t("queue.title.with_topic", { head: "\u0000", topic: "\u0001" });
  return filled.slice(filled.indexOf("\u0000") + 1, filled.indexOf("\u0001"));
}

/** A title written "Head · Topic" split into its topic and its head; a title with no topic is all subject. */
export function leadWithSubject(title: string, join: string): { subject: string; lead: string | null } {
  const at = join ? title.indexOf(join) : -1;
  if (at <= 0 || at + join.length >= title.length) return { subject: title, lead: null };
  return { subject: title.slice(at + join.length), lead: title.slice(0, at) };
}

/** What the list row keeps in view without the change being chosen: what is being learned from it, and the drafts and files
 * it made. */
function OnTheRow(props: { item: S["ChangeItem"] }) {
  const { item } = props;
  const cs = item.changeset;
  return (
    <>
      <div className="learned-inset">
        <LearnedLines changesets={[cs?.id, item.redoes]} />
      </div>
      {cs && (cs.made ?? []).length > 0 && <MadeLinks made={cs.made ?? []} />}
    </>
  );
}

/** One change in full: what the assistant did, nested, with the buttons for it. `open` shows it expanded from the start (the
 * Today inspector), `sendBack` starts with the note to send it back with, and `pane` is the detail beside the list, where the
 * title is the pane's own heading and `want` is what the list row asked to have opened. */
export function ChangeRow(props: {
  item: S["ChangeItem"];
  reveal: number;
  onOpenGuide?: (step: string) => void;
  open?: boolean;
  sendBack?: boolean;
  pane?: boolean;
  /** What changed's own detail: the history, with every choice in the menu and no button, except for what waits for the person (Today's inspector has them all). */
  history?: boolean;
  want?: ChangeWant | null;
}) {
  const { t, tn } = useWords();
  const spentLine = useSpent();
  const { item } = props;
  // The row says what was done in a line from the list's own items; each item in full is read when the change is open.
  const light = item.changeset;
  // In the detail beside the list, a change that waits for the person is decided where it is read: its buttons are the ones its
  // line on Today has, so nothing sends the person to another screen to act. Everything else stays the history.
  const decidesHere = !!props.pane && (item.state === "needs_you" || !!light?.ops.some((o) => o.status === "held" || (o.ask && o.ask.status === "open")));
  const history = !!props.history && !decidesHere;
  // Every row that holds a question for the person starts open, whatever state its request is in, so none sits closed.
  const asks = !!light?.ops.some((o) => o.ask?.status === "open");
  const gated = waitsForGo(item);
  const [open, setOpen] = useState(!!props.open || !!props.pane || !!props.sendBack || !!props.want || asks || item.state === "review" || (item.state === "needs_you" && !gated));
  const details = useChangeDetails(item, open);
  const cs = details.item?.changeset;
  const [sendingBack, setSendingBack] = useState(!!props.sendBack || props.want?.what === "sendback");
  const [choosing, setChoosing] = useState(props.want?.what === "choose");
  const ref = useRef<HTMLLIElement>(null);
  const { title, primary, menu, undoAllDialog, canSendBack } = useChangeActions(item, {
    onOpenGuide: props.onOpenGuide,
    startSendBack: () => {
      setOpen(true);
      setSendingBack(true);
    },
    startChoosing: () => {
      setOpen(true);
      setChoosing(true);
    },
  });
  const sub = useChangeSub(item);
  useEffect(() => {
    if (!props.reveal) return;
    setOpen(true);
    showRow(ref.current);
  }, [props.reveal]);
  // What the list row asked for (its menu's Send back, or Send to another account) opens here, in the detail.
  const wantedN = props.want?.n;
  useEffect(() => {
    if (!props.want) return;
    setOpen(true);
    if (props.want.what === "sendback") setSendingBack(true);
    else setChoosing(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wantedN]);

  useRowKeys(ref, {
    toggle: props.pane ? undefined : () => setOpen((v) => !v),
    primary: history ? undefined : primary?.run,
    send_back: canSendBack ? () => {
      setOpen(true);
      setSendingBack(true);
    } : undefined,
  });

  const actions = (
    <Actions>
      {primary && !history && (
        <Button variant="primary" onClick={primary.run}>
          {primary.label}
        </Button>
      )}
      <RowMenu label={title} actions={history ? historyMenu(primary, menu) : menu} />
      {undoAllDialog}
    </Actions>
  );
  const status = statusOf(item, gated, t);
  const secondOpinion = light?.second_opinion ? <span className="second-opinion">{t(`changes.second.${light.second_opinion}`)}</span> : null;
  // The assistant's own sentence leads the card, and the list of what it did folds behind it until opened; a change that
  // holds a question or a held item, or was opened to be sent back, shows the list at once.
  // Until the details are in, the change's items are only what its row names, so none of them is drawn as if it were read.
  const full = !details.pending && !details.failed;
  // A sentence the row's own title already says is not said again under "You" or as "Your note".
  const said = (words: string) => !!words && saidAlready(words, title);
  const account = full && cs && cs.ops.length > 0 && !said(cs.summary) ? cs.summary.trim() : "";
  const foldOpen = !!props.sendBack || !!props.want || asks || !!light?.ops.some((o) => o.status === "held");
  const list = full && cs && cs.ops.length > 0 && (
            <ItemList pane={props.pane} aria-label={tn(item.own ? "changes.did_own" : "changes.did", cs.ops.length)}>
              {(cs.groups ?? []).map((group) => (
                <GroupRow key={`g-${group.id}`} group={group} cs={cs} history={history} />
              ))}
              {cs.ops
                .filter((op) => !op.answer_group)
                .map((op) =>
                  op.op === "project.add" && op.status === "held" && !history ? (
                    <ProjectProposalRow key={op.index} op={op} changeset={cs.id} />
                  ) : (
                    <OpRow key={op.index} op={op} cs={cs} source={item.source} history={history} />
                  ),
                )}
            </ItemList>
  );
  const opened = (
    <>
          {full && cs && cs.ops.length > 0 && account && <AssistantAccount summary={account} named={cs.named} words={cs.trust === "untrusted" ? (cs.words ?? "outside") : "own"} you={item.own === true} typed={["note", "question", "answer"].includes(item.title?.kind ?? "")} />}
          {/* The first line of why it stopped is on the row's own line under the title; the card's body holds only what follows it (the detail pane has no such line, so it holds the whole), so no sentence is said twice in one card. */}
          {item.waiting && item.state !== "review" && (props.pane ? item.waiting : restOf(item.waiting)) && <p data-waiting-reason="">{props.pane ? item.waiting : restOf(item.waiting)}</p>}
          {item.unread_parts?.map((part, n) => (
            <p key={n} className="hint" data-unread-part="">
              {part.line}
            </p>
          ))}
          {item.note?.trim() && item.title?.kind !== "screen" && !said(item.note) && (
            <div className="your-note">
              <span className="what">{item.title?.kind === "answer" || isQuestion(item) ? t(`queue.title.${item.title!.kind}`) : t("changes.your_note")}</span>
              <p>{item.note}</p>
            </div>
          )}
          {(item.state === "review" || item.state === "done") && spentLine(item.spent_usd, item.range_usd, item.maybe_charged_usd) && (
            <p className="hint">{spentLine(item.spent_usd, item.range_usd, item.maybe_charged_usd)}</p>
          )}
          <StoppedRounds item={item} />
          {props.pane && <MadeLinks made={(light?.made ?? []).filter(isWritten)} />}
          {details.pending && <Skeleton />}
          {details.failed && <p className="hint">{t("queue.detail.gone")}</p>}
          {full && cs && <Because cs={cs} />}
          {full && cs && cs.ops.length === 0 && <p className="hint">{t("changes.nothing_done")}</p>}
          {full && cs && !history && cs.ops.filter((o) => o.status === "held").length > 1 && <ReleaseAll cs={cs} />}
          {full && cs && cs.ops.length > 0 && (account && !foldOpen && !item.own ? <Fold label={t("changes.account.fold", { n: cs.ops.length })}>{list}</Fold> : list)}
          {sendingBack && cs && <SendBackForm cs={cs.id} onDone={() => setSendingBack(false)} />}
          {choosing && <AccountChooser request={item.id} onDone={() => setChoosing(false)} />}
    </>
  );
  if (props.pane) {
    return (
      <DetailItem data-row="" tabIndex={-1} ref={ref} data-changeset={cs?.id}>
        <DetailTop
          state={
            <>
              <StateMark tone={toneOfPill(status.tone)} quiet>
                {status.word}
              </StateMark>
              <span>{sub}</span>
            </>
          }
          actions={actions}
        />
        {secondOpinion && <p className="hint">{secondOpinion}</p>}
        {open && <RowBody pane id={`b-${item.id}`}>{opened}</RowBody>}
      </DetailItem>
    );
  }
  return (
    <ExpandableRow
      ref={ref}
      aria-labelledby={`t-${item.id}`}
      data-changeset={cs?.id}
      title={title}
      titleId={`t-${item.id}`}
      metaLines={[withStatus(status, sub), secondOpinion]}
      expand={{ expanded: open, controls: `b-${item.id}`, onToggle: () => setOpen(!open) }}
      primary={
        primary && !history ? (
          <Button variant="primary" onClick={primary.run}>
            {primary.label}
          </Button>
        ) : undefined
      }
      menu={
        <>
          <RowMenu label={title} actions={history ? historyMenu(primary, menu) : menu} />
          {undoAllDialog}
        </>
      }
    >
      <OnTheRow item={item} />
      {open && <RowBody id={`b-${item.id}`}>{opened}</RowBody>}
    </ExpandableRow>
  );
}

/** The assistant's own sentence about a change: what it did and what it could not confirm, said as its words under its name,
 * and marked with whose words the input held when they weren't the person's own. */
function AssistantAccount(props: { summary: string; named?: S["SaidRecordView"][]; words: S["ChangesetView"]["words"]; you?: boolean; typed?: boolean }) {
  const { t } = useWords();
  const mark = props.words === "outside" && props.typed ? t("source.beside_mail") : whoseWords(props.words, t);
  return (
    <div className="assistant-account" data-assistant-account="">
      <span className="what">
        {t(props.you ? "changes.account.you" : "changes.account.by")}
        {mark && <span className="tag">{mark}</span>}
      </span>
      <p><SaidRecords text={props.summary} named={props.named} /></p>
    </div>
  );
}

/** What follows the first line of a text, or nothing when it is one line. */
/** Behind Details on a request with return rounds (stopped or ended well): why each round was sent back or refused, in plain words, and the assistant's last answer,
 * both as plain text (never as markup). */
function StoppedRounds(props: { item: S["ChangeItem"] }) {
  const { t, tn } = useWords();
  const { item } = props;
  const rounds = item.stopped_rounds ?? [];
  if (!rounds.length && !item.stopped_answer) return null;
  const tries = new Set(rounds.map((r) => r.attempt)).size;
  // A request that ended well says how many rounds it took; a stopped one says why each was turned down.
  const endedWell = item.state !== "needs_you" && item.state !== "failed";
  // Those words are written for the assistant, so on a request that ended well they stand behind their own name.
  const why = (
    <ul>
      {rounds.map((r) => (
        <li key={`${r.attempt}-${r.round}`}>
          <strong>{tries > 1 ? t("changes.stopped.try_round", { attempt: r.attempt, round: r.round }) : t("changes.stopped.round", { round: r.round })}</strong>{" "}
          {r.reasons.join(" ")}
        </li>
      ))}
    </ul>
  );
  return (
    <div data-stopped-rounds="">
      {rounds.length > 0 && (
        <>
          <p className="hint">{endedWell ? tn("changes.rounds.count", rounds.length) : t("changes.stopped.rounds")}</p>
          {endedWell ? <Fold label={t("changes.rounds.why")}>{why}</Fold> : why}
        </>
      )}
      {item.stopped_answer && (
        <Fold label={t("changes.stopped.answer")}>
          <pre data-stopped-answer="" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{item.stopped_answer}</pre>
        </Fold>
      )}
    </div>
  );
}

function restOf(text: string | null): string {
  return (text ?? "").split("\n").filter((l) => l.trim()).slice(1).join("\n");
}

function firstLine(text: string | null): string {
  return (text ?? "").split("\n").find((l) => l.trim())?.trim() ?? "";
}

/** The drafts, files and drafted replies a change made, one link each, shown without opening the change's details. A draft opens
 * on the record it is for, where it waits for review; a file opens in the files list; a reply has a button to the to-do it is on, a message to where it waits to go out. */
function MadeLinks(props: { made: S["MadeView"][] }) {
  const replies = props.made.filter(isWritten);
  const others = props.made.filter((m) => !isWritten(m));
  return (
    <>
      {replies.length > 0 && <Written made={replies} />}
      {others.length > 0 && <Others made={others} />}
    </>
  );
}

/** Words drafted for the person to send: a reply, or a message to somebody. */
const isWritten = (m: S["MadeView"]) => m.kind === "reply" || m.kind === "message";

function Written(props: { made: S["MadeView"][] }) {
  const { t } = useWords();
  return (
    <Actions>
      {props.made.map((m) =>
        m.kind === "message" ? (
          <Button key={m.id} size="sm" onClick={() => showInOutgoing(m.id)} aria-label={t("changes.made.message_named", { label: m.label })}>
            {t("changes.made.message")}
          </Button>
        ) : (
          <ButtonLink key={m.id} size="sm" href={viewHref(recordView(m.record.kind, m.record.id))} aria-label={t("changes.made.reply_named", { label: m.label })}>
            {t("changes.made.reply")}
          </ButtonLink>
        ),
      )}
    </Actions>
  );
}

function Others(props: { made: S["MadeView"][] }) {
  const { t } = useWords();
  return (
    <ul className="made plain-list" aria-label={t("changes.made")}>
      {props.made.map((m) => (
        <li key={`${m.kind}-${m.id}`}>
          <span className="what">{t("changes.made")}</span>{" "}
          <a href={viewHref(m.kind === "file" ? "records/files" : recordView(m.record.kind, m.record.id))}>
            {t(`changes.made.${m.kind}`, { label: m.label })}
          </a>
        </li>
      ))}
    </ul>
  );
}

type T = (key: string, vars?: Record<string, string | number>) => string;
type TN = (key: string, n: number, vars?: Record<string, string | number>) => string;

// What each kind of op did, in the words the screens use for it (the same grouping Today's review lines use).
const DID: Record<string, string> = {
  "action.add": "actions_added",
  "action.close": "actions_closed",
  "question.add": "questions",
  note: "notes",
  fact: "recorded",
  "event.add": "recorded",
  "event.set": "recorded",
  "event.cancel": "recorded",
  "series.add": "recorded",
  "series.link": "recorded",
  "agenda.add": "recorded",
  "record.set": "recorded",
  "record.log": "recorded",
  "person.add": "people",
  "person.keep_offer": "people",
  "person.same": "people",
  "area.reader": "projects",
  "project.add": "projects",
  "text.draft": "drafts",
  "report.draft": "drafts",
  "text.propose": "drafts",
};
/** The group an op counts in. A question for someone else that hasn't gone out was only written: it is never counted as asked. */
const didGroup = (op: S["OpView"]): string | undefined => (op.op === "question.add" && op.meta.unsent ? `questions_${op.meta.unsent}` : DID[op.op]);
const DID_ORDER = ["actions_added", "actions_closed", "questions", "questions_waits", "questions_never", "notes", "recorded", "people", "projects", "drafts"];

/** The step that made the thing a reminder is for, when `op` only sets that thing's reminder and the same change made it: the two
 * are then one thing said once, with its reminder. Null for any other step. */
export function remindsAbout(op: S["OpView"], ops: S["OpView"][]): S["OpView"] | null {
  if (op.op !== "record.set" || op.meta.field !== "remind_at" || !op.meta.value || !op.record) return null;
  return ops.find((o) => o !== op && o.op !== "record.set" && o.record?.kind === op.record?.kind && o.record?.id === op.record?.id) ?? null;
}

/** What the changes did, said as what they were: "Added 3 to-dos, Filed 1 note". Ops of a kind with no words here are
 * counted as "did N things", so nothing is left out. */
function didText(ops: S["OpView"][], t: T, tn: TN, own = false): string {
  const counts = new Map<string, number>();
  let other = 0;
  for (const op of ops) {
    if (remindsAbout(op, ops)) continue;
    // A question that waits for the person's yes was never put to anyone.
    if (op.op === "question.add" && op.status === "held") continue;
    const group = didGroup(op);
    if (group) counts.set(group, (counts.get(group) ?? 0) + 1);
    else other += 1;
  }
  const said = DID_ORDER.filter((g) => counts.has(g)).map((g) => tn(`changes.did_what.${g}`, counts.get(g)!));
  if (other) said.push(tn(own ? "changes.did_own" : "changes.did", other));
  return said.length ? said.join(t("changes.did_what.join")) : t("changes.did_nothing");
}

/** The most things a change names one by one: more than this and the line counts them by kind. */
const NAMED_MOST = 4;

/** A small change said by name: each thing by its kind and title ("Added to-do “Send the proof”"), and the one that waits for the
 * person by its title, so the line never hides which. A reminder is said once, after the thing it is for. Null when it has more than a few things, or one with no words of its own. */
function namedText(ops: S["OpView"][], t: T, tn: TN): { did: string; held: string } | null {
  const things = ops.filter((o) => !remindsAbout(o, ops));
  if (things.length === 0 || things.length > NAMED_MOST || things.some((o) => !DID[o.op] || !o.title.trim())) return null;
  const reminder = (o: S["OpView"]) => {
    const set = ops.find((r) => remindsAbout(r, ops) === o);
    return set ? t(opWaits(set) ? "changes.named.reminder_waits" : "changes.named.reminder", { when: monthDay(String(set.meta.value)) }) : "";
  };
  const did = things.filter((o) => !opWaits(o)).flatMap((o) => [t(`changes.named.${didGroup(o)}`, { title: firstLine(o.title) }), reminder(o)].filter(Boolean));
  const held = things.filter(opWaits);
  return {
    did: did.join(t("changes.did_what.join")),
    held: held.length === 1 ? t("changes.named.held", { title: firstLine(held[0].title) }) : held.length > 1 ? tn("changes.held", held.length) : "",
  };
}

/** The steps the row's line speaks of: a question that is over changed nothing, so it is never told as done (someone who was not
 * added isn't "Added 1 person"), and a step taken back isn't either while others of the change stand. */
function toldSteps(ops: S["OpView"][]): S["OpView"][] {
  const real = ops.filter((o) => opWaits(o) || !(o.status === "undone" && o.lapsed));
  const standing = real.filter((o) => opWaits(o) || o.status !== "undone");
  return standing.length ? standing : real;
}

/** The row's second line; files handed in with it that couldn't be read are counted at its end (each is named, with why, in the row). */
function subLine(item: S["ChangeItem"], t: T, tn: TN): string {
  const unread = item.unread_parts?.length ?? 0;
  return resultLine(item, t, tn) + (unread ? ` · ${tn("changes.sub.unread", unread)}` : "");
}

function resultLine(item: S["ChangeItem"], t: T, tn: TN): string {
  const when = dayAndTime(item.created_at);
  const key = (name: string) => `changes.sub.${name}${isQuestion(item) ? ".question" : ""}`;
  if (item.state === "queued" || item.state === "running") return t(key("waiting"), { when });
  if (item.dismissed) return t(wasAnswered(item) ? "changes.sub.answered.question" : key("dismissed"), { when });
  if (item.state === "needs_you" || item.state === "failed") return item.waiting ? t(key("stopped_why"), { when, why: firstLine(item.waiting) }) : t(key("stopped"), { when });
  const ops = toldSteps(item.changeset?.ops ?? []);
  const held = ops.filter(opWaits).length;
  const refused = ops.filter((o) => o.status === "refused").length;
  const applied = ops.filter((o) => o.status === "applied").length;
  // Every item refused: it says so. Some done and some not: it says how many of each.
  if (refused && refused === ops.length) return t("changes.sub.not_done", { not_done: tn("changes.group.refused", refused), when });
  if (refused && applied) return t("changes.sub.mixed", { done: tn("changes.group.applied", applied), not_done: tn("changes.group.refused", refused), when });
  const named = !item.own && applied + held === ops.length ? namedText(ops, t, tn) : null;
  if (named) return [named.did, named.held].filter(Boolean).join(t("changes.did_what.join")) + ` · ${when}`;
  const did = ops.length ? didText(ops, t, tn, !!item.own) : t("changes.did_nothing");
  return held ? t("changes.sub.held", { did, held: tn("changes.held", held), when }) : t("changes.sub.did", { did, when });
}

function undoMessage(report: S["UndoReport"], t: T, tn: TN): string {
  const restored = report.restored.length;
  const skipped = report.skipped.length;
  if (!restored && !skipped) return t("toast.nothing_undone");
  return skipped ? t("toast.undo_partial", { skipped: tn("toast.skipped", skipped) }) : t("toast.undone_items");
}

const OP_PILL: Record<S["OpView"]["status"], "warn" | "danger" | "neutral" | null> = {
  applied: null,
  held: "warn",
  refused: "danger",
  undone: "neutral",
};

/** The kinds of item a review card's row can be changed as (the kinds the change route takes). */
const CHANGEABLE: ChangeKind[] = ["action", "question", "decision", "event", "fact"];

/** The kinds of record a change's row can link to, as the matter it is about. */
const MATTER = new Set(["action", "question", "project", "person", "fact", "event", "note"]);

/** A value as the words it is read in: a list joins, a day reads as a day. */
export function valueText(value: unknown): string {
  if (Array.isArray(value)) return value.map(valueText).filter(Boolean).join(", ");
  // A structured value has no words of its own: it is never turned into text.
  if (value !== null && typeof value === "object") return "";
  return value === null || value === undefined ? "" : spoken(value);
}

/** What the field an op changed held before and holds now, when the ledger kept a previous value. */
function beforeAndNow(op: S["OpView"]): { before: string; now: string } | null {
  const m = op.meta;
  if (m.before === null || m.before === undefined) return null;
  const before = valueText(m.before);
  const now = valueText(m.after ?? m.value);
  // Nothing readable on either side (a setting, not words): no Before and Now.
  return before || now ? { before, now } : null;
}

/** The ops about a promise: the row shows why it exists and how it ended, beside the words the op rests on. */
const PROMISE_OPS = new Set(["action.add", "action.close", "action.drop", "action.move", "action.part", "action.news"]);

/** What a list of single steps shows on each beside what it did: its own way back as a button in view (`back`; Undo unless the
 * list names another), and how it ended when it is not simply done (`ended`). */
export interface StepEnd {
  back?: { label: string; named: string; run: () => void };
  ended?: React.ReactNode;
}

/** One thing the assistant did. In the history (`history`) the row has no button and Undo is in its menu; a held item is not
 * history, it is decided in its row with the answers its line on Today has. With `step` its way back is a button on the row. */
export function OpRow(props: { op: S["OpView"]; cs: S["ChangesetView"]; source: string | null; history?: boolean; step?: StepEnd }) {
  const { t, tn, has } = useWords();
  const act = useAct();
  const { op, cs, history } = props;
  const ref = useRef<HTMLLIElement>(null);
  const [showSource, setShowSource] = useState(false);
  const ask = op.ask && op.ask.status === "open" ? op.ask : null;
  const needsOwner = op.meta.action_status === "held";
  // A step closed with no answer of its own stays in the change it came from, with what it asks and a way to ask it.
  const lapsed = op.status === "undone" && !!op.lapsed;
  const pillKey = needsOwner && ask ? "owner" : op.status;
  const pill = needsOwner && ask ? "warn" : OP_PILL[op.status];

  const release = () =>
    act(
      () => api.release(cs.id, op.index),
      () => ({ message: t("toast.released"), undo: () => api.undo(cs.id, [op.index]) }),
    );
  const undoThis = () =>
    act(
      () => api.undo(cs.id, [op.index]),
      (report) => ({ message: undoMessage(report, t, tn) }),
    );
  // The button a step was undone with goes with it, so the cursor stays on the step and never falls to the page.
  const undoStep = async () => {
    const pressed = document.activeElement;
    if ((await undoThis()) && (document.activeElement === pressed || document.activeElement === document.body)) ref.current?.focus();
  };
  // A held change the line on Today asks as a question has the same two answers here, in the same words.
  const heldWords = useHeldAnswers(cs.id, op.index, op.status === "held" && !ask ? op.held : null, () => ref.current?.focus());
  const told = op.held ? heldTold(op.held, t) : "";

  // Each item the assistant made can be changed on its own, without sending the others back.
  const changeKind = op.record && CHANGEABLE.includes(op.record.kind as ChangeKind) ? (op.record.kind as ChangeKind) : null;
  const [undoOptionsOpen, setUndoOptionsOpen] = useState(false);
  // A reminder for a thing the same change made is the reminder alone: the thing's own row, just before it, says what it is for.
  const about = remindsAbout(op, cs.ops);
  const itemWords = shortTitle(op.title, op.meta.due);
  // A to-do's title is shown as it is stored, with only its dates in words: a code in it ("the Q-4 report") is the person's own.
  const aTodo = op.record?.kind === "action" || op.op.startsWith("action.");
  const labelOf = useFieldLabel();
  const beforeNow = beforeAndNow(op);
  // The words a reminder rests on are the thing's own, which its row gives.
  const evidence = about?.evidence && about.evidence.quote === op.evidence?.quote ? null : op.evidence;
  // Correct opens beside the item and the words it rests on, so the person reads what they are correcting as they write.
  const change = useChangeThis(
    { kind: changeKind ?? "action", id: op.record?.id ?? "" },
    () => ref.current?.focus(),
    changeKind
      ? {
          cs: cs.id,
          op: op.index,
          item: itemWords,
          context: (
            <>
              <div className="what">{t("correct.record")}</div>
              <div className="title">{itemWords}</div>
              {beforeNow && <BeforeNow before={beforeNow.before} now={beforeNow.now} />}
              {op.evidence && (
                <div className="because">
                  {t("correct.evidence")}: <q>{op.evidence.quote}</q>
                </div>
              )}
            </>
          ),
          undoOptions: (
            <>
              <Button variant="quiet" aria-expanded={undoOptionsOpen} onClick={() => setUndoOptionsOpen((v) => !v)}>
                {t("correct.undo")}
              </Button>
              {undoOptionsOpen &&
                (op.status === "applied" ? (
                  <Button variant="secondary" onClick={() => void undoThis()}>
                    {t("op.undo_this")}
                  </Button>
                ) : (
                  <span className="hint">{t("correct.undo_none")}</span>
                ))}
            </>
          ),
        }
      : undefined,
  );
  const menu: MenuAction[] = [];
  // In a list of single steps the way back is on the row; what was learned has its own, and Undo stays in its menu.
  const back = props.step && op.status === "applied" ? (props.step.back ?? { label: t("handled.step.undo"), named: t("handled.step.undo_named", { title: about ? t("changes.named.reminder", { when: monthDay(String(op.meta.value)) }) : itemWords }), run: () => void undoStep() }) : null;
  if (op.status === "applied" && !(back && !props.step?.back)) menu.push({ id: "undo", label: t("op.undo_this"), run: () => void undoThis() });
  // Something newer settled it, so a yes could do nothing now.
  if (lapsed && op.lapsed !== "settled" && op.lapsed !== "earlier")
    menu.push({ id: "ask-again", label: t("queue.held.ask_again"), run: () => void act(() => api.undeclineOp(cs.id, op.index), () => ({ message: t("toast.asked_again") })) });
  if (changeKind && op.status === "applied") menu.push(change.entry);
  if (op.evidence && props.source)
    menu.push({ id: "source", label: t(showSource ? "op.hide_source" : "op.show_source"), run: () => setShowSource((v) => !v) });

  if (heldWords && !history) for (const extra of heldWords.menu) menu.push(extra);
  if (heldWords?.reword && !history) menu.push({ id: "reword", ...heldWords.reword });
  if (heldWords?.narrow && !history) menu.push({ id: "narrow", ...heldWords.narrow });
  useRowKeys(ref, { primary: op.status === "held" && !ask && !history ? (heldWords ? heldWords.primary.run : () => void release()) : undefined });

  const factLine = useFactLine();
  const readable = useReadable();
  const { justMe } = useSides();
  const meta = about ? "" : metaLine(op, t, labelOf);
  return (
    <Item row ref={ref}>
      <div>
        {heldWords && told && (
          <div className="reason">
            <strong>{told}</strong>
          </div>
        )}
        <div className="what">
          {about ? t(op.status === "held" ? "op.would.reminder.set" : "op.reminder.set") : opLabel(op, t, has, justMe)}
          {pill && (
            <Pill tone={pill} className="pill-gap">
              {lapsed ? t(op.lapsed === "no_answer" ? "queue.held.lapsed" : `queue.held.${op.lapsed}`) : t(`op.status.${pillKey}`)}
            </Pill>
          )}
        </div>
        <div className="title">{about ? spoken(op.meta.value) : op.op === "fact" ? readable(factLine(op.title, op.meta.said_by, op.meta.said_by_you)) : aTodo ? itemWords : readable(itemWords)}</div>
        {heldWords && op.held && !history && (
          <div className="meta" data-effect="">
            {t("queue.held.yes", { effect: heldEffect(op.held, t, tn) })} {t("queue.held.stays")}
          </div>
        )}
        {heldWords && op.held && ruleWords(op.held) && !history && (
          <DefinitionList>
            <RuleWords rule={ruleWords(op.held)!} />
          </DefinitionList>
        )}
        {meta && <div className="meta">{meta}</div>}
        {op.op === "note" && op.status === "applied" && (
          <div className="meta">
            <a href={viewHref("records/notes")}>{t("notes.see")}</a>
          </div>
        )}
        {op.reason && op.status !== "applied" && <div className="reason">{op.reason}</div>}
        {props.step?.ended && (
          <div className="meta" data-step-ended="">
            {props.step.ended}
          </div>
        )}
        {op.record && op.status !== "undone" && MATTER.has(op.record.kind) && op.op !== "note" && (
          <div className="matter" data-matter="">
            <a href={viewHref(recordView(op.record.kind, op.record.id))}>{t(`changes.matter.${op.record.kind}`)}</a>
          </div>
        )}
      </div>
      <Actions>
        {history ? null : heldWords ? (
          <>
            {heldWords.other && (
              <Button size="sm" variant="quiet" data-key="other" onClick={heldWords.other.run}>
                {heldWords.other.label}
              </Button>
            )}
            <Button variant="primary" onClick={heldWords.primary.run}>
              {heldWords.primary.label}
            </Button>
          </>
        ) : (
          op.status === "held" &&
          !ask && (
            <Button variant="primary" onClick={() => void release()}>
              {t("op.do_anyway")}
            </Button>
          )
        )}
        {back && (
          <Button size="sm" data-key="primary" aria-label={back.named} onClick={back.run}>
            {back.label}
          </Button>
        )}
        {(menu.length > 0 || !props.step) && <RowMenu label={shortTitle(op.title, op.meta.due)} actions={menu} />}
      </Actions>
      {heldWords?.noting && heldWords.other && (
        <div className="full">
          <NoteBox sends={[{ label: heldWords.other.label, run: heldWords.declineWithNote }]} onClose={heldWords.closeNote} />
        </div>
      )}
      {heldWords?.rewording && !history && op.held && (
        <div className="full">
          <RewordRule words={op.held.item} answers={heldWords} />
        </div>
      )}
      {heldWords?.narrowing && !history && (
        <div className="full">
          <NarrowRule back={op.read_back} onSave={heldWords.saveNarrow} onCancel={heldWords.closeNarrow} />
        </div>
      )}
      {op.read_back && op.status !== "undone" && op.status !== "refused" && (
        <div className="full">
          <ReadBack back={op.read_back} asked={!!heldWords && op.held?.ask === "typed_rule" && !history} />
        </div>
      )}
      {beforeNow && op.status !== "refused" && <BeforeNow before={beforeNow.before} now={beforeNow.now} />}
      {evidence && (
        <div className="because">
          {t("op.because")} <q>{evidence.quote}</q>{" "}
          {props.source && (
            <button type="button" aria-expanded={showSource} onClick={() => setShowSource(!showSource)}>
              {t(showSource ? "op.hide_source" : "op.show_source")}
            </button>
          )}
        </div>
      )}
      {showSource && op.evidence && props.source && <SourceReader id={props.source} quote={op.evidence.quote} />}
      {op.record?.kind === "action" && PROMISE_OPS.has(op.op) && op.status !== "undone" && (
        <div className="full">
          <PromiseWhy action={op.record.id} quiet omitQuote line />
        </div>
      )}
      {changeKind && change.form}
      {ask && !history && (
        <div className="full">
          <AskChooser ask={ask} fold={{ changeset: cs.id, index: op.index }} />
        </div>
      )}
    </Item>
  );
}

/** What a Keep, a Drop or a Release all left alone, said as one toast: the ops that wait on the person's own choice, or whose
 * Undo would overwrite a later change. */
function leftMessage(done: S["AnswerGroupDone"], done_key: string, t: T, tn: TN): string {
  return done.skipped.length
    ? t("toast.group_partial", { skipped: tn("toast.skipped", done.skipped.length) })
    : t(done_key);
}

/** One row for a group of an answer the task kind grouped: what it is, how its ops stand, Keep for all of them (while some
 * wait) and Drop for all of them in the menu. */
function GroupRow(props: { group: S["AnswerGroupView"]; cs: S["ChangesetView"]; history?: boolean }) {
  const { t, tn } = useWords();
  const act = useAct();
  const { group, cs } = props;
  const ref = useRef<HTMLLIElement>(null);
  const counts = [
    group.applied ? tn("changes.group.applied", group.applied) : "",
    group.held ? tn("changes.held", group.held) : "",
    group.undone ? tn("changes.group.undone", group.undone) : "",
    group.refused ? tn("changes.group.refused", group.refused) : "",
  ].filter(Boolean);
  const keep = () =>
    act(
      () => api.keepGroup(cs.id, group.id),
      (done) => ({
        message: leftMessage(done, "toast.group_kept", t, tn),
        undo: done.released.length ? () => api.undo(cs.id, done.released) : undefined,
      }),
    );
  const drop = () =>
    act(
      () => api.dropGroup(cs.id, group.id),
      (done) => ({ message: leftMessage(done, "toast.group_dropped", t, tn) }),
    );
  const menu: MenuAction[] = [];
  if (group.applied || group.held) menu.push({ id: "drop", danger: true, label: t("changes.group.drop"), run: () => void drop() });
  useRowKeys(ref, { primary: group.held && !props.history ? () => void keep() : undefined });
  return (
    <Item row ref={ref}>
      <div>
        <div className="title">{group.label}</div>
        <div className="meta">{counts.join(" · ")}</div>
      </div>
      <Actions>
        {group.held > 0 && !props.history && (
          <Button variant="primary" onClick={() => void keep()}>
            {tn("changes.group.keep", group.held)}
          </Button>
        )}
        <RowMenu label={group.label} actions={menu} />
      </Actions>
    </Item>
  );
}

/** Release every held change of one answer together, with one Undo. */
function ReleaseAll(props: { cs: S["ChangesetView"] }) {
  const { t, tn } = useWords();
  const act = useAct();
  const { cs } = props;
  return (
    <Actions align="end">
      <Button
        onClick={() =>
          void act(
            () => api.releaseAll(cs.id),
            (done) => ({
              message: leftMessage(done, "toast.released_all", t, tn),
              undo: done.released.length ? () => api.undo(cs.id, done.released) : undefined,
            }),
          )
        }
      >
        {t("changes.release_all")}
      </Button>
    </Actions>
  );
}

/** What the assistant did, in words; a filed note also says where it went. */
export function opLabel(op: S["OpView"], t: T, has: (key: string) => boolean, alone = false): string {
  // Before it is decided an op is only what would happen ("Would close a to-do"); done is said once it is.
  const word = op.status === "held" && has(`op.would.${op.op}`) ? "op.would" : "op";
  if (op.op === "note") {
    if (op.meta.project) return t(`${word}.note.under`, { project: op.meta.project });
    // With nothing beside Personal, "not in a project" says nothing: a note is simply filed in Personal.
    return op.meta.side_name ? t(`${word}.note.${alone ? "in_personal" : "in_side"}`, { side: op.meta.side_name }) : t(`${word}.note.none`);
  }
  // An entry of what was learned that the person brought back into use says so; any other edit says what it changed on its row.
  if (op.op === "record.edit" && op.meta.edited?.includes("kept_at")) return t("changes.record_edit_used");
  if (op.op === "question.add" && op.meta.unsent && word === "op") return t("op.question.add.unsent");
  // A look at who the person deals with that added nobody asks about whoever may be someone on file.
  if (op.op === "person.offer" && word === "op" && !op.record) return t("changed.person_offer.asked");
  return t(`${word}.${op.op}`);
}

function metaLine(op: S["OpView"], t: T, labelOf: (name: string) => string): string {
  const bits: string[] = [];
  const m = op.meta;
  if (m.owners?.length) bits.push(m.owners.join(", "));
  if (m.to_send) bits.push(t("action.to_send"));
  if (m.to) bits.push(t("op.meta.to", { name: m.to }));
  // A question that would only be made once the person says yes has nothing to send yet.
  if (m.unsent && op.status !== "held") bits.push(t(`op.meta.unsent.${m.unsent}`));
  if (m.due) bits.push(t("op.meta.due", { date: day(m.due) }));
  // A project shows only when the item has one: no chip says "not in a project".
  if (op.op !== "note" && m.project) bits.push(m.project);
  if (m.field) bits.push(t("op.meta.set", { field: labelOf(m.field), value: spoken(m.value) }));
  // The fields of a person's own edit, by their labels (one brought back into use says itself in its row's heading and lists none).
  if (op.op === "record.edit" && m.edited?.length && !m.edited.includes("kept_at")) bits.push(t("op.meta.edited", { fields: m.edited.map(labelOf).join(", ") }));
  if (m.said_by && m.as_of) bits.push(day(m.as_of));
  if (m.role) bits.push(t("op.meta.role", { role: t(`role.${m.role}`) }));
  if (m.stance) bits.push(t("op.meta.stance", { stance: t(`stance.${m.stance}`) }));
  return bits.join(" · ");
}

/** `op` and `item` make it a note about one item of the change: only that item is undone, and the box names it. */
export function SendBackForm(props: { cs: string; onDone: (sent?: boolean) => void; op?: number; item?: string; estimate?: string | null }) {
  const { t } = useWords();
  const act = useAct();
  // A note being written is kept outside this form (`correction-draft`), so redrawing the screen under it never loses it.
  const kept = draftKey(props.cs, props.op);
  const [note, setNoteState] = useState(() => getDraft(kept)?.note ?? "");
  const setNote = (text: string) => {
    setNoteState(text);
    setDraft(kept, { ...(getDraft(kept) ?? { cs: props.cs, op: props.op, item: props.item ?? "" }), note: text, marks: undefined });
  };
  // Starting again from nothing is the usual choice; keeping what it did and changing it from there is the other.
  const [undoFirst, setUndoFirst] = useState(true);
  const area = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (!getDraft(kept)) setDraft(kept, { cs: props.cs, op: props.op, item: props.item ?? "", note: "" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kept]);
  // Inside a review's own scroll area the field takes the cursor without moving what the person is reading.
  useEffect(() => area.current?.focus({ preventScroll: !!area.current.closest("[data-review-scroll]") }), []);
  return (
    <form
      className="sendback"
      onSubmit={(e) => {
        e.preventDefault();
        void act(
          () => api.sendBack(props.cs, note, undoFirst, props.op === undefined ? undefined : [props.op]),
          // One receipt, naming what the assistant will revisit.
          () => ({ message: props.item ? t("toast.sent_back_item", { item: props.item.replace(/[.!?]+$/, "") }) : t("toast.sent_back") }),
        ).then((done) => {
          if (done) {
            clearDraft(kept);
            props.onDone(true);
          } else props.onDone();
        });
      }}
    >
      <label className="hint" htmlFor={`sb-${props.cs}-${props.op ?? "all"}`}>
        {props.item ? t("changes.send_back_label_item", { item: props.item.replace(/[.!?]+$/, "") }) : t("changes.send_back_label")}
      </label>
      <textarea id={`sb-${props.cs}-${props.op ?? "all"}`} ref={area} value={note} onChange={(e) => setNote(e.target.value)} required />
      {props.op !== undefined && (
        <p className="hint">
          <span>{t("changes.send_back_item_redo")}</span>
          {props.estimate && <span> · {props.estimate}</span>}
        </p>
      )}
      {props.op === undefined && <p className="hint">{t("changes.send_back_whole_redo")}</p>}
      {props.op === undefined && (
        <label className="check-line">
          <input type="checkbox" checked={undoFirst} onChange={(e) => setUndoFirst(e.target.checked)} />
          {t("changes.send_back_undo")}
        </label>
      )}
      <Actions align="end">
        <Button
          variant="quiet"
          onClick={() => {
            clearDraft(kept);
            props.onDone();
          }}
        >
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={!note.trim()} reason={t("changes.send_back_needs_note")}>
          {t("changes.send_back_go")}
        </Button>
      </Actions>
    </form>
  );
}

/** Where a request that an account declined can go instead: the other accounts that may take its material. */
function AccountChooser(props: { request: string; onDone: () => void }) {
  const { t } = useWords();
  const act = useAct();
  const accounts = useQuery({
    queryKey: ["request-accounts", props.request],
    queryFn: () => api.requestAccounts(props.request),
    gcTime: 0,
  });
  const box = useRef<HTMLDivElement>(null);
  const ready = !accounts.isPending;
  useEffect(() => {
    if (ready) box.current?.querySelector<HTMLElement>("button")?.focus();
  }, [ready]);
  const choose = (account: S["AccountChoice"]) =>
    void act(
      () => api.retry(props.request, account.use),
      () => ({ message: t("toast.sent_other", { account: account.label }) }),
    ).then((done) => {
      if (done) props.onDone();
    });
  const list = accounts.data ?? [];
  return (
    <div className="sendback" role="group" aria-labelledby={`ac-${props.request}`} ref={box}>
      <p className="hint" id={`ac-${props.request}`}>
        {t(ready && list.length === 0 ? "changes.no_accounts" : "changes.choose_account")}
      </p>
      {accounts.isPending && <Skeleton rows={1} />}
      {accounts.isError && <p className="problem-note">{t("changes.accounts_failed")}</p>}
      {list.length > 0 && (
        <ul className="plain-list account-list">
          {list.map((a) => (
            <li key={a.use}>
              <Button onClick={() => choose(a)}>
                {a.label}
              </Button>
            </li>
          ))}
        </ul>
      )}
      <Actions align="end">
        <Button variant="quiet" onClick={props.onDone}>
          {t("action.cancel")}
        </Button>
      </Actions>
    </div>
  );
}
