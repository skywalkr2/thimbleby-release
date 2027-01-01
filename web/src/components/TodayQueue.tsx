// Today's queue (design 7.7): one ranked list of lines, each starting with a verb and showing the one thing to do for it.
// The engine ranks and groups (6.15); this draws them, with the plugins' own lines placed in the groups they name. A line
// is a row (pill, words, its one button, a menu), or one of the held lines (a restart, a paused account) or a people
// line, which have their own cards. A line that has items opens them under itself, at every width; a review of many items opens in a
// panel at the window's edge. The list holds still while the person is working in it: new lines
// wait behind "N new · Show", and a line settled somewhere else stays in place until the person moves on.
import { useReadiness } from "../lib/ai-ready";
import { draftsNotes } from "../lib/drop-notes";
import { newPress, stillWithTheLine } from "../lib/asked-focus";
import { useAim } from "../lib/aim";
import { levelBecause } from "../lib/level-because";
import { useQuery } from "@tanstack/react-query";
import { useOneChange } from "../lib/change-details";
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { api, ApiError, type S } from "../lib/api";
import { LoadFailed } from "../ui/LoadFailed";
import { NotShown } from "./NotShown";
import { ActScope, STAGE_WRITES, useAct } from "../lib/act";
import { clockDay, clockTime, day, sinceDay, todayOn, wallTime, weekday, weekdayLong } from "../lib/dates";
import { backupAge, backupWord, backupSaid } from "../lib/backup";
import { useFirstGoText } from "../lib/first-go";
import { durationWords } from "../lib/duration";
import { useRowKeys } from "../lib/keys";
import { isQuestion, SUGGESTION_KINDS, useNotNow } from "../lib/not-now";
import { useGuests, useSame, useTie } from "../lib/tie";
import { useAttention } from "../lib/attention";
import { useChoices } from "../lib/suggestion-choices";
import { chooseFilters } from "../lib/open-items";
import { onShowNewLines, onUndoEnded, onUndoStarted } from "../lib/queue-hold";
import { useToasts } from "../lib/toasts";
import { useHeldAnswers } from "../lib/held-answers";
import { afterMove, awaiting, factDay, dayTodo, plainDay, withoutNumbers, heldItem, heldMeta, heldTitle, heldYes, moveTitle, neededBy, titleWho, titleWords } from "../lib/queue-words";
import { revealOrKeep, showRow, useShownLineCursor } from "../lib/reveal";
import { useDraftOffer } from "../lib/draft-offer";
import { clearDrafts, useDraftState } from "../lib/draft";
import { EVENT_PAGE, entryOnDate, settingsView, type View } from "../lib/views";
import { runBackup, useBackingUp } from "../lib/backup-now";
import { mixesAreas, useStoredArea } from "../lib/area-filter";
import { heldList, keptAfter, newMemory, remember, scopeOf, successorsOf, type Hold } from "../lib/held-list";
import { PartBoundary } from "../ui/PartBoundary";
import { useIsNarrow } from "../lib/media";
import { AREAS_FOLD_FROM, asksAboutPeople, GROUPS, inGroup, isSuggestedArea, mixesProjects, needsPerson, neverTucked, QUESTIONS_FOLD_FROM, tuckedLines, useHeavyDay, useQueue, useSideBare, useTodayCount, useTodayReadFailures, useTodayRows, type QueueLine } from "../lib/today";
import type { TodayRow } from "../lib/today-rows";
import { useWaiting, waitingUnder } from "../lib/waiting";
import { AccountTodayRows } from "./AccountToday";
import { SetupGroup, setupHidden } from "../shell/SetupLine";
import { useSetupSteps } from "../lib/setup-next";
import { useSideFilter, useSides } from "../lib/sides";
import { useCalendarColor, useSideSlot } from "../lib/marks";
import { clashEach } from "../lib/calendar";
import { requestAsk } from "../lib/ask-request";
import { clashLateRequest } from "./ClashPanel";
import { useWords } from "../lib/wording";
import { HeldLine, isHeld } from "../shell/HeldLines";
import { isRestoreLine, RestoreLine } from "./RestoreLine";
import { useQuietChoices } from "./QuietLine";
import { Item, ItemList } from "../ui/ItemList";
import { Button } from "../ui/Button";
import { IconButton } from "../ui/IconButton";
import { Icon, type IconName } from "../ui/Icon";
import { MarkDot } from "../ui/MarkDot";
import { SideMark } from "../ui/SideMark";
import { FilledPrimary, InRowActions } from "../ui/rowContext";
import type { PillTone } from "../ui/Pill";
import { withStatus } from "../ui/StateMark";
import { GroupLabel } from "../ui/GroupLabel";
import { Panel } from "../ui/Panel";
import { Row } from "../ui/Row";
import { RowFold } from "../ui/RowFold";
import { FilteredEmpty } from "../ui/FilteredEmpty";
import { ListState } from "../ui/ListState";
import { TodayEmpty } from "./TodayEmpty";
import { DoneButton } from "./DoneWays";
import { oneLate, usePromiseChoices } from "./PromiseLine";
import { todoNowWords } from "./TodosNow";
import { dateAndTime, digestTitle, reminderTitle, useReminderChoices, useReminderNotices } from "./ReminderLine";
import { CaptureForm } from "./CaptureForm";
import { DropForm, NewDateForm } from "./CalledOff";
import { COPY_REPLY, ReplyWarnings, replyTitle, useReplyChoices } from "./ReplyLine";
import { useTextReview } from "./TextReview";
import { sentCheckTitle, useSentCheckChoices } from "./SentCheckLine";
import { PeopleOffersLine, isPeopleOffer } from "./LearnedToday";
import { hasWay, useWaysOut } from "./WaysOut";
import { PluginRows, usePluginToday } from "./PluginToday";
import { QueueGroup } from "./QueueGroup";
import { useKeyboardInput } from "../lib/input-mode";
import { RowMenu, type MenuAction } from "./RowMenu";
import type { MenuGroup } from "../ui/MenuButton";
import { ActTodayRows } from "./ActToday";
import { ReminderWhereRow } from "./ReminderWhereRow";
import { ReadingOffRows } from "./ReadingOffRow";
import { StageTodayRows } from "./StageToday";
import { NoteBox } from "./NoteBox";
import { ProjectTag } from "./ProjectTag";
import { ViewTags } from "./ViewTags";
import { LineDetail, opensItems } from "./TodayDetail";
import styles from "./Today.module.css";
import { RowType } from "./RowType";
import { dayAsks, lineVerb, REVIEW_KINDS, reviewParts } from "../lib/line-verb";
import { answerTitle, saysDay, shortTitle, withoutDay } from "../lib/title-dates";
import { undoInOrder, undone } from "../lib/undo-outcome";

export interface QueueHandlers {
  onOpenAiAccounts: () => void;
  onOpenHandover: () => void;
  onOpenRules: () => void;
  onOpenKnowledge?: () => void;
  /** Opens Ask at the answer to a question, which marks it read. */
  onOpenAnswer?: (request: string) => void;
  onAddAccount?: () => void;
  onOpenSources?: () => void;
  onOpenRecord?: (kind: string, id: string) => void;
  onOpenGuide?: (step: string) => void;
  /** Opens the form that hands something to the assistant. */
  onHandIn?: () => void;
  /** Go to a screen: the Projects list where unfiled work is filed. */
  onOpenView?: (view: View) => void;
}

/** With the brief to read under the list, a list of more than this many lines shows its first ones, and how many those are. */
const BESIDE_BRIEF_FROM = 6;
const BESIDE_BRIEF_ROWS = 5;

/** Keys that do nothing by themselves: held down to switch windows, they are no move in the list. */
const MODIFIERS = ["Shift", "Control", "Alt", "Meta"];

/** The lines that never stay as a ghost once they are gone: what is held back, what an Undo put back and an offer about people. */
const neverGhost = (line: QueueLine): boolean => isHeld(line) || isRestoreLine(line) || isPeopleOffer(line);

/** What a line is selected as: the line, and whether its card opens on the note to send it back with. */
export interface Selection {
  key: string;
  sendBack: boolean;
  /** The person's own press that opened it (`lib/asked-focus.ts`); none when the line is only shown (the cursor passed its row, a link, new data). */
  asked?: number;
}

export function TodayQueue(props: {
  /** Where "Show N new" is drawn: Today's count line. */
  newSlot?: HTMLElement | null;
  selected: Selection | null;
  onSelect: (selection: Selection | null) => void;
  handlers: QueueHandlers;
  /** The workspace the setup group's hiding is remembered for. */
  workspace?: string;
  /** The panel at the window's edge a review of many items opens in; none for any other line, which opens under itself. */
  sheetSlot?: HTMLElement | null;
  /** The brief stands under the list, still to be read: a long list then shows its first lines, so the brief is in view. */
  briefDue?: boolean;
}) {
  const { t, tn } = useWords();
  // A link that names a line (the one that blocks a read) takes the cursor to it once the lines are drawn.
  useAim();
  const paned = !!props.sheetSlot;
  const today = todayOn(new Date());
  // With nothing in the list and setup not finished, the steps still to do are the list, and no line about setup repeats them.
  const steps = useSetupSteps();
  const stepsAreTheList = steps.length > 0 && !setupHidden(props.workspace ?? "");
  const filter = useSideFilter();
  const queue = useQueue(filter.picked);
  const heavy = useHeavyDay();
  const narrow = useIsNarrow();
  const openToDos = waitingUnder(useWaiting()?.open, filter.picked);
  // On a heavy day each group shows its first lines; the groups the person opened show them all.
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set());
  const everything = useQueue();
  const count = useTodayCount(filter.picked);
  const total = useTodayCount();
  const readFailures = useTodayReadFailures();
  // Every row besides the queue's own lines, from the one list the count is made from too.
  const { rows: others } = useTodayRows(filter.picked);
  const accountsUnread = others.flatMap((row) => (row.kind === "account" ? [row.account] : []));
  const plugins = usePluginToday(props.handlers.onOpenRecord);
  const pane = useRef<HTMLDivElement>(null);
  const lines = queue.data ?? [];
  useReminderNotices(everything.data);

  // The list holds still while the person is working in it: a cursor they moved or the pointer in the queue or the inspector, or
  // a line open under itself. New lines wait behind "N new · Show". A line settled somewhere else stays in place, struck
  // through, until the person moves on; a line the person settled here leaves at once. What is held is worked out in
  // `lib/held-list.ts`; `frozen` is the keys on screen while held, in order, for the side and the area picked, and null while nothing
  // holds the list, when it simply follows the data. Choosing another side or area, or a new day, starts the list again, all of it:
  // the hold and everything remembered belong to the choice and the day they were made under.
  const pointer = useRef(false);
  // The line this page put the cursor on itself, for as long as the person has not pressed a key or a button there: a cursor nobody
  // moved holds nothing, so a Today left standing shows a due reminder at its time.
  const placed = useRef<HTMLElement | null>(null);
  const moved = () => {
    placed.current = null;
  };
  const scope = scopeOf(filter.picked, useStoredArea(), todayOn(new Date()));
  const remembered = useRef(newMemory(scope));
  remembered.current = remember(remembered.current, scope, lines);
  const [frozen, setFrozen] = useState<Hold | null>(null);
  // Several clashes at risk are one row and a fold: the rest open when the person asks (folding one would save no room).
  const [clashesOpen, setClashesOpen] = useState(false);
  // Several questions about people are one row that opens them in place, and so are several areas. Each stays as the person left it
  // while Today is on the screen, also through a reload of the page; Today opens with it closed, as it does with every line.
  const [questionsOpen, setQuestionsOpen] = useDraftState("today", "questions-open", false);
  const [areasOpen, setAreasOpen] = useDraftState("today", "areas-open", false);
  useEffect(() => () => clearDrafts("today"), []);
  const noQuestions = !!everything.data && !everything.data.some(asksAboutPeople);
  useEffect(() => {
    if (noQuestions) setQuestionsOpen(false);
  }, [noQuestions, setQuestionsOpen]);
  const heldNow = () => {
    const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const here = !!active && active !== placed.current && (!!pane.current?.contains(active) || !!active.closest("[data-queue-inspector]"));
    // A line's open menu is drawn outside the list and has the cursor, and the person who opened it is working in the list.
    const menu = !!pane.current?.querySelector('[aria-haspopup][aria-expanded="true"]');
    return here || menu || pointer.current || props.selected !== null;
  };
  // Where the cursor is, read as the data changes and before the page does.
  const working = useRef<{ held: boolean; placed: boolean; row: number; keys: string[] }>({ held: false, placed: false, row: -1, keys: [] });
  const rows = pane.current ? Array.from(pane.current.querySelectorAll<HTMLElement>("[data-row]")) : [];
  // The cursor in the inspector is on the line the inspector shows, so settling that line moves the cursor on like any other.
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const shownByInspector = active?.closest("[data-queue-inspector]") ? props.selected?.key : undefined;
  const focused = active?.closest<HTMLElement>("[data-row]") ?? (shownByInspector ? (rows.find((row) => row.dataset.lineKey === shownByInspector) ?? null) : null);
  working.current = { held: heldNow(), placed: active !== null && active === placed.current, row: focused ? rows.indexOf(focused) : -1, keys: rows.map((row) => row.dataset.lineKey ?? "") };
  const focusKey = useRef<{ key: string; tries: number } | null>(null);

  const live = new Map(lines.map((line) => [line.key, line]));
  const regroup = useRef(false); // the person asked for the waiting lines: how the list is grouped is settled again
  // While the person is working in the list it keeps what is on screen even in the render that brings the new data, so a row
  // under the cursor is never replaced; the effect below keeps that as the state once the data has changed.
  // An empty list has nothing to hold still: new lines then come straight in.
  const { keys: holding, shown: held, waiting } = heldList({ lines, scope, hold: frozen, working: working.current.held, memory: remembered.current, leaves: neverGhost });
  // Whether the questions about people stand under one row is settled when nothing holds the list, and kept while it is held: a row
  // under the person's cursor never turns into another kind of row, and the group they work through stays to its last question.
  const questionsLeft = held.filter((d) => !d.ghost && asksAboutPeople(d.line)).length;
  const grouped = useRef(false);
  if (holding === null || regroup.current) grouped.current = questionsLeft >= QUESTIONS_FOLD_FROM;
  regroup.current = false;
  const questionsGrouped = grouped.current && questionsLeft > 0;
  // They stand together, where the first of them is, in the order they came.
  const display = questionsGrouped ? together(held, (d) => asksAboutPeople(d.line)) : held;
  // Before the screen is painted, so a line that should hold is never seen to move.
  useLayoutEffect(() => {
    if (!queue.data) return;
    const kept = keptAfter({ lines: queue.data, scope, hold: frozen, working: working.current.held, memory: remembered.current, leaves: neverGhost });
    setFrozen(kept);
    if (kept === null) remembered.current.touched.clear();
    if (kept !== null || working.current.placed) {
      // The line that had the cursor is gone: the cursor goes to the line now in its place, not to the top of the page.
      const active = document.activeElement;
      if (working.current.row >= 0 && (!active || active === document.body)) {
        const { keys: before, row } = working.current;
        const next = [...before.slice(row + 1), ...before.slice(0, Math.max(0, row)).reverse()].find((key) => key && (kept?.keys ?? queue.data.map((line) => line.key)).includes(key));
        focusKey.current = { key: next ?? "", tries: 2 };
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queue.data]);
  // Once the list is as it will stay, the cursor lands on the line chosen for it: tried on the commit of the change and the one
  // after it (a ghost the change keeps is drawn then), never later, so it can't take the cursor from where the person put it.
  useLayoutEffect(() => {
    const want = focusKey.current;
    if (want === null) return;
    const active = document.activeElement;
    const target =
      active && active !== document.body
        ? null
        : want.key
          ? pane.current?.querySelector<HTMLElement>(`[data-line-key="${CSS.escape(want.key)}"]`)
          : pane.current?.querySelector<HTMLElement>("[data-row]");
    if (target && placed.current && !placed.current.isConnected) placed.current = target; // still a cursor nobody moved
    if (target) target.focus({ preventScroll: true });
    focusKey.current = target || (active && active !== document.body) || want.tries <= 1 ? null : { ...want, tries: want.tries - 1 };
  });
  useLayoutEffect(() => {
    remembered.current.shown = display.map((d) => d.line.key);
    if (queue.data) remembered.current.drawn = true;
  });

  // What the person acted on here while the list was held is theirs, however many lines in a row: when it leaves the list it goes at once, not as a ghost.
  // A line's menu is drawn outside its row, so the line says itself that something in it was chosen.
  const acted = (key: string) => void remembered.current.touched.add(key);
  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (target && pane.current?.contains(target)) moved();
      const row = target?.closest<HTMLElement>("[data-line-key]");
      const key = row && pane.current?.contains(row) ? row.dataset.lineKey : target?.closest("[data-queue-inspector]") ? props.selected?.key : undefined;
      if (key) remembered.current.touched.add(key);
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [props.selected]);

  // A button pressed down in the list that is gone from the page when it is let go never gets its click: the line changed under the
  // press. The person is told nothing was done, not left to wonder why nothing happened.
  const { push } = useToasts();
  const pressed = useRef<Element | null>(null);
  const tell = useRef(push);
  tell.current = push;
  useEffect(() => {
    const down = (event: Event) => {
      const target = event.target instanceof Element ? event.target.closest("button, [role='menuitem']") : null;
      pressed.current = target && pane.current?.contains(target) ? target : null;
    };
    const up = () => {
      const node = pressed.current;
      pressed.current = null;
      if (node && !node.isConnected) tell.current({ message: t("queue.press_lost") });
    };
    document.addEventListener("pointerdown", down, true);
    document.addEventListener("pointerup", up, true);
    return () => {
      document.removeEventListener("pointerdown", down, true);
      document.removeEventListener("pointerup", up, true);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Letting go: the waiting lines come in and the ghosts leave. The button, Shift+N and the end of every hold do it.
  // Showing makes what is in the data now the list to hold from here (the cursor may still be in it); when nothing holds the
  // list any more it just follows the data.
  const latest = useRef<Hold>({ scope, keys: [] });
  latest.current = { scope, keys: lines.map((line) => line.key) };
  const show = () => {
    regroup.current = true;
    setFrozen(latest.current);
  };
  useEffect(() => onShowNewLines(show), []);
  // Taking an action back closes the line the person had open, so a line that comes back is drawn
  // closed. While the Undo runs the list may be read in the state before it lands, which lacks the line: a line the person
  // opens meanwhile is not closed by that read (`undoing`), and what the lists hold is reconciled again when the Undo ends.
  const selectedNow = useRef(props.selected);
  selectedNow.current = props.selected;
  const undoing = useRef(false);
  const [undone, setUndone] = useState(0);
  useEffect(() => {
    const stopStart = onUndoStarted(() => {
      undoing.current = true;
      if (selectedNow.current) props.onSelect(null);
    });
    const stopEnd = onUndoEnded(() => {
      undoing.current = false;
      setUndone((n) => n + 1);
    });
    return () => {
      stopStart();
      stopEnd();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const releaseIfFree = () =>
    window.setTimeout(() => {
      if (!heldNow()) setFrozen(null);
    }, 0);
  useEffect(() => {
    if (frozen !== null && !heldNow()) setFrozen(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.selected]);

  // The keyboard starts on the queue: once the lines are there, the first has the cursor, unless the person has put it somewhere of
  // their own.
  const started = useRef(false);
  useEffect(() => {
    if (started.current || !queue.data || queue.data.length === 0) return;
    started.current = true;
    const active = document.activeElement;
    const free = !active || active === document.body || active.tagName === "MAIN" || !!active.closest("h1");
    if (!free) return;
    const target = pane.current?.querySelector<HTMLElement>("[data-row]");
    placed.current = target ?? null;
    target?.focus({ preventScroll: true });
  }, [queue.data]);

  const folded = clashesOpen ? new Set<string>() : foldedClashes(display.map((d) => d.line));
  // A heavy day tucks each type to its first rows. While the list is held for the person (they are working in it), whether the day
  // is heavy stays as it was when the hold began: lines waiting behind "N new" never tuck away the row the person is typing in.
  const heavyNow = count !== null && count >= heavy.from;
  // With the brief still to read under it, a list of more than a few lines shows its first ones, so the brief is in view. A meeting
  // about to start and what is for today are never among the ones put away.
  const briefNow = !!props.briefDue && count !== null && count > BESIDE_BRIEF_FROM;
  const heavyKept = useRef({ heavy: heavyNow, brief: briefNow });
  if (holding === null) heavyKept.current = { heavy: heavyNow, brief: briefNow };
  const { heavy: heavyDay, brief: shortened } = heavyKept.current;
  // The questions under one row are tucked by that row alone.
  const questions = questionsGrouped ? display.map((d) => d.line).filter(asksAboutPeople) : [];
  const asked = new Set(questions.map((line) => line.key));
  const listed = display.map((d) => d.line).filter((line) => !asked.has(line.key) && needsPerson(line));
  const tucked = shortened ? new Set(opened.size > 0 ? [] : listed.slice(BESIDE_BRIEF_ROWS).filter((line) => !neverTucked(line)).map((line) => line.key)) : heavyDay ? tuckedLines(listed, heavy.rows, opened) : new Set<string>();
  const shut = questionsOpen ? new Set<string>() : asked;
  // The suggested areas come after everything that needs the person; several stand under one row.
  const areas = display.map((d) => d.line).filter(isSuggestedArea);
  const areasGrouped = areas.length >= AREAS_FOLD_FROM;
  const areasShut = areasGrouped && !areasOpen ? new Set(areas.map((line) => line.key)) : new Set<string>();
  const away = new Set([...folded, ...tucked, ...shut, ...areasShut]);
  // A line asked for by a link that the screen holds back (folded clashes, questions under one row, a type tucked on a heavy day) opens its fold, so the line
  // is drawn and takes the cursor.
  const wanted = props.selected?.key;
  const heldBack = wanted !== undefined && away.has(wanted);
  useEffect(() => {
    if (!wanted || !heldBack) return;
    if (folded.has(wanted)) setClashesOpen(true);
    if (shut.has(wanted)) setQuestionsOpen(true);
    if (areasShut.has(wanted)) setAreasOpen(true);
    if (tucked.has(wanted)) setOpened(new Set(GROUPS));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wanted, heldBack]);
  // A selected line that is gone (dealt with, or answered elsewhere) is no longer open.
  useEffect(() => {
    if (undoing.current) return;
    if (props.selected && queue.data && !queue.data.some((line) => line.key === props.selected!.key)) {
      const next = successorsOf(props.selected.key, [], queue.data, remembered.current)[0];
      props.onSelect(next ? { key: next, sendBack: false } : null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queue.data, props.selected, undone]);

  // A ghost whose line the cursor has left goes.
  const onFocus = (event: React.FocusEvent) => {
    const key = (event.target as HTMLElement).closest<HTMLElement>("[data-line-key]")?.dataset.lineKey;
    if (!key) return;
    if (frozen?.keys.some((k) => !live.has(k) && k !== key)) setFrozen((prev) => prev && { ...prev, keys: prev.keys.filter((k) => live.has(k) || k === key) });
  };

  // One of the other rows, by its kind. Every kind is named, so a kind that counts is a kind that is drawn; the accounts are drawn
  // together (`accountRows`), since the first of them can carry the screen's filled button.
  const otherRow = (row: TodayRow): ReactNode => {
    const onView = props.handlers.onOpenView;
    switch (row.kind) {
      case "account":
        return accountRows([row.account]);
      case "go":
        return <StageTodayRows key={row.key} today={{ waiting: [row.waiting], moves: [] }} />;
      case "move":
        return <StageTodayRows key={row.key} today={{ waiting: [], moves: [row.move] }} />;
      case "act":
        return <ActTodayRows key={row.key} lines={[row.act]} onView={onView} />;
      case "reminders":
        return <ReminderWhereRow key={row.key} view={row.view} onView={onView} />;
      case "reading_off":
        return <ReadingOffRows key={row.key} off={[row.off]} onView={onView} />;
      case "plugin":
        return <PluginRows key={row.key} lines={[row.line]} plugins={plugins} />;
    }
  };
  const apart = others.filter((row) => row.place === "apart");

  const lineTitle = useLineTitle();
  const mixed = mixesProjects(lines);
  const areasMixed = mixesAreas(lines);
  const shown = display.map((d) => d.line);
  // With every step done or left out and still no AI account, the gaps in setup are the list: they already ask for the account, so no
  // second box does.
  const setupLines = inGroup(shown, "setup");
  const gapsAreTheList = count === 0 && steps.length === 0 && setupLines.some((line) => line.kind === "no_account");
  const ghosts = new Set(display.filter((d) => d.ghost).map((d) => d.line.key));
  // A side with nothing of its own says so even while the app's own lines (they belong to no side) stay under every choice.
  const sideBare = useSideBare();
  const firstDecision = inGroup(shown, "decide").find((line) => !isHeld(line) && !isRestoreLine(line) && !isPeopleOffer(line))?.key;
  // A line that is open has the screen's one filled button inside it (a decision's answer), so the first Decide
  // line is drawn as the others are.
  const detailOpen = !!props.selected && !!(live.get(props.selected.key) ?? remembered.current.known.get(props.selected.key)) && opensItems(live.get(props.selected.key) ?? remembered.current.known.get(props.selected.key)!);
  // With no decision of the usual kind (only a stop or a check of the assistant's own work, or only something at risk), the first
  // line that can be acted on carries the screen's one filled button instead.
  const actable = (line: QueueLine) => !ghosts.has(line.key) && (isHeld(line) || (!isRestoreLine(line) && !isPeopleOffer(line)));
  const decideActable = inGroup(shown, "decide").find(actable)?.key;
  // An account that is not being read is the first row of At risk and, with no decision above it, carries the one filled button.
  const accountPrimary = !firstDecision && !decideActable && accountsUnread.length > 0;
  // A side with nothing of its own has the empty card's quiet button above these lines, so none of them takes the filled one.
  const accountRows = (accounts: typeof accountsUnread) => (
    <AccountTodayRows key="accounts-unread" accounts={accounts} filled={accountPrimary} everySide={filter.choice !== "all" && !sideBare} onOpenConnections={() => props.handlers.onOpenSources?.()} />
  );
  const onlyPrimary = firstDecision || accountPrimary || sideBare ? undefined : gapsAreTheList ? setupLines[0].key : (decideActable ?? inGroup(shown, "risk").find(actable)?.key);
  // Only the most urgent row of At risk is tinted: the account that is not read, else the first line that says something is wrong.
  const riskFirst = accountsUnread.length > 0 ? null : (inGroup(shown, "risk").find((line) => line.kind !== "todo_now")?.key ?? null);
  const lineItem = (line: QueueLine, emphasis = false) => (
    <LineItem
      key={line.key}
      line={line}
      emphasis={emphasis}
      screenPrimary={line.key === onlyPrimary}
      tinted={line.key === riskFirst}
      demote={detailOpen}
      ghost={ghosts.has(line.key)}
      selection={props.selected?.key === line.key ? props.selected : null}
      paned={paned}
      mixed={mixed}
      everySideTag={!sideBare}
      onActed={acted}
      areasMixed={areasMixed}
      onSelect={props.onSelect}
      handlers={props.handlers}
    />
  );
  const needItem = (line: QueueLine) => lineItem(line, line.group === "decide" && line.key === firstDecision);
  // Closed, the questions' row stands for the first of them: it carries the screen's one filled button when that line would.
  const questionsFirst = !questionsOpen && !!firstDecision && asked.has(firstDecision);
  // Closing the row closes the question that was open under it.
  const toggleQuestions = () => {
    if (questionsOpen && props.selected && asked.has(props.selected.key)) props.onSelect(null);
    setQuestionsOpen(!questionsOpen);
  };
  const questionsRow = () => (
    <RowFold
      key="questions"
      name="questions"
      title={tn("queue.questions", questionsLeft)}
      before={<RowType verb="answer" />}
      after={filter.choice !== "all" && !sideBare && questions.every(onNoSide) ? <span className={styles.tag} data-every-side="">{t("queue.every_side")}</span> : null}
      lead={<Icon name="users" />}
      meta={t("queue.questions.meta")}
      open={questionsOpen}
      onToggle={toggleQuestions}
      show={t("queue.questions.show")}
      hide={t("queue.questions.hide")}
      filled={questionsFirst && !detailOpen}
      tint={questionsFirst ? "decide" : undefined}
    >
      {questions.map(needItem)}
    </RowFold>
  );
  const toggleAreas = () => {
    if (areasOpen && props.selected && areas.some((line) => line.key === props.selected?.key)) props.onSelect(null);
    setAreasOpen(!areasOpen);
  };
  const areaRows = areas.length > 0 && (
    <ul className={styles.list} data-queue-list="suggested">
      {areasGrouped ? (
        <RowFold
          name="areas"
          title={tn("queue.areas", areas.length)}
          before={<RowType verb="look_over" />}
          lead={<Icon name="folder" />}
          meta={areas.map((line) => line.text).join(" · ")}
          open={areasOpen}
          onToggle={toggleAreas}
          show={t("queue.areas.show")}
          hide={t("queue.areas.hide")}
        >
          {areas.map((line) => lineItem(line))}
        </RowFold>
      ) : (
        areas.map((line) => lineItem(line))
      )}
    </ul>
  );
  // The line that is open, wherever it sits in the list (the rail shows it as the inspector does).
  const openLine = props.selected ? (live.get(props.selected.key) ?? remembered.current.known.get(props.selected.key)) : undefined;
  // Esc closes the line that is open, from anywhere in the queue or in its pane, and puts the cursor back on its row. A key a menu or
  // a field has already used is theirs, and a field with words in it keeps them.
  const readAway = useReadAway();
  const closeOpened = () => {
    const key = props.selected?.key;
    readAway(openLine, props.selected?.sendBack);
    props.onSelect(null);
    if (key) window.setTimeout(() => document.querySelector<HTMLElement>(`[data-line-key="${CSS.escape(key)}"] [data-key="primary"], [data-line-key="${CSS.escape(key)}"]`)?.focus(), 0);
  };
  const onEscape = (event: React.KeyboardEvent) => {
    if (event.key !== "Escape" || event.defaultPrevented || !props.selected) return;
    const target = event.target as HTMLElement;
    if (target.closest("[role=menu], [role=dialog], [role=listbox]")) return;
    if ((target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) && target.value.trim() !== "") return;
    event.preventDefault();
    closeOpened();
  };
  return (
    <>
      <div
        ref={pane}
        className={styles.queue}
        data-region=""
        data-menu-slot=""
        onKeyDown={onEscape}
        onKeyDownCapture={(event) => {
          if (!MODIFIERS.includes(event.key)) moved();
        }}
        onPointerDownCapture={() => {
          // A finger's press comes with no move before it, and holds the list as a mouse over it does.
          moved();
          pointer.current = true;
        }}
        onFocus={onFocus}
        onBlur={(event) => {
          if (!pane.current?.contains(event.relatedTarget as Node | null)) releaseIfFree();
        }}
        onMouseMove={(event) => {
          // A page that opens or changes under a still pointer tells of it with a move of nothing.
          if (event.nativeEvent.movementX !== 0 || event.nativeEvent.movementY !== 0) pointer.current = true;
        }}
        onMouseLeave={() => {
          pointer.current = false;
          releaseIfFree();
        }}
      >
        <Panel
          title={t("today.needs.title")}
          flush
          hideTitle
          count={
            count === null || count === 0 ? null : (
              <>
                <span aria-hidden="true">{count}</span>
                <span className="sr">{tn("today.needs.count", count)}</span>
              </>
            )
          }
        >
          <div role="status" className="sr">
            {waiting > 0 ? tn("queue.new_announce", waiting) : ""}
          </div>
          {/* "Show N new" is drawn in Today's count line, in its own words: lines arriving while the person works add nothing
              above the list, so nothing moves; the status line and Shift+N say it wherever the person is. */}
          {/* The slot always holds its room: with nothing new it holds the control's words unseen, so a line that has to wrap does so
              before anything arrives and an arrival never changes the line's height. Nothing in the line is cut. On a phone the
              control says a fixed "New", so a count of any size takes the same room; the exact count is its name, the status line
              announces it and Shift+N shows the lines. */}
          {props.newSlot &&
            createPortal(
              waiting > 0 ? (
                <span className={styles.newInLine}>
                  {" · "}
                  <button type="button" className={`link-button ${styles.newInLine}`} aria-label={tn("queue.new_show", waiting)} aria-keyshortcuts="Shift+N" data-new-lines="" onClick={show}>
                    {narrow ? t("queue.new_narrow") : tn("queue.new_short", waiting)}
                  </button>
                </span>
              ) : (
                <span className={`${styles.newInLine} ${styles.newHeld}`} aria-hidden="true" data-new-room="">
                  {" · "}
                  <span className={styles.newHeldWord}>{narrow ? t("queue.new_narrow") : tn("queue.new_short", 1)}</span>
                </span>
              ),
              props.newSlot,
            )}
          <NotShown list="today/queue" read={queue.dataUpdatedAt} />
          <ListState query={queue} failed={t("queue.load_failed")} rows={5} >
            {() => (
            <>
              {/* A read Today depends on that failed is a line of its own with the reason: it is never counted as nothing. */}
              {readFailures.map((failure) => (
                <LoadFailed
                  key={failure.key}
                  message={t(failure.wording, { reason: failure.error instanceof ApiError && failure.error.detail ? failure.error.detail : t("queue.read_failed.no_answer") })}
                  onRetry={failure.retry}
                />
              ))}
              {sideBare && <FilteredEmpty data-queue-empty="side" text={t("sides.empty.today", { side: filter.named })} others={(total ?? 0) - (count ?? 0) > 0 ? tn("sides.empty.today_others", (total ?? 0) - (count ?? 0)) : undefined} label={t("sides.empty.show_all")} onClear={() => filter.set("all")} />}
              {/* With a side picked and nothing on it, what still needs the person is not on any side, and says so under its own label. */}
              {sideBare && (shown.some(needsPerson) || others.length > 0) && <GroupLabel data-not-on-side="">{t("queue.not_on_any_side")}</GroupLabel>}
              {(() => {
                // One list in the engine's order (by when each line needs the person); every row keeps its type as a label.
                // What setup has not finished is its own card under this one: it is not among what needs the person.
                // The suggested areas are a list of their own at the end, for the same reason.
                const these = shown.filter(needsPerson);
                const inList = others.filter((row) => row.place === "list");
                const tuckedHere = these.filter((line) => tucked.has(line.key)).length;
                const tuckedToday = these.filter((line) => tucked.has(line.key) && line.due === today).length;
                const everyOpen = GROUPS.every((group) => opened.has(group));
                if (these.length === 0 && accountsUnread.length === 0 && inList.length === 0) return null;
                // Each row the list draws, the questions under one row being one of them, where the first of them stands.
                const drawn = these.filter((line) => (asked.has(line.key) ? line.key === questions[0].key : !away.has(line.key)));
                return (
                  <ul className={styles.list} data-queue-list="needs">
                    {drawn.flatMap((line, at) => [
                      // Accounts that aren't being read are undated At-risk rows: they sit right after the lines that rank ahead of one.
                      ...(line.ahead_of_undated_risk !== true && (at === 0 || drawn[at - 1].ahead_of_undated_risk === true) ? [accountRows(accountsUnread)] : []),
                      asked.has(line.key) ? questionsRow() : needItem(line),
                    ])}
                    {drawn.every((line) => line.ahead_of_undated_risk === true) && accountRows(accountsUnread)}
                    {(heavyDay || shortened) && (tuckedHere > 0 || opened.size > 0) && (
                      <li className={`${styles.item} ${styles.moreLines}`}>
                        <Button variant="quiet" aria-expanded={everyOpen} data-group-more="all" onClick={() => setOpened(everyOpen ? new Set() : new Set(GROUPS))}>
                          {everyOpen ? t("queue.heavy.fewer") : tuckedToday > 0 ? tn("queue.heavy.more_today", tuckedHere, { today: tuckedToday }) : tn("queue.heavy.more", tuckedHere)}
                        </Button>
                      </li>
                    )}
                    {folded.size > 0 && (
                      <li className={styles.item}>
                        <Button variant="quiet" aria-expanded="false" data-clashes-fold="" onClick={() => setClashesOpen(true)}>
                          {tn("queue.clash.more", folded.size)}
                        </Button>
                      </li>
                    )}
                    {inList.map(otherRow)}
                  </ul>
                );
              })()}
              {apart.length > 0 && (
                <QueueGroup id="plugin-today-title" title={t("today.plugins.title")}>
                  {apart.map(otherRow)}
                </QueueGroup>
              )}
              {plugins.review}
              {heavyDay && openToDos > 0 && (
                <p className={styles.heavyEnd} data-heavy-todos="">
                  <span>{tn("queue.heavy.todos", openToDos)}</span>
                  <Button variant="quiet" size="sm" onClick={() => props.handlers.onOpenView?.("work/open")}>
                    {t("queue.heavy.open_todos")}
                  </Button>
                </p>
              )}
              {/* A side with nothing says so, by its name, whether or not the other sides have anything or setup is unfinished. */}
              {count === 0 && filter.choice !== "all" && (
                <FilteredEmpty
                  data-queue-empty="side"
                  text={t("sides.empty.today", { side: filter.named })}
                  others={(total ?? 0) > 0 ? tn("sides.empty.today_others", total ?? 0) : undefined}
                  label={t("sides.empty.show_all")}
                  onClear={() => filter.set("all")}
                />
              )}
              {count === 0 && filter.choice === "all" && (
                <TodayEmpty
                  steps={stepsAreTheList || gapsAreTheList ? steps : undefined}
                  gaps={inGroup(shown, "setup")
                    .filter((line) => !(line.kind === "no_account" && steps.some((s) => s.id === "ai")) && !(line.kind === "backup" && steps.some((s) => s.id === "backup")))
                    .map((line) => lineItem(line))}
                  onContinueSetup={props.handlers.onOpenGuide ? (step) => props.handlers.onOpenGuide?.(step) : undefined}
                  onHandIn={props.handlers.onHandIn}
                />
              )}
              {areaRows}
            </>
            )}
          </ListState>
        </Panel>
      </div>
      {/* What setup has not finished is one line under the list, so the list holds only what needs the person; with nothing in the list
          the steps are the list (TodayEmpty). */}
      {queue.data && !(count === 0 && filter.choice === "all" && (stepsAreTheList || gapsAreTheList)) && (
        <SetupGroup card workspace={props.workspace ?? ""} onOpenGuide={(step) => props.handlers.onOpenGuide?.(step)} gaps={inGroup(shown, "setup").length}>
          {inGroup(shown, "setup").map((line) => lineItem(line))}
        </SetupGroup>
      )}
      {/* A review of many items opens in the panel at the window's edge. */}
      {paned && props.sheetSlot && openLine && createPortal(
        <ReviewPane line={openLine} title={lineTitle(openLine)} sendBack={props.selected?.sendBack} asked={props.selected?.asked} onOpenGuide={props.handlers.onOpenGuide} onClose={closeOpened} />,
        props.sheetSlot,
      )}
    </>
  );
}

/** The list with the items that match standing together, where the first of them is, in the order they came. */
function together<T>(list: T[], match: (item: T) => boolean): T[] {
  const at = list.findIndex(match);
  return at < 0 ? list : [...list.slice(0, at), ...list.filter(match), ...list.slice(at).filter((item) => !match(item))];
}

/** Whether a line is on no side: the app's own, or about all of them. */
const onNoSide = (line: QueueLine): boolean => line.side == null && !(line.sides ?? []).length;

/** From this many clashes at risk, the first stays a row of its own and the others fold under it. */
const CLASH_FOLD_FROM = 3;

/** The keys of the clash lines that fold: all but the first once there are enough of them to be worth folding. */
function foldedClashes(lines: QueueLine[]): Set<string> {
  const clashes = lines.filter((line) => line.kind === "clash" && line.group === "risk");
  return clashes.length >= CLASH_FOLD_FROM ? new Set(clashes.slice(1).map((line) => line.key)) : new Set();
}

/** A line that only tells what couldn't be added leaves Today once the person opened it and closed it again: it was read. One that
 * is being corrected stays, and so does one with more in it, which is gone over at the person's own pace. */
function useReadAway(): (line: QueueLine | undefined, sendBack?: boolean) => void {
  const { t } = useWords();
  const act = useAct();
  return (line, sendBack) => {
    if (!line || sendBack || (line.kind !== "review" && line.kind !== "intake_review") || !line.changesets?.length || !reviewParts(line).refusedOnly) return;
    void act(
      () => api.dismissBatch(line.changesets ?? [], true),
      (done) => (done.changesets.length > 0 ? { message: t("toast.review_read"), undo: () => undone(api.bringBackBatch(done)) } : undefined),
      undefined,
      { key: line.key, kinds: ["changeset", "request"] },
    );
  };
}

/** A review of many items in its panel: the line's title, Close, and the items as the one scroll area. */
function ReviewPane(props: { line: QueueLine; title: string; sendBack?: boolean; asked?: number; onOpenGuide?: (step: string) => void; onClose: () => void }) {
  const { t } = useWords();
  const { line } = props;
  return (
    <aside
      className={styles.inspector}
      aria-label={t("queue.inspector.title")}
      data-queue-inspector=""
      data-region=""
      tabIndex={-1}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || event.defaultPrevented) return;
        const target = event.target as HTMLElement;
        if (target.closest("[role=menu], [role=dialog], [role=listbox]")) return;
        if ((target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) && target.value.trim() !== "") return;
        event.preventDefault();
        props.onClose();
      }}
    >
      <Panel title={props.title} scrollArea actions={<IconButton icon="close" size="sm" label={t("action.close")} onPress={props.onClose} />}>
        <div className={styles.detail}>
          <LineDetail key={line.key} line={line} sendBack={props.sendBack} asked={props.asked} onOpenGuide={props.onOpenGuide} />
        </div>
      </Panel>
    </aside>
  );
}

type LineItemProps = {
  line: QueueLine;
  /** The first line of Decide: the one line of the screen that may carry the filled button, and the tint and edge of a decision. */
  emphasis: boolean;
  /** No line of Decide is a decision: this line, the first that can be acted on, carries the screen's one filled button. */
  screenPrimary: boolean;
  /** The most urgent row of At risk: the only one of the group with a tint and an edge. */
  tinted: boolean;
  /** A review is open and has the filled button: the emphasis keeps its tint, its button is drawn as the others. */
  demote: boolean;
  /** The line was settled somewhere else; it stays, struck through, until the person moves on. */
  ghost: boolean;
  selection: Selection | null;
  /** A line's items open in the rail's column, not under the line. */
  paned: boolean;
  mixed: boolean;
  /** A line on no side says "Every side" under a side's filter, when the list also holds lines of that side to tell it from. */
  everySideTag: boolean;
  /** The person chose something in the line's menu, so the line is theirs when it leaves the list. */
  onActed: (key: string) => void;
  /** Today's lines are in more than one place (two areas of life, or an area and none), so a line names its area. */
  areasMixed: boolean;
  onSelect: (selection: Selection | null) => void;
  handlers: QueueHandlers;
};

function LineItem(props: LineItemProps) {
  // One line's actions go one at a time: a second press while the first is out is ignored.
  return (
    <ActScope.Provider value={props.line.key}>
      <LineItemBody {...props} />
    </ActScope.Provider>
  );
}

function LineItemBody(props: LineItemProps) {
  const { line, handlers } = props;
  if (isHeld(line)) {
    return (
      <li className={styles.item}>
        <PartBoundary>
        <FilledPrimary.Provider value={props.screenPrimary}>
        <HeldLine line={line} onOpenAiAccounts={handlers.onOpenAiAccounts} onOpenHandover={handlers.onOpenHandover} onOpenRules={handlers.onOpenRules} onOpenKnowledge={handlers.onOpenKnowledge} onAddAccount={handlers.onAddAccount} onOpenSources={handlers.onOpenSources} />
        </FilledPrimary.Provider>
        </PartBoundary>
      </li>
    );
  }
  if (isRestoreLine(line)) {
    return (
      <li className={styles.item}>
        <PartBoundary><RestoreLine line={line} /></PartBoundary>
      </li>
    );
  }
  if (isPeopleOffer(line)) {
    return (
      <li className={styles.item}>
        <PartBoundary><PeopleOffersLine line={line} /></PartBoundary>
      </li>
    );
  }
  return (
    <li className={styles.item}>
      <PartBoundary>
        <QueueRow {...props} />
      </PartBoundary>
    </li>
  );
}

/** The icon that tells one kind of line from another, by kind. Each is decoration beside the line's words (`aria-hidden`): the pill
 * and the title say what it is, and the icon never carries status alone. */
const KIND_ICONS: Record<QueueLine["kind"], IconName> = {
  decision: "chat",
  question: "chat",
  answer: "chat",
  no_effect: "chat",
  who_is: "users",
  owner: "users",
  invitation: "users",
  guests: "users",
  same: "calendar",
  held: "flag",
  endings: "flag",
  go: "refresh",
  first_go: "refresh",
  catch_up_go: "refresh",
  intake_go: "refresh",
  older_read: "refresh",
  source_older_copy: "refresh",
  source_gone: "folder",
  side_needed: "flag",
  whose: "users",
  same_person: "users",
  draft_offer: "send",
  person_side: "flag",
  restart: "refresh",
  intake_review: "inbox",
  batches: "layers",
  batch_item: "layers",
  review: "inbox",
  unfiled: "inbox",
  refused: "alert",
  stuck: "alert",
  ended: "alert",
  handover: "alert",
  failed: "alert",
  paused: "alert",
  limit: "alert",
  borrow: "alert",
  offline: "alert",
  source_unread: "alert",
  extractor: "alert",
  slow_work: "alert",
  failing_step: "alert",
  addon_off: "alert",
  addon_update: "puzzle",
  forget_unfinished: "alert",
  switch_failed: "alert",
  account_check: "gear",
  account_move: "gear",
  model_watch: "gear",
  model_moved: "gear",
  cost_gap: "gear",
  cost_read_failed: "gear",
  identity: "gear",
  work_access: "gear",
  credential: "gear",
  no_account: "gear",
  pack_tier: "puzzle",
  backup: "archive",
  restore: "archive",
  sent_folder: "folder",
  folder_rename: "folder",
  update: "refresh",
  updated: "check",
  area: "folder",
  moved: "folder",
  project_ending: "folder",
  overdue: "flag",
  todo_now: "clock",
  promise: "flag",
  quiet_promise: "flag",
  nudge: "flag",
  escalate: "flag",
  stale: "flag",
  reminder: "flag",
  reminder_digest: "flag",
  reply: "send",
  send: "send",
  sends: "send",
  sent_check: "send",
  work_draft: "note",
  rule_review: "book",
  people_offers: "users",
  pattern: "book",
  terms: "book",
  since_yesterday: "note",
  attention: "note",
  needs_date: "calendar",
  date_reminder: "calendar",
  capacity: "calendar",
  clash: "calendar",
  tie: "calendar",
  called_off: "calendar",
  called_off_todos: "calendar",
  meeting_prep: "calendar",
  meeting_capture: "calendar",
};

/** The icon in a line's leading slot: a person to place, something to look over, something to send, a clash or anything else at
 * risk first, then the line's kind, so every line carries one beside its words. A kind the screen has no icon for shows the color
 * of its side, or nothing. */
function leadIcon(line: QueueLine): IconName | null {
  if (line.kind === "who_is" || line.kind === "owner") return "users";
  // What is only for today is no alarm: it has a clock, and the sign for what went wrong stays with that.
  if (line.group === "risk") return line.kind === "todo_now" ? "clock" : "alert";
  if (line.group === "send") return "send";
  if (line.group === "review") return "inbox";
  return KIND_ICONS[line.kind] ?? null;
}

type Tone = PillTone;

/** What the row says and does for one kind of line. `opens` is a button that shows the line's items rather than acting. */
interface Described {
  pill: string;
  tone: Tone;
  meta: ReactNode;
  /** `messages`: pressing it also tells someone, so it is never drawn filled. `done`: it marks a to-do done, and says what that means. */
  primary: { label: string; run?: () => void; messages?: boolean; loading?: boolean; done?: boolean } | null;
  /** The other answer to a question the line asks, as a visible button (7.6: a held line may show two). */
  other?: { label: string; run: () => void };
  menu: MenuAction[];
  /** Further titled groups of choices in the menu (a reminder's snooze choices). */
  groups?: MenuGroup[];
}

type ItemTitle = S["ItemTitle"];

function useTitleWords(): (title: ItemTitle | null | undefined) => string {
  const { t, has } = useWords();
  return (title) => titleWords(title, t, has);
}

/** What the line for the changes since yesterday counted, in plain words: "3 closed, 2 moved, 4 new". */
const SINCE_ACTS = ["closed", "moved", "added", "merged", "dropped", "set_aside", "news"] as const;

function sinceWords(line: QueueLine, t: (key: string, vars?: Record<string, string | number>) => string): string {
  return SINCE_ACTS.filter((k) => ((line.outcome ?? {})[k] ?? 0) > 0)
    .map((k) => t(`queue.since.count.${k}`, { n: (line.outcome ?? {})[k] ?? 0 }))
    .join(", ");
}

/** A promise that has had replies without an answer, and what to do: "Sam replied twice without a date: ask again?" */
function repliedWords(replies: number, name: string, t: (key: string, vars?: Record<string, string | number>) => string): string {
  const times = replies === 1 ? t("queue.replied.once") : replies === 2 ? t("queue.replied.twice") : t("queue.replied.times", { n: replies });
  return t("queue.replied", { name, times });
}

/** What an intake's results were, in the order a person thinks of them: "3 actions, 2 questions". What waits for an answer is the line's title, and a row that couldn't be
 * added is listed in the panel, never said beside something else on Today. */
const INTAKE_KINDS = [...REVIEW_KINDS, "other"] as const;

/** How many things a look-over with nothing to answer lists: every row its panel opens, so the line's number and the panel's are the
 * same count (a row that couldn't be added is one of them). Before the rows are known, the kinds its own words count. */
function intakeTotal(line: QueueLine): number {
  if ((line.items ?? []).length > 0) return line.items!.length;
  const found = (line.outcome ?? {}) as Record<string, number>;
  const listed = [...REVIEW_KINDS, "other", "held", "refused"].reduce((n, k) => n + (found[k] ?? 0), 0);
  return listed || line.count;
}

/** The question itself, for a line that asks one thing; null when it asks more, or doesn't carry it. */
function oneAsked(line: QueueLine, asked: number, t: ReturnType<typeof useWords>["t"]): string | null {
  const waiting = (line.items ?? []).filter((i) => i.held);
  return asked === 1 && waiting.length === 1 ? heldTitle(waiting[0]!.held!, t) : null;
}

/** A name written into the middle of a sentence: "Your inbox" reads "your inbox" there. */
function midSentence(name: string): string {
  return /^Your\s/.test(name) ? `your${name.slice(4)}` : name;
}

export function useIntakeWords(): (line: QueueLine) => string {
  const { tn } = useWords();
  return (line) =>
    INTAKE_KINDS.filter((k) => ((line.outcome ?? {})[k] ?? 0) > 0)
      .map((k) => tn(`queue.intake_review.${k}`, (line.outcome ?? {})[k] ?? 0))
      .join(", ");
}

/** The words a review line counts, "3 actions it added" when it did one kind of thing, else "3 things it did". */
function useReviewCount(): (line: QueueLine) => string {
  const { tn } = useWords();
  return (line) => {
    const { kinds, done, refusedOnly } = reviewParts(line);
    return refusedOnly ? tn("queue.review.refused_only", line.count) : kinds.length === 1 ? tn(`queue.review.${kinds[0]}`, done) : tn("queue.review.things", line.count);
  };
}

/** A line's title (design 7.14): what to do, in a verb. A line that holds one item is titled by the item itself, with its
 * pill saying what it is and its button what to do; a line that groups several says how many. */
export function useLineTitle(): (line: QueueLine) => string {
  // With no AI account there is nothing to start: the line says what waits for one.
  const noAccount = useReadiness() === "none";
  const { t, tn, has } = useWords();
  const titleWords = useTitleWords();
  const firstGoText = useFirstGoText();
  const reviewCount = useReviewCount();
  const { justMe } = useSides();
  return (line) => {
    const what = titleWords(line.title);
    const name = line.person_name ?? "";
    switch (line.kind) {
      case "decision":
        // A decision's or a question's words are what the person answers: whole up to a character bound, else cut (`answerTitle`).
        return answerTitle(line.text ?? "") || t("queue.decision");
      case "question":
        return answerTitle(line.text ?? "") || t("queue.question");
      case "who_is":
        return t("queue.who_is", { name: line.text ?? "" });
      case "owner":
        return t("queue.owner", { text: answerTitle(line.text ?? "", line.due) });
      case "endings":
        return tn("queue.endings", line.count);
      case "held":
        return line.held ? heldTitle(line.held, t) : answerTitle(line.text ?? "", line.due);
      case "draft_offer": {
        const vars = { about: line.text ?? "", name };
        return t(line.state === "offered" ? "queue.offer.title" : line.state === "drafted" ? "queue.offer.drafted.title" : "queue.offer.drafting.title", vars);
      }
      case "same_person":
        return line.sender_address ? t("queue.same_person.sender", { name: line.subject ?? "", address: line.sender_address }) : t(line.subject === line.other ? "queue.same_person.alike" : "queue.same_person", { name: line.subject ?? "", other: line.other ?? "" });
      case "whose":
        // Who it is from comes first, then which side they are on; the item itself is asked about last. Someone new whom the
        // message names is asked about by their side at once.
        return line.state === "item"
          ? line.count === 1
            ? t("queue.whose.item", { text: answerTitle(line.text ?? "").replace(/[.!?\s]+$/, "") })
            : tn("queue.whose.items", line.count)
          : line.state === "who" && !line.subject
            ? t("queue.whose.who_from")
            : t(`queue.whose.${line.state === "new" ? "side" : (line.state ?? "who")}`, { name: name || (line.subject ?? "") });
      case "unfiled":
        // Asking which side: the one other side by name, or, with several, which of them.
        return line.state === "which_side"
          ? line.subject
            ? tn("queue.sides", line.count, { business: line.subject })
            : tn("queue.sides.many", line.count)
          : justMe
            ? tn("queue.unfiled.just_me", line.count)
            : tn("queue.unfiled", line.count);
      case "moved":
        return moveTitle(line, t, tn);
      case "terms":
        return tn("queue.terms", line.count);
      case "project_ending": {
        const project = line.subject ?? "";
        return line.count > 0 ? tn("queue.project_ending", line.count, { project }) : t("queue.project_ending.none", { project });
      }
      case "go":
        return t("queue.go", { what });
      case "first_go":
        // Without an AI account of the person's own the line asks for one, with how many things wait for it underneath.
        return noAccount ? t("queue.no_account") : firstGoText({ count: line.count, estimate: line.estimate_usd ?? null, estimate_max: line.estimate_max_usd, unpriced: line.unpriced });
      case "refused":
        if (line.count > 1) return line.state === "no_person" ? tn("queue.refused.no_person", line.count) : tn("queue.refused.group", line.count);
        return line.title?.kind === "email"
          ? t("queue.refused.email", { who: titleWho(line.title, t) }) + (line.title.topic ? ` · ${line.title.topic}` : "")
          : t("queue.refused", { what });
      case "no_effect":
        return t("queue.no_effect", { title: line.subject ?? "" });
      case "failed":
        if (line.count > 1) return tn("queue.failed.group", line.count);
        return t("queue.failed", { what });
      case "overdue":
        return line.count === 1 && line.subject ? shortTitle(line.subject) : tn("queue.overdue", line.count);
      case "todo_now":
        return (line.parts ?? []).length ? tn(`queue.todo_now.more.${line.state ?? "due"}`, line.count) : shortTitle(line.subject ?? "");
      case "review": {
        const asked = (line.outcome ?? {}).held ?? 0;
        // What the person has to answer is what the line is for, so it is what the line counts, or asks when it is one.
        if (asked > 0) return oneAsked(line, asked, t) ?? tn("queue.review.asks", asked);
        if (!(line.count === 1 && line.subject && !reviewParts(line).refusedOnly)) return reviewCount(line);
        // What the assistant did is said as done, never as an order: "<name> dropped 'X'". Under Decide it stays a question.
        const did = line.did;
        const what = did && `queue.review.did.${did.op}${did.unsent ? ".unsent" : ""}`;
        return did && what && has(what) ? t(what, { item: did.item }) : line.subject;
      }
      case "intake_review": {
        const source = midSentence(line.subject ?? line.source ?? "");
        const asked = (line.outcome ?? {}).held ?? 0;
        if (asked > 0) return oneAsked(line, asked, t) ?? tn("queue.intake_review.asks", asked, { source });
        const { done, refusedOnly } = reviewParts(line);
        if (refusedOnly && done + ((line.outcome ?? {}).other ?? 0) === 0) return tn("queue.intake_review.refused_only", (line.outcome ?? {}).refused ?? 0, { source });
        return tn("queue.intake_review.title", intakeTotal(line), { source });
      }
      case "batches":
        return tn("queue.batches.title", line.count);
      case "send": {
        const q = (line.questions ?? []).length;
        const a = (line.actions ?? []).length;
        return q && a ? tn("queue.send.items", q + a, { name }) : q ? tn("queue.send.questions", q, { name }) : tn("queue.send.actions", a || line.count, { name });
      }
      case "sends":
        return tn("queue.sends.title", (line.parts ?? []).length, { items: tn("queue.sends.items", line.count) });
      case "nudge":
        return t("queue.nudge", { name });
      case "backup":
        return t(line.state === "unset" ? "queue.backup.title.unset" : line.state === "folder_missing" ? "queue.backup.title.missing" : line.state === "unlocked" ? "queue.backup.title.unlocked" : line.state === "key_pending" ? "queue.backup.title.key_pending" : line.state === "place_asked" ? "queue.backup.title.place_asked" : "queue.backup.title");
      case "escalate":
        return t("queue.escalate", { text: shortTitle(line.text ?? "").replace(/[?.!\s]+$/, "") });
      case "answer":
        return t(line.state === "none" ? "queue.answer.none" : "queue.answer", { text: line.text ?? "" });
      case "stale":
        return line.count > 1 ? tn("queue.stale.folded", line.count, { days: line.waiting_days ?? 0 }) : t("queue.stale.one_named", { text: shortTitle(line.subject ?? "") });
      case "needs_date":
        if (line.state === "to_check") return line.subject && line.due ? t("queue.check_date.named", { text: shortTitle(line.subject), date: day(line.due) }) : tn("queue.check_date", line.count);
        // A single one is named: beside a line about another to-do, "1 new to-do" would read as being about that one.
        return line.count === 1 && line.subject ? t("queue.needs_date.named", { text: shortTitle(line.subject) }) : tn("queue.needs_date", line.count);
      case "pattern": {
        const vars = { text: shortTitle(line.text ?? ""), name };
        return tn(`queue.pattern.${line.state ?? "moved"}`, line.count, vars);
      }
      case "capacity": {
        const time = durationWords(line.minutes ?? 0, tn);
        return line.count > 0 ? tn("queue.capacity", line.count, { time }) : t("queue.capacity.none", { time });
      }
      case "clash":
        // One clash is one line, in the words every screen uses: how many meetings overlap and when; a clash for want of travel time
        // says so, with how short it is.
        return clashEach(t, tn, Math.max(2, line.count), `${line.due ? `${weekday(line.due)} ` : ""}${line.starts ? wallTime(line.starts) : ""}`.trim(), line.state === "travel" ? Math.max(1, line.minutes ?? 0) : 0);
      case "tie":
        return t("queue.tie", { text: answerTitle(line.text ?? "").replace(/[.!?\s]+$/, ""), other: line.other ?? "", when: day(line.due) });
      case "same":
        return t("queue.same", { title: line.text ?? "", other: line.other ?? "", when: day(line.due) });
      case "guests":
        return t("queue.guests", { title: line.text ?? "", names: (line.names ?? []).join(", "), when: day(line.due) });
      case "attention":
        return tn(`queue.attention.${line.state === "stopped" ? "stopped" : "quiet"}`, line.count, { kind: t(`queue.attention.kind.${line.text ?? ""}`) });
      case "promise": {
        const vars = { name, text: shortTitle(line.text ?? "", line.due).replace(/[.!?\s]+$/, ""), date: line.due ? day(line.due) : "" };
        if ((line.replies ?? 0) > 0) return repliedWords(line.replies ?? 0, name, t);
        // Someone the person reports to is waited on, never chased (design 6.34).
        const waiting = line.stance === "report_to";
        if (!line.due) {
          const n = line.waiting_days ?? 0;
          return waiting ? tn("queue.promise.wait_undated", n, { ...vars, n }) : tn("queue.promise.chase_undated", n, { ...vars, n });
        }
        if (!line.person) return t("queue.promise.own", vars);
        return waiting ? t("queue.promise.wait", vars) : t("queue.promise.chase", vars);
      }
      case "reminder":
        return reminderTitle(line, t);
      case "reminder_digest":
        return digestTitle(line, t);
      case "date_reminder": {
        // What to do by a day is said only when the day asks it of the person; else the line tells what it is, after its verb. The
        // day is said once: not again when the words say it.
        if (line.plain && line.due) return plainDay(line.plain, line.due, todayOn(new Date()), t);
        // With no plain words for it, the fact's own, without the item number a person never reads here.
        const text = withoutNumbers((line.text ?? "").replace(/[.\s]+$/, ""));
        const what = !line.due || saysDay(text, line.due) ? text : t("queue.date_reminder", { text: withoutDay(text, line.due), date: factDay(line.state, line.due) });
        const key = `queue.date_reminder.${line.state ?? ""}`;
        return dayAsks(line) ? t(key, { what }) : what;
      }
      case "area":
        return t("queue.area", { name: line.text ?? "" });
      case "reply":
        return replyTitle(line, t);
      case "sent_check":
        return sentCheckTitle(line, t);
      case "work_draft":
        return t("queue.work_draft", { text: shortTitle(line.subject ?? "") });
      case "since_yesterday":
        return t(line.state === "first_day" ? "queue.since.title.first_day" : "queue.since.title");
      case "invitation":
        return t("queue.invitation", { title: line.text ?? "" });
      case "meeting_prep":
        return t("queue.meeting_prep", { title: line.text ?? "" });
      case "meeting_capture":
        return t("queue.meeting_capture", { title: line.text ?? "" });
      case "called_off":
        return line.state === "mail" ? t("queue.called_off.mail", { title: line.text ?? "", day: day(line.at) }) : t("queue.called_off", { title: line.text ?? "" });
      case "called_off_todos":
        return t("queue.called_off_todos", { title: line.text ?? "" });
      case "quiet_promise":
        return t("queue.quiet_promise", { name, text: shortTitle(line.text ?? "") });
      default:
        return line.text ?? line.kind;
    }
  };
}

function QueueRow(props: {
  line: QueueLine;
  emphasis: boolean;
  screenPrimary: boolean;
  tinted: boolean;
  demote: boolean;
  ghost: boolean;
  selection: Selection | null;
  /** A line's items open in the rail's column, not under the line. */
  paned: boolean;
  mixed: boolean;
  areasMixed: boolean;
  everySideTag: boolean;
  /** The person chose something in the line's menu, so the line is theirs when it leaves the list. */
  onActed: (key: string) => void;
  onSelect: (selection: Selection | null) => void;
  handlers: QueueHandlers;
}) {
  const { t, tn, has } = useWords();
  const act = useAct();
  const backingUp = useBackingUp();
  // The person's own id, so the overdue line opens the list narrowed to their own to-dos, the ones it counts.
  const me = useQuery({ queryKey: ["me"], queryFn: api.me });
  const titleWords = useTitleWords();
  const lineTitle = useLineTitle();
  const noAccount = useReadiness() === "none";
  const verb = lineVerb(props.line);
  // A status word that only repeats the line's verb ("Review" beside Look over, "Send" beside "Send 3 questions") says nothing.
  const headers = props.line.group === "risk" ? [] : [t(`queue.group.${props.line.group}`)];
  const repeatsHeader = (word: string) => headers.some((header) => word === header || header.startsWith(`${word} `));
  const reviewCount = useReviewCount();
  const intakeWords = useIntakeWords();
  const { justMe } = useSides();
  const slotOf = useSideSlot();
  const sideFilter = useSideFilter();
  const calendarColor = useCalendarColor();
  const one = useOneChange(props.line.request, props.line.kind === "go" || props.line.kind === "no_effect" || props.line.kind === "refused");
  const ref = useRef<HTMLLIElement & HTMLDivElement>(null);
  const { line } = props;
  useShownLineCursor(line.key, ref);
  const open = props.selection !== null;
  // The row the keyboard focus is in is the cursor row: a soft fill and a bar at its left edge.
  // The fill and bar show for the keyboard only: a row that takes the cursor by itself as Today opens shows neither until a key is pressed.
  const [cursor, setCursor] = useState(false);
  const keyboard = useKeyboardInput();
  const opens = opensItems(line);
  const inPlace = open && !props.paned;
  const detailId = `detail-${line.key.replace(/[^A-Za-z0-9_-]/g, "-")}`;
  const readAway = useReadAway();
  const select = (next: boolean, sendBack = false) => {
    if (!next && open) readAway(line, props.selection?.sendBack);
    props.onSelect(next ? { key: line.key, sendBack, asked: newPress() } : null);
  };
  // The cursor goes to the first field of the panel a review opens in.
  const intoPane = () => {
    let tries = 0;
    const look = () => {
      if (tries > 0 && !stillWithTheLine()) return; // the person has gone on to another field meanwhile
      const inner = document.querySelector<HTMLElement>("[data-queue-inspector] textarea, [data-queue-inspector] input, [data-queue-inspector] [data-ui=select]");
      const pane = document.querySelector<HTMLElement>("[data-queue-inspector]");
      if (inner) inner.focus();
      else {
        // A pane with no field (yet) takes the cursor itself, so the keyboard is where the line opened and Esc closes it from there.
        if (tries === 0 && pane && !pane.contains(document.activeElement)) pane.focus();
        if (tries++ < 20) window.setTimeout(look, 50);
      }
    };
    look();
  };
  const choose = () => {
    select(true);
    if (props.paned) intoPane();
  };
  const show: MenuAction = { id: "look", label: t("queue.look_closer"), run: choose };
  const promiseRow = usePromiseChoices(line, () => ref.current?.focus());
  const replyRow = useReplyChoices(line, () => ref.current?.focus());
  const sentRow = useSentCheckChoices(line);
  const draftReview = useTextReview();
  const heldWords = useHeldAnswers(line.changeset ?? "", line.op ?? 0, line.kind === "held" && line.changeset != null && line.op != null ? line.held : null, () => ref.current?.focus());
  const notNow = useNotNow();
  const waysOut = useWaysOut(line);
  const areaMessages = (line.mail ?? []).reduce((all, _, n) => all + (line.mail_told?.[n] ?? 1), 0);
  const offerAnswers = useDraftOffer(line);
  const tieAnswers = useTie();
  const guestAnswers = useGuests();
  const sameAnswers = useSame();
  const attention = useAttention();
  const quietRow = useQuietChoices(line);
  // The offered area's name is a field the person may change before starting it.
  const [areaName, setAreaName] = useState(line.text ?? "");
  // The suggested name is already filled in; the box for another name is behind Rename.
  const [renaming, setRenaming] = useState(false);
  const areaNameId = useId();
  // When its items say more than one side, starting it is picking the side: one answer each, and no plain start.
  const mySides = useSides();
  const areaSides = line.kind === "area" ? (line.choices ?? []).map((id) => ({ id, name: id === mySides.personal ? t("sides.filter.personal") : (mySides.sides.find((s) => s.project === id)?.name ?? "") })).filter((s) => s.name) : [];
  const keepArea = (side?: string) =>
    void act(
      () => api.keepArea(line.subject ?? "", areaName.trim(), side),
      (kept) => ({
        message: tn("queue.area.kept", line.count, { name: areaName.trim() || (line.text ?? "") }),
        undo: () => undoInOrder([() => api.undo(kept.filed), () => api.undo(kept.started)]),
      }),
      undefined,
      { key: line.key, once: `area:${line.subject ?? ""}`, settle: true, kinds: ["project", "action", "note", "question", "fact", "changeset"] },
    );
  const dismissArea = () =>
    void act(
      () => api.dismissArea(line.subject ?? ""),
      (done) => ({
        message: done.mail ? tn("queue.area.dismissed_mail", done.mail, { name: line.text ?? "" }) : t("queue.area.dismissed", { name: line.text ?? "" }),
        undo: () => api.undo(done.changeset),
      }),
      undefined,
      { key: line.key, kinds: ["area_offer"] },
    );
  const choices = useChoices(line);
  const reminderRow = useReminderChoices(line.kind === "reminder" ? (line.actions ?? [])[0] ?? "" : "", line.snoozes ?? [], () => ref.current?.focus());
  // The question of what happened at a meeting opens its box under the row; the cursor goes back to the row when it closes.
  const [capturing, setCapturing] = useState(false);
  const [calledOff, setCalledOff] = useState<false | "date" | "drop">(false);
  const [areaLists, setAreaLists] = useState(false);

  const what = titleWords(line.title);
  // One case, order or saved search is one row, with of how many it is one when there are several.
  const toldAs = (words: string, times: number | undefined, key: "queue.area.told" | "queue.area.told_mail") => (times && times > 1 ? tn(key, times, { text: shortTitle(words) }) : shortTitle(words));
  const title = line.kind === "area" ? t("queue.area", { name: areaName.trim() || (line.text ?? "") }) : lineTitle(line);
  // The line's words, on one line (it is cut with an ellipsis, and the inspector has the rest). What came from outside is
  // said once in the inspector, never on a line.
  const meta = (...parts: Array<string | null | undefined | false>): ReactNode => parts.filter(Boolean).join(" · ");
  const d: Described = (() => {
    switch (line.kind) {
      case "decision":
        return { pill: t(line.state === "unread" ? "queue.pill.unread" : "queue.pill.decision"), tone: "need", meta: meta(what, line.said && t("queue.question.said", { words: line.said }), afterMove(line, t), line.due && t("op.meta.due", { date: day(line.due) }), neededBy(line, t), ...awaiting(line, t)), primary: { label: t(line.state === "unread" ? "queue.act.open" : "queue.act.answer") }, menu: [] };
      case "question":
        return { pill: t("queue.pill.question"), tone: "need", meta: meta(what, line.said && t("queue.question.said", { words: line.said }), afterMove(line, t), neededBy(line, t), ...awaiting(line, t)), primary: { label: t("queue.act.answer") }, menu: [] };
      case "who_is":
        return { pill: t("queue.pill.waiting"), tone: "warn", meta: meta(what, line.count > 1 && tn("queue.who_is.more", line.count - 1)), primary: { label: t("queue.act.pick") }, menu: [] };
      case "owner":
        return { pill: t("queue.pill.waiting"), tone: "warn", meta: meta(line.due && t("op.meta.due", { date: day(line.due) })), primary: { label: t("queue.act.pick_owner") }, menu: [] };
      case "held": {
        const ask = line.held;
        if (!ask || !heldWords) {
          return { pill: t("queue.pill.waiting"), tone: "warn", meta: meta(line.waiting, what), primary: { label: t("queue.act.decide") }, menu: [] };
        }
        // The item as a question with two answers that name the result, the same two in the inspector. The line keeps the
        // words it rests on and who said them; the rest (who was told, why it waits, where it came from) is in the inspector.
        const about = heldItem(ask);
        return {
          pill: t("queue.pill.waiting"),
          tone: "warn",
          meta: [heldYes(ask, t, tn), heldMeta(ask, t), ask.ask !== "project_side" && what].filter(Boolean).join(" · "),
          primary: { ...heldWords.primary, messages: ask.ask === "drop" && draftsNotes(ask.drop_notes) },
          other: heldWords.other,
          menu: [
            ...heldWords.menu,
            // A rule to write over needs its form, which the inspector has.
            ...(heldWords.reword ? [{ id: "reword", label: heldWords.reword.label, run: choose }] : []),
            ...(about && props.handlers.onOpenRecord ? [{ id: "change", label: t("queue.held.a.open"), run: () => props.handlers.onOpenRecord?.(about.kind, about.id) }] : []),
          ],
        };
      }
      case "draft_offer": {
        // One decision: the draft is offered (Create draft, Not now), then being written, then it waits for approval in To send.
        const offered = line.state === "offered";
        const toSend = () => {
          props.handlers.onOpenView?.("work/followups");
          if (line.offer_act) revealOrKeep("act", line.offer_act);
        };
        return {
          pill: t("queue.offer.label"),
          tone: offered ? "warn" : "neutral",
          meta: offered ? meta(line.quote && t("queue.held.quote", { quote: line.quote })) : t(line.state === "drafted" ? "queue.offer.drafted.meta" : "queue.offer.drafting.meta"),
          primary: offered ? { label: t("queue.offer.create"), run: offerAnswers.create } : line.state === "drafted" ? { label: t("queue.offer.open_draft"), run: toSend } : null,
          other: offered ? { label: t("queue.offer.not_now"), run: offerAnswers.notNow } : undefined,
          menu: offered ? [{ id: "view-request", label: t("queue.offer.view"), run: choose }] : [],
        };
      }
      case "same_person":
        return {
          pill: t("queue.pill.question"),
          tone: "need",
          meta: t(`queue.same_person.meta.${line.sender_address ? "sender" : (line.state ?? "name")}`, { shared: line.text ?? "" }),
          primary: { label: t("queue.act.answer") },
          menu: [],
        };
      case "whose": {
        const text = shortTitle(line.text ?? "");
        return {
          pill: t("queue.pill.question"),
          tone: "need",
          meta: line.state === "item" ? t("queue.whose.meta.item") : line.count === 1 ? t("queue.whose.meta.one", { text }) : tn("queue.whose.meta", line.count, { text }),
          primary: { label: t("queue.act.answer") },
          // The draft of a reply that waits on this can be read before it is said who asked.
          menu: (line.reply_actions ?? []).slice(0, 1).map((reply) => ({ id: "read-reply", label: t("queue.reply.read"), run: () => props.handlers.onOpenRecord?.("action", reply) })),
        };
      }
      case "unfiled":
        return {
          pill: t("queue.pill.unfiled"),
          tone: "neutral",
          meta: line.state === "which_side" ? t(line.subject ? "queue.sides.meta" : "queue.sides.meta.many") : t(justMe ? "queue.unfiled.meta.just_me" : "queue.unfiled.meta"),
          // Asking which side: the primary opens the list of sides to pick from (and "File them" stays the way to the
          // unfiled items one by one); otherwise it goes to the unfiled items.
          primary:
            line.state === "which_side"
              ? { label: t("queue.act.pick_side") }
              : { label: t("queue.act.file_them"), run: () => props.handlers.onOpenView?.("records/projects") },
          menu: [],
        };
      case "terms":
        return { pill: t("queue.pill.terms"), tone: "neutral", meta: t("queue.terms.meta"), primary: { label: t("queue.act.answer") }, menu: [] };
      case "endings":
        return { pill: t("queue.pill.waiting"), tone: "warn", meta: what, primary: { label: t("queue.stale.open") }, menu: [] };
      case "project_ending": {
        const cs = line.changeset ?? "";
        const index = line.op ?? 0;
        const project = line.subject ?? "";
        return {
          pill: t("queue.pill.project_ending"),
          tone: "warn",
          meta: meta(what, t(line.untrusted ? "queue.project_ending.meta" : "queue.project_ending.meta.yours")),
          primary: { label: t("queue.stale.open") },
          menu: [
            {
              id: "keep-project",
              label: t("project_ending.keep_project"),
              run: () =>
                void act(
                  async () => {
                    const view = await api.projectEnding(cs, index);
                    await api.chooseProjectEnding(cs, index, { end: false, keep: [] });
                    return [index, ...view.items.map((i) => i.index)];
                  },
                  (indexes) => ({
                    message: t("project_ending.kept_project", { project }),
                    undo: () => undoInOrder(indexes.map((i) => () => undone(api.undeclineOp(cs, i)))),
                  }),
                  undefined,
                  { key: line.key, kinds: ["changeset", "request", "project", "action"] },
                ),
            },
          ],
        };
      }
      case "moved": {
        const after = line.after_move;
        const others = after?.others ?? [];
        const toAsk = after?.to_ask ?? [];
        const open: MenuAction[] = [];
        if (after && props.handlers.onOpenRecord) open.push({ id: "meeting", label: t("queue.moved.open", { what: after.title }), run: () => props.handlers.onOpenRecord!(after.kind, after.record) });
        if (line.changeset) {
          const cs = line.changeset;
          open.push({ id: "undo-run", label: t("queue.moved.undo"), run: () => void act(() => api.undo(cs), () => ({ message: t("queue.moved.undone") }), undefined, { key: line.key }) });
        }
        return {
          pill: t("queue.pill.moved"),
          tone: "warn",
          meta: meta(
            after && t(after.by === "pm" ? "queue.moved.from_you" : "queue.moved.from_input"),
            others.length > 0 && t("queue.moved.others", { names: others.join(", ") }),
            toAsk.length > 0 && t("queue.moved.to_ask", { names: toAsk.join(", ") }),
          ),
          primary: { label: t("queue.act.look_closer") },
          menu: open,
        };
      }
      case "go": {
        const item = one.data;
        return {
          pill: t("queue.pill.go"),
          tone: "warn",
          meta: meta(line.waiting),
          primary: item
            ? { label: t("changes.go"), run: () => void act(() => api.stageGo(item.id, item.version), () => ({ message: t("toast.go") }), undefined, { ...STAGE_WRITES, key: line.key, kinds: ["request"] }) }
            : { label: t("queue.act.open") },
          menu: [],
        };
      }
      case "first_go":
        // Without an AI account Start would start nothing: the one action is to add the account.
        if (noAccount) {
          return {
            pill: t("queue.no_account.label"),
            tone: "warn",
            meta: tn("first_go.no_account", line.count),
            primary: { label: t("queue.no_account.open"), run: () => props.handlers.onAddAccount?.() },
            menu: [],
          };
        }
        return {
          pill: t("queue.pill.go"),
          tone: "warn",
          meta: t("first_go.sub"),
          primary: { label: t("changes.go"), run: () => void act(api.firstGo, () => ({ message: t("toast.go") }), undefined, { key: line.key }) },
          menu: [],
        };
      case "refused":
        if (line.count > 1 && line.state === "no_person" && props.handlers.onOpenGuide) {
          const guide = props.handlers.onOpenGuide;
          return { pill: t("queue.pill.stopped"), tone: "neutral", meta: meta(line.waiting), primary: { label: t("changes.say_who"), run: () => guide("workspace") }, menu: [] };
        }
        if (line.count > 1) return { pill: t("queue.pill.stopped"), tone: "neutral", meta: meta(line.waiting), primary: { label: t("queue.stopped.group.open", { n: line.count }) }, menu: [] };
        {
          // One stopped item: what happened is the title; the way on is Try again, with reading it, skipping it and another account in the menu.
          const item = one.data;
          const skip = () =>
            item &&
            void act(
              () => api.dismiss(item.id, item.version),
              (result) => ({ message: t("toast.skipped_stopped"), undo: () => undone(api.undismiss(item.id, result.version)) }),
              undefined,
              { key: line.key, kinds: ["request"] },
            );
          const link = item?.link;
          const menu: MenuAction[] = [
            ...(link ? [{ id: "read", label: t("queue.refused.read"), run: () => void window.open(link, "_blank", "noopener,noreferrer") }] : []),
            ...(item ? [{ id: "skip", label: t("queue.refused.skip"), run: () => void skip() }] : []),
            { id: "choose", label: t("changes.send_other"), run: () => select(true) },
          ];
          // A stop for want of access to the material's level says which account and level, and its one action lets that account see it.
          const cause = item?.cause?.kind === "data_level" && item.cause.account && item.cause.level ? { account: item.cause.account, level: item.cause.level, because: item.cause.because, side: item.cause.side_name } : null;
          const levelWord = (level: string) => (has(`changes.level.${level}`) ? t(`changes.level.${level}`) : level);
          if (item && cause) {
            return {
              pill: t("queue.pill.stopped"),
              tone: "neutral",
              meta: [t("queue.refused.data_level", { account: cause.account, level: levelWord(cause.level) }), levelBecause(t, cause.level, cause.because, cause.side)].filter(Boolean).join(" "),
              primary: {
                label: item.source_title
                  ? t("changes.allow_data.source", { account: cause.account, level: levelWord(cause.level), source: item.source_title })
                  : t("changes.allow_data", { account: cause.account, level: levelWord(cause.level) }),
                run: () =>
                  void act(
                    () => api.allowData(item.id),
                    (done) => ({ message: t("toast.allowed_data", { account: done.account, level: levelWord(done.level) }) }),
                    undefined,
                    { key: line.key, kinds: ["request"] },
                  ),
              },
              menu,
            };
          }
          return {
            pill: t("queue.pill.stopped"),
            tone: "neutral",
            meta: t("queue.refused.sub"),
            primary: item
              ? { label: t("action.try_again"), run: () => void act(() => api.retry(item.id), () => ({ message: t("toast.retrying") }), undefined, { key: line.key, kinds: ["request"] }) }
              : { label: t("queue.act.open") },
            menu,
          };
        }
      case "failed":
        return { pill: t("queue.pill.stopped"), tone: "neutral", meta: meta(line.waiting), primary: { label: line.count > 1 ? t("queue.stopped.group.open", { n: line.count }) : t("queue.act.open") }, menu: [] };
      case "no_effect": {
        // The person's own words, then two ways on: open the question to answer again, or leave it.
        const item = one.data;
        const leave = () =>
          item &&
          void act(
            () => api.dismiss(item.id, item.version),
            (result) => ({ message: t("toast.dismissed"), undo: () => undone(api.undismiss(item.id, result.version)) }),
            undefined,
            { key: line.key, kinds: ["request"] },
          );
        return {
          pill: t("queue.pill.no_effect"),
          tone: "warn",
          meta: line.text ? t("queue.no_effect.said", { words: line.text }) : "",
          primary: { label: t("queue.no_effect.open"), run: () => props.handlers.onOpenRecord?.("question", line.question ?? "") },
          other: item ? { label: t("queue.no_effect.leave"), run: () => void leave() } : undefined,
          menu: [],
        };
      }
      case "overdue":
        // One late to-do is answered where it stands, like one that is for today.
        if (oneLate(line)) {
          return {
            pill: t("queue.pill.overdue"),
            tone: "danger",
            meta: line.due ? tn("queue.overdue.was_due", line.waiting_days ?? 0, { date: day(line.due) }) : "",
            primary: promiseRow.primary,
            menu: [show, ...promiseRow.menu],
          };
        }
        return {
          pill: t("queue.pill.overdue"),
          tone: "danger",
          meta: !line.due
            ? ""
            : line.count === 1 && line.subject
              ? tn("queue.overdue.was_due", line.waiting_days ?? 0, { date: day(line.due) })
              : tn("queue.overdue.oldest", line.waiting_days ?? 0, { date: day(line.due) }),
          // A to-do is acted on in To-dos and questions, so the line opens that list narrowed to the overdue ones.
          primary: {
            label: t("queue.overdue.open"),
            run: () => {
              chooseFilters({ state: "overdue", person: me.data?.person ?? "" });
              props.handlers.onOpenView?.("work/open");
            },
          },
          menu: [],
        };
      case "review": {
        const held = (line.outcome ?? {}).held ?? 0;
        // The held ops of this change are asked once, on their own lines under Decide; this line says how many and goes there.
        const deciding = line.deciding ?? [];
        const goToDeciding: MenuAction[] =
          deciding.length > 0
            ? [
                {
                  id: "waiting",
                  label: t("queue.review.show_waiting"),
                  run: () => {
                    props.onSelect({ key: deciding[0] ?? "", sendBack: false });
                    window.setTimeout(() => showRow(document.querySelector<HTMLElement>(`[data-line-key="${CSS.escape(deciding[0] ?? "")}"]`)), 0);
                  },
                },
              ]
            : [];
        // A line that holds one item is titled by it, so the counted sentence moves to the words under the title.
        const single = title !== reviewCount(line);
        // Look over opens the batch in the details pane, where each item has "Correct". A batch is a line only while something in it
        // couldn't be recorded; Dismiss lets that go and what was done stays. One that asks the person something names nothing to
        // dismiss: that is answered.
        const changesets = line.changesets ?? [];
        const dismiss: MenuAction[] =
          changesets.length > 0
            ? [
                {
                  id: "dismiss",
                  label: t("queue.review.dismiss"),
                  run: () =>
                    void act(
                      () => api.dismissBatch(changesets),
                      (done) => ({ message: t("toast.review_dismissed"), undo: () => undone(api.bringBackBatch(done)) }),
                      undefined,
                      { key: line.key, kinds: ["changeset", "request"] },
                    ),
                },
              ]
            : [];
        // A batch in which every item was refused has nothing to look over: its way on is Correct (ask again with a note).
        if (reviewParts(line).refusedOnly && line.changeset) {
          return {
            pill: t("queue.pill.review"),
            tone: "neutral",
            meta: meta(single && reviewCount(line), what),
            primary: { label: t("changes.send_back"), run: () => select(true, true) },
            menu: [...goToDeciding, ...dismiss],
          };
        }
        return {
          pill: t("queue.pill.review"),
          tone: "neutral",
          meta: meta(held > 0 ? intakeWords(line) : single && reviewCount(line), what, deciding.length > 0 && tn("queue.review.waits_decide", deciding.length)),
          primary: { label: t("queue.act.look_over") },
          menu: [...goToDeciding, { id: "send-back", label: t("changes.send_back"), run: () => select(true, true) }, ...dismiss],
        };
      }
      case "intake_review":
        // What a new source's first read found: one line for the source, opened in the details pane like any batch.
        return {
          pill: t("queue.pill.review"),
          tone: "neutral",
          meta: meta(intakeWords(line)),
          primary: { label: t("queue.act.look_over") },
          menu: [],
        };
      case "batches":
        // Batches left unopened, as one line, oldest first.
        return {
          pill: t("queue.pill.review"),
          tone: "neutral",
          meta: meta(line.at && t("queue.batches.oldest", { date: day(clockDay(line.at)) })),
          primary: { label: t("queue.act.look_over") },
          menu: [],
        };
      case "send": {
        const q = (line.questions ?? []).length;
        const a = (line.actions ?? []).length;
        return {
          pill: t("queue.pill.send"),
          tone: "need",
          meta: meta(
            q && a ? [tn("queue.send.n_questions", q), tn("queue.send.n_actions", a)].join(" · ") : t("queue.send.ready"),
            // A batch that has waited says since when; one ready today says nothing of it.
            sinceDay(line.ready_since, new Date()) && t("queue.send.ready_since", { day: sinceDay(line.ready_since, new Date()) }),
          ),
          primary: { label: t("queue.act.review_copy") },
          menu: [],
        };
      }
      case "sends":
        // The people who have messages ready, as one line that opens the list of them in Follow-ups (To send).
        return {
          pill: t("queue.pill.send"),
          tone: "need",
          meta: meta(sinceDay(line.ready_since, new Date()) && t("queue.send.ready_since", { day: sinceDay(line.ready_since, new Date()) })),
          primary: { label: t("queue.act.review_copy"), run: () => props.handlers.onOpenView?.("work/followups") },
          menu: [],
        };
      case "nudge": {
        // One line for the person: the first two to-dos that are overdue or due soon with their days, earliest first, and how
        // many more wait; with no dated to-do, what they were asked longest ago.
        const days = line.waiting_days ?? 0;
        const dated = line.due_items ?? [];
        const named = dated.slice(0, 2).map((item) =>
          t(item.overdue ? "queue.nudge.item_late" : "queue.nudge.item_due", { text: shortTitle(item.text, item.due).replace(/[?.!\s]+$/, ""), date: day(item.due) }),
        );
        const more = Math.max(0, line.count - named.length);
        const words =
          named.length > 0
            ? [...named, more > 0 ? tn("queue.nudge.more", more) : ""].filter(Boolean).join(" · ")
            : line.text
              ? [t(line.text.trim().endsWith("?") ? "queue.nudge.asked" : "queue.nudge.owed", { text: shortTitle(line.text).replace(/[.!\s]+$/, "") }), line.count > 1 ? tn("queue.nudge.more", line.count - 1) : ""].filter(Boolean).join(" · ")
              : days === 0
                ? tn("queue.nudge.meta_today", line.count)
                : tn("queue.nudge.meta", line.count, { days });
        const replied = (line.replies ?? 0) > 0 ? repliedWords(line.replies ?? 0, line.person_name ?? "", t) : "";
        return {
          // Nothing has waited a day yet. It may be something they promised, so it never says that anything was sent.
          pill: days === 0 ? t("queue.pill.no_word") : tn("queue.pill.waiting_days", days),
          tone: "warn",
          meta: meta([words, replied].filter(Boolean).join(" · ")),
          primary: { label: t("queue.act.follow_up") },
          menu: [],
        };
      }
      case "backup": {
        // The one place besides the header chip: Back up now runs it, and with no folder the button opens the step that picks one.
        const state = line.state;
        // With more than one place, the line names the one that is behind.
        const place = line.subject ?? "";
        const at = (key: string, values: Record<string, string> = {}) => t(place ? `${key}_at` : key, { place, ...values });
        const age = backupAge({ age_hours: line.age_hours ?? null }, t) ?? "";
        const words =
          state === "unset" ? t("queue.backup.unset") : state === "unlocked" ? t("queue.backup.unlocked") : state === "key_pending" ? t("queue.backup.key_pending") : state === "place_asked" ? t("queue.backup.place_asked") : state === "folder_missing" ? (line.since ? t("queue.backup.missing", { time: clockTime(line.since) }) : t("queue.backup.missing_unknown")) : state === "failed" ? (line.text ? t("queue.backup.settings_unreadable", { reason: line.text }) : at("queue.backup.failed")) : state === "overdue" ? at("queue.backup.overdue", { age }) : state === "smaller" ? at("queue.backup.smaller") : state === "settings" ? t("queue.backup.settings", { reason: line.text ?? "" }) : at("queue.backup.never");
        const run = () => void act(runBackup, (made) => backupSaid(made, t), undefined, { key: line.key, touches: ["today", "status", "backups", "setup", "sync"] });
        // Opened at a new place: the one question, answered at once, and taken back until the next copy is made.
        const say = (answer: "moved" | "copy") =>
          void act(() => api.backupPlace(answer), () => ({ message: t(answer === "moved" ? "toast.backup_place_moved" : "toast.backup_place_copy"), undo: () => undone(api.backupPlaceUndo()) }), undefined, { key: line.key, touches: ["today", "status", "backups", "setup", "sync"] });
        if (state === "place_asked") {
          return {
            pill: t("queue.pill.backup.place_asked"),
            tone: "warn",
            meta: words,
            primary: { label: t("queue.backup.place_moved"), run: () => say("moved") },
            menu: [{ id: "copied", label: t("queue.backup.place_copied"), run: () => say("copy") }],
          };
        }
        return {
          // Never set up or never run is a gap in setup; once it ran and stopped, or fails, it is a risk.
          pill: t(state === "unset" ? "queue.pill.backup.unset" : state === "unlocked" ? "queue.pill.backup.unlocked" : state === "key_pending" ? "queue.pill.backup.key_pending" : state === "never" ? "queue.pill.backup.never" : "queue.pill.backup"),
          tone: state === "failed" || state === "overdue" ? "danger" : "warn",
          // The title is what the person does; the state keeps its one word, then what happened.
          meta: state === "unset" || state === "unlocked" || state === "key_pending" || state === "never" ? words : `${backupWord(state ?? "failed", t)} · ${words}`,
          // No folder, or a folder that isn't there: the one action mends the folder (reconnect or pick another); Back up now,
          // which only keeps a copy on this computer meanwhile, is in the menu.
          primary:
            state === "unlocked"
              ? { label: t("queue.backup.lock"), run: () => props.handlers.onOpenView?.(settingsView("backups")) }
              : state === "key_pending"
                ? { label: t("queue.backup.save_key"), run: () => props.handlers.onOpenView?.(settingsView("backups")) }
              : state === "unset" || state === "folder_missing"
                ? { label: t("queue.backup.pick"), run: () => props.handlers.onOpenGuide?.("backup") }
                : { label: t(backingUp ? "backup.running" : "backup.now"), run, loading: backingUp },
          menu: state === "folder_missing" ? [{ id: "now", label: t(backingUp ? "backup.running" : "backup.now"), run, disabled: backingUp }] : [],
        };
      }
      case "escalate": {
        const days = line.waiting_days ?? 0;
        return {
          pill: tn("queue.pill.waiting_days", days),
          tone: "warn",
          meta: tn("queue.escalate.meta", line.count, { name: line.person_name ?? "" }),
          primary: { label: t("queue.escalate.pick") },
          menu: [],
        };
      }
      case "capacity":
        return {
          pill: t("queue.pill.capacity"),
          tone: "warn",
          meta: line.needed_minutes ? t("queue.capacity.meta", { needed: durationWords(line.needed_minutes, tn) }) : undefined,
          primary: line.count > 0 ? { label: t("queue.capacity.look") } : null,
          menu: [],
        };
      case "clash": {
        // Ways out that exist: open either meeting, or say the clash is fine. Moving or declining one needs a calendar
        // connection that can write, which is not offered here.
        const open = props.handlers.onOpenRecord;
        const ways: MenuAction[] = [];
        // An event the app keeps no entry for opens the page of what its calendar says.
        const firstPage = line.entry ? ["event", entryOnDate(line.entry, line.occurrence)] : line.event_page ? [EVENT_PAGE, line.event_page] : null;
        const secondPage = line.other_entry ? ["event", entryOnDate(line.other_entry, line.other_occurrence)] : line.other_event_page ? [EVENT_PAGE, line.other_event_page] : null;
        if (firstPage && open) ways.push({ id: "open-first", label: t("queue.clash.open_named", { name: line.text ?? "" }), run: () => open(firstPage[0], firstPage[1]) });
        if (secondPage && open) ways.push({ id: "open-second", label: t("queue.clash.open_named", { name: line.other ?? "" }), run: () => open(secondPage[0], secondPage[1]) });
        ways.push({ id: "fine", label: t("queue.clash.fine"), run: () => notNow(line.key, t("queue.clash.fine_done")) });
        // The time between the meetings is what the travel time asked for less what falls short.
        const needed = line.travel_minutes ?? 0;
        const between = Math.max(0, needed - (line.minutes ?? 0));
        const travel =
          line.place && line.other_place
            ? tn("queue.clash.meta.travel", between, { need: durationWords(needed, tn), from: line.place, to: line.other_place })
            : tn("queue.clash.meta.travel_apart", between, { need: durationWords(needed, tn) });
        // Which calendars the two are in, so two meetings of different accounts are told apart: each by its name, marked with its color,
        // each a part of its own in the meta line (no word between them), and one calendar named once.
        // The side each meeting is on is told by the side's own mark; a calendar that serves no side is named by itself.
        // An address in a calendar's name is left out of what is read (it is the tooltip).
        const names = [...new Set([line.source_name, line.other_source_name].filter((n): n is string => !!n))];
        const bare = (name: string) => name.replace(/[,:]?\s*[\w.+-]+@[\w.-]+/g, "").trim() || name;
        const onSides = line.sides?.length ? line.sides : line.side ? [line.side] : [];
        const calendars =
          onSides.length > 0
            ? onSides.map((side) => (
                <span key={side} className={styles.mp} title={names.join(", ") || undefined}>
                  <SideMark side={side} />
                </span>
              ))
            : names.map((name) => (
                <span key={name} className={styles.mp}>
                  <span className={styles.markName}>
                    <MarkDot kind="calendar" color={calendarColor(name)} />
                    <span className={styles.markText} title={name}>
                      {bare(name)}
                    </span>
                  </span>
                </span>
              ));
        // The meetings by their names, now that the line's title says only how many overlap and when.
        const named = (line.count > 2 ? tn("queue.clash.names_more", line.count - 2, { text: line.text ?? "", other: line.other ?? "" }) : t("queue.clash.names", { text: line.text ?? "", other: line.other ?? "" }));
        // When the two meetings overlap: the day and the minutes they share (the day alone when the clock times are not known).
        const startsAt = [line.starts, line.other_starts].filter((x): x is string => !!x).sort().pop();
        const endsAt = [line.ends, line.other_ends].filter((x): x is string => !!x).sort()[0];
        const dayWord = line.due && clockDay(line.due) === todayOn(new Date()) ? t("today.agenda.today") : day(line.due);
        const whenWords = startsAt && endsAt && line.state !== "travel" ? `${dayWord} ${t("today.agenda.range", { start: clockTime(startsAt), end: clockTime(endsAt) })}` : dayWord;
        // With more than two, the minutes are those of the two named first, and the line says so.
        const how = line.state === "travel" ? travel : line.count > 2 ? tn("queue.clash.meta.overlap_pair", line.minutes ?? 0, { text: line.text ?? "", other: line.other ?? "" }) : tn("queue.clash.meta.overlap", line.minutes ?? 0);
        return {
          pill: "",
          tone: "warn",
          // The facts (when, and how far they overlap or fall short) are one line; the calendars the two meetings are in are a second.
          // Each part is its own item of its line, so a narrow window moves a whole part down and never leaves a separator stranded.
          meta: (
            <>
              <span className={styles.metaLine}>
                <span className={styles.mp}>
                  <strong>{whenWords}</strong>
                </span>
                <span className={styles.mp}>{line.state === "travel" ? how : <strong>{how}</strong>}</span>
              </span>
              <span className={styles.metaLine}>
                {calendars}
                <span className={styles.mp}>{named}</span>
              </span>
            </>
          ),
          // The fix is the first thing offered: a note that the person will be late, written into Ask for them to send or change.
          primary: { label: t("clash.panel.late"), run: () => requestAsk(clashLateRequest(t, line.state === "travel" ? "travel" : "overlap", [{ title: line.text ?? "", starts: line.starts }, { title: line.other ?? "", starts: line.other_starts }], line.due ? weekdayLong(line.due) : "")) },
          menu: [show, ...ways],
        };
      }
      case "tie": {
        // A calendar entry on the to-do's day whose title and the to-do's words contain one another: tie it, or not this one.
        const action = (line.actions ?? [])[0] ?? "";
        const text = shortTitle(line.text ?? "").replace(/[.!?\s]+$/, "");
        const other = line.other ?? "";
        return {
          pill: t("queue.pill.tie"),
          tone: "neutral",
          meta: t("queue.tie.meta"),
          primary: { label: t("queue.tie.yes"), run: () => void tieAnswers.tie(action, text, other) },
          other: { label: t("queue.tie.no"), run: () => void tieAnswers.notThis(action, text, other) },
          menu: [show],
        };
      }
      case "same": {
        // An entry made from an input looks like a calendar event at the same moment: one entry only when the person says so.
        const entry = line.entry ?? "";
        const title = line.text ?? "";
        const other = line.other ?? "";
        return {
          pill: t("queue.pill.same"),
          tone: "neutral",
          meta: t("queue.same.meta", {
            made: line.state && line.subject ? t(`queue.same.made.${line.state}`, { title: shortTitle(line.subject) }) : t("queue.same.made.unknown"),
            calendar: line.other_source_name ?? t("queue.same.calendar"),
          }),
          primary: { label: t("queue.same.yes"), run: () => void sameAnswers.same(entry, title) },
          other: { label: t("queue.same.no"), run: () => void sameAnswers.different(entry, title, other) },
          menu: [show],
        };
      }
      case "guests": {
        // A plain entry's title names known people: they are guests only when the person says so.
        const entry = line.entry ?? "";
        const title = line.text ?? "";
        const names = (line.names ?? []).join(", ");
        return {
          pill: t("queue.pill.guests"),
          tone: "neutral",
          meta: t("queue.guests.meta"),
          primary: { label: t("queue.guests.yes"), run: () => void guestAnswers.confirm(entry, title, names) },
          other: { label: t("queue.guests.no"), run: () => void guestAnswers.notThem(entry, title, names) },
          menu: [show],
        };
      }
      case "attention": {
        // The person's own taps reached a threshold: ask once whether to quiet (or stop) the kind. Nothing changes until they say.
        const kind = line.text ?? "";
        const stopping = line.state === "stopped";
        return {
          pill: t("queue.pill.attention"),
          tone: "neutral",
          meta: t("queue.attention.meta"),
          primary: stopping
            ? { label: t("queue.attention.stop_yes"), run: () => void attention.stop(kind) }
            : { label: t("queue.attention.quiet_yes"), run: () => void attention.quiet(kind) },
          other: { label: t("queue.attention.keep"), run: () => void attention.keep(kind) },
          menu: [show],
        };
      }
      case "pattern": {
        // The choices the line offers: the first is the main button, the second sits beside it, the rest are in the menu.
        const [first, second, ...rest] = choices;
        const open: MenuAction[] =
          line.person && props.handlers.onOpenRecord ? [{ id: "open-person", label: t("queue.pattern.open_person", { name: line.person_name ?? "" }), run: () => props.handlers.onOpenRecord?.("person", line.person ?? "") }] : [];
        return {
          pill: t(`queue.pill.pattern.${line.state ?? "moved"}`),
          tone: "neutral",
          meta: undefined,
          primary: first ? { label: first.label, run: first.run } : null,
          other: second ? { label: second.label, run: second.run } : undefined,
          menu: [...rest.map((c) => ({ id: c.id, label: c.label, run: c.run })), ...open],
        };
      }
      case "answer":
        return {
          pill: t(line.state === "none" ? "queue.pill.answer.none" : "queue.pill.answer"),
          tone: line.state === "none" ? "warn" : "neutral",
          meta: null,
          primary: { label: t(line.state === "none" ? "queue.answer.none.open" : "queue.answer.open"), run: () => void (line.request && props.handlers.onOpenAnswer?.(line.request)) },
          menu: [],
        };
      case "stale": {
        // Several to-dos are one line that opens To-dos filtered to the ones nobody has touched, where each is kept or dropped.
        if (line.count > 1)
          return {
            pill: t("queue.pill.stale"),
            tone: "neutral",
            meta: null,
            primary: {
              label: t("queue.stale.open"),
              run: () => {
                chooseFilters({ state: "stale" });
                props.handlers.onOpenView?.("work/open");
              },
            },
            menu: [],
          };
        // One to-do is a line of its own: Drop (what the assistant suggests, the line's one button), Keep as a plain link beside it, and Snooze in the menu.
        const [first, second, ...rest] = [...choices.filter((c) => c.id === "drop"), ...choices.filter((c) => c.id === "keep"), ...choices.filter((c) => c.id !== "drop" && c.id !== "keep")];
        return {
          pill: t("queue.pill.stale"),
          tone: "neutral",
          meta: tn("queue.stale.meta", line.waiting_days ?? 0),
          primary: first ? { label: first.label, run: first.run } : { label: t("queue.stale.open"), run: () => props.handlers.onOpenRecord?.("action", line.actions?.[0] ?? "") },
          other: second ? { label: second.label, run: second.run } : undefined,
          menu: rest.map((c) => ({ id: c.id, label: c.label, run: c.run })),
        };
      }
      case "needs_date":
        // One line for all of them: they open under it, each with its date box.
        return {
          pill: t(line.state === "to_check" ? "queue.pill.check_date" : "queue.pill.needs_date"),
          tone: "neutral",
          meta: tn(line.state === "to_check" ? "queue.check_date.meta" : "queue.needs_date.meta", line.count),
          primary: { label: tn(line.state === "to_check" ? "queue.check_date.open" : "queue.needs_date.open", line.count) },
          menu: [],
        };
      case "promise": {
        const days = line.waiting_days ?? 0;
        // A date still ahead and no date at all are the waiting-ons that ask for a nudge early; only a passed date is late.
        const pill = !line.due ? t("queue.pill.undated") : days > 0 ? t("queue.pill.overdue") : t("queue.pill.due_soon");
        const meta = !line.due ? t("queue.promise.undated") : days > 0 ? tn("queue.promise.late", days, { n: days }) : days === 0 ? t("queue.promise.today") : tn("queue.promise.ahead", -days, { n: -days });
        return {
          pill,
          tone: days > 0 ? "danger" : "warn",
          meta,
          primary: promiseRow.primary,
          menu: [show, ...promiseRow.menu],
        };
      }
      case "todo_now":
        // What more than a few leave over is one line that lists them under itself, each with its own Done.
        if ((line.parts ?? []).length) return { pill: "", tone: "neutral", meta: undefined, primary: { label: tn("queue.todo_now.show", line.count) }, menu: [] };
        return { pill: "", tone: "neutral", meta: todoNowWords(line, t), primary: promiseRow.primary, menu: [show, ...promiseRow.menu] };
      case "reminder":
        return {
          pill: t("queue.pill.reminder"),
          tone: line.late ? "danger" : "warn",
          meta: undefined,
          primary: { label: t("queue.reminder.done"), run: reminderRow.done, done: true },
          menu: [reminderRow.note],
          groups: reminderRow.groups,
        };
      case "reminder_digest":
        return { pill: t("queue.pill.reminder"), tone: "neutral", meta: undefined, primary: { label: t("queue.reminder.show") }, menu: [] };
      case "date_reminder": {
        const openFact = line.fact ? { label: t("queue.act.open_fact"), run: () => props.handlers.onOpenRecord?.("fact", line.fact ?? "") } : null;
        return {
          pill: "",
          tone: "warn",
          // The day is in the title; what is left to say is whether they have to do anything.
          meta: meta(dayTodo(line, t)),
          primary: waysOut.gotIt ?? openFact,
          menu: [...(opens ? [show] : []), ...(waysOut.gotIt && openFact ? [{ id: "open-fact", ...openFact }] : [])],
        };
      }
      case "area":
        return {
          pill: t("queue.pill.area"),
          tone: "neutral",
          // How much it would take and the reason the assistant gave; what that is, is behind one press.
          meta: meta(areaSides.length > 1 && t("queue.area.which_side"), tn("queue.area.meta", line.count), areaMessages > 0 ? tn("queue.area.meta_mail", areaMessages) : "", line.reason),
          primary: areaSides.length > 1 ? { label: t("queue.area.keep_on", { side: areaSides[0].name }), run: () => keepArea(areaSides[0].id) } : { label: t("queue.area.keep"), run: () => keepArea() },
          other: areaSides.length > 1 ? { label: t("queue.area.keep_on", { side: areaSides[1].name }), run: () => keepArea(areaSides[1].id) } : undefined,
          menu: [
            ...areaSides.slice(2).map((s) => ({ id: `on-${s.id}`, label: t("queue.area.keep_on", { side: s.name }), run: () => keepArea(s.id) })),
            { id: "rename", label: t("queue.area.rename"), run: () => setRenaming(true) },
            { id: "never", label: t("queue.area.never"), run: dismissArea },
          ],
        };
      case "reply":
        // Closed, the line says who is owed what; its draft is read before it can be copied, since copying approves it.
        return {
          pill: t("queue.pill.reply"),
          tone: "warn",
          meta: meta(),
          primary: !open && replyRow.primary?.id === COPY_REPLY ? { label: t("queue.reply.read") } : replyRow.primary,
          menu: open ? replyRow.menu : [show, ...replyRow.menu.filter((entry) => entry.id !== COPY_REPLY)],
        };
      case "work_draft":
        return {
          pill: t("queue.pill.work_draft"),
          tone: "warn",
          meta: meta(t("queue.work_draft.meta")),
          primary: { label: t("work.hand.review"), run: () => line.draft && draftReview.open(line.draft, () => ref.current) },
          menu: [{ id: "todo", label: t("queue.act.open"), run: () => props.handlers.onOpenRecord?.("action", line.actions?.[0] ?? "") }],
        };
      case "sent_check":
        return { pill: t("queue.pill.sent_check"), tone: "warn", meta: meta(), primary: sentRow.primary, menu: sentRow.menu };
      case "since_yesterday":
        // Look over opens the list, and opening it is what marks it seen: the line goes until something new happens.
        return {
          pill: t("queue.pill.since"),
          tone: "neutral",
          meta: sinceWords(line, t),
          primary: { label: t("queue.since.open"), run: () => props.handlers.onOpenView?.("work/since") },
          menu: [],
        };
      case "invitation":
        return {
          pill: t("queue.pill.invitation"),
          tone: "need",
          meta: meta(line.at && dateAndTime(line.at), line.subject && t("queue.invitation.from", { name: line.subject })),
          primary: { label: t("queue.act.reply_invitation"), run: () => props.handlers.onOpenRecord?.("event", line.event ?? "") },
          menu: [],
        };
      case "meeting_prep": {
        const names = line.names ?? [];
        const extra = line.count - names.length;
        const who = line.count === 0 && names.length === 0 ? "" : names.length === 0 ? tn("queue.meeting_prep.with_unlisted", line.count) : extra > 0 ? tn("queue.meeting_prep.with_and", extra, { names: names.join(", ") }) : t("queue.meeting_prep.with", { names: names.join(", ") });
        return {
          pill: t("queue.pill.meeting_prep"),
          tone: "neutral",
          meta: meta(line.at && dateAndTime(line.at), who, (line.open_items ?? 0) > 0 && tn("queue.meeting_prep.open", line.open_items ?? 0), line.state === "no_agenda" && t("queue.meeting_prep.no_agenda")),
          primary: { label: t("queue.act.prep"), run: () => props.handlers.onOpenRecord?.("event", entryOnDate(line.event ?? "", line.occurrence)) },
          menu: [],
        };
      }
      case "called_off": {
        const mail = line.state === "mail";
        const own = line.state === "own" || mail;
        const event = line.event ?? "";
        return {
          pill: t("queue.pill.called_off"),
          tone: "warn",
          meta: meta(line.at && dateAndTime(line.at), own ? undefined : t("queue.called_off.connected"), line.count > 0 && tn("queue.called_off.todos", line.count)),
          primary: own
            ? { label: t(mail ? "queue.act.rebook" : "queue.act.new_date"), run: () => setCalledOff("date") }
            : { label: t("queue.act.open_entry"), run: () => props.handlers.onOpenRecord?.("event", event) },
          menu: [{ id: "drop-entry", label: t(mail ? "queue.act.let_go" : "queue.act.drop_entry"), run: () => setCalledOff("drop") }],
        };
      }
      case "called_off_todos": {
        const event = line.event ?? "";
        const todos = tn("queue.called_off.todos", line.count);
        return {
          pill: t("queue.pill.called_off_todos"),
          tone: "warn",
          meta: meta(todos),
          primary: { label: t("queue.act.keep_todos"), run: () => void act(() => api.keepEventTodos(event), (r) => ({ message: t("queue.called_off.kept", { title: line.text ?? "" }), undo: () => api.undo(r.changeset ?? "") }), undefined, { key: line.key, kinds: ["action", "changeset"] }) },
          menu: [{ id: "drop-todos", label: t("queue.act.drop_todos"), run: () => void act(() => api.dropEventTodos(event), (r) => ({ message: t("queue.called_off.dropped", { title: line.text ?? "" }), undo: () => api.undo(r.changeset ?? "") }), undefined, { key: line.key, kinds: ["action", "changeset"] }) }],
        };
      }
      case "meeting_capture":
        return {
          pill: t("queue.pill.meeting_capture"),
          tone: "warn",
          meta: meta(line.at && t("queue.meeting_capture.ended", { when: dateAndTime(line.at) })),
          primary: { label: t("queue.act.capture"), run: () => setCapturing(true) },
          menu: [],
        };
      case "quiet_promise": {
        const n = line.waiting_days ?? 0;
        return {
          pill: t("queue.pill.quiet_promise"),
          tone: "warn",
          meta: meta(t(line.promised === false ? (line.state === "from" ? "queue.quiet_promise.from_them" : "queue.quiet_promise.for_them") : line.state === "from" ? "queue.quiet_promise.from" : "queue.quiet_promise.to"), tn("queue.quiet_promise.days", n), line.due && t("queue.quiet_promise.due", { date: day(line.due) })),
          primary: { label: t("queue.act.open_person"), run: () => props.handlers.onOpenRecord?.("person", line.person ?? "") },
          menu: quietRow.menu,
          groups: quietRow.groups,
        };
      }
      default:
        // A kind the screen has no words for yet still shows, so nothing the engine ranks is hidden.
        return { pill: "", tone: "neutral", meta: meta(line.waiting), primary: null, menu: [] };
    }
  })();

  // A suggestion can be put off until something about it changes; what is due cannot.
  // The backup line is put off only as the nudge to pick a folder; a failed or old copy stays until it is mended.
  // Which lines that wait can be put off is the engine's to say (`ways`); a dated fact's days are in its own group.
  const waits = hasWay(line, "later") && !hasWay(line, "done");
  const offerable = SUGGESTION_KINDS.has(line.kind) || isQuestion(line) || waits || (line.kind === "backup" && (line.state === "unset" || line.state === "unlocked"));
  // Not now on a question or the backup nudge says the day it comes back (the line's `until`).
  const comesBack = line.kind === "backup" || isQuestion(line) || waits;
  const notNowMessage = comesBack ? (put: { until?: string | null }) => (put.until ? t("queue.backup.not_now_back", { day: day(put.until) }) : t("queue.notnow.done")) : undefined;
  const menu: MenuAction[] = [...d.menu, ...waysOut.menu, ...(offerable ? [{ id: "not-now", label: t("queue.notnow"), run: () => notNow(line.key, notNowMessage) }] : [])];
  const groups = [...(d.groups ?? []), ...waysOut.groups];
  useRowKeys(ref, { toggle: opens ? () => (props.paned && !open ? choose() : select(!open)) : undefined });
  // Under one side's filter, a line that is on no side (the app's own, or about all of them) says so, so it is never read as that side's.
  const everySide = props.everySideTag && sideFilter.choice !== "all" && onNoSide(line) ? <span className={styles.tag} data-every-side="">{t("queue.every_side")}</span> : null;
  // A line on one of the person's sides names it in its meta line, after a mark in the side's color; the title keeps only the
  // project's own tag. With no sides to tell apart, the tag stays as it was.
  const slot = slotOf(line.side);
  // A question that is asked once for messages of more than one side names each of them, as it stands under each. A clash line names its
  // sides itself, with the meetings.
  const shared = line.kind === "who_is" ? (line.sides ?? []).filter((side) => slotOf(side) !== null) : [];
  const sideMark =
    shared.length > 0 ? (
      <span data-sides={shared.join(" ")}>
        {shared.map((side) => (
          <span key={side} className={styles.mp}>
            <SideMark side={side} />
          </span>
        ))}
      </span>
    ) : slot !== null && line.side_name && line.kind !== "clash" ? (
      <span data-side={line.side ?? undefined}>
        <SideMark side={line.side} />
      </span>
    ) : null;
  const project = props.mixed && (line.project_name || (line.side_name && !sideMark)) ? <ProjectTag name={line.project_name} parent={line.parent_name} side={sideMark ? null : line.side_name} className={styles.tag} /> : null;
  // The area's own tag, unless the project's tag says it already: the area is the project, or the one it is part of.
  const areaSaid = !!project && (line.project === line.area || line.project_name === line.area_name || line.parent_name === line.area_name);
  const area = props.areasMixed && line.area_name && !areaSaid ? <span className={styles.tag} data-area={line.area}>{t("queue.area_tag", { area: line.area_name })}</span> : null;
  const metaNode: ReactNode = !d.meta && !sideMark ? undefined : sideMark ? (typeof d.meta === "string" || !d.meta ? <>{d.meta ? <span className={styles.mp}>{d.meta}</span> : null}<span className={styles.mp}>{sideMark}</span></> : <>{d.meta}<span className={styles.mp}>{sideMark}</span></>) : d.meta;
  // What marks the line in its 24px slot: the kind of line as an icon, or, for a line with none, the color of its side.
  const icon = leadIcon(line);
  // The queue's groups are lists of their own, and their titles start on one edge across them: a line with no mark keeps its slot
  // (an empty span) so a group of plain lines does not give up the width the next group's icons need.
  const lead: ReactNode = icon ? <Icon name={icon} /> : slot !== null ? <MarkDot kind="side" slot={slot} /> : <span aria-hidden="true" />;
  // The first Decide line carries the screen's one filled button; a review that is open has it instead.
  const filled = (props.emphasis || props.screenPrimary) && !props.demote && !!d.primary && !d.primary.messages;
  // A to-do for today carries none either: nothing is wrong with it. Work that stopped is a line at risk, but not a risk of its own: it carries no tint or edge, so the red goes only to what is
  // wrong now (an account not read, a clash) and "Stopped" is said in words.
  const state = line.group === "risk" && line.kind !== "refused" && line.kind !== "todo_now" ? (props.tinted ? "danger" : undefined) : props.emphasis ? "decide" : undefined;
  const onClick = (event: React.MouseEvent) => {
    // The line's own words open and close it. What is opened under it is its own: a tick's label, or words being selected to copy, never folds it.
    const at = event.target as HTMLElement;
    if (!event.currentTarget.contains(at) || at.closest("button, a, input, textarea, select, [role='menuitem'], [data-row-extra]")) return;
    if (opens) {
      select(!open);
      if (props.paned && !open) intoPane();
    }
  };
  // The button that opened a line under itself closes it again.
  // What is opened may hold the line's own answers: they are there once, never on the row above them as well.
  const answersInside = inPlace && (line.kind === "held" || line.kind === "draft_offer") && !!d.other;
  const closes = inPlace && !!d.primary && (!d.primary.run || answersInside);
  const Press = d.primary?.done && !closes ? DoneButton : Button;
  const primary: ReactNode = d.primary ? (
    <InRowActions.Provider value={!filled}>
      {/* The other answer is always a plain text button to the left of the one button, so the choice that keeps things as they are is in the same place on every row. */}
      {d.other && !answersInside && (
        <Button size="sm" variant="quiet" data-key="other" aria-describedby={`${detailId}-title`} onClick={d.other.run}>
          {d.other.label}
        </Button>
      )}
      <Press
        size="sm"
        variant="primary"
        data-key="primary"
        loading={d.primary.loading}
        aria-disabled={d.primary.loading || undefined}
        aria-expanded={closes || (!d.primary.run && opens) ? open : undefined}
        aria-controls={closes || (!d.primary.run && opens && !props.paned) ? detailId : undefined}
        aria-describedby={`${detailId}-title`}
        onClick={closes ? () => select(false) : (d.primary.run ?? choose)}
      >
        {answersInside || closes ? t("queue.hide_details") : d.primary.label}
      </Press>
    </InRowActions.Provider>
  ) : undefined;
  const asksBelow = open && !props.paned && (line.kind === "decision" || line.kind === "question");
  // A line settled somewhere else stays where it was, said so and with nothing to press, until the person moves on.
  if (props.ghost)
    return (
      <Row
        as="div"
        ref={ref}
        data-queue-line={line.kind}
        data-line-key={line.key}
        data-ghost=""
        aria-label={line.assistant_settles ? t("queue.worked_out_named", { title }) : t("queue.settled_named", { title })}
        role="group"
        title={<s id={`${detailId}-title`}>{title}</s>}
        meta={withStatus(d.pill ? { word: d.pill } : null, t(line.assistant_settles ? "queue.worked_out" : "queue.settled"))}
      />
    );
  return (
    <Row
      as="div"
      ref={ref}
      selected={open || (cursor && keyboard)}
      onFocus={() => setCursor(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setCursor(false);
      }}
      className={line.kind === "clash" ? styles.plain : undefined}
      // The backup line sits in Finish setting up, whose rows have no menu; its Not now (and Back up now) must stay reachable.
      keepActions={line.kind === "backup" && (line.state === "unset" || line.state === "folder_missing" || line.state === "unlocked")}
      lead={lead}
      data-state={state}
      data-queue-line={line.kind}
      data-line-key={line.key}
      aria-label={title}
      aria-describedby={line.notes ? `${detailId}-notes` : undefined}
      role="group"
      // What the person is asked to decide wraps whole; other lines keep two lines and a tip.
      clamp={line.group === "decide" || line.kind === "decision" || line.kind === "question" || d.other ? undefined : title}
      title={
        <>
          <RowType verb={verb} />
          <span id={`${detailId}-title`} title={line.notes ?? undefined}>
            {title}
            {area}
            {project}
            {everySide}
            <ViewTags views={line.views} className={styles.tag} />
          </span>
          {line.notes && (
            <span id={`${detailId}-notes`} className="sr">
              {line.notes}
            </span>
          )}
        </>
      }
      meta={withStatus(d.pill && !repeatsHeader(d.pill) ? { tone: d.tone, word: d.pill } : null, metaNode)}
      // A line's detail is one short clause that wraps at a word; it is never cut with an ellipsis.
      primary={primary}
      // A question answered under its line brings its own menu: one menu of that name at a time.
      menu={!asksBelow && (menu.length > 0 || groups.length > 0) ? <RowMenu label={title} actions={menu} groups={groups} onChosen={() => props.onActed(line.key)} /> : undefined}
      onClick={onClick}
    >
      {line.kind === "reminder" && reminderRow.form}
      {line.kind === "held" && heldWords?.noting && heldWords.other && (
        <NoteBox sends={[{ label: heldWords.other.label, run: heldWords.declineWithNote }]} onClose={heldWords.closeNote} />
      )}
      {line.kind === "area" && (
        <Button size="sm" variant="quiet" aria-expanded={areaLists} aria-controls={areaLists ? `${detailId}-takes` : undefined} onClick={() => setAreaLists(!areaLists)}>
          {areaLists ? t("queue.area.hide") : t("queue.area.show")}
        </Button>
      )}
      {line.kind === "area" && areaLists && (
        <div id={`${detailId}-takes`}>
          <ItemList aria-label={t("queue.area.items")} data-area-items="">
            {(line.names ?? []).map((words, n) => (
              <Item key={n} single data-area-item="">
                {toldAs(words, line.names_told?.[n], "queue.area.told")}
              </Item>
            ))}
          </ItemList>
          {areaMessages > 0 && (
            <>
              <p className="hint">{tn("queue.area.mail", areaMessages)}</p>
              <ItemList aria-label={t("queue.area.mail_list")} data-area-mail="">
                {(line.mail ?? []).map((subject, n) => (
                  <Item key={n} single data-area-message="">
                    {toldAs(subject, line.mail_told?.[n], "queue.area.told_mail")}
                  </Item>
                ))}
              </ItemList>
            </>
          )}
        </div>
      )}
      {line.kind === "area" && renaming && (
        <div className="answer-form">
          <label className="hint" htmlFor={areaNameId}>
            {t("queue.area.name")}
          </label>
          <input id={areaNameId} type="text" value={areaName} onChange={(e) => setAreaName(e.target.value)} autoFocus />
        </div>
      )}
      {line.kind === "meeting_capture" && capturing && line.event && (
        <CaptureForm
          event={line.event}
          occurrence={line.occurrence}
          title={line.text ?? ""}
          onClose={() => {
            setCapturing(false);
            ref.current?.focus();
          }}
        />
      )}
      {line.kind === "called_off" && calledOff === "date" && line.event && (
        <NewDateForm event={line.event} title={line.text ?? ""} onClose={() => { setCalledOff(false); ref.current?.focus(); }} />
      )}
      {line.kind === "called_off" && calledOff === "drop" && line.event && (
        <DropForm event={line.event} title={line.text ?? ""} onClose={() => { setCalledOff(false); ref.current?.focus(); }} />
      )}
      {draftReview.dialog}
      {line.kind === "reply" && (
        <>
          <ReplyWarnings line={line} />
          {replyRow.form}
        </>
      )}
      {(inPlace || promiseRow.form) && (
        <>
          {inPlace && (
            <div id={detailId} className={styles.detail} data-inset="">
              <LineDetail line={line} sendBack={props.selection?.sendBack} asked={props.selection?.asked} onOpenGuide={props.handlers.onOpenGuide} />
              {!closes && (
                <div className={styles.detailEnd}>
                  <Button size="sm" variant="quiet" onClick={() => select(false)}>
                    {t("queue.hide_details")}
                  </Button>
                </div>
              )}
            </div>
          )}
          {promiseRow.form}
        </>
      )}
    </Row>
  );
}
