// Follow-ups by person (design 7.5): other people only, A to Z, each with one clean message to copy, then mark sent. The person's
// own to-dos, decisions and questions are one row at the top that opens them where they are kept. The To send tab also holds what
// waits for the person's approval to go out (design 7.4), above the messages, in one list | detail. The message can be edited where it is shown; what is marked sent is the box's text.
// The same follow-ups can be shown as a table (Message | Table) and copied as one: as an HTML table for mail and chat, or as
// tab-separated cells for a spreadsheet. The table is on screen before anything is copied, and no AI run makes it.
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, type S } from "../lib/api";
import { useReviewTime } from "../lib/review-time";
import { PUT_OFF_WRITES, useAct } from "../lib/act";
import { actTitle, useWaitingActs } from "../lib/acts";
import { copyBoth, copyMessage, copyPlain, type CopyResult, type ToCopy } from "../lib/copy";
import { day, todayOn, monthDay, sinceDay, shortDay } from "../lib/dates";
import { dueState } from "../lib/due-state";
import { tablesOf, toHtml, toTsv, type TableWords } from "../lib/followup-table";
import { useEditedMessage } from "../lib/edited-message";
import { itemKey, notSaid, type MessageBase, type MessageItem } from "../lib/message-items";
import { sendKeyTo, useRowKeys, type RowKey } from "../lib/keys";
import { choiceRow, useListChoice, type ListChoice } from "../lib/list-choice";
import { useIsNarrow, useMediaQuery } from "../lib/media";
import { PANE_QUERY } from "../lib/widths";
import { showRow, useReveal } from "../lib/reveal";
import { onSide, useSideFilter, useSides, type SideChoice } from "../lib/sides";
import { useToasts } from "../lib/toasts";
import { recordView, viewHref } from "../lib/views";
import { useHandedToast, useWaitsForStart, type Waits } from "../lib/handed-toast";
import { answerBody, saidIn, useOwnWords, type Said } from "../lib/own-words";
import { useWords } from "../lib/wording";
import { AfterMoveAnswers } from "./AfterMoveAnswers";
import { AskChooser } from "./AskChooser";
import { useChangeThis, useNotMineToTrack, useQuestionMenu } from "./ChangeThis";
import { LearnedLines } from "./Learned";
import { useDropAction } from "./DropAction";
import { HoldNote, useHold } from "./OnHold";
import { useHoldFor, useSendNow } from "./HoldFor";
import { useDefer } from "./DeferRow";
import { NotesTitle } from "./ActionNotes";
import { NoteBox, useAnswered, useNoted } from "./NoteBox";
import { NudgeLeftOut } from "./NudgeLeftOut";
import { OriginLink } from "./Origin";
import { OutsideStep } from "./OutsideStep";
import { filterBarShown } from "../lib/filterbar";
import { usePlaceText } from "../lib/place";
import { ProjectTag } from "./ProjectTag";
import { ViewTags } from "./ViewTags";
import { useReassign } from "./ReassignAction";
import { RowMenu, type MenuAction } from "./RowMenu";
import { useAddOwnRequest } from "./HandIn";
import { SafeLink, SafeText } from "./SafeText";
import { OwnWordsArea } from "./OwnWordsArea";
import { Button } from "../ui/Button";
import { ListDetail } from "../ui/ListDetail";
import { SegmentedControl } from "../ui/SegmentedControl";
import { FilteredEmpty } from "../ui/FilteredEmpty";
import { ListState } from "../ui/ListState";
import { DroppedQuestions, useDroppedQuestions } from "./DroppedQuestions";
import { LoadFailed } from "../ui/LoadFailed";
import { NotShown } from "./NotShown";
import { useLoadFailure } from "../lib/load-failure";
import { FollowUpTables, tableBar, tableHint } from "./FollowUpTable";
import { useSideCounts } from "../lib/side-counts";
import { MessageStyle } from "./MessageStyle";
import { ActsList, actKey } from "./ToSendActs";
import { OutgoingDetail } from "./OutgoingDetail";
import { SentActs } from "./SentActs";
import { isDueSoon } from "../lib/due-soon";
import { TitleText } from "../ui/TitleText";
import { FollowUpsByProject } from "./FollowUpsByProject";
import { ReviewMode } from "./ReviewMode";
import { DocumentAuthorAnswers } from "./DocumentAuthor";
import { CurrentCopy } from "./SameDocument";
import { copyStands, NotInMessage, Reconcile, VoidedCopy } from "./CopyAttest";
import { ExactSendReview, reviewBinding, type ReviewRecipient } from "./ExactSendReview";
import { SendFrom } from "./SendFrom";
import { Pill } from "../ui/Pill";

import { EmptyState } from "../ui/EmptyState";
import { Paged } from "../ui/Pager";
import { PageHeader } from "../ui/PageHeader";
import { TabStrip } from "../ui/TabStrip";
import { Actions } from "../ui/Actions";
import { RowList, DetailItem } from "../ui/RowList";
import { SectionRow } from "../ui/SectionRow";
import { DetailTop } from "../ui/DetailTop";
import { RowBody } from "../ui/RowBody";
import { ItemList, Item } from "../ui/ItemList";
import { ExpandableRow } from "../ui/Row";
import { answerTitle, fullTitle } from "../lib/title-dates";
import { AnswerKeptOpen } from "./PointedParts";
import { LeftOutNote } from "./DraftNotes";
import { requestHandIn } from "../lib/open-hand-in";
import { useKeptCursor } from "../lib/kept-cursor";
import { undone } from "../lib/undo-outcome";
import { useHeld } from "../lib/address";
import { cut, usePages } from "../lib/pages";
type Group = "person" | "project";
type Filter = "send" | "later" | "waiting" | "dropped";
const FILTERS: Filter[] = ["send", "later", "waiting", "dropped"];

/** What names one section on screen: the person, and with them the side when a person has a section per side (design 7.5). */
export const keyOf = (s: S["FollowupSection"]): string => (s.side ? `${s.person}~${s.side}` : s.person);
/** The section a request is for, when the server made one section per side (a section with no `side` field is across sides). */
const scopeOf = (s: S["FollowupSection"]): S["SectionScope"] | null => (s.side === undefined ? null : { side: s.side });
/** Where the person sits for this section: the side's name, else their organization. */
const whereOf = (s: S["FollowupSection"]): string | null => s.side_name || s.org_name || null;

const toSendQuestions = (s: S["FollowupSection"]) => s.questions.filter((q) => q.status === "open");
/** Ready to send to this owner: never told, and not a promise they made themselves (which they know already). */
const isToSend = (a: S["FollowupAction"]) => a.to_send;
const toSendActions = (s: S["FollowupSection"]) => s.actions.filter(isToSend);

/** What a message holds when it is copied: each question and to-do it says (`left`: the ones it doesn't) with the version it has,
 * and the words as drafted. It is kept with the copy and handed back with Mark sent, so only what went out is marked: an item that
 * arrives afterwards stays to send, and one that changes afterwards is asked about. */
function heldOf(drafted: MessageBase, basis: string | null | undefined, copiedText: string | null, left: MessageItem[] = []): S["HeldItems"] {
  const out = new Set(left.map(itemKey));
  const said = drafted.items.filter((i) => !out.has(itemKey(i)));
  return {
    questions: said.filter((i) => i.kind === "question").map(({ id, version }) => ({ id, version })),
    actions: said.filter((i) => i.kind === "action").map(({ id, version }) => ({ id, version })),
    message: drafted.message,
    as_copied: false,
    // The exact words copied and what they were bound to: Mark sent holds only while both are still as they were.
    copied_text: copiedText,
    copy_basis: basis ?? null,
  };
}
/** The questions a message shows, each with its version, for a yes that covers exactly these. */
const shownOf = (questions: S["FollowupQuestion"][]): S["HeldItem"][] => questions.map((q) => ({ id: q.id, version: q.version ?? 0 }));
const holdsNothing = (held: S["HeldItems"]) => (held.questions ?? []).length + (held.actions ?? []).length === 0;

const itemsAbout = (questions: S["FollowupQuestion"][], actions: S["FollowupAction"][]): MessageItem[] => [
  ...questions.map((q) => ({ kind: "question" as const, id: q.id, version: q.version ?? 0, words: q.title })),
  ...actions.map((a) => ({ kind: "action" as const, id: a.id, version: a.version ?? 0, words: a.text })),
];
/** A person's message as drafted now, and the questions and to-dos it is about. */
const draftedOf = (s: S["FollowupSection"]): MessageBase => ({ message: s.message, items: itemsAbout(toSendQuestions(s), toSendActions(s)) });

/** The words of one message as the person has them, kept while they are away from the screen (`edited-message`), and what those
 * words cover: the drafted message covers all it is about, an edited one only what it still says. `key` names the message. */
function useMessageWords(key: string, drafted: MessageBase, basis: string | null | undefined) {
  const { edited, write, cover, forget } = useEditedMessage(key, drafted);
  const base = edited?.base ?? drafted;
  const left = (text: string, covered: string[] = edited?.covered ?? []) => notSaid(text, drafted.items, base, covered);
  const draft = edited?.text ?? null;
  const message = draft ?? drafted.message;
  return {
    draft,
    message,
    write,
    cover,
    forget,
    covered: edited?.covered ?? [],
    left,
    /** The items waiting that the words in the box don't say; none while the words are the drafted ones. */
    missing: draft === null ? [] : left(message),
    /** What a copy or a send of `text` covers. A table holds every item, whatever the box says (`whole`). */
    held: (copiedText: string | null, missing: MessageItem[]): S["HeldItems"] => ({ ...heldOf(drafted, basis, copiedText, missing), message: base.message }),
  };
}
/** What is put off (an unsent question held for a day, or something sent that the person put off): Later's rows. */
const laterRows = (s: S["FollowupSection"]) => (s.later ?? []).length + (s.later_actions ?? []).length;
const waitingQuestions = (s: S["FollowupSection"]) => s.questions.filter((q) => q.status === "sent");
// What was told to the person, and the promises they made themselves (design 6.33): one state each, never also to send.
const waitingActions = (s: S["FollowupSection"]) => s.actions.filter((a) => !isToSend(a));

/** The rows of a section that show under a side choice: those on that side and those on neither. */
const rowsOnSide = (s: S["FollowupSection"], choice: SideChoice): S["FollowupSection"] => ({
  ...s,
  questions: s.questions.filter((q) => onSide(q.side, choice, q.views, !!q.project_name)),
  later: (s.later ?? []).filter((q) => onSide(q.side, choice, q.views, !!q.project_name)),
  later_actions: (s.later_actions ?? []).filter((a) => onSide(a.side, choice, a.views, !!a.project_name)),
  actions: s.actions.filter((a) => onSide(a.side, choice, a.views, !!a.project_name)),
});
const hasRows = (s: S["FollowupSection"]) => s.questions.length + laterRows(s) + s.actions.length > 0;

/** The rows of a section that a tab (To send, Later, Waiting on them) holds, for the grouping by project, which lists rows
 * and not people.  */
function rowsOnTab(s: S["FollowupSection"], filter: Filter): S["FollowupSection"] {
  if (filter === "later") return { ...s, questions: [], actions: [] };
  if (filter === "send") return { ...s, questions: toSendQuestions(s), actions: toSendActions(s), later: [], later_actions: [] };
  return { ...s, questions: waitingQuestions(s), actions: waitingActions(s), later: [], later_actions: [] };
}

/** What shows under a side choice. A person's follow-ups are one section per side (the server makes them so, each with its own
 * message, counts and ages), so a section shows when its rows are on the side, and the rows on no side show under every choice. */
function sectionsOnSide(found: S["FollowupSection"][], choice: SideChoice): S["FollowupSection"][] {
  if (choice === "all") return found;
  return found.flatMap((s) => {
    const kept = rowsOnSide(s, choice);
    return hasRows(kept) ? [kept] : [];
  });
}

/** One person with every section the server made for them (one per side they have follow-ups on): the list has one row for each. */
interface PersonGroup {
  person: string;
  name: string;
  sections: S["FollowupSection"][];
}

/** The sections gathered by person, in the order each person first appears. */
function groupPeople(sections: S["FollowupSection"][]): PersonGroup[] {
  const found = new Map<string, PersonGroup>();
  for (const s of sections) {
    const at = found.get(s.person);
    if (at) at.sections.push(s);
    else found.set(s.person, { person: s.person, name: s.name, sections: [s] });
  }
  return [...found.values()];
}

/** `compact` is for a narrow column on Today: headings sit one level down, and the PM's own actions are left to the to-do list beside it. */
export function FollowUps(props: { compact?: boolean }) {
  const { t, tn } = useWords();
  const compact = !!props.compact;
  // The full screen counts as time spent looking over the assistant's work; the compact one on Today is part of that screen.
  useReviewTime("followups", !compact);
  // The cursor stays on the list when the row that has it is sent, finished or taken back: the next person's, or the one an Undo restored.
  const screen = useRef<HTMLElement>(null);
  useKeptCursor(screen, () => document.getElementById("followups-title"));
  // The tab, the grouping and the page are kept in the address, so coming back from a row opens the same rows; Today's compact list keeps
  // none of it.
  const [filter, setFilter] = useHeld<Filter>("tab", "send");
  const [group, setGroup] = useHeld<Group>("group", "person");
  const [styleOpen, setStyleOpen] = useState(false);
  const followups = useQuery({ queryKey: ["followups"], queryFn: api.followups });
  // The Dropped tab is offered when the person has dropped a question (or while it is open), and never on Today's compact list.
  const dropped = useDroppedQuestions();
  const droppedTab = !compact && ((dropped.data ?? []).length > 0 || filter === "dropped");
  const onList = filter !== "dropped";
  const latest = useRef(followups.data);
  latest.current = followups.data;
  // A row the person is sent to (a question to answer, a person's group): once the list shows it, it is chosen and in view.
  const [picked, setPicked] = useState<{ key: string; n: number; focus: boolean; enter?: boolean } | null>(null);
  // A link to a person's group (a to-do that waits on them): the filter that shows them is chosen, and their group is looked at.
  // A person with something on two sides has a section for each: the one that waits on them is the one looked at.
  const seekSection = (person: string) => {
    const mine = (latest.current ?? []).filter((s) => !s.is_pm && s.person === person);
    const found = mine.find((s) => waitingQuestions(s).length + waitingActions(s).length > 0) ?? mine[0];
    if (!found) return null;
    setGroup("person");
    setFilter(waitingQuestions(found).length + waitingActions(found).length > 0 ? "waiting" : "send");
    setPicked({ key: found.person, n: Date.now(), focus: true });
    return found;
  };
  const seek = (person: string) => seekSection(person) !== null;
  useReveal("person", seek);
  // A to-do waiting on someone, with its Nudge: their group is looked at and the follow-up message opens, ready to copy.
  const [nudgeFor, setNudgeFor] = useState<string | null>(null);
  useReveal("nudge", (person) => {
    const found = seekSection(person);
    if (!found) return false;
    setNudgeFor(keyOf(found));
    return true;
  });
  // Follow-ups is about other people. The person's own section is one row that opens To-dos and questions.
  const present = (followups.data ?? []).filter((s) => !s.is_pm && (s.questions.length || laterRows(s) || s.actions.length));
  const side = useSideFilter();
  // With no side beside Personal the follow-ups are by person only: there is no grouping by project to choose.
  const { justMe } = useSides();
  const byProject = group === "project" && !justMe;
  const sections = sectionsOnSide(present, side.picked);
  // By project the tab picks the rows, since a project holds rows of several people.
  const projectSections = byProject ? sections.map((s) => rowsOnTab(s, filter)).filter(hasRows) : sections;
  const shown = sections.filter((s) =>
    filter === "send" ? s.to_send > 0 : filter === "later" ? laterRows(s) > 0 : waitingQuestions(s).length + waitingActions(s).length > 0,
  );
  const people = groupPeople(shown);
  // The list | detail choice (design 7.13): beside the list the first row is chosen as the list opens; without the room a row opens
  // its detail as a drawer.
  const beside = useMediaQuery(PANE_QUERY) && !compact;
  // What waits to go out is the first part of To send, ahead of the messages: one list, one detail.
  const acts = useWaitingActs();
  const actsFailure = useLoadFailure(acts);
  // Each tab counts the to-dos and questions it holds on the side chosen, the unit of the menu's count and of each row's "4 to send"
  // (and, on To send, what waits to go out too), never the people they are for.
  const itemsOnTab = (f: Filter, s: S["FollowupSection"]) =>
    f === "send" ? toSendQuestions(s).length + toSendActions(s).length : f === "later" ? laterRows(s) : waitingQuestions(s).length + waitingActions(s).length;
  const tabRows = (f: Filter) => sections.reduce((n, s) => n + itemsOnTab(f, s), 0) + (f === "send" && !compact && !byProject ? (acts.data ?? []).length : 0);
  const actRows = !compact && !byProject && filter === "send" ? (acts.data ?? []) : [];
  // With nothing to follow up on any tab (and nothing waiting to go out), the choices between tabs and groupings change nothing, so
  // they are not drawn until there is something. The side choice is the screen's own and stays.
  // What the open tab holds under a side choice, so a count on the side choices is the list's own and an empty tab shows none.
  const rowsHeld = (r: S["FollowupSection"]) => r.questions.length + r.actions.length + laterRows(r);
  const tabCount = (choice: SideChoice) => present.reduce((n, p) => n + rowsHeld(rowsOnTab(rowsOnSide(p, choice), filter)), 0) + (choice === "all" ? actRows.length : 0);
  const tabHolds = tabCount("all");
  // The header's "Filter by side" says how many rows the tab holds under each choice.
  useSideCounts(tabCount);
  const nothingAnywhere = followups.isSuccess && present.length === 0 && (compact || (!acts.isPending && (acts.data ?? []).length === 0));
  // What waits to go out leads the list, so no row is chosen as the first until it has been read: the messages below may be
  // here sooner, and the first row would then be one of them.
  const actsComing = !compact && !byProject && filter === "send" && acts.isPending && !actsFailure.failed;
  // The pane opens on the first person's message when nothing waits to go out.
  const firstOther = actRows.length === 0 ? (people[0]?.person ?? null) : null;
  const rowKeys = [...actRows.map((a) => actKey(a.id)), ...people.map((p) => p.person)];
  const pages = usePages({ keys: rowKeys, reset: `${group}|${filter}`, waiting: !followups.data || actsComing });
  const onPage = cut(rowKeys, pages);
  const here = new Set(onPage);
  const actsHere = actRows.filter((a) => here.has(actKey(a.id)));
  const peopleHere = people.filter((p) => here.has(p.person));
  const choice = useListChoice({
    keys: onPage,
    first: firstOther,
    beside,
    reset: `${group}|${filter}|${side.picked}`,
    wait: actsComing,
  });
  const pickDone = useRef<number | null>(null);
  useEffect(() => {
    if (!picked || pickDone.current === picked.n) return;
    // A row on another page: its page opens first, and the row is chosen once it is drawn.
    if (rowKeys.includes(picked.key) && !onPage.includes(picked.key)) {
      pages.show(picked.key);
      return;
    }
    pickDone.current = picked.n;
    if (picked.enter) choice.enter(picked.key);
    else choice.choose(picked.key);
    // A person's line takes the cursor here.
    if (picked.focus) showRow(choiceRow(picked.key) ?? document.getElementById("followups-group-title"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [picked, onPage.join("|")]);
  // The acts the person has looked at again since they went stale; a fresh read keeps it.
  const [looked, setLooked] = useState<Record<string, true>>({});
  // Another part of the app (a Today line, a record page) asks for an act to be opened; it may be asked before the list has loaded.
  const [wantAct, setWantAct] = useState<string | null>(null);
  useReveal("act", (id) => {
    setWantAct(id);
    return true;
  });
  useEffect(() => {
    if (wantAct === null || !acts.data) return;
    const held = acts.data.some((a) => a.id === wantAct);
    // The list kept from an earlier visit may be older than the act asked for (it was drafted since): while it is being read
    // again the request waits for that, and is dropped only when a read that has finished doesn't hold the act either.
    if (!held && acts.isFetching) return;
    if (held) {
      setGroup("person");
      setFilter("send");
      setPicked({ key: actKey(wantAct), n: Date.now(), focus: false, enter: true });
    }
    setWantAct(null);
  }, [wantAct, acts.data, acts.isFetching, setGroup, setFilter]);
  const selectedAct = actRows.find((a) => actKey(a.id) === choice.chosen) ?? null;
  const selected = people.find((p) => p.person === choice.chosen) ?? null;
  // What a person's message keeps while it is shown on the line and in the detail.
  const [messages, setMessages] = useState<Record<string, MessageState>>({});
  const sharedMessage = (person: string) => ({
    state: messages[person] ?? { copied: false },
    set: (patch: Partial<MessageState>) => setMessages((all) => ({ ...all, [person]: { ...(all[person] ?? { copied: false }), ...patch } })),
  });
  // On a phone the messages to send can be gone through one at a time (design 7.1).
  const phone = useIsNarrow() && !compact;
  const [reviewing, setReviewing] = useState(false);
  const reviewable = filter === "send" && group === "person" ? shown.map((s) => ({ id: keyOf(s), section: s })) : [];
  // A person's group opens with what is due soon, whichever tab is open, so a date on another tab is never out of sight.
  const detailOf = (s: S["FollowupSection"]) => (
    <>
      <DueSoonBand section={s} filter={filter} compact={compact} onShowMessage={showMessage} />
      {detailBody(s)}
    </>
  );
  const showMessage = (person: string) => {
    setGroup("person");
    setFilter("send");
    setPicked({ key: person, n: Date.now(), focus: false });
  };
  // One person's detail: each side's follow-ups under its own heading with its own message, so the sides never share one.
  const personDetail = (p: PersonGroup) =>
    p.sections.length === 1 ? (
      <RowList as="ol" detail>{detailOf(p.sections[0])}</RowList>
    ) : (
      p.sections.map((s) => (
        <section key={keyOf(s)} className="person-side" aria-labelledby={`side-${keyOf(s)}`}>
          <h3 id={`side-${keyOf(s)}`}>{whereOf(s) ?? t("followups.by_project.no_side")}</h3>
          <RowList as="ol" detail>{detailOf(s)}</RowList>
        </section>
      ))
    );
  const detailBody = (s: S["FollowupSection"]) =>
    filter === "later" ? (
      <LaterSection section={s} pane />
    ) : filter === "send" ? (
      <PersonSection section={s} pane shared={sharedMessage(keyOf(s))} onStyle={compact ? undefined : () => setStyleOpen(true)} />
    ) : (
      <WaitingSection section={s} compact={compact} pane nudgeOpen={nudgeFor === keyOf(s)} />
    );

  return (
    <section ref={screen} className={compact ? "panel-section compact" : "panel-section"} aria-labelledby="followups-title">
      <PageHeader
        id="followups-title"
        focusable
        level={compact ? 3 : 1}
        title={t("followups.title")}
        tabs={
          !nothingAnywhere || droppedTab ? (
            <TabStrip
              label={t("followups.filter")}
              value={filter}
              onChange={setFilter}
              options={FILTERS.filter((f) => f !== "dropped" || droppedTab).map((f) => ({ value: f, label: t(`followups.filter.${f}`), ...(f === "dropped" ? {} : { count: tabRows(f), countWords: tn("followups.tab.count", tabRows(f)) }) }))}
            />
          ) : undefined
        }
        filterSheet={{
          shown: onList && !compact && !justMe && !nothingAnywhere && filterBarShown(tabHolds, group === "project"),
          active: group === "project" ? 1 : 0,
        }}
        filters={
          !compact && !justMe && !nothingAnywhere && filterBarShown(tabHolds, group === "project") ? (
            <SegmentedControl
              label={t("followups.group")}
              value={group}
              onChange={setGroup}
              options={[
                { value: "person", label: t("followups.group.person") },
                { value: "project", label: t("followups.group.project") },
              ]}
            />
          ) : undefined
        }
      />
      {!onList ? (
        <DroppedQuestions />
      ) : (
      <>
      <NotShown list="followups" read={followups.dataUpdatedAt} />
      <ListState query={followups} failed={t("followups.load_failed")} row={{ lead: false, framed: true }}>
        {() =>
      sections.length === 0 && actRows.length === 0 ? (
        present.length > 0 ? (
          <FilteredEmpty text={t("sides.empty.followups", { side: side.named })} label={t("sides.empty.show_all")} onClear={() => side.set("all")} />
        ) : (
          <EmptyState text={t("followups.empty")} action={{ label: t("handin.open"), onClick: requestHandIn }} />
        )
      ) : byProject ? (
        projectSections.length === 0 ? (
          <EmptyState text={t(`followups.empty_${filter}`)} />
        ) : (
          <FollowUpsByProject empty={t(`followups.empty_${filter}`)} sections={projectSections} everything={sections} reset={filter} compact={compact} beside={beside} onOpenPerson={(person) => void (seek(person) || (setGroup("person"), setFilter("send")))} />
        )
      ) : shown.length === 0 && actRows.length === 0 ? (
        <EmptyState text={t(`followups.empty_${filter}`)} />
      ) : reviewing && phone && reviewable.length > 0 ? (
        <ReviewMode
          progress="followups.review.progress"
          items={reviewable}
          render={(item) => <PersonSection key={item.id} section={item.section} open />}
          onClose={() => setReviewing(false)}
        />
      ) : people.length === 1 && actRows.length === 0 && !compact ? (
        // One group has nothing to choose between: its items are shown in place, not as a list beside a pane that holds them.
        <div className="in-place" data-in-place="" key={people[0].person}>
          <h2 id="followups-group-title" tabIndex={-1} data-cursor-row={people[0].person}>{people[0].name}</h2>
          {personDetail(people[0])}
        </div>
      ) : (
        <ListDetail
          title={selectedAct ? actTitle(selectedAct, t) : selected ? selected.name : ""}
          onClose={choice.close}
          detailKey={selectedAct ? `${selectedAct.id}:${selectedAct.fingerprint}` : selected ? selected.person : undefined}
          detail={
            selectedAct ? (
              <OutgoingDetail
                key={`${selectedAct.id}:${selectedAct.fingerprint}`}
                act={selectedAct}
                looked={!!looked[selectedAct.id]}
                onLook={() => setLooked((now) => ({ ...now, [selectedAct.id]: true }))}
              />
            ) : selected ? (
              personDetail(selected)
            ) : null
          }
        >
          <Paged by={pages} label={t("followups.title")}>
          {actsHere.length > 0 && <ActsList acts={actsHere} choice={choice} onLook={(id) => setLooked((now) => ({ ...now, [id]: true }))} />}
          {peopleHere.length > 0 && actRows.length > 0 && <h2 id="followups-messages-title">{t("followups.messages_title")}</h2>}
          {peopleHere.length > 0 && (
            <RowList as="ol" aria-labelledby={actRows.length > 0 ? "followups-messages-title" : undefined}>
              {phone && reviewable.length > 0 && (
                <li className="review-start">
                  <Button icon="send" onClick={() => setReviewing(true)}>
                    {t("followups.review.start")}
                  </Button>
                </li>
              )}
              {peopleHere.map((p) => (
                <FollowListRow key={p.person} sections={p.sections} kind={filter} choice={choice} compact={compact} state={sharedMessage(keyOf(p.sections[0])).state} />
              ))}
            </RowList>
          )}
          </Paged>
        </ListDetail>
      )
        }
      </ListState>
      </>
      )}
      {!compact && !byProject && filter === "send" && actsFailure.failed && !followups.isError && (
        <LoadFailed message={t("outgoing.load_failed")} onRetry={() => void acts.refetch()} />
      )}
      {!compact && !byProject && filter === "send" && acts.isSuccess && <SentActs />}
      {!compact && !byProject && filter === "send" && <MessageStyle open={styleOpen} onClose={() => setStyleOpen(false)} />}
    </section>
  );
}

/** What the person's own section says it holds: decisions, questions and to-dos. */

/** The cursor goes to the message in the detail once it is on screen (a drawer takes a moment to open). */
function focusMessage(tries = 12): void {
  const box = document.querySelector<HTMLTextAreaElement>("[data-detail-pane] textarea.msg, [data-modal-open] textarea.msg");
  if (box) box.focus();
  else if (tries > 0) window.requestAnimationFrame(() => focusMessage(tries - 1));
}

/** The height of a message's box, in lines: all of a usual message is read at once, and a long one scrolls. */
const messageRows = (text: string): number => Math.min(16, Math.max(6, text.split("\n").length + 1));

/** Who a person's message goes to, as the exact-send review lists it. */
function recipientsOf(s: S["FollowupSection"], t: T): ReviewRecipient[] {
  return [
    {
      key: s.person,
      name: s.name,
      address: (s.reach ?? []).join(", ") || t("outgoing.review.no_address"),
      addHref: (s.reach ?? []).length === 0 && !s.is_pm ? viewHref(recordView("person", s.person)) : undefined,
      where: [...(s.person_sides ?? []), ...(s.org_name ? [s.org_name] : [])].join(", ") || null,
    },
  ];
}

/** What a check on a person's message covers: these words, this recipient and address, this side and this way of going. */
function copyBinding(s: S["FollowupSection"], text: string, basis: string | null | undefined, t: T): string {
  return reviewBinding({ text, recipients: recipientsOf(s, t), side: s.side_name, channel: `copy|${basis ?? ""}`, attachments: s.attachments ?? [] });
}

/** The person's section as the server has it now, read again rather than taken from the screen: a panel left open keeps what it
 * was drawn with, and only a fresh read shows that a recipient or an address changed since. A read that answers also redraws the
 * screen with it; one that fails throws and leaves the screen as it was. */
async function sectionNow(client: QueryClient, key: string): Promise<S["FollowupSection"] | undefined> {
  const latest = await api.followups();
  client.setQueryData(["followups"], latest);
  return latest.find((x) => keyOf(x) === key);
}

/** One person as a line of the list (design 7.13): who, how many asks and how long the oldest has waited, and on To send the
 * one primary, Copy. Choosing the line shows the person's message and asks in the detail. The line never copies by itself: its
 * Copy and its keys go to the detail, whose exact-send review must be checked for the message, recipient and address as they
 * stand now. Copy on a line whose detail is not shown opens it with the cursor on that check, and copies nothing. */
function FollowListRow(props: {
  sections: S["FollowupSection"][];
  kind: "send" | "later" | "waiting";
  choice: ListChoice;
  compact: boolean;
  /** Whether the person's message was copied, and what it held. */
  state: MessageState;
}) {
  const { t, tn } = useWords();
  const { sections, choice, kind } = props;
  const s = sections[0];
  const key = s.person;
  // The person has one message for each side they are on: the line's own Copy and keys are for a person with one.
  const single = sections.length === 1;
  const words = useMessageWords(keyOf(s), draftedOf(s), s.copy_basis);
  const copied = single && copyStands(props.state.copied, props.state.held, words.draft, words.message, s.copy_basis);
  const ref = useRef<HTMLLIElement>(null);
  const questions = sections.flatMap(waitingQuestions);
  const actions = sections.flatMap(waitingActions);
  const toSend = sections.reduce((n, x) => n + x.to_send, 0);
  const laterCount = sections.reduce((n, x) => n + laterRows(x), 0);
  // The longest anyone has waited, and whether it is time to follow up.
  // From the first send: a chase moves the last word, never the start of the wait.
  const days = [...questions.map((q) => q.waiting_since_days ?? q.waiting_days), ...actions.map((a) => a.waiting_since_days ?? a.told_days)].filter((d): d is number => d !== null && d !== undefined);
  const oldest = days.length ? Math.max(...days) : null;
  const chase = questions.some((q) => q.chase_due) || actions.some((a) => a.chase_due);
  const soonToSend = sections.reduce((n, x) => n + (x.is_pm ? 0 : x.actions.filter((a) => isDueSoon(a) && a.to_send).length), 0);
  const name = s.name;
  const where = [...new Set(sections.map(whereOf).filter((w): w is string => !!w))].join(", ") || null;
  // A batch that has waited says since when ("ready since Tue"), so a stale one shows; one ready today says nothing of it.
  const since = sinceDay(sections.map((x) => x.ready_since).filter((d): d is string => !!d).sort()[0] ?? null, new Date());
  const sinceText = (what: string) => (since ? t("followups.ready_since", { what, day: since }) : what);
  const sub =
    kind === "send"
      ? sinceText(tn("followups.to_send", toSend))
      : kind === "later"
        ? tn("followups.later_count", laterCount)
        : [
            tn("followups.waiting_count", questions.length + actions.length),
            // The panel also lists the not yet sent to-dos that are due soon, in a band of their own: the line counts them too.
            soonToSend > 0 ? tn("followups.due_soon.title", soonToSend) : "",
          ]
            .filter(Boolean)
            .join(" · ");
  // Someone away or on a holiday is not chased until they are back.
  const outUntil = s.out_until ? shortDay(s.out_until) : "";
  // An absence with no return date says since when, never a day they might be back.
  const outSince = !outUntil && s.out_since ? shortDay(s.out_since) : "";
  // The line's keys and button reach the person's message in the detail once it is shown there. Until then they show it: Edit
  // with the cursor in the message, Copy with the cursor on the review's check. The next press is the one that acts.
  const toDetail = (key: RowKey) => {
    const detail = choice.chosen === s.person ? document.querySelector<HTMLElement>("[data-detail-pane] [data-row], [data-modal-open] [data-row]") : null;
    if (detail) {
      sendKeyTo(detail, key);
      return;
    }
    choice.choose(s.person);
    if (kind !== "send" || !single) return;
    focusMessage();
  };
  useRowKeys(ref, {
    toggle: () => choice.enter(key),
    primary: kind === "send" && single ? () => toDetail("primary") : undefined,
    copy: kind === "send" && single ? () => toDetail("copy") : undefined,
    edit: kind === "send" && single ? () => toDetail("edit") : undefined,
  });
  return (
    <ExpandableRow
      ref={ref}
      aria-label={name}
      {...choice.rowProps(key)}
      title={name}
      meta={
        <>
          {sub}
          {where && <span data-where="">{` · ${where}`}</span>}
          {outUntil && <span data-out-until="">{` · ${t("followups.out_until", { day: outUntil })}`}</span>}
          {outSince && <span data-out-since="">{` · ${t("followups.out_since", { day: outSince })}`}</span>}
          {kind === "waiting" && <WaitingPill days={oldest} chase={chase} />}
        </>
      }
      expand={{ expanded: choice.chosen === key, inert: choice.chosen === key, onToggle: () => choice.choose(key) }}
      // The detail holds the one Copy: a line only opens it (its keys still copy), so the same action is never in view twice.
      primary={
        kind === "send" && props.compact && single ? (
          <Button variant="primary" onClick={(e) => (copied && e.detail > 1 ? undefined : toDetail("primary"))}>
            {copied ? t("followups.mark_sent") : t("followups.copy_message")}
          </Button>
        ) : undefined
      }
    />
  );
}

/** What a read couldn't fetch asks nothing: the person looks for it themselves, and says so with one press. */
function UnreadDone(props: { question: string }) {
  const { t } = useWords();
  const act = useAct();
  return (
    <Actions align="end">
      <Button
        variant="primary"
        data-key="primary"
        onClick={() =>
          void act(
            () => api.dropQuestion(props.question, t("followups.unread.done_reason")),
            (done) => ({ message: t("followups.unread.done_toast"), undo: () => api.undo(done.changeset) }),
            undefined,
            { once: `unread:${props.question}`, settle: true },
          )
        }
      >
        {t("followups.unread.done")}
      </Button>
    </Actions>
  );
}

/** A question the person is asked. After a move, `check` gives it its own two answers in place of the answer form; `move` is
 * what it came after. `inLine`: the row sits under the line that already says the question, so it is not said again. */
export function DecisionRow(props: { question: S["FollowupQuestion"]; reveal: number; check?: S["AfterMoveCheck"] | null; move?: S["AfterMove"] | null; inLine?: boolean }) {
  const { t } = useWords();
  const act = useAct();
  const answered = useAnswered();
  const q = props.question;
  const ref = useRef<HTMLLIElement>(null);
  const answer = useOwnWords();
  const who = q.about === "owner" || q.about === "held-op" || q.about === "away";
  const back = () => ref.current?.focus();
  const menu = useQuestionMenu(q, { canMarkSent: false, onClosed: back });
  const change = useChangeThis({ kind: q.kind === "decision" ? "decision" : "question", id: q.id }, back);
  const notMine = useNotMineToTrack({ kind: "question", id: q.id }, q.origin);
  useEffect(() => {
    if (props.reveal) showRow(ref.current, true);
  }, [props.reveal]);
  return (
    <Item row ref={ref} data-cursor-row={q.id}>
      <div>
        {!props.inLine && <div className="what">{t(who ? "followups.who_question" : q.kind === "decision" ? "followups.decision" : "followups.question")}</div>}
        {!props.inLine && <div className="title">{q.title}</div>}
        {/* Opened from Today, the row above says the title; when that row had to shorten it, the whole of it is said here. */}
        {props.inLine && answerTitle(q.title) !== fullTitle(q.title) && (
          <div className="title" data-full-title="">
            {fullTitle(q.title)}
          </div>
        )}
        {/* Words that only repeat the title are not shown a second time. */}
        {q.text && q.text.trim() !== q.title.trim() && <SafeText text={q.text} />}
        {q.links.map((l) => (
          <div key={l.url}>
            <SafeLink label={l.label} url={l.url} />
          </div>
        ))}
        {q.from_outside && q.links.length > 0 && <OutsideStep word="outside.step.open" />}
        <OriginLink origin={q.origin} />
        <AnswerKeptOpen pointed={q.pointed} />
      </div>
      <Actions>
        <RowMenu label={q.title} actions={[...menu.entries, change.entry, ...notMine.entries]} />
      </Actions>
      {menu.form}
      {change.form}
      <LearnedLines records={[q.id]} />
      <div className="full">
        {menu.open || change.open ? null : who ? (
          <AskChooser ask={{ id: q.id, about: q.about ?? "other", options: q.options, name: null }} />
        ) : q.about === "watch_unreadable" ? (
          <UnreadDone question={q.id} />
        ) : q.about === "version" ? (
          <CurrentCopy question={q.id} copies={q.options} />
        ) : q.about === "document_author" ? (
          <DocumentAuthorAnswers question={q} />
        ) : props.check ? (
          <AfterMoveAnswers question={q} check={props.check} move={props.move} />
        ) : (
          <form
            className="answer-form"
            onSubmit={(e) => {
              e.preventDefault();
              void act(
                () => api.answer(q.id, answerBody(saidIn(answer.box))),
                (done) => answered(q.id, done, t("toast.answered")),
                undefined,
                { once: `answer:${q.id}`, settle: true },
              );
            }}
          >
            <label className="hint" htmlFor={`ans-${q.id}`}>
              {t("followups.answer_label")}
            </label>
            <OwnWordsArea id={`ans-${q.id}`} className="short" words={answer} />
            <Actions align="end">
              <Button variant="primary" type="submit" data-key="primary" disabled={!answer.box.text.trim()}>
                {t("followups.answer")}
              </Button>
            </Actions>
          </form>
        )}
      </div>
    </Item>
  );
}

/** One of the person's own to-dos, as Follow-ups lists it: its words, due date and project, and a link to To-dos and questions,
 * where it is marked done and changed. */
type T = (key: string, vars?: Record<string, string | number>) => string;
type Tn = (key: string, n: number, vars?: Record<string, string | number>) => string;

function dueWords(a: S["FollowupAction"], t: T): string {
  return a.due ? t(a.due_check ? "op.meta.due_check" : "op.meta.due", { date: day(a.due) }) : "";
}

/** An ask that is an action says its project first, as a tag with the project it is part of when there is one, then `rest`. */
function ActionMeta(props: { a: S["FollowupAction"]; rest: string }) {
  const { a, rest } = props;
  const where = usePlaceText()({ name: a.project_name, parent: a.parent_name, side: a.side_name });
  return (
    <>
      {where && <ProjectTag name={a.project_name} parent={a.parent_name} side={a.side_name} />}
      <ViewTags views={a.views} />
      {where && rest && " · "}
      {rest}
    </>
  );
}

/** What a person's message keeps while the list shows them and the detail edits them: whether the message has been copied (so
 * its button says Mark sent). The screen holds it, so the list's line and the detail agree. */
export interface MessageState {
  copied: boolean;
  /** What the message held when it was copied; none until it is. */
  held?: S["HeldItems"] | null;
}

const withItems = (held: S["HeldItems"], items: MessageItem[]): S["HeldItems"] => {
  const more = heldOf({ message: "", items }, null, null);
  return { ...held, questions: [...(held.questions ?? []), ...(more.questions ?? [])], actions: [...(held.actions ?? []), ...(more.actions ?? [])] };
};

/** One person's message to send. `open` shows the message box from the start (the Today inspector). `pane` is the detail
 * beside the list: the person's name is the pane's heading and the message is always shown. `shared` holds the message's
 * state for a screen that shows it in two places. */
export function PersonSection(props: { section: S["FollowupSection"]; open?: boolean; pane?: boolean; onStyle?: () => void; shared?: { state: MessageState; set: (patch: Partial<MessageState>) => void } }) {
  const { t, tn } = useWords();
  const act = useAct();
  const { push } = useToasts();
  const { justMe } = useSides();
  const s = props.section;
  const key = keyOf(s);
  const ref = useRef<HTMLLIElement>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const [open, setOpen] = useState(!!props.open || !!props.pane);
  const [ownCopied, setOwnCopied] = useState(false);
  const { shared } = props;
  const words = useMessageWords(key, draftedOf(s), s.copy_basis);
  const { draft, message, missing } = words;
  const copiedBefore = shared ? shared.state.copied : ownCopied;
  const [ownHeld, setOwnHeld] = useState<S["HeldItems"] | null>(null);
  const held = shared ? (shared.state.held ?? null) : ownHeld;
  const keepCopy = (kept: S["HeldItems"] | null) => {
    if (shared) shared.set({ copied: !!kept, held: kept });
    else {
      setOwnCopied(!!kept);
      setOwnHeld(kept);
    }
  };
  // Copying keeps what the message holds at that moment and the exact words copied; anything that takes the copy back forgets it.
  // A table holds every item it lists, whatever the box says.
  const setCopied = (value: boolean, text: string | null = null, table = false) => keepCopy(value ? words.held(text, table ? [] : missing) : null);
  // What the copied message held that changed before Mark sent, with the words that went: the person says whether it went as copied.
  const [changed, setChanged] = useState<{ items: S["SentChanged"][]; text: string; basis: string | null } | null>(null);
  // The server refused Mark sent because the message changed since it was copied (its sentence), and the person saying what they
  // actually sent, which is the way to mark a message that went out some other way.
  const [voided, setVoided] = useState<string | null>(null);
  const [reconciling, setReconciling] = useState(false);
  const [view, setView] = useState<"message" | "table">("message");
  // The browser refused the last copy: Mark sent is then offered beside the box, for a message sent some other way.
  const [copyRefused, setCopyRefused] = useState(false);
  // A copy holds only while the box has the words that were copied and the recipient, sides and channel are as they were.
  const copied = copyStands(copiedBefore, held, draft, message, s.copy_basis);
  const questions = toSendQuestions(s);
  const actions = toSendActions(s);
  // What the person is about to copy is held against the server's copy of it: these words, this person, this side and this way of
  // going (the person sends a copy themselves, so there is no tick).
  const recipients = recipientsOf(s, t);
  const attachments = s.attachments ?? [];
  const binding = copyBinding(s, message, s.copy_basis, t);
  const client = useQueryClient();
  // Before anything reaches the clipboard, the message is held against the person's message as the server has it now. A recipient,
  // an address or the words changed since the screen was drawn: nothing is copied and the screen shows them as they are now.
  // A read that fails copies nothing too: the message can't be confirmed, so the clipboard is left as it was.
  const stillChecked = async (): Promise<boolean> => {
    const now = await sectionNow(client, key).catch(() => null);
    if (now === null) {
      push({ message: t("followups.copy_unconfirmed"), tone: "warn" });
      return false;
    }
    if (now && copyBinding(now, draft ?? now.message, now.copy_basis, t) === binding) return true;
    push({ message: t("followups.copy_stale", { name: s.name }), tone: "warn" });
    return false;
  };

  const edit = () => {
    setView("message");
    setOpen(true);
    window.setTimeout(() => area.current?.focus(), 0);
  };

  // Two deliberate steps. Copy only puts the text on the clipboard, formatted and plain together (mail and documents take
  // the formatting, chat the plain text); nothing changes on the server. Once it has copied, the card offers Mark sent,
  // which records the box's text as sent (with Undo). The row menu always offers Mark sent, for after a reload or a
  // message sent some other way, and Copy as plain text. If the browser blocks the copy, the text is selected for a
  // manual copy.
  // The check runs while the clipboard waits for its answer, so the copy stays inside the click (S-1423).
  const checked = (words: string) => stillChecked().then((ok) => (ok ? words : null));
  const copyWith = async (put: (text: ToCopy) => Promise<CopyResult>, done: string) => {
    if (!message.trim()) return;
    const result = await put(checked(message));
    if (result === "withdrawn") return;
    if (result === "blocked") {
      setCopied(false);
      setCopyRefused(true);
      setOpen(true);
      window.setTimeout(() => {
        area.current?.focus();
        area.current?.select();
      }, 0);
      push({ message: t("toast.copy_blocked"), tone: "warn" });
      return;
    }
    setCopyRefused(false);
    setVoided(null);
    setCopied(true, message);
    push({ message: t(done) });
  };
  const copy = () => copyWith(copyMessage, "followups.copied_not_sent");
  const copyPlainText = () => copyWith(copyPlain, "toast.copied_plain");
  // The person says their own words cover what the app didn't find in them, for a copy already made too.
  const cover = (items: MessageItem[]) => {
    words.cover(items);
    if (copied && held) keepCopy(withItems(held, items));
  };

  // The table is what the message holds, in rows: its words come from the sheet and nothing is added to it.
  const tableWords: TableWords = {
    // A person with only their own life has everything in one place, so the table has no column for it.
    project: justMe ? null : t("followups.table.project"),
    action: t("followups.table.action"),
    question: t("followups.table.question"),
    due: t("followups.table.due"),
    asked: t("followups.table.asked"),
    link: t("followups.table.link"),
    update: t("followups.table.update"),
    answer: t("followups.table.answer"),
    notSent: t("followups.table.not_sent"),
    noLink: t("followups.table.no_link"),
    overdue: (date) => t("followups.table.overdue", { date }),
    side: (side) => t("side.not_in_project", { side }),
    due_day: day,
    asked_day: monthDay,
  };
  const tables = tablesOf(s, tableWords, todayOn(new Date()));
  const preview = useRef<HTMLDivElement>(null);
  // If the browser won't copy, the table on screen is selected so the person can copy it by hand.
  const blocked = () => {
    setCopied(false);
    setCopyRefused(true);
    const shown = preview.current;
    if (shown) {
      const range = document.createRange();
      range.selectNodeContents(shown);
      window.getSelection()?.removeAllRanges();
      window.getSelection()?.addRange(range);
    }
    push({ message: t("toast.copy_blocked"), tone: "warn" });
  };
  /** Copies the table as HTML (with the tab-separated cells as its plain text), for mail and chat. */
  const copyTable = async () => {
    if (!tables.length) return;
    const result = await copyBoth(checked(toTsv(tables, tableWords)), toHtml(tables, tableWords));
    if (result === "withdrawn") return;
    // A table that could not go as a table is not told as one: the table on screen is selected to copy by hand.
    if (result !== "formatted") {
      blocked();
      return;
    }
    // The table is the message in rows, so a table copy is bound to the message's words.
    setCopied(true, message, true);
    push({ message: t("toast.copied_table") });
  };
  /** Copies the table as tab-separated cells with full web addresses, for a spreadsheet. */
  const copySheet = async () => {
    if (!tables.length) return;
    const result = await copyPlain(checked(toTsv(tables, tableWords)));
    if (result === "withdrawn") return;
    if (result === "blocked") {
      blocked();
      return;
    }
    setCopied(true, message, true);
    push({ message: t("toast.copied_sheet") });
  };

  // Mark sent marks what the copied message held, never what came after, and says it went as copied. With no copy that holds (none
  // made, or the box or what it was for changed since) it asks what was actually sent instead, and nothing is marked until the person
  // confirms those words. `answer` is the person saying the items that changed since went as copied.
  const markSent = async (answer?: { items: S["SentChanged"][]; text: string; basis: string | null }) => {
    // A copy that says none of what waits has nothing to mark, so the person says what went out.
    if (!answer && (!copied || (held && holdsNothing(held)))) {
      setVoided(null);
      setReconciling(true);
      return;
    }
    const text = answer ? answer.text : (held?.copied_text ?? message);
    if (!text.trim()) return;
    const only = (kind: string) => (answer?.items ?? []).filter((c) => c.kind === kind).map((c) => ({ id: c.id, version: 0 }));
    const what: S["HeldItems"] = answer
      ? { questions: only("question"), actions: only("action"), message: null, as_copied: true, copied_text: answer.text, copy_basis: answer.basis }
      : (held ?? words.held(null, missing));
    await send(text, what, answer ? "answer" : "first", false, answer);
  };
  /** Marks sent with `what` as copied (or, `reconciled`, with the words the person says they sent). */
  const send = async (text: string, what: S["HeldItems"], once: string, reconciled: boolean, answer?: { items: S["SentChanged"][] }) => {
    const result = await act(
      () => api.markSent(s.person, text, what, reconciled, scopeOf(s)),
      (counts) => ({
        message: t("toast.marked_sent", { name: s.name }),
        undo: () => undone(api.unmarkSent(s.person, { question_ids: counts.question_ids, action_ids: counts.action_ids })),
      }),
      (err) => {
        if (err instanceof ApiError && err.needs === "copy-again") {
          setCopied(false);
          setVoided(err.detail);
          return;
        }
        push({ message: t("error.failed", { detail: err instanceof ApiError ? err.detail : "" }), tone: "warn" });
      },
      { once: `mark-sent:${key}:${once}`, settle: true },
    );
    if (result) {
      words.forget();
      setCopied(false);
      setCopyRefused(false);
      setVoided(null);
      setReconciling(false);
      const left = answer ? [] : (result.changed ?? []);
      setChanged(left.length > 0 ? { items: left, text, basis: what.copy_basis ?? null } : null);
    }
  };
  const voidedNote = voided !== null && (
    <VoidedCopy
      sentence={voided}
      onCopyAgain={() => {
        setVoided(null);
        copyShown();
      }}
      onReconcile={() => {
        setVoided(null);
        setReconciling(true);
      }}
    />
  );
  const reconcileForm = reconciling && (
    <Reconcile
      id={`sent-${key}`}
      name={s.name}
      initial={message}
      covered={words.covered}
      left={words.left}
      waiting={toSendQuestions(s).length + toSendActions(s).length}
      onCancel={() => setReconciling(false)}
      onConfirm={(text, left) => void send(text, words.held(null, left), "reconcile", true)}
    />
  );
  const changedNote = changed && (
    <div className="problem-note" role="alert" data-changed-since-copy="">
      <p>{tn("followups.changed_since_copy", changed.items.length, { name: s.name })}</p>
      <ul className="plain-list">
        {changed.items.map((c) => (
          <li key={`${c.kind}:${c.id}`}>{c.text}</li>
        ))}
      </ul>
      <Actions>
        <Button variant="secondary" onClick={() => void markSent(changed)}>
          {t("followups.changed_since_copy.sent")}
        </Button>
        <Button variant="quiet" onClick={() => setChanged(null)}>
          {t("followups.changed_since_copy.leave")}
        </Button>
      </Actions>
    </div>
  );

  // Copy never reaches the clipboard unless the message it copies is on screen: on a closed card it opens the message with the cursor
  // in it, and the next Copy is the one that copies.
  const showForCopy = () => {
    setView("message");
    setOpen(true);
    window.setTimeout(() => area.current?.focus(), 0);
  };
  const copyShown = () => void (!open ? showForCopy() : view === "table" ? copyTable() : copy());
  const primary = () => void (copied ? markSent() : copyShown());
  // The button turns into Mark sent under the cursor once it has copied: the second click of a double click is Copy's own, never
  // the next step, so nothing is marked sent that was not sent.
  const press = (e: { detail: number }) => (copied && e.detail > 1 ? undefined : primary());
  const hold = useHoldFor(questions, s.person, scopeOf(s));
  const menu: MenuAction[] = [
    { id: "edit", label: t("followups.edit"), run: edit },
    {
      id: "copy-plain",
      label: t("followups.copy_plain"),
      run: () => void (!open ? edit() : view === "table" ? copySheet() : copyPlainText()),
    },
    // The table is the same message in rows; it is chosen from the menu, and the message is one choice away.
    { id: "view-as", label: t(view === "table" ? "followups.view.show_message" : "followups.view.show_table"), run: () => (view === "table" ? edit() : (setOpen(true), setView("table"))) },
    ...(questions.length > 1 ? [hold.messageEntry] : []),
    ...(questions.length > 0 ? [hold.entry] : []),
    ...(props.onStyle ? [{ id: "style", label: t("followups.style.open"), run: props.onStyle }] : []),
    { id: "mark-sent", label: t("followups.mark_sent"), run: () => void markSent() },
  ];
  useRowKeys(ref, {
    toggle: props.pane ? undefined : () => setOpen((v) => !v),
    primary,
    copy: copyShown,
    edit,
  });

  const buttons = (
    <Actions>
      <Button variant="primary" onClick={press}>
        {copied ? t("followups.mark_sent") : t("followups.copy_message")}
      </Button>
      <RowMenu label={s.name} actions={menu} />
    </Actions>
  );
  const review = (
    <ExactSendReview
      title={t("outgoing.section.who")}
      recipients={recipients}
      side={s.side_name}
      attachments={attachments}
      via={t("outgoing.review.by_copy")}
      compact
    />
  );
  const opened = (
    <>
          {review}
          {view === "table" ? (
            <>
              {s.withheld && (
                <p className="hint" role="alert">
                  {s.withheld}
                </p>
              )}
              <LeftOutNote show={s.secret_left_out} />
              <div ref={preview}>
                <FollowUpTables tables={tables} name={s.name} noLink={tableWords.noLink} />
              </div>
              <div className={tableBar}>
                <Button variant="primary" disabled={!tables.length || !!s.withheld} onClick={() => void copyTable()}>
                  {t("followups.copy_table")}
                </Button>
                <Button disabled={!tables.length || !!s.withheld} onClick={() => void copySheet()}>
                  {t("followups.copy_sheet")}
                </Button>
                <p className={tableHint}>{t("followups.copy_table_hint")}</p>
                <Button variant={copied ? "primary" : "secondary"} onClick={() => void markSent()}>
                  {t("followups.mark_sent")}
                </Button>
              </div>
            </>
          ) : (
            <>
              <ul className="plain-list visually-hidden" aria-label={t("followups.in_message")}>
                {questions.map((q) => (
                  <li key={q.id}>
                    <span className="title">{q.title}</span>
                  </li>
                ))}
                {actions.map((a) => (
                  <li key={a.id}>
                    {/* The list is for a screen reader alone, so its titles are plain words: a cut title takes a keyboard stop, and here it would be one nobody sees. */}
                    <span className="title">{fullTitle(a.text, a.due)}</span>
                    {(a.project_name || a.side_name || dueWords(a, t)) && (
                      <span className="meta">
                        <ActionMeta a={a} rest={dueWords(a, t)} />
                      </span>
                    )}
                  </li>
                ))}
              </ul>
              <div className="message">
                {(s.limited_out ?? []).map((x) => (
                  <p key={`${x.kind}:${x.id}`} className="hint" data-limited-out="">
                    {t("followups.limited_out", { name: s.name, text: x.text, names: x.limited_to })}
                  </p>
                ))}
                {s.withheld && (
                  <p className="hint" role="alert">
                    {s.withheld}
                  </p>
                )}
                {((s.uses_sides ?? []).length > 0 || s.uses_unknown_side) && (
                  <Button
                    variant="secondary"
                    size="sm"
                    data-allow-sides=""
                    onClick={() => void act(() => api.allowFollowupSides(s.person, "first", shownOf(questions), scopeOf(s)), () => ({ message: t("followups.sides.allowed", { name: s.name }) }))}
                  >
                    {t("outgoing.sides.ack", {
                      sides: [...(s.uses_sides ?? []).map((x) => x.name), ...(s.uses_unknown_side ? [t("outgoing.sides.unknown_name")] : [])].join(", "),
                    })}
                  </Button>
                )}
                {s.mention && (
                  <p className="hint" role="note" data-mention="">
                    {s.mention}
                  </p>
                )}
                <LeftOutNote show={s.secret_left_out} />
                <SendFrom section={s} />
                <label className="hint" htmlFor={`msg-${key}`}>
                  {t("followups.message_label", { name: s.name })}
                </label>
                <textarea id={`msg-${key}`} className="msg" ref={area} rows={messageRows(message)} value={message} onChange={(e) => words.write(e.target.value)} />
                <NotInMessage items={missing} onCover={cover} />
                <Actions align="end">
                  <span className="hint">{t("followups.clean_copy")}</span>
                  {draft !== null && (
                    <Button variant="quiet" onClick={words.forget}>
                      {t("followups.reset")}
                    </Button>
                  )}
                  {copyRefused && !copied && (
                    <Button variant="secondary" onClick={() => void markSent()} disabled={!!s.withheld}>
                      {t("followups.mark_sent")}
                    </Button>
                  )}
                  <Button variant="primary" onClick={press} disabled={!!s.withheld}>
                    {copied ? t("followups.mark_sent") : t("followups.copy_message")}
                  </Button>
                </Actions>
              </div>
            </>
          )}
    </>
  );
  if (props.pane) {
    return (
      <DetailItem data-row="" tabIndex={-1} ref={ref}>
        {/* The message is on screen with its own Copy and Mark sent, so the detail's top holds only the menu: one button for each step. */}
        <DetailTop state={<span>{tn("followups.to_send", s.to_send)}</span>} actions={open ? <Actions><RowMenu label={s.name} actions={menu} /></Actions> : buttons} />
        {hold.form}
        {changedNote}
        {voidedNote}
        {reconcileForm}
        {open && <RowBody pane>{opened}</RowBody>}
      </DetailItem>
    );
  }
  return (
    <ExpandableRow
      ref={ref}
      aria-labelledby={`p-${key}`}
      title={s.name}
      titleId={`p-${key}`}
      meta={tn("followups.to_send", s.to_send)}
      expand={{ expanded: open, onToggle: () => setOpen(!open) }}
      primary={
        <Button variant="primary" onClick={press}>
          {copied ? t("followups.mark_sent") : t("followups.copy_message")}
        </Button>
      }
      menu={<RowMenu label={s.name} actions={menu} />}
    >
      {hold.form}
      {changedNote}
      {voidedNote}
      {reconcileForm}
      {open && <RowBody>{opened}</RowBody>}
    </ExpandableRow>
  );
}

// Questions held for a meeting or a day, per person: out of To send until that day, with the way to send one now.
function LaterSection(props: { section: S["FollowupSection"]; pane?: boolean }) {
  const { tn } = useWords();
  const s = props.section;
  const later = s.later ?? [];
  const laterActions = s.later_actions ?? [];
  return (
    <SectionRow pane={props.pane} title={s.name} titleId={`l-${keyOf(s)}`} meta={tn("followups.later_count", laterRows(s))}>
      <ul className="plain-list" aria-label={s.name}>
        {later.map((q) => (
          <LaterQuestion key={q.id} question={q} />
        ))}
        {laterActions.map((a) => (
          <LaterAction key={a.id} action={a} />
        ))}
      </ul>
    </SectionRow>
  );
}

function LaterQuestion(props: { question: S["FollowupQuestion"] }) {
  const { t } = useWords();
  const q = props.question;
  const sendNow = useSendNow(q);
  const bringBack = useBringBack(q.deferral_signal);
  const when = q.held_until ? day(q.held_until) : "";
  // Something already sent that the person put off keeps its sent date and first wait, and comes back to Waiting.
  const putOff = q.status === "sent";
  return (
    <li>
      <span className="title">{q.title}</span>
      <span className="meta">
        {putOff
          ? t("followups.later_deferred", { date: when })
          : q.held_for_name
            ? t("followups.later_for", { meeting: q.held_for_name, date: when })
            : t("followups.later_until", { date: when })}
      </span>
      {q.person_name && q.person_where && <span className="meta">{t("followups.row.person", { name: q.person_name, where: q.person_where })}</span>}
      {putOff && <WaitFacts row={q} kind="question" id={q.id} />}
      <RowMenu label={q.title} actions={putOff ? (q.deferral_signal ? [bringBack] : []) : [sendNow]} />
    </li>
  );
}

function LaterAction(props: { action: S["FollowupAction"] }) {
  const { t } = useWords();
  const a = props.action;
  const bringBack = useBringBack(a.deferral_signal);
  return (
    <li>
      <span className="title">{a.text}</span>
      <span className="meta">{t("followups.later_deferred", { date: a.held_until ? day(a.held_until) : "" })}</span>
      <WaitFacts row={a} kind="action" id={a.id} />
      <RowMenu label={a.text} actions={a.deferral_signal ? [bringBack] : []} />
    </li>
  );
}

/** Take a put-off back at once: it is chased by its own dates again. Undo puts it off again to the same day. */
function useBringBack(signal: string | null | undefined): MenuAction {
  const { t } = useWords();
  const act = useAct();
  return {
    id: "bring-back",
    label: t("followups.bring_back"),
    run: () => {
      if (signal) void act(() => api.undoNotNowSuggestion(signal), () => ({ message: t("toast.brought_back") }), undefined, PUT_OFF_WRITES);
    },
  };
}

// What each person has already been sent or told, one line each, with the step that closes it.
export function WaitingSection(props: { section: S["FollowupSection"]; compact: boolean; nudgeOpen?: boolean; pane?: boolean }) {
  const { tn } = useWords();
  const s = props.section;
  const Heading = props.compact ? "h4" : "h3";
  const questions = waitingQuestions(s);
  const actions = waitingActions(s);
  return (
    <SectionRow
      pane={props.pane}
      tabIndex={-1}
      title={<Heading id={`w-${keyOf(s)}`}>{s.name}</Heading>}
      labelledBy={`w-${keyOf(s)}`}
      meta={tn("followups.waiting_count", questions.length + actions.length)}
    >
      {s.nudge && <NudgeCard section={s} nudge={s.nudge} start={!!props.nudgeOpen} />}
      <ItemList pane={props.pane}>
        {questions.map((q) => (
          <WaitingQuestion key={q.id} question={q} person={s.name} deferDays={s.defer_days ?? []} />
        ))}
        {actions.map((a) => (
          <WaitingAction key={a.id} action={a} person={s.person} name={s.name} deferDays={s.defer_days ?? []} />
        ))}
      </ItemList>
    </SectionRow>
  );
}

/** What is due soon for one person (design 7.5): their to-dos that are overdue, due today or due within `ui.followups.soon_days`
 * and still wait on the person (not yet sent, or sent with a follow-up due), at the top of their group on every tab. What
 * the open tab already lists is not repeated. A to-do that waits on a reply has
 * its own row, with the primary it has on Waiting on them; one not yet sent has Show message, which opens the message. */
function DueSoonBand(props: { section: S["FollowupSection"]; filter: Filter; compact: boolean; onShowMessage: (person: string) => void }) {
  const { tn } = useWords();
  const s = props.section;
  // Only what still waits on the person: a to-do not yet sent, or one already sent whose follow-up is due. A sent to-do that
  // only waits on the other person's own date is on Waiting on them and nowhere else. A to-do put off until a later day is in
  // `later_actions`, not here, so it never shows as due soon; on Later every row of this band is from another tab.
  const rows = s.is_pm ? [] : s.actions.filter((a) => isDueSoon(a) && (props.filter === "send" ? !a.to_send : props.filter === "waiting" ? a.to_send : true));
  if (rows.length === 0) return null;
  const Heading = props.compact ? "h4" : "h3";
  const id = `soon-${keyOf(s)}`;
  return (
    <DetailItem data-due-soon="" aria-labelledby={id}>
      <Heading id={id}>{tn("followups.due_soon.title", rows.length)}</Heading>
      <ItemList pane>
        {rows.map((a) => (a.to_send ? <DueSoonToSend key={a.id} action={a} name={s.name} person={s.person} onShow={props.onShowMessage} /> : <WaitingAction key={a.id} action={a} person={s.person} name={s.name} deferDays={s.defer_days ?? []} />))}
      </ItemList>
    </DetailItem>
  );
}

function DueSoonToSend(props: { action: S["FollowupAction"]; name: string; person: string; onShow: (person: string) => void }) {
  const { t } = useWords();
  const a = props.action;
  const when = dueState(a.due, a.due_check, todayOn(new Date()), t);
  return (
    <Item>
      <div>
        <div className="title">
          <NotesTitle notes={a.notes}><TitleText text={a.text} due={a.due} /></NotesTitle>
        </div>
        <div className="meta">
          <ActionMeta a={a} rest={[when, t("followups.by_project.to_send")].filter(Boolean).join(" · ")} />
        </div>
        <OriginLink origin={a.origin} />
      </div>
      <Actions>
        <Button variant="primary" aria-label={t("followups.due_soon.show_named", { name: props.name })} onClick={() => props.onShow(props.person)}>
          {t("followups.due_soon.show_message")}
        </Button>
      </Actions>
    </Item>
  );
}

/** The drafted follow-up to one person, from a template with no AI run: what it lists, the message to edit, then Copy and
 * Mark sent, as for every message. Marking it sent records a chase on each item and starts the wait again; what the
 * message listed was first asked stays on each item. */
function NudgeCard(props: { section: S["FollowupSection"]; nudge: S["NudgeView"]; start: boolean }) {
  const { t, tn, has } = useWords();
  const act = useAct();
  const { push } = useToasts();
  const s = props.section;
  const key = keyOf(s);
  const { nudge } = props;
  const questions = s.questions.filter((q) => nudge.question_ids.includes(q.id));
  const actions = s.actions.filter((a) => nudge.action_ids.includes(a.id));
  const words = useMessageWords(`nudge:${key}`, { message: nudge.text, items: itemsAbout(questions, actions) }, nudge.copy_basis);
  const { draft, message: text, missing } = words;
  // A follow-up the person was editing is open again when they come back to it.
  const [open, setOpen] = useState(props.start || draft !== null);
  const [focusBox, setFocusBox] = useState(false);
  const [copiedBefore, setCopiedBefore] = useState(false);
  // What the follow-up listed when it was copied, each item with its version, and the exact words copied.
  const [held, setHeld] = useState<S["HeldItems"] | null>(null);
  const [voided, setVoided] = useState<string | null>(null);
  const [reconciling, setReconciling] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  // Asked to open from outside (a to-do's Nudge): the message opens with the cursor in it.
  useEffect(() => {
    if (props.start) {
      setFocusBox(true);
      setOpen(true);
    }
  }, [props.start]);
  const today = todayOn(new Date());
  const setCopied = (value: boolean, copiedText: string | null = null) => {
    setCopiedBefore(value);
    setHeld(value ? words.held(copiedText, missing) : null);
  };
  const cover = (items: MessageItem[]) => {
    words.cover(items);
    if (copied && held) setHeld(withItems(held, items));
  };
  // A copy holds only while the box has the words copied and the recipient, sides and channel are as they were.
  const copied = copyStands(copiedBefore, held, draft, text, nudge.copy_basis);
  const recipients = recipientsOf(s, t);
  const attachments = s.attachments ?? [];
  // What a copy is held against: these words, this person and address.
  const binding = copyBinding(s, text, nudge.copy_basis, t);
  const client = useQueryClient();
  // The nudge is held against the server's copy of it before anything is copied (as for a person's message).
  const stillChecked = async (): Promise<boolean> => {
    const now = await sectionNow(client, keyOf(s)).catch(() => null);
    if (now === null) {
      push({ message: t("followups.copy_unconfirmed"), tone: "warn" });
      return false;
    }
    const fresh = now?.nudge;
    if (now && fresh && copyBinding(now, draft ?? fresh.text, fresh.copy_basis, t) === binding) return true;
    push({ message: t("followups.copy_stale", { name: s.name }), tone: "warn" });
    return false;
  };
  const first = s.name.split(" ")[0];
  const round = has(`followups.nudge.round.${nudge.round}`) ? t(`followups.nudge.round.${nudge.round}`) : t("followups.nudge.round_n", { n: nudge.round });
  // The check runs while the clipboard waits for its answer, so the copy stays inside the click (S-1423).
  const copyWith = async (put: (text: ToCopy) => Promise<CopyResult>, done: string) => {
    if (!text.trim()) return;
    const result = await put(stillChecked().then((ok) => (ok ? text : null)));
    if (result === "withdrawn") return;
    if (result === "blocked") {
      setCopied(false);
      area.current?.focus();
      area.current?.select();
      push({ message: t("toast.copy_blocked"), tone: "warn" });
      return;
    }
    setVoided(null);
    setCopied(true, text);
    push({ message: t(done) });
  };
  const copy = () => copyWith(copyMessage, "followups.copied_not_sent");
  const copyPlainText = () => copyWith(copyPlain, "toast.copied_plain");
  // With no copy that holds (none made, or the box or what it was for changed since) it asks what was actually sent, and nothing is
  // marked until the person confirms those words.
  const markSent = async (reconciledText?: string, left: MessageItem[] = []) => {
    if (reconciledText === undefined && (!copied || !held || holdsNothing(held))) {
      setVoided(null);
      setReconciling(true);
      return;
    }
    const sent = reconciledText ?? held?.copied_text ?? text;
    if (!sent.trim()) return;
    // Only what the words say counts as chased: an item that isn't in them stays due.
    const what = reconciledText === undefined && held ? held : words.held(null, left);
    const done = await act(
      () =>
        api.nudgeSent(s.person, {
          text: sent,
          question_ids: (what.questions ?? []).map((q) => q.id),
          action_ids: (what.actions ?? []).map((a) => a.id),
          held: what,
          reconciled: reconciledText !== undefined,
          ...(scopeOf(s) ? { scope: scopeOf(s) } : {}),
        }),
      (result) => ({
        message: t("toast.followed_up", { name: first }),
        undo: () =>
          undone(api.nudgeUnsent(s.person, {
            question_ids: result.question_ids,
            action_ids: result.action_ids,
            on: result.on,
            previous_told: result.previous_told,
            signal_at: result.signal_at ?? null,
          })),
      }),
      (err) => {
        if (err instanceof ApiError && err.needs === "copy-again") {
          setCopied(false);
          setVoided(err.detail);
          return;
        }
        push({ message: t("error.failed", { detail: err instanceof ApiError ? err.detail : "" }), tone: "warn" });
      },
      { once: `nudge-sent:${key}`, settle: true },
    );
    if (done) {
      words.forget();
      setCopied(false);
      setVoided(null);
      setReconciling(false);
      setOpen(false);
    }
  };
  if (!open)
    return (
      <div className="nudge-start">
        <Button variant="primary"
          onClick={() => {
            setFocusBox(true);
            setOpen(true);
          }}
        >
          {t("followups.nudge.draft")}
        </Button>
      </div>
    );
  return (
    <div className="nudge" data-nudge="">
      {voided !== null && (
        <VoidedCopy
          sentence={voided}
          onCopyAgain={() => {
            setVoided(null);
            void copy();
          }}
          onReconcile={() => {
            setVoided(null);
            setReconciling(true);
          }}
        />
      )}
      {reconciling && (
        <Reconcile id={`nudge-sent-${key}`} name={s.name} initial={text} covered={words.covered} left={words.left} waiting={questions.length + actions.length} onCancel={() => setReconciling(false)} onConfirm={(sent, left) => void markSent(sent, left)} />
      )}
      <div className="what" id={`nudge-${key}`}>
        {t("followups.in_message")}
      </div>
      <ul className="plain-list" aria-labelledby={`nudge-${key}`}>
        {questions.map((q) => (
          <li key={q.id}>
            <span className="title">{q.title}</span>
            <span className="meta">
              {[
                q.sent ? t("followups.nudge.first_asked", { date: day(q.sent) }) : "",
                q.followed_up ? t("followups.followed_up_on", { date: day(q.followed_up) }) : "",
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </li>
        ))}
        {actions.map((a) => (
          <li key={a.id}>
            <span className="title"><TitleText text={a.text} due={a.due} /></span>
            <span className="meta">
              {[
                a.due ? t(a.due_check ? "op.meta.due_check" : a.due < today ? "followups.nudge.overdue" : "op.meta.due", { date: day(a.due) }) : "",
                a.told ? tn("followups.sent_on", a.told_days ?? 0, { date: day(a.told) }) : "",
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </li>
        ))}
        <NudgeLeftOut items={nudge.left_out} />
      </ul>
      <div className="message">
        {nudge.withheld && (
          <p className="hint" role="alert">
            {nudge.withheld}
          </p>
        )}
        {((nudge.uses_sides ?? []).length > 0 || nudge.uses_unknown_side) && (
          <Button
            variant="secondary"
            size="sm"
            data-allow-sides=""
            onClick={() => void act(() => api.allowFollowupSides(s.person, "follow_up", shownOf(questions), scopeOf(s)), () => ({ message: t("followups.sides.allowed", { name: s.name }) }))}
          >
            {t("outgoing.sides.ack", {
              sides: [...(nudge.uses_sides ?? []).map((x) => x.name), ...(nudge.uses_unknown_side ? [t("outgoing.sides.unknown_name")] : [])].join(", "),
            })}
          </Button>
        )}
        {nudge.mention && (
          <p className="hint" role="note" data-mention="">
            {nudge.mention}
          </p>
        )}
        <LeftOutNote show={nudge.secret_left_out} />
        <ExactSendReview
          title={t("outgoing.section.who")}
          recipients={recipients}
          side={s.side_name}
          attachments={attachments}
          via={t("outgoing.review.by_copy")}
          compact
        />
        <SendFrom section={s} />
        <label className="hint" htmlFor={`nudge-msg-${key}`}>
          {t("followups.message_label", { name: s.name })}
        </label>
        <textarea
          id={`nudge-msg-${key}`}
          className="msg"
          ref={area}
          rows={messageRows(text)}
          autoFocus={focusBox}
          value={text}
          onChange={(e) => words.write(e.target.value)}
        />
        <NotInMessage items={missing} onCover={cover} />
        <Actions align="end">
          <span className="hint">{round}</span>
          {draft !== null && (
            <Button variant="quiet" onClick={words.forget}>
              {t("followups.reset")}
            </Button>
          )}
          {!copied && (
            <Button variant="quiet" onClick={() => void markSent()} disabled={!!nudge.withheld}>
              {t("followups.mark_sent")}
            </Button>
          )}
          <Button
            variant="primary"
            onClick={() => void (copied ? markSent() : copy())}
            disabled={!!nudge.withheld}
          >
            {copied ? t("followups.mark_sent") : t("followups.nudge.copy")}
          </Button>
          <RowMenu label={s.name} actions={[
              {
                id: "copy-plain",
                label: t("followups.copy_plain"),
                run: () => void copyPlainText(),
              },
            ]} />
        </Actions>
      </div>
    </div>
  );
}

function sentLine(date: string | null, days: number | null, project: string, tn: Tn, t: T): string {
  const when = !date ? "" : !days ? t("followups.sent_today") : tn("followups.sent_on", days, { date: day(date) });
  return [project, when].filter(Boolean).join(" · ");
}

/** "waiting 5 days", in the warning color and with "follow up" added once the follow-up rule says it is time. Nothing on
 * the day it went out, which the sent line already says ("sent today"). */
type WaitFacts = Pick<
  S["FollowupQuestion"],
  | "person_name"
  | "person_where"
  | "waiting_since"
  | "waiting_since_days"
  | "last_contact"
  | "last_contact_days"
  | "next_step"
  | "next_touch_why"
  | "still_waiting"
  | "holds_up"
  | "sent_message"
>;

/** What a waiting row says beyond its title, from the record's own fields: who and where, the day it has waited since
 * and the last verified contact (apart, never one blended date), the next step, what it holds up, the sent message and
 * the record page. A day that is not on the record is never written. */
function WaitFacts(props: { row: WaitFacts; kind: string; id: string }) {
  const { t, tn } = useWords();
  const r = props.row;
  const since =
    r.waiting_since == null
      ? null
      : r.waiting_since_days
        ? tn("followups.waiting_since", r.waiting_since_days, { date: day(r.waiting_since) })
        : t("followups.waiting_since_today");
  const contact =
    r.last_contact == null
      ? t("followups.last_contact_none")
      : r.last_contact_days
        ? tn("followups.last_contact", r.last_contact_days, { date: day(r.last_contact) })
        : t("followups.last_contact_today");
  return (
    <ul className="plain-list wait-facts" data-wait-facts="">
      {r.person_name && (
        <li className="meta">
          {r.person_where ? t("followups.row.person", { name: r.person_name, where: r.person_where }) : r.person_name}
        </li>
      )}
      {since && <li className="meta">{since}</li>}
      <li className="meta">{contact}</li>
      {r.still_waiting && (
        <li className="meta" data-still-waiting="">
          {t("followups.still_waiting", { date: day(r.still_waiting.on) })}
          {r.still_waiting.quote && <> {t("followups.still_waiting_quote", { quote: r.still_waiting.quote })}</>}
          {r.still_waiting.source && (
            <>
              {" "}
              <a href={viewHref(recordView("source", r.still_waiting.source))}>{r.still_waiting.source_title || t("followups.still_waiting_source")}</a>
            </>
          )}
        </li>
      )}
      {r.next_step && <li className="meta">{t("followups.next", { step: r.next_step })}</li>}
      {r.next_touch_why && <li className="meta">{t("followups.next_why", { why: r.next_touch_why })}</li>}
      {(r.holds_up ?? []).map((h) => (
        <li key={h.id} className="meta">
          <a href={viewHref(recordView("action", h.id))}>{t("followups.holds_up", { text: h.text })}</a>
        </li>
      ))}
      {r.sent_message && (
        <li className="meta">
          <OriginLink origin={r.sent_message} label={t("followups.sent_message")} inline />
        </li>
      )}
      <li className="meta">
        <a href={viewHref(recordView(props.kind, props.id))}>{t("followups.open_record")}</a>
      </li>
    </ul>
  );
}

function WaitingPill(props: { days: number | null; chase: boolean }) {
  const { tn } = useWords();
  if (props.days === null || (props.days === 0 && !props.chase)) return null;
  return (
    <Pill tone={props.chase ? "danger" : "need"} className="pill-gap">
      {props.chase ? tn("followups.waiting_pill.chase", props.days) : tn("followups.waiting_pill", props.days)}
    </Pill>
  );
}

function WaitingQuestion(props: { question: S["FollowupQuestion"]; person: string; deferDays: S["SnoozeDayView"][] }) {
  const { t, tn } = useWords();
  const act = useAct();
  const addOwn = useAddOwnRequest();
  const q = props.question;
  const [replying, setReplying] = useState(false);
  const [text, setText] = useState("");
  const row = useRef<HTMLLIElement>(null);
  const menu = useQuestionMenu(q, { canMarkSent: false, onClosed: () => row.current?.focus() });
  const defer = useDefer({ kind: "question", id: q.id }, props.deferDays);
  const change = useChangeThis({ kind: "question", id: q.id }, () => row.current?.focus());
  const notMine = useNotMineToTrack({ kind: "question", id: q.id }, q.origin);
  const first = props.person.split(" ")[0];
  const waitsForStart = useWaitsForStart();
  const toast = useHandedToast();
  const submit = async () => {
    let waits: Waits = false;
    const handed = await act(
      async () => {
        const made = await api.reply(q.id, text);
        waits = await waitsForStart();
        return made;
      },
      () => toast(waits, t("toast.reply_handed_in", { name: first }), t("toast.handed_in_waiting")),
      undefined,
      // One press, one reply: a second press before the answer would hand the same words in again, and pay for reading them twice.
      { once: `reply:${q.id}`, settle: true },
    );
    if (handed) {
      addOwn(handed.request);
      setText("");
      setReplying(false);
    }
  };
  const meta = sentLine(q.sent, q.waiting_days, "", tn, t);
  return (
    <Item ref={row} tabIndex={-1} data-cursor-row={q.id}>
      <div>
        <div className="title">
          {q.title}
          <WaitingPill days={q.waiting_days} chase={!!q.chase_due} />
        </div>
        {meta && <div className="meta">{meta}</div>}
        <WaitFacts row={q} kind="question" id={q.id} />
        <OriginLink origin={q.origin} />
      </div>
      <Actions>
        {!replying && !menu.open && !change.open && (
          <Button onClick={() => setReplying(true)}>
            {t("followups.record_reply")}
          </Button>
        )}
        <RowMenu label={q.title} actions={[...menu.entries, defer.entry, change.entry, ...notMine.entries]} />
      </Actions>
      {defer.form}
      {menu.form}
      {change.form}
      <LearnedLines records={[q.id]} />
      {replying && !menu.open && !change.open && (
        <form
          className="answer-form"
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <label className="hint" htmlFor={`reply-${q.id}`}>
            {t("followups.reply_label", { name: first })}
          </label>
          <textarea
            id={`reply-${q.id}`}
            className="short"
            autoFocus
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") setReplying(false);
            }}
          />
          <Actions align="end">
            <Button variant="quiet" onClick={() => setReplying(false)}>
              {t("action.cancel")}
            </Button>
            <Button variant="primary" type="submit" disabled={!text.trim()}>
              {t("followups.reply_go")}
            </Button>
          </Actions>
        </form>
      )}
    </Item>
  );
}

// A waiting action's one primary is Followed up once it has waited past the nudge threshold, and They finished it before
// then; the other is in the row's menu. A chase keeps the action open and counts as told again.
function WaitingAction(props: { action: S["FollowupAction"]; person: string; name: string; deferDays: S["SnoozeDayView"][] }) {
  const { t, tn } = useWords();
  const act = useAct();
  const noted = useNoted();
  const a = props.action;
  const first = props.name.split(" ")[0];
  const ref = useRef<HTMLLIElement>(null);
  const [noting, setNoting] = useState(false);
  const finished = (note?: Said) =>
    act(
      () => api.theyFinished(props.person, a.id, note),
      (result) => ({
        message: noted(t("toast.they_finished", { name: first }), result.request, result.questions_closed),
        undo: () => undone(api.actionStatus(a.id, "open")),
      }),
      undefined,
      { once: `followed-up:${a.id}`, settle: true },
    );
  const followedUp = (note?: Said) =>
    act(
      () => api.followedUp(props.person, a.id, note),
      (done) => ({
        message: noted(t("toast.followed_up", { name: first }), done.request),
        undo: () => undone(api.unfollow(props.person, a.id, { on: done.on, previous_told: done.previous_told })),
      }),
undefined,
      { once: `followed-up:${a.id}`, settle: true },
    );
  const chase = a.chase_due;
  const hold = useHold(a);
  const defer = useDefer({ kind: "action", id: a.id }, props.deferDays);
  const change = useChangeThis({ kind: "action", id: a.id }, () => ref.current?.focus());
  const notMine = useNotMineToTrack({ kind: "action", id: a.id }, a.origin);
  const drop = useDropAction(a, () => ref.current?.focus());
  const reassign = useReassign({ id: a.id, version: a.version ?? 0, owners: a.owners ?? [] }, () => ref.current?.focus(), props.person);
  const sent = a.followed_up ? t("followups.followed_up_on", { date: day(a.followed_up) }) : sentLine(a.told, a.told_days, "", tn, t);
  const rest = [dueState(a.due, a.due_check, todayOn(new Date()), t), sent].filter(Boolean).join(" · ");
  const finish: MenuAction = { id: "finished", label: t("followups.they_finished"), run: () => void finished() };
  const chased: MenuAction = { id: "followed-up", label: t("followups.followed_up"), run: () => void followedUp() };
  const note: MenuAction = { id: "note", label: t("note.add"), run: () => setNoting(true) };
  // A note can go with either act; the row's main one comes first, so Enter sends that one.
  const finishing = { label: t("followups.they_finished"), run: finished };
  const chasing = { label: t("followups.followed_up"), run: followedUp };
  // Paused before it ever went to them: there is nothing to follow up, or to put off, until it has gone.
  const known = a.out !== false;
  const sends = chase ? [chasing, finishing] : known ? [finishing, chasing] : [finishing];
  return (
    <Item row ref={ref} data-cursor-row={a.id}>
      <div>
        <div className="title">
          <NotesTitle notes={a.notes}><TitleText text={a.text} due={a.due} /></NotesTitle>
          {a.on_hold || a.blocker ? <HoldNote on_hold={a.on_hold} blocker={a.blocker} due={a.due} /> : <WaitingPill days={a.told_days} chase={chase} />}
        </div>
        {(a.project_name || a.side_name || rest) && (
          <div className="meta">
            <ActionMeta a={a} rest={rest} />
          </div>
        )}
        <WaitFacts row={a} kind="action" id={a.id} />
        <OriginLink origin={a.origin} />
      </div>
      <Actions>
        <Button variant="primary" onClick={() => void (chase ? followedUp() : finished())}>
          {t(chase ? "followups.followed_up" : "followups.they_finished")}
        </Button>
        <RowMenu label={a.text} actions={[...(chase ? [finish] : known ? [chased] : []), note, ...(a.version != null && a.owners ? [reassign.entry] : []), ...(known ? [defer.entry] : []), hold.entry, change.entry, ...notMine.entries, drop.entry]} />
      </Actions>
      {defer.form}
      {noting && (
        <NoteBox
          sends={sends}
          onClose={() => {
            setNoting(false);
            ref.current?.focus();
          }}
        />
      )}
      {reassign.form}
      {hold.form}
      {change.form}
      {drop.form}
      <LearnedLines records={[a.id]} />
    </Item>
  );
}
