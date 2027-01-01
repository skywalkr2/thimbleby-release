// Any record's page: its ordinary fields as a list of labelled values, each long text with its versions and working
// copies, and what the plugins offer on it (design 5.3, 7.2). Nothing here knows what kind of record it is.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ApiError, api, type S } from "../lib/api";
import { deliveryLines, type Delivery, type DeliveryFields } from "../lib/deliveries";
import { resolveOffers, usePluginActions, useTaskKinds, type Offer } from "../lib/plugin-actions";
import { usePluginRun } from "../lib/plugin-run";
import { problemText } from "../lib/problem";
import { changedFields, editableFields, initialDraft, type Draft } from "../lib/record-edit";
import { inReadingOrder, readableTail, useDetailLines, useFieldLabel, useValueLines } from "../lib/records";
import { reconcile, type Refreshed } from "../lib/refreshed";
import { day, dayAndTime, time, writtenDay, writtenTime } from "../lib/dates";
import { useAct } from "../lib/act";
import { useToasts } from "../lib/toasts";
import { useReadable } from "../lib/readable";
import { useWords } from "../lib/wording";
import { useAddedWords, useSeen } from "./AddedBy";
import { AnswerOnToday } from "./AnswerOnToday";
import { useChangeThis, useNotMineToTrack, useQuestionMenu, type ChangeKind } from "./ChangeThis";
import { AskedWhoLine } from "./AskedWhoLine";
import { WaitsForAnswer } from "./WaitsForAnswer";
import { FactSource } from "./FactSource";
import { FiledLine } from "./Filed";
import { TieLine } from "./TieLine";
import { LearnedLines } from "./Learned";
import { OriginLink, hasOrigin } from "./Origin";
import { useIsNarrow } from "../lib/media";
import { PersonDrawer, heldReach, kindLabel, useContactKinds } from "./PersonForm";
import { PersonReach } from "./PersonReach";
import { MenuButton } from "../ui/MenuButton";
import { PersonAvatar } from "./PersonAvatar";
import { FilesFromCard, PersonFilesList, usePersonFiles } from "./PersonFiles";
import { useAddTodo } from "./AddTodo";
import { useSideSlot } from "../lib/marks";
import { useForgetPerson } from "./ForgetPerson";
import { onWorkSide, usePersonMenu } from "./PersonMenu";
import { useSamePerson } from "./SamePerson";
import { PersonPicker } from "./PersonPicker";
import { AgendaSection } from "./AgendaList";
import { Attendees } from "./Attendees";
import { DAYS_OFF_FIELDS, DaysOff } from "./DaysOff";
import { MeetingPrep } from "./MeetingPrep";
import { useInvitationActs } from "./InvitationActs";
import { DoneButton } from "./DoneWays";
import { useEventActs } from "./EventActs";
import { useMessageActs } from "./MessageActs";
import { useVersionActs } from "./SameDocument";
import { ProjectKnows } from "./ProjectKnows";
import { SideInside } from "./SideInside";
import { SideHolidays } from "./SideHolidays";
import { SidePeople } from "./SidePeople";
import { useSideOf, useSides } from "../lib/sides";
import { recordView, toHash, viewHref, type View } from "../lib/views";
import { backNameKey, wayBack } from "../lib/view-names";
import { NotFound } from "../ui/NotFound";
import { PersonSidesRow } from "./PersonSidesRow";
import { ChangeTodoDue, ChangeTodoOwner, ChangeTodoPlace } from "./TodoInPlace";
import { OwedReply } from "./ReplyLine";
import { PromiseWhy } from "./PromiseWhy";
import { useNoted } from "./NoteBox";
import { ProjectDrawer } from "./ProjectForm";
import { ProjectPicker } from "./ProjectPicker";
import { CONVERSATION_KINDS, RecordConversation } from "./RecordConversation";
import { RecordActivity } from "./RecordActivity";
import { RefreshedLines } from "./RefreshedLines";
import { WriteToPerson } from "./WriteToPerson";
import { RowMenu, type MenuAction } from "./RowMenu";
import { PICKED_FROM, textsOf, useRememberPassword } from "./RememberPassword";
import { SafeLink, domainOf } from "./SafeText";
import { PersonSides } from "./PersonSides";
import { NotOnASide } from "./NotOnASide";
import { OrgAddresses } from "./OrgAddresses";
import { Unfiled } from "./Unfiled";
import { TextSection } from "./TextSection";
import { useTextReview } from "./TextReview";
import { ValueSelect } from "./ValueSelect";
import { ChangedElsewhere, type ElsewhereChange } from "../ui/ChangedElsewhere";
import { LoadFailed } from "../ui/LoadFailed";
import { NotSaved } from "../ui/NotSaved";
import { Skeleton } from "../ui/Skeleton";
import { SourceReader } from "../ui/SourceReader";
import { plainTitle } from "../lib/title-dates";
import { offeredInForm, shownAsDetail } from "../lib/record-internals";
import { useEditDetailsOfTodo } from "./EditDetailsOfTodo";
import { EntryEditor, NoteEditor } from "./EntryDetailsEditor";
import { AddTracking } from "./DeliveryTracking";
import { useFocusAfterRender } from "../lib/focus-after-render";
import { AddressText } from "../ui/AddressText";
import { Button, MenuTriggerButton } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { PageHeader } from "../ui/PageHeader";
import { Pill } from "../ui/Pill";
import { ProjectStatusMark } from "./ProjectStatusMark";
import { statusDisagrees } from "../lib/project-health";
import { DateField } from "../ui/DateField";
import { Select } from "../ui/Select";
import { FormField } from "../ui/FormField";
import { FormBlock } from "../ui/FormBlock";
import { Actions } from "../ui/Actions";
import { DefinitionList, Definition, ValueLine } from "../ui/DefinitionList";
import { TabStrip } from "../ui/TabStrip";
import styles from "./RecordPage.module.css";
import { whoTheyAre } from "../lib/people-who";
import { Row } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { useLoadFailure } from "../lib/load-failure";
import { useWrite } from "../lib/write";
import { RecordFactInPlace, inPlace } from "./RecordFactInPlace";
import { undone } from "../lib/undo-outcome";
/** How an entry repeats, in words: "Every week, until Dec 31". */
function repeatLines(value: { every?: string; until?: string | null } | null, t: (key: string, vars?: Record<string, string | number>) => string, dayText: (iso: string) => string): string[] {
  if (!value?.every) return [];
  return [value.until ? t("record.repeat_until", { how: t(`meeting.repeat.${value.every}`), date: dayText(value.until) }) : t(`meeting.repeat.${value.every}`)];
}

/** A value's lines, with what follows the value on its line where there is something. */
function WithAfter(props: { after: ReactNode; children: ReactNode }) {
  return props.after ? <ValueLine after={props.after}>{props.children}</ValueLine> : <>{props.children}</>;
}

/** `embedded` draws the page inside a list's detail pane (design 7.13): the pane's own head carries the name and the way to this
 * page, so the page keeps its actions and details but says its name only to a screen reader and has no way back. */
export function RecordPage(props: { kind: string; id: string; /** The date of a repeating entry the page was opened for. */ occurrence?: string | null; onBack: () => void; /** Where the way back goes, and its name: the screen the page was opened from, else its own list. */ backView?: View; backLabel?: string; embedded?: boolean }) {
  const { t, tn, has } = useWords();
  const { kind, id } = props;
  const record = useQuery({ queryKey: ["record", kind, id], queryFn: () => api.record(kind, id) });
  const fields = useQuery({ queryKey: ["kind", kind], queryFn: () => api.kindView(kind) });
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  // Only an organization's own page and a side's say something of an organization, so no other record's page reads the list.
  const organizations = useQuery({ queryKey: ["organizations"], queryFn: api.organizations, enabled: kind === "organization" || kind === "project" });
  const teams = useQuery({ queryKey: ["teams"], queryFn: api.teams, enabled: kind === "person" });
  // What is open with the record, what was finished and what happened to it; a record the page can't be read for shows none.
  const page = useQuery({ queryKey: ["record-page", kind, id], queryFn: () => api.recordPage(kind, id) });
  const lines = useValueLines();
  const { justMe, personal, sides } = useSides();
  const narrow = useIsNarrow();
  const sideOf = useSideOf();
  // Personal's page and each side's page are the top of a side: they say what is inside and never call themselves a project.
  const isSide = kind === "project" && (personal === id || sides.some((s) => s.project === id));
  // An organization that is one of the person's own businesses or jobs says so, and links to that side.
  // A project says which side it is on, when the person has sides to tell apart.
  const onSide = kind === "project" && !isSide && !justMe && sides.length > 0 ? sideOf(id) : null;
  const sideName = onSide ? (onSide === personal ? t("sides.filter.personal") : sides.find((s) => s.project === onSide)?.name) : undefined;
  const ownSide = kind === "organization" ? sides.find((s) => s.organization === id) : undefined;
  const { open, dialog } = useTextReview();
  // A job or business is one thing with one page: the organization it made opens that page, in place of its own, so the two can
  // never say different things about it. A company the assistant keeps among the people for its mail is its organization too.
  const company = kind === "person" ? (people.data ?? []).find((p) => p.id === id)?.stands_for : undefined;
  const sidePage = ownSide ? viewHref(recordView("project", ownSide.project)) : company ? viewHref(recordView("organization", company)) : null;
  useEffect(() => {
    if (sidePage) window.location.replace(sidePage);
  }, [sidePage]);
  // Correcting the assistant: a button of its own on a to-do, and in a menu beside the record's own actions for the other kinds of
  // record it can be asked for.
  const change = useChangeThis({ kind: kind as ChangeKind, id });
  // A question also has its own menu: reword it, ask someone else, drop it, or say it was already sent.
  const questionFields = record.data?.fields;
  // A question or decision waiting on the person is answered on Today; the page links to its line there.
  const me = useQuery({ queryKey: ["me"], queryFn: api.me });
  // The page of the person themselves reads as theirs: "You", their own details and what waits for them, and none of what
  // describes someone else to them (who they are to you, when you were last in touch, what you asked them).
  const isSelf = kind === "person" && !!me.data?.person && me.data.person === id;
  // A person's page also knows how you were last in touch, their dates and what matters to them, and says how each open item
  // relates to them; the details panel and the open list carry these, so none is said twice.
  const memory = useQuery({ queryKey: ["person-memory", id], queryFn: () => api.personMemory(id), enabled: kind === "person" && !isSelf });
  const filesFrom = usePersonFiles(id, kind === "person" && !isSelf);
  const kinds = useContactKinds();
  const [addingStaff, setAddingStaff] = useState(false);
  // With an address on file the hint no longer asks for one.
  const hasEmail = Object.entries(heldReach(record.data?.fields.how_to_reach)).some(([kind, values]) => kind.trim().toLocaleLowerCase() === "email" && values.length > 0);
  const [tab, setTab] = useState<"overview" | "open" | "everything" | "files" | "activity">("overview");
  const waitingOnYou = kind === "question" && questionFields?.status === "open" && !!me.data?.person && questionFields?.to === me.data.person;
  const questionMenu = useQuestionMenu(
    { id, version: record.data?.version, title: String(questionFields?.title ?? ""), text: String(questionFields?.text ?? ""), may_change: record.data?.may_change },
    { canMarkSent: questionFields?.status === "open" },
  );
  // "Not mine to track" is offered for an open to-do or question that a watched source handed in.
  const notMine = useNotMineToTrack({ kind: kind === "question" ? "question" : "action", id }, record.data?.origin);
  const stillOpen = ["open", "held", "sent"].includes(String(questionFields?.status ?? ""));
  const menu = [
    ...(kind === "question" ? questionMenu.entries : []),
    ...(kind === "action" ? [] : [change.entry]),
    ...(kind === "action" || kind === "question" ? (stillOpen ? notMine.entries : []) : []),
  ];
  // A password or a code said in a fact, a note or a to-do is picked out of its words here.
  const remember = useRememberPassword();
  const pickFrom = PICKED_FROM.has(kind) ? textsOf(record.data?.fields ?? {}) : [];
  const rememberEntry: MenuAction[] = pickFrom.length
    ? [{ id: "remember-password", label: t("passwords.remember"), run: () => remember.open({ how: "picked", record: { kind: kind as "fact" | "note" | "action", id }, texts: pickFrom }) }]
    : [];
  // A saved message can be replied to, forwarded or filed: each drafts an act that opens in Waiting to go out.
  const message = useMessageActs(id, String(record.data?.fields.title ?? ""), kind === "source");
  // A saved file from a watched folder can be said to be the same document as another, or not (design 6.2).
  const versions = useVersionActs(kind === "source" ? id : null);
  // An invitation on a calendar entry can be answered the same way.
  const invite = useInvitationActs(id, kind === "event" && record.data?.fields.invitation === true);
  // Which date of a repeating entry the prep on this page is for: the one its prep names (the same read as `MeetingPrep`'s).
  const prepOn = useQuery({ queryKey: ["meeting-prep", id, props.occurrence ?? null], queryFn: () => api.meetingPrep(id, props.occurrence), enabled: kind === "event" && !!record.data && !record.data.fields.delivery });
  // An event that is the person's own on a connected calendar can be moved or cancelled, each through the same yes.
  // An entry that repeats is changed from the date this page is about, never from its first one, which may be long over; until that
  // date is read nothing is offered.
  const repeats = kind === "event" && !!record.data?.fields.repeat && !record.data.fields.delivery;
  const onDate = repeats && prepOn.data?.occurrence ? { was: prepOn.data.occurrence, start: prepOn.data.start, end: prepOn.data.end } : undefined;
  const eventActs = useEventActs(
    id,
    { start: record.data?.fields.start as string | undefined, end: record.data?.fields.end as string | null | undefined },
    kind === "event" && !(repeats && prepOn.isLoading),
    undefined,
    onDate,
    true,
  );
  // A to-do that is open can be marked done from its page, with Undo.
  const act = useAct();
  const noted = useNoted();
  const markDone = () =>
    void act(
      () => api.actionStatus(id, "done"),
      (result) => ({ message: noted(name ? t("toast.action_done_named", { text: name }) : t("toast.action_done"), result.request, result.questions_closed), undo: () => undone(api.actionStatus(id, "open")) }),
    );
  // A person who is gone is either removed (the record is kept, so Restore brings them back) or was never there.
  const removal = useQuery({ queryKey: ["person-removal", id], queryFn: () => api.personRemoval(id), enabled: kind === "person" && record.isError && record.error instanceof ApiError && record.error.status === 404 });
  const restore = (who: string) =>
    void act(
      () => api.restorePerson(id),
      () => ({ message: t("toast.restored", { name: who }), undo: () => undone(api.removePerson(id)) }),
    );
  const [editing, setEditing] = useState(false);
  // The name is said by the heading, so it is changed from Rename beside it rather than a row of its own.
  const [renaming, setRenaming] = useState(false);
  const renameButton = useRef<HTMLButtonElement>(null);
  const [writingSummary, setWritingSummary] = useState(false);
  const summaryButton = useRef<HTMLButtonElement>(null);
  // A kind of contact detail the person chose to add from the card (Add…, or "Add an email to write to"): its row opens with its box.
  // The box "Draft a message" opens under the heading, and the button the cursor goes back to when it closes.
  const draftButton = useRef<HTMLButtonElement>(null);
  const [writing, setWriting] = useState(false);
  const [wanted, setWanted] = useState<{ kind: string; n: number } | null>(null);
  // A person and a project are edited in the same drawer as on their own screens.
  const drawer = kind === "person" ? (people.data ?? []).find((p) => p.id === id) : kind === "project" ? (projects.data ?? []).find((p) => p.id === id) : undefined;
  // A note and an entry the app keeps itself are edited in a drawer, like a to-do; an entry read from a calendar is changed there.
  const ownEditor = kind === "note" || (kind === "event" && !record.data?.fields.key);
  const editButton = useRef<HTMLButtonElement>(null);
  const focusAfterRender = useFocusAfterRender();
  const stopEditing = () => {
    setEditing(false);
    focusAfterRender(() => editButton.current);
  };
  // A to-do is edited with the short editor its row has, never a form of the record's own fields.
  const todoEdit = useEditDetailsOfTodo(id, kind === "action", () => focusAfterRender(() => editButton.current));

  const info = new Map((fields.data?.fields ?? []).map((f) => [f.name, f]));
  // Every id the page can name: the people and projects on file, and whatever the server resolved for this record (an
  // organization, a team, anything a field refers to). An id is never shown.
  const names = new Map<string, string>([
    ...(people.data ?? []).map((p) => [p.id, p.name] as [string, string]),
    ...(projects.data ?? []).map((p) => [p.id, p.name] as [string, string]),
    ...(page.data?.details ?? []).flatMap((d) => (d.refs ?? []).filter((r) => r.name).map((r) => [r.id, r.name] as [string, string])),
    // A record a reference still names after it was deleted is said to be removed, never shown as its id.
    ...(page.data?.details ?? []).flatMap((d) => (d.refs ?? []).filter((r) => r.removed).map((r) => [r.id, t("record.removed")] as [string, string])),
  ]);
  const shown = (name: string, value: unknown): string[] =>
    lines(value).map((line) => (info.get(name)?.refers_to && names.has(line) ? names.get(line)! : line));
  const detailLines = useDetailLines();
  const labelOf = useFieldLabel();

  const data = record.data;
  // A calendar entry that is a parcel or order: a stretch of days with its own words, not a meeting.
  const isDelivery = kind === "event" && !!data?.fields.delivery;
  // A team's days off and a person's time away are edited in their own section, not in the form of ordinary details.
  const hasDaysOff = kind === "team" || kind === "person";
  // A name, a note, a status or an owner changes where it is said (S-1660); the Edit form keeps the rest. A side's page changes only
  // what it shows.
  const changesInPlace = (f: S["FieldView"]) => inPlace(kind, f, record.data?.fields[f.name]) && (!isSide || SIDE_FIELDS.has(f.name));
  const factsInPlace = (fields.data?.fields ?? []).filter(changesInPlace);
  const offered = editableFields(fields.data?.fields ?? []).filter((f) => !(hasDaysOff && DAYS_OFF_FIELDS.has(f.name)) && offeredInForm(kind, f.name) && !changesInPlace(f));
  // The record's name, never its id: the page says it (a person is named by their full name).
  // While what resolves the names is still on its way the page has no name yet, and no detail: an id is never shown.
  // A record that isn't there (removed, or an address with a wrong id) is said so; trying again can't bring it back.
  const gone = record.isError && record.error instanceof ApiError && record.error.status === 404;
  const failure = useLoadFailure(record);
  // The one way back: the screen this page was opened from, named; opened directly, the page's own list.
  const ownList = wayBack(null, kind, props.id, { justMe, personal });
  const backView: View = props.backView ?? ownList.view;
  const backLabel = props.backLabel ?? t(props.backView ? (backNameKey(props.backView, { justMe, personal }) ?? "nav.home") : ownList.key);
  const settled = !page.isPending && !people.isPending && !projects.isPending;
  // A project whose typed status disagrees with what the app sees: the page says why, and its first action is Update status.
  const projectSeen = kind === "project" ? (projects.data ?? []).find((x) => x.id === id) : undefined;
  const projectOut = !!projectSeen && statusDisagrees(projectSeen);
  const due = kind === "action" && typeof data?.fields.due === "string" ? data.fields.due : null;
  // A note the person wrote is titled by its first line as they wrote it.
  const ownNote = kind === "note" && data?.fields.trust !== "untrusted";
  const named = data && settled ? page.data?.name || shown("title", data.fields.title)[0] || shown("name", data.fields.name)[0] || "" : "";
  const name = ownNote ? named : plainTitle(named, due);
  const ownOrganization = kind === "project" ? sides.find((s) => s.project === id) : undefined;
  type Row = { custom?: ReactNode; name: string; label?: string; lines: Array<string | { label: string; url: string }>; link?: { text: string; href: string }; links?: Array<{ text: string; href: string }>; muted?: boolean; onAdd?: () => void; reach?: string; open?: number; after?: ReactNode };
  const person = kind === "person" ? (people.data ?? []).find((p) => p.id === id) : undefined;
  const addedWords = useAddedWords();
  const added = person ? addedWords(person) : null;
  useSeen(person);
  // Someone forgotten has no details left and none can be added, so no control here offers to edit them.
  const forgottenOn = person?.forgotten_on ?? null;
  const generic: Row[] = data && settled && kind !== "person"
    ? inReadingOrder(
        Object.entries(data.fields)
          // The id of the input an item came from is shown as its "Where it came from" link instead.
          .filter(([name]) => !isSide || SIDE_FIELDS.has(name))
          .filter(([name]) => !(hasDaysOff && DAYS_OFF_FIELDS.has(name)))
          // A to-do's page says its owner and day once, in words, and keeps what only the app uses out of sight.
          .filter(([name]) => !(kind === "action" && TODO_HIDDEN.has(name)))
          // What only the app keeps about an input (its hash, how it arrived, what watched it) is not a detail of it.
          .filter(([name]) => shownAsDetail(kind, name))
          .filter(([name]) => name !== "id" && name !== "filed_by" && !(name === "source" && data.origin))
          // A calendar entry's people are a list of their own below; its internal key, flags and answer aren't details.
          .filter(([name, value]) => !(kind === "event" && (CALENDAR_LISTED.has(name) || name === "exceptions" || (name === "cancelled" && value !== true))))
          // A delivery's days are one line at the head of its details (below), and it is never something attended.
          .filter(([name]) => !(isDelivery && DELIVERY_SAID.has(name)))
          .map(([name, value]): Row => {
            // A side is its organization too, and has one page: the organization's details are rows of this one (below), and
            // its name is the heading's.
            if (ownOrganization?.organization && name === "organization" && value === ownOrganization.organization) {
              return { name, lines: [] };
            }
            return {
              name,
              // A yes or no says only what is so: a flag that is off is left out, and one that is on is said in words.
              // A delivery is said in words (its status, carrier and numbers), never as the stored object.
              lines:
                info.get(name)?.type === "yes_no" || typeof value === "boolean"
                  ? flagLines(value, name, t, has)
                  : kind === "event" && name === "delivery"
                    ? deliveryLines(value as DeliveryFields | null, t)
                    : kind === "event" && name === "repeat"
                      ? repeatLines(value as { every?: string; until?: string | null } | null, t, day)
                      : detailLines(name, value, info.get(name), names),
            };
          })
          // What the heading already says is not said again under it: the name field, or a to-do's wording, when it is the name.
          .filter((row) => !(NAME_FIELDS.has(row.name) && row.lines.length === 1 && row.lines[0] === name))
          // An organization's note is the line under its title.
          .filter((row) => !(kind === "organization" && row.name === "notes"))
          .map((row) =>
            kind === "event" && row.name === "delivery" && data.fields.delivery && !(data.fields.delivery as DeliveryFields).tracking && data.fields.cancelled !== true && !forgottenOn
              ? { ...row, after: <AddTracking record={data} /> }
              : row,
          )
          .filter((row) => row.lines.length > 0 || !!row.after),
      )
    : [];
  // A to-do's owner and day are said once, in words, at the head of its details.
  if (data && settled && kind === "action") {
    const owners = (Array.isArray(data.fields.owners) ? data.fields.owners : []) as Array<{ person?: string }>;
    const named = owners.map((o) => (o.person ? names.get(o.person) : undefined)).filter((n): n is string => !!n);
    const dueText = typeof data.fields.due === "string" && data.fields.due ? day(data.fields.due) : t("promise.no_date");
    // Someone with only their own life is not told who does their own to-do.
    const mine = justMe && owners.length > 0 && owners.every((o) => o.person === me.data?.person);
    const todo = { id, text: String(data.fields.text ?? data.fields.title ?? name), version: data.version };
    // Its side or project is changed in its own row too, and what moving it teaches is the same as ever (`usePlaceItem`).
    const place = typeof data.fields.project === "string" ? data.fields.project : "";
    const placeRow = generic.find((row) => row.name === "project");
    if (placeRow && place && data.fields.status === "open") placeRow.after = <ChangeTodoPlace todo={{ ...todo, project: place }} projects={projects.data ?? []} filed={page.data?.filed ?? null} />;
    generic.unshift(
      ...(mine ? [] : [{ name: "todo_owner", lines: [named.length > 0 ? named.join(", ") : (page.data?.asked_who?.name ?? t("open.nobody"))], after: data.fields.status !== "open" ? undefined : <ChangeTodoOwner todo={todo} owners={owners as Array<{ person: string; team?: string }>} people={people.data ?? []} /> }]),
      { name: "todo_due", lines: [dueText], after: data.fields.status !== "open" ? undefined : <ChangeTodoDue todo={{ ...todo, due: typeof data.fields.due === "string" ? data.fields.due : null }} /> },
    );
  }
  // A delivery says when it is expected first, as one line from its first day to its last.
  if (data && settled && isDelivery) {
    const first = typeof data.fields.start === "string" ? data.fields.start : "";
    const last = typeof data.fields.end === "string" ? data.fields.end : "";
    const dated = (data.fields.delivery as Delivery | null)?.dated !== false;
    const when = !first || !dated ? t("today.agenda.delivery.no_date") : last && writtenDay(last) !== writtenDay(first) ? t("today.agenda.range", { start: day(first), end: day(last) }) : day(first);
    generic.unshift({ name: "delivery_when", label: t("record.delivery.when"), lines: [when] });
  }
  // A message says who it is from, in the sender's own words; how the watcher found it is not a detail.
  if (data && settled && kind === "source") {
    const author = (data.fields.watched as { author?: unknown } | null)?.author;
    const from = typeof author === "string" ? author.replace(/\s*<[^>]*>/, "").trim() : "";
    if (from) generic.unshift({ name: "from", label: t("record.from"), lines: [from] });
  }
  // The organization a side is, as part of the side's own page: what is known about it and who works for it.
  if (ownOrganization?.organization) {
    const org = (organizations.data ?? []).find((o) => o.id === ownOrganization.organization);
    const staff = (people.data ?? []).filter((p) => p.org === ownOrganization.organization).map((p) => p.name);
    if (org?.notes) generic.push({ name: "org-notes", label: t("orgs.row.notes"), lines: [org.notes] });
    if (staff.length > 0) generic.push({ name: "org-people", label: t("orgs.row.people"), lines: staff });
  }
  // A person's details are read from the person as the lists read them, so a fact is said once: how to reach them, who they are
  // to you and on which sides, when you were last in touch, their dates and what matters to them.
  const personRows: Row[] = [];
  // How you were last in touch is the head of a person's card, not a row of it.
  let lastWords = "";
  let lastNone = false;
  if (data && settled && kind === "person") {
    // Each kind lists every value the person has of it, with Remove and Add in place; the first two kinds are offered even when empty.
    const held = heldReach(data.fields.how_to_reach);
    // A kind with nothing yet is not a row of its own: one Add… menu lists the kinds still missing, and choosing one opens its box
    // in place. A kind the person asked for stays a row, with its box open.
    const missing: string[] = [];
    kinds.forEach((ck) => {
      const found = Object.keys(held).some((k) => k.trim().toLocaleLowerCase() === ck.trim().toLocaleLowerCase());
      if (found || wanted?.kind === ck) personRows.push({ name: `reach-${ck}`, label: kindLabel(ck), lines: [], reach: ck, open: wanted?.kind === ck ? wanted.n : undefined });
      else missing.push(ck);
    });
    if (missing.length > 0 && drawer && !forgottenOn) {
      personRows.push({
        name: "reach-add",
        label: t("person.row.contact"),
        lines: [],
        after: (
          <MenuButton
            placement="bottom start"
            groups={[{ id: "add", entries: missing.map((ck) => ({ id: ck, label: kindLabel(ck), run: () => setWanted({ kind: ck, n: (wanted?.n ?? 0) + 1 }) })) }]}
            trigger={<MenuTriggerButton variant="quiet" size="sm" icon="plus" className={styles.add}>{t("person.add_menu")}</MenuTriggerButton>}
          />
        ),
      });
    }
    const role = String(data.fields.role ?? "").trim();
    const who = person && !isSelf ? whoTheyAre(person, personal, sides, t) : role;
    // Who they are is the line under their name, so the card does not say it again; a role that line doesn't say is a row of its own.
    // The role is said once: under the name when that line is the role itself, else as a row of its own.
    if (role && !who.includes(role)) personRows.push({ name: "role", label: labelOf("role"), lines: [role] });
    else if (role && who === role && isSelf) personRows.push({ name: "role", label: labelOf("role"), lines: [role] });
    const org = names.get(String(data.fields.org ?? "")) ?? person?.org_name ?? "";
    if (isSelf && !justMe && sides.length > 0) {
      // The person's own page lists every job and business they keep, not only the one their record names.
      personRows.push({ name: "org", label: t("person.row.own_orgs"), lines: sides.map((x) => x.name) });
    } else if (org && !(sides.some((x) => x.name === org) && (isSelf || who.includes(org)))) {
      // Someone who works for the person's own business says so here, unless the line under their name does ("Editor at ...").
      personRows.push({ name: "org", label: labelOf("org"), lines: [org] });
    }
    // The teams they are on, each a link: a team's page is where its people and days off are kept.
    const ownTeam = String(data.fields.team ?? "");
    const onTeams = (teams.data ?? []).filter((x) => x.people.includes(id));
    // The team their own record names is on the list before the teams are read.
    if (ownTeam && names.get(ownTeam) && !onTeams.some((x) => x.id === ownTeam)) onTeams.push({ id: ownTeam, name: names.get(ownTeam)!, people: [id] });
    if (onTeams.length > 0) {
      personRows.push({ name: "team", label: tn("person.row.teams", onTeams.length), lines: onTeams.map((x) => x.name), links: onTeams.map((x) => ({ text: x.name, href: viewHref(recordView("team", x.id)) })) });
    }
    if (person && !justMe && sides.length > 0) {
      const named = (person.sides ?? []).map((sid) => (sid === personal ? t("sides.filter.personal") : sides.find((x) => x.project === sid)?.name)).filter((n): n is string => !!n);
      if (named.length > 0) {
        const places = [...(personal ? [{ id: personal, name: t("sides.filter.personal") }] : []), ...sides.map((x) => ({ id: x.project, name: x.name }))];
        // Not for the person's own page or someone forgotten: the sides are changed where they are said.
        personRows.push({
          name: "sides",
          label: labelOf("sides"),
          lines: named,
          ...(isSelf || forgottenOn ? {} : { custom: <PersonSidesRow person={id} version={person.version} name={name} held={person.sides ?? []} places={places} /> }),
        });
      }
    }
    if (!isSelf && memory.data) {
      const touch = memory.data.last_in_touch;
      lastWords = touch ? `${t(`person.touch.${touch.kind}`, { date: day(touch.on) })}${touch.subject ? ` · ${touch.subject}` : ""}` : t("person.no_contact");
      lastNone = !touch;
    }
    const aliases = (data.fields.aliases ?? []) as string[];
    if (aliases.length > 0) personRows.push({ name: "aliases", label: labelOf("aliases"), lines: [aliases.join(", ")] });
    if (data.fields.first_name) personRows.push({ name: "first_name", label: labelOf("first_name"), lines: [String(data.fields.first_name)] });
    if (memory.data && memory.data.dates.length > 0) {
      personRows.push({ name: "dates", label: t("memory.dates"), lines: memory.data.dates.map((d) => (d.on ? `${d.text} · ${t(d.yearly ? "memory.dates.next_yearly" : "memory.dates.on", { date: day(d.on) })}` : d.text)) });
    }
    if (memory.data && memory.data.matters.length > 0) personRows.push({ name: "matters", label: t("memory.matters"), lines: memory.data.matters.map((m) => m.text) });
    const why = shown("why_they_matter", data.fields.why_they_matter);
    if (why.length > 0) personRows.push({ name: "why_they_matter", label: labelOf("why_they_matter"), lines: why });
    if (added) personRows.push({ name: "added", label: t("people.added_by.label"), lines: [added] });
    if (data.fields.status === "left") personRows.push({ name: "status", label: labelOf("status"), lines: [t("setup.left")] });
  }
  // Bookkeeping about where a value came from, and the app's own flags, are one fold below the facts, never among them.
  // A project's people are said under its name on a phone, where the card would be the last thing on a long page.
  const peopleUnderName = narrow && kind === "project" && !isSide ? generic.find((row) => row.name === "owner") : undefined;
  const peopleLine = peopleUnderName?.lines.filter((l): l is string => typeof l === "string").join(", ");
  // A message that was received the minute it was sent says it once.
  const sentLines = generic.find((row) => row.name === "sent_at")?.lines.join("|");
  const sameTime = (row: Row) => kind === "source" && row.name === "received_at" && sentLines !== undefined && row.lines.join("|") === sentLines;
  const placed = new Set(factsInPlace.map((f) => f.name));
  // A project with no summary offers to write one where it would be said.
  const summaryField = kind === "project" && !isSide && id !== personal ? info.get("summary") : undefined;
  const summaryOffer: Row[] =
    data && settled && summaryField && summaryField.editable !== false && !String(data.fields.summary ?? "").trim()
      ? [
          {
            name: "summary",
            lines: [],
            custom: writingSummary ? (
              <RecordFactInPlace
                kind={kind}
                record={data}
                field={summaryField}
                label={labelOf("summary")}
                people={[]}
                projects={[]}
                shown={null}
                startOpen
                onClose={() => {
                  setWritingSummary(false);
                  focusAfterRender(() => summaryButton.current);
                }}
              />
            ) : (
              <Button ref={summaryButton} variant="quiet" size="sm" icon="plus" className={styles.add} onClick={() => setWritingSummary(true)}>
                {t("record.write_summary")}
              </Button>
            ),
          },
        ]
      : [];
  const inPlaceRows: Row[] =
    data && settled && !forgottenOn
      ? factsInPlace
          .filter((f) => !(kind === "organization" && f.name === "notes") && f.name !== "name")
          .map((f) => {
            const plain = generic.find((row) => row.name === f.name)?.lines.filter((l): l is string => typeof l === "string");
            const said = plain && plain.length > 0 ? plain : shown(f.name, data.fields[f.name]).filter(Boolean);
            return {
              name: f.name,
              lines: [],
              custom: (
                <RecordFactInPlace
                  kind={kind}
                  record={data}
                  field={f}
                  label={labelOf(f.name)}
                  people={people.data ?? []}
                  projects={projects.data ?? []}
                  shown={said.length > 0 ? said.map((line, i) => <div key={i}>{line}</div>) : <span className="muted">{t("record.none")}</span>}
                />
              ),
            };
          })
      : [];
  const rows =
    kind === "person"
      ? personRows
      : [...inPlaceRows, ...summaryOffer, ...generic.filter((row) => !placed.has(row.name) && !FOLDED.has(row.name) && !sameTime(row) && !(peopleLine && row === peopleUnderName))];
  const folded = kind === "person" ? [] : generic.filter((row) => FOLDED.has(row.name));
  // How each open item relates to the person whose page this is, in a few words.
  const how = new Map<string, string>();
  if (kind === "person" && memory.data && !isSelf) {
    const first = person?.first_name || (page.data?.name ?? "").split(" ")[0] || "";
    for (const k of ["promised_to", "promised_by", "asked_by", "asked_of"] as const) {
      for (const item of memory.data[k]) how.set(item.id, t(item.unsent ? "person.rel.to_ask" : item.promised || !k.startsWith("promised") ? `person.rel.${k}` : k === "promised_to" ? "person.rel.for" : "person.rel.theirs", { name: first }));
    }
    for (const a of page.data?.open_actions ?? []) {
      if (!how.has(a.id) && (a.owners ?? []).some((o) => o.includes(page.data?.name ?? "\u0000"))) how.set(a.id, t("person.rel.theirs", { name: first }));
    }
  }
  const nameInPlace = data && settled && !forgottenOn ? factsInPlace.find((f) => f.name === "name") : undefined;
  // An organization's note is said once, under its title, and changed there.
  const notesInPlace = kind === "organization" && !forgottenOn ? factsInPlace.find((f) => f.name === "notes") : undefined;
  const staff = kind === "organization" ? (people.data ?? []).filter((p) => p.org === id) : [];
  const dealings = kind === "organization" ? (organizations.data ?? []).find((o) => o.id === id) : undefined;
  const heading = isSelf && name ? t("record.you_named", { name }) : name;
  const openCount = (page.data?.open_actions.length ?? 0) + (isSelf ? 0 : (page.data?.open_questions.length ?? 0));
  const forgetting = useForgetPerson({ id, name: name || "", version: data?.version });
  // The page of an entry that became part of another opens the one that stands.
  const same = useSamePerson((kept) => {
    if (kept.id !== id) window.location.hash = toHash(recordView("person", kept.id));
  }, true);
  const menuOf = usePersonMenu(() => setEditing(true), isSelf ? undefined : forgetting.open, isSelf ? undefined : same.open);
  const addTodo = useAddTodo();
  const slotOf = useSideSlot();

  if (sidePage) return <Skeleton />;
  const isPerson = kind === "person";
  // A person's page has tabs: the overview, everything open with them, and the whole history.
  const tabbed = isPerson && !isSelf;
  // On a page with a write box, the history (Activity) comes after the box, and the cost line under the box is last.
  const activityInConversation = CONVERSATION_KINDS.has(kind) && !(isPerson && !isSelf) && (!tabbed || tab === "overview");
  const activity = page.data && (
    <RecordActivity
      page={page.data}
      show={tabbed ? (tab === "open" ? ["completed", "facts", "repeat"] : tab === "everything" ? ["completed", "facts", "repeat", "activity"] : ["activity"]) : activityInConversation ? ["repeat", "completed", "facts"] : ["repeat", "completed", "facts", "activity"]}
      shown={tabbed ? (tab === "overview" ? 3 : 20) : undefined}
      quietHeading={tabbed && (tab === "activity" || tab === "everything")}
      emptyNote={activityInConversation}
    />
  );
  // Everything with them: what is open, what finished and the whole history, in one list.
  const everythingCount = openCount + (page.data?.completed_actions?.length ?? 0) + (page.data?.activity?.length ?? 0);
  // A person's details are a contact card: their initials on the color of their side, how you were last in touch, and Edit.
  const asCard = isPerson && !isSelf;
  const firstName = person?.first_name || name.split(" ")[0] || name;
  const cardSlot = person ? slotOf((person.sides ?? [])[0]) : null;
  const nothingToList = kind === "organization" && rows.length === 0 && folded.length === 0 && !editing;
  // A page with nothing to put in its card draws none, and the column goes to the page.
  const bare = !asCard && !editing && settled && rows.length === 0 && folded.length === 0 && !hasOrigin(data?.origin) && !hasDaysOff && kind !== "action" && !isPerson;
  const detailsPanel = data && !nothingToList && (
    <div className={asCard ? "record-side" : "record-side record-sticky"} data-contact-card={asCard ? "" : undefined} data-bare={bare ? "" : undefined}>
      {asCard && !editing && (
        <div className="contact-head">
          <PersonAvatar name={name} slot={cardSlot} />
          <div className="contact-last">
            {lastWords && (
              <>
                <span className="hint">{t("people.col.last")}</span>
                <strong className={lastNone ? "muted" : undefined}>{lastWords}</strong>
              </>
            )}
          </div>
          {(drawer || offered.length > 0) && !forgottenOn && (
            <Button ref={editButton} variant="quiet" size="sm" className="contact-edit" onClick={() => setEditing(true)}>
              {t("setup.edit")}
            </Button>
          )}
        </div>
      )}
      <OriginLink origin={data.origin} />
      <section aria-labelledby="record-details">
        <h2 id="record-details" className="sr">
          {t(isSelf ? "record.details_you" : "record.details")}
        </h2>
        {editing && drawer && kind === "person" && <PersonDrawer person={drawer as S["PersonView"]} onClose={stopEditing} />}
        {editing && drawer && kind === "project" && <ProjectDrawer project={drawer as S["ProjectView"]} onClose={stopEditing} />}
        {editing && !drawer && !ownEditor ? (
          <DetailsForm kind={kind} record={data} fields={offered} people={people.data ?? []} projects={projects.data ?? []} onDone={stopEditing} />
        ) : !settled ? (
          <Skeleton />
        ) : rows.length === 0 ? null : (
          <DefinitionList>
            {rows.map((row) => (
              <Definition key={row.name}>
                <dt>{row.label ?? labelOf(row.name)}</dt>
                <dd>
                  {row.link ? (
                    <div>
                      <a href={row.link.href}>{row.link.text}</a>
                    </div>
                  ) : row.links ? (
                    row.links.map((link) => (
                      <div key={link.href}>
                        <a href={link.href}>{link.text}</a>
                      </div>
                    ))
                  ) : row.custom ? (
                    row.custom
                  ) : row.reach ? (
                    <PersonReach key={`${row.reach}-${row.open ?? 0}`} person={id} name={name} kind={row.reach} held={data.fields.how_to_reach} autoOpen={row.open !== undefined} />
                  ) : row.onAdd ? (
                    <Button variant="quiet" size="sm" icon="plus" className={styles.add} onClick={row.onAdd}>
                      {row.lines[0] as string}
                    </Button>
                  ) : (
                    <WithAfter after={row.lines.length > 0 ? row.after : undefined}>
                      {row.lines.map((line, i) => (
                        <div key={i} className={row.muted ? "muted" : undefined}>
                          {typeof line === "string" ? <AddressText text={line} /> : <SafeLink label={line.label || domainOf(line.url) || line.url} url={line.url} />}
                        </div>
                      ))}
                    </WithAfter>
                  )}
                  {row.lines.length === 0 && row.after}
                  {kind === "project" && row.name === "status" && projectOut && (
                    <div data-detail-status-mark="">
                      <ProjectStatusMark project={projectSeen!} />
                    </div>
                  )}
                </dd>
              </Definition>
            ))}
          </DefinitionList>
        )}
        {kind === "action" && <PromiseWhy action={id} quiet omitOrigin skip={["owner", "due"]} title={name} />}
        {settled && folded.length > 0 && !editing && (
          <details className="more-options" data-record-fold="">
            <summary>{t("record.more_details")}</summary>
            <DefinitionList>
              {folded.map((row) => (
                <Definition key={row.name}>
                  <dt>{row.label ?? labelOf(row.name)}</dt>
                  <dd>
                    {row.lines.map((line, i) => (
                      <div key={i}>{typeof line === "string" ? <AddressText text={line} /> : <SafeLink label={line.label || domainOf(line.url) || line.url} url={line.url} />}</div>
                    ))}
                  </dd>
                </Definition>
              ))}
            </DefinitionList>
          </details>
        )}
      </section>
      {hasDaysOff && settled && !editing && <DaysOff kind={kind as "person" | "team"} record={data} />}
      {/* How the person works with someone is a question about people at work: it is asked only of someone from a side of work. */}
      {isPerson && person && !isSelf && !justMe && onWorkSide(person, personal, sides) && (
        <PersonSides person={id} version={data.version} stance={data.fields.stance} trackOnly={data.fields.track_only === true} />
      )}
      {/* Someone on Personal alone has their Personal side here too, where their important dates are edited. */}
      {isPerson && person && !isSelf && !(!justMe && onWorkSide(person, personal, sides)) && personal !== null && (person.sides ?? []).includes(personal) && (
        <PersonSides person={id} version={data.version} stance={data.fields.stance} trackOnly={data.fields.track_only === true} work={false} />
      )}
    </div>
  );

  // A page that is not there is the one not-found page; a person who was removed is told so, with the way to bring them back.
  if (!props.embedded && gone && !(isPerson && (removal.isPending || removal.data?.state === "removed"))) {
    return <NotFound back={{ label: backLabel, name: t("record.back_named", { where: backLabel }), href: viewHref(backView), onClick: props.onBack }} />;
  }
  return (
    <section className="panel-section record-page" aria-labelledby="record-title" data-embedded={props.embedded ? "" : undefined}>
      {/* A page that is gone is headed like every missing page: a title, one line and one way on. */}
      <PageHeader
        id="record-title"
        level={props.embedded ? 3 : 1}
        title={props.embedded ? <span className="sr">{heading}</span> : heading && kind !== "note" ? <span className={styles.wholeTitle}>{heading}</span> : heading ? heading : gone ? (removal.data?.name || t("person.removed_someone")) : heading}
        kind={!props.embedded && !isSide && !isSelf && !gone && !isPerson ? <Pill tone="neutral">{justMe && kind === "project" ? t("record.kind.area") : sideName ? t("record.kind.project_in", { side: sideName }) : isDelivery ? t("record.kind.delivery") : has(`record.kind.${kind}`) ? t(`record.kind.${kind}`) : readableTail(kind)}</Pill> : undefined}
        subtitle={
          isPerson && person && !isSelf ? (
            whoTheyAre(person, personal, sides, t) || undefined
          ) : kind === "organization" && data && settled ? (
            <>
              {notesInPlace ? (
                <RecordFactInPlace
                  kind={kind}
                  record={data}
                  field={notesInPlace}
                  label={labelOf("notes")}
                  people={[]}
                  projects={[]}
                  shown={String(data.fields.notes ?? "").trim() || <span className="muted">{t("record.no_note")}</span>}
                />
              ) : (
                <>
                  {String(data.fields.notes ?? "").trim() && <span>{String(data.fields.notes).trim()}</span>}
                  {String(data.fields.notes ?? "").trim() && <br />}
                </>
              )}
              <span>
                {[tn("orgs.people", staff.length), tn("orgs.open_items", openCount), dealings?.last_contact ? t("orgs.last_contact", { when: day(dealings.last_contact) }) : ""]
                  .filter(Boolean)
                  .join(" \u00b7 ")}
              </span>
              {dealings && <OrgAddresses addresses={dealings.addresses} />}
            </>
          ) : kind === "project" && projectSeen && statusDisagrees(projectSeen) ? (
            <ProjectStatusMark project={projectSeen} />
          ) : peopleLine || (eventActs.calledOff ? t("calledoff.on_hold") : undefined)
        }
        back={props.embedded ? undefined : { label: backLabel, name: t("record.back_named", { where: backLabel }), href: viewHref(backView), onClick: props.onBack }}
        primary={
          data && message.options && !message.options.from_automated ? (
            // While a form is open under the heading, its own button is the filled one.
            <Button variant={message.form ? "secondary" : "primary"} onClick={() => message.ask("reply")}>
              {t("acts.reply")}
            </Button>
          ) : kind === "action" && data && data.fields.status === "open" ? (
            <DoneButton variant="primary" onClick={markDone}>
              {t("followups.mark_done")}
            </DoneButton>
          ) : asCard && data && person && !forgottenOn ? (
            hasEmail ? (
              <Button ref={draftButton} variant={writing ? "secondary" : "primary"} onClick={() => setWriting(true)}>
                {t("person.draft")}
              </Button>
            ) : (
              <Button variant="primary" icon="plus" onClick={() => setWanted({ kind: kinds.find((k) => k.trim().toLocaleLowerCase() === "email") ?? "email", n: (wanted?.n ?? 0) + 1 })}>
                {t("person.add_email_to_write", { name: firstName })}
              </Button>
            )
          ) : asCard && data && person ? (
            <Button variant="primary" icon="plus" onClick={() => addTodo.open("", id)}>
              {t("person.add_todo")}
            </Button>
          ) : kind === "project" && data && !editing && projectOut ? (
            <Button variant="primary" onClick={() => setEditing(true)}>
              {t("project.health.update")}
            </Button>
          ) : kind === "project" && data && !editing ? (
            <Button variant="primary" icon="plus" onClick={() => addTodo.open("", undefined, id)}>
              {t("addtodo.open")}
            </Button>
          ) : isPerson && !asCard && !forgottenOn && data && (drawer || offered.length > 0) && !editing ? (
            <Button ref={editButton} onClick={() => setEditing(true)}>
              {t("setup.edit")}
            </Button>
          ) : undefined
        }
        actions={
          data ? (
            <>
              {asCard && data && person && !forgottenOn && (
                <Button icon="plus" onClick={() => addTodo.open("", id)}>
                  {t("person.add_todo")}
                </Button>
              )}
              {kind === "project" && projectOut && !editing && (
                <Button icon="plus" onClick={() => addTodo.open("", undefined, id)}>
                  {t("addtodo.open")}
                </Button>
              )}
              {nameInPlace && !renaming && !editing && (
                <Button ref={renameButton} onClick={() => setRenaming(true)}>
                  {t("in_place.rename")}
                </Button>
              )}
              <Offers kind={kind} id={id} />
              {message.options && <RowMenu label={heading} actions={message.menu(message.options.from_automated ? [] : ["reply"])} />}
              {versions.entries.length > 0 && <RowMenu label={heading} actions={versions.entries} />}
              {invite.buttons}
              {eventActs.menu.length > 0 && <RowMenu label={t("acts.event.menu")} actions={eventActs.menu} />}
              {waitingOnYou && <AnswerOnToday question={id} />}
              {[...(CHANGEABLE.has(kind) ? menu : []), ...rememberEntry].length > 0 && <RowMenu label={heading} actions={[...(CHANGEABLE.has(kind) ? menu : []), ...rememberEntry]} />}
              {kind === "action" && data && (
                <Button aria-expanded={change.open} data-correct="" onClick={change.entry.run}>
                  {change.entry.label}
                </Button>
              )}
              {kind === "action" && data && todoEdit.entry && (
                <Button ref={editButton} onClick={todoEdit.entry.run}>
                  {t("record.edit")}
                </Button>
              )}
              {!isPerson && kind !== "action" && data && (drawer || offered.length > 0) && !editing && !(kind === "event" && !ownEditor) && (
                <Button ref={editButton} onClick={() => setEditing(true)}>
                  {t("record.edit")}
                </Button>
              )}
            </>
          ) : undefined
        }
        more={data && isPerson && person && !isSelf ? <RowMenu label={heading} actions={menuOf(person).filter((entry) => entry.id !== "edit")} /> : undefined}
      />
      {data && asCard && narrow && <ContactLine held={data.fields.how_to_reach} />}
      {data && kind === "question" && questionMenu.form}
      {data && message.form}
      {data && asCard && person && !forgottenOn && writing && <WriteToPerson person={person} onClose={() => { setWriting(false); focusAfterRender(() => draftButton.current); }} />}
      {data && versions.form}
      {data && isPerson && forgetting.dialog}
      {data && isPerson && same.dialog}
      {data && isPerson && forgottenOn && <p className="hint">{t("person.forgotten_on", { when: day(forgottenOn) })}</p>}
      {data && invite.form}
      {data && eventActs.form}
      {data && eventActs.note}
      {data && kind === "action" && todoEdit.form}
      {data && editing && !drawer && kind === "note" && <NoteEditor record={data} onClose={stopEditing} />}
      {data && editing && !drawer && kind === "event" && ownEditor && !(repeats && prepOn.isLoading) && <EntryEditor record={data} occurrence={onDate?.was} onClose={stopEditing} />}
      {data && CHANGEABLE.has(kind) && change.form}
      {data && renaming && nameInPlace && (
        <RecordFactInPlace
          kind={kind}
          record={data}
          field={nameInPlace}
          label={labelOf(nameInPlace.name)}
          people={[]}
          projects={[]}
          shown={name}
          startOpen
          onClose={() => {
            setRenaming(false);
            focusAfterRender(() => renameButton.current);
          }}
        />
      )}
      {data && page.data?.filed && <FiledLine kind={kind} id={id} filed={page.data.filed} placed={kind === "action" && data.fields.status === "open" && (projects.data ?? []).length > 1} />}
      {data && kind === "action" && <WaitsForAnswer record={id} />}
      {data && kind === "action" && page.data?.asked_who && <AskedWhoLine asked={page.data.asked_who} />}
      {data && kind === "action" && page.data?.tie && <TieLine action={id} text={plainTitle(page.data.name || "", due)} tie={page.data.tie} />}
      {data && kind === "fact" && page.data?.fact_source && <FactSource source={page.data.fact_source} fact={id} version={data.version} />}
      {data && <LearnedLines records={[id]} page />}
      {record.isPending && !failure.failed && <Skeleton />}
      {record.isError && gone && isPerson && removal.data?.state === "removed" && (
        <EmptyState
          title={t("person.removed_title", { name: removal.data.name || t("person.removed_someone") })}
          text={removal.data.removed_at ? t("person.removed_text_when", { when: dayAndTime(removal.data.removed_at) }) : t("person.removed_text")}
          action={{ label: t("person.removed_restore"), onClick: () => restore(removal.data?.name || t("person.removed_someone")) }}
        >
        </EmptyState>
      )}
      {failure.failed && !gone && <LoadFailed message={t("record.load_failed")} detail={failure.error instanceof ApiError && failure.error.detail ? failure.error.detail : null} onRetry={() => void record.refetch()} />}
      {data && tabbed && (
        <div data-slot="tabs">
        <TabStrip
          label={t("person.tabs")}
          value={tab}
          onChange={setTab}
          options={[
            { value: "overview", label: t("person.tab.overview") },
            { value: "open", label: t("person.tab.open"), count: openCount },
            { value: "everything", label: t("person.tab.everything"), count: everythingCount },
            ...(filesFrom.length > 0 ? [{ value: "files" as const, label: t("person.tab.files"), count: filesFrom.length }] : []),
            { value: "activity", label: t("person.tab.activity") },
          ]}
        />
        </div>
      )}
      {data && (
        <div className="record-grid" data-person-page={asCard ? "" : undefined} data-todo-page={kind === "action" ? "" : undefined}>
          <div className="record-main">
            {kind === "organization" && (
              <section aria-labelledby="org-people" data-org-people="">
                <h2 id="org-people">
                  {t("orgs.row.people")}
                </h2>
                {staff.length > 0 ? (
                  <RowList>
                    {staff.map((p) => (
                      <Row key={p.id} title={<a href={viewHref(recordView("person", p.id))}>{p.name}</a>} meta={p.role || undefined} oneLine />
                    ))}
                  </RowList>
                ) : (
                  <EmptyState text={t("orgs.no_people")} action={{ label: t("setup.add_person"), onClick: () => setAddingStaff(true) }} />
                )}
              </section>
            )}
            <NotOnASide kind={kind} id={id} />
            {kind === "action" && data.fields.status === "open" && <OwedReply action={id} />}
            {kind === "team" && <TeamMembers team={id} />}
            {kind === "source" && <SourceBody id={id} />}
            {kind === "note" && <NoteBody text={String(data.fields.text ?? "")} title={heading} own={ownNote} />}
            {kind === "event" && !isDelivery && <AgendaSection items={page.data?.agenda ?? []} id="record-agenda" />}
            {kind === "event" && !isDelivery && <Attendees fields={data.fields} names={names} />}
            {kind === "event" && !isDelivery && <MeetingPrep entry={id} occurrence={props.occurrence} title={heading} />}
            {/* What is open comes first, then what finished and the history, and the box to talk about it last. */}
            {tabbed && tab === "files" && (
              <section aria-labelledby="person-files-tab">
                <h2 id="person-files-tab" className="sr">
                  {t("person.files.title", { name: firstName })}
                </h2>
                <PersonFilesList files={filesFrom} />
              </section>
            )}
            {page.data && (!tabbed || (tab !== "activity" && tab !== "files")) && (
              <div data-slot="open">
              {/* The open items are one list, on the Open items tab: the overview says how many and links to it. */}
              {tabbed && tab === "overview" ? (
                openCount > 0 && (
                  <p data-person-open-count="">
                    <Button variant="quiet" size="sm" onClick={() => setTab("open")}>
                      {tn("person.open_link", openCount, { name: firstName })}
                    </Button>
                  </p>
                )
              ) : (
                <RecordActivity page={page.data} show={["open"]} self={isSelf} how={how} />
              )}
              {asCard && tab === "overview" && openCount === 0 && (
                <p className="hint" data-person-nothing="">
                  {t(hasEmail ? "person.nothing_text_has_email" : "person.nothing_text", { name: firstName })}
                </p>
              )}
              </div>
            )}
            {activity && !(tabbed && tab === "files") && <div data-slot="rest">{activity}</div>}
            {kind === "project" && justMe && id === personal && <Unfiled />}
            {kind === "project" && <SideInside id={id} />}
            {kind === "project" && <SidePeople side={id} />}
            {kind === "project" && <SideHolidays side={id} />}
            {kind === "project" && <ProjectKnows id={id} plain={justMe} />}
            {(!tabbed || tab === "overview") &&
              data.long_text
                .filter((field) => !(kind === "action" && TODO_HIDDEN.has(field)))
                // A delivery has nothing to prepare, so its page has no preparation to write.
                .filter((field) => !(isDelivery && field === "prep"))
                .map((field) => (
                <TextSection
                  key={field}
                  kind={kind}
                  id={id}
                  field={field}
                  quiet={kind === "action" && field === "work"}
                  occurrence={field === "prep" ? (prepOn.data?.occurrence ?? props.occurrence) : undefined}
                  help={has(`field.${field}.help`) ? t(`field.${field}.help`) : kind.includes("/") ? info.get(field)?.description || undefined : undefined}
                  onReview={open}
                />
              ))}
            {/* The page reads facts, then the ask box whole (its field, hint, cost line, what is sent and its file button together), then
                Activity: nothing comes between the parts of the box. */}
            {CONVERSATION_KINDS.has(kind) && !asCard && (!tabbed || tab === "overview") && (
              <>
                <RecordConversation kind={kind} id={id} />
                {page.data && <RecordActivity page={page.data} show={["activity"]} />}
              </>
            )}
          </div>
          {asCard ? (
            <div className="record-rail">
              {detailsPanel}
              {filesFrom.length > 0 && tab !== "files" && <FilesFromCard name={firstName} files={filesFrom} onSeeAll={() => setTab("files")} />}
              {/* The box to ask about them is the last card of the rail, on a phone the last thing on the page. */}
              <div className="record-side" data-slot="ask">
                <RecordConversation kind={kind} id={id} about={firstName} />
              </div>
            </div>
          ) : (
            detailsPanel
          )}
        </div>
      )}
      {addTodo.form}
      {remember.form}
      {addingStaff && <PersonDrawer org={id} onClose={() => setAddingStaff(false)} />}
      {dialog}
    </section>
  );
}

/** The fields that name a record: the page's heading says the name, so a detail that repeats it is left out. A to-do's own
 * words (`text`) are its heading too. */
const NAME_FIELDS = new Set<string>(["name", "full_name", "title", "text"]);

/** Bookkeeping about where a value came from, and the app's own flags: shown under "More details", never beside the facts. */
const FOLDED = new Set<string>(["evidence", "trust", "basis", "name_verified", "track_only", "due_by_person", "due_words", "due_check", "also_said", "reply_reviewed"]);

/** A yes or no in words: nothing for a no, the wording sheet's phrase for a yes (`flag.<field>`), else "Yes". */
function flagLines(value: unknown, field: string, t: (key: string) => string, has: (key: string) => boolean): string[] {
  if (value !== true) return [];
  return [t(has(`flag.${field}`) ? `flag.${field}` : "value.yes")];
}

/** What a side keeps (a side is a group, not a project): the rest of a project's fields are not listed on its page. */
const SIDE_FIELDS = new Set<string>(["name", "aliases", "summary", "links", "tags", "content_levels", "data_level", "organization"]);

/** A delivery's fields said in its own line ("Expected") or not at all: it is a stretch of days, never a meeting. */
const DELIVERY_SAID = new Set<string>(["start", "end", "window", "role"]);

/** The fields of a calendar entry the page shows in its own way (its people and its answer), or not at all (its key). */
const CALENDAR_LISTED = new Set<string>(["key", "attendees", "organizer", "invitation", "response", "agenda", "captured_at", "captured_dates"]);

/** What a to-do's page does not list as a detail: its words are the heading, owner and day are said once above, and the
 * rest is the app's own bookkeeping. */
// `news` is the page's own "What was heard since" section, never a joined detail. Who it was promised to and who said it
// are rows of the promise block under the details (with Change where it can be changed), so they are not said twice.
const TODO_HIDDEN = new Set<string>(["text", "owners", "due", "due_words", "due_check", "due_event", "proposed_event", "due_by_person", "evidence", "told", "status", "news", "promised_to", "said_by", "reply", "reply_owed", "reply_from", "reply_needs"]);

/** The kinds of record a change can be asked for. */
const CHANGEABLE = new Set<string>(["action", "question", "event", "fact"]);

/** What the plugins offer on this record: the first thing is the primary button and the rest are in its menu. */
function Offers(props: { kind: string; id: string }) {
  const { t } = useWords();
  const actions = usePluginActions(props.kind, props.id);
  const tasks = useTaskKinds(props.kind, props.id);
  const { run, review } = usePluginRun();
  const box = useRef<HTMLDivElement>(null);
  const names = [...(actions.data ?? []).map((a) => a.name), ...(tasks.data ?? []).map((k) => k.name)];
  const offers: Offer[] = resolveOffers(names, actions.data ?? [], tasks.data ?? []);
  if (offers.length === 0) return review;
  const target = { kind: props.kind, id: props.id };
  const [primary, ...rest] = offers;
  const menu: MenuAction[] = rest.map((o) => ({
    id: o.name,
    label: o.label,
    run: () => run(o, target, () => box.current?.querySelector<HTMLElement>("button.more")),
  }));
  return (
    <Actions ref={box} role="group" aria-label={t("record.actions")}>
      <Button variant="primary"
        data-key="primary"
        onClick={(e) => {
          const button = e.currentTarget;
          run(primary, target, () => button);
        }}
      >
        {primary.label}
      </Button>
      <RowMenu label={t("record.actions")} actions={menu} />
      {review}
    </Actions>
  );
}

/** A team's people, as a list of their own on its page: each can be taken off, and a person is put on from a list of the people on
 * file (never a typed name). Both act at once with Undo. With no one in it, the page says so. */
function TeamMembers(props: { team: string }) {
  const { t } = useWords();
  const act = useAct();
  const teams = useQuery({ queryKey: ["teams"], queryFn: api.teams });
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const [pick, setPick] = useState("");
  const here = teams.data?.find((x) => x.id === props.team)?.people ?? [];
  const byId = new Map((people.data ?? []).map((p) => [p.id, p]));
  const available = (people.data ?? []).filter((p) => p.status === "active" && !p.unlisted && !here.includes(p.id));
  const once = { once: `team:${props.team}` };
  const add = async () => {
    const who = byId.get(pick);
    if (!who) return;
    const done = await act(
      () => api.addTeamMember(props.team, who.id),
      (result) => ({ message: t("team.added", { name: who.name }), undo: () => api.undo(result.changeset) }),
      undefined,
      once,
    );
    if (done) setPick("");
  };
  const remove = (personId: string, name: string) =>
    void act(
      () => api.removeTeamMember(props.team, personId),
      (result) => ({ message: t("team.removed", { name }), undo: () => api.undo(result.changeset) }),
      undefined,
      once,
    );
  return (
    <section aria-labelledby="team-members" data-team-members="">
      <h2 id="team-members">{t("team.members")}</h2>
      {here.length > 0 ? (
        <RowList aria-label={t("team.members")}>
          {here.map((personId) => {
            const name = byId.get(personId)?.name ?? t("record.removed");
            return (
              <Row
                key={personId}
                title={<a href={viewHref(recordView("person", personId))}>{name}</a>}
                primary={
                  <Button variant="quiet" size="sm" aria-label={t("team.remove_named", { name })} onClick={() => remove(personId, name)}>
                    {t("team.remove")}
                  </Button>
                }
              />
            );
          })}
        </RowList>
      ) : (
        <p className="hint">
          {t("team.no_members")}
          {" "}
          <a href={viewHref("records/people")}>{t("team.see_people")}</a>
        </p>
      )}
      {available.length > 0 && (
        <form
          className="inline-field"
          aria-label={t("team.add_form")}
          onSubmit={(e) => {
            e.preventDefault();
            void add();
          }}
        >
          <PersonPicker label={t("team.add_label")} value={pick} onChange={setPick} suggested={[]} people={available} noAdd />
          <Button type="submit" disabled={!pick} reason={t("team.add_reason")}>
            {t("team.add")}
          </Button>
        </form>
      )}
    </section>
  );
}

/** What came in, as the body of its page: the message's own words as it was kept, shown as plain text (it is outside content, so
 * never as markup), or a line saying it was not kept. */
function SourceBody(props: { id: string }) {
  const { t } = useWords();
  return (
    <section aria-labelledby="source-body-title" className="record-section" data-source-body="">
      <h2 id="source-body-title">{t("record.source_body")}</h2>
      <SourceReader id={props.id} bare />
    </section>
  );
}

/** A note's own words, as the body of its page: its first line is the title above, kept to two lines, so the whole text is here
 * whenever the title is not all there is of it. The person's own note (`own`) is shown as they wrote it, every code, date and dash of
 * it; one the assistant wrote has its dates as words and its records named. */
function NoteBody(props: { text: string; title: string; own: boolean }) {
  const { t } = useWords();
  const readable = useReadable();
  const text = props.text.trim();
  if (!text || (text === props.title.trim() && !text.includes("\n") && text.length <= 90)) return null;
  const shown = props.own ? text : text.split("\n").map((line) => readable(line.trim())).join("\n").trim();
  return (
    <section aria-labelledby="note-body-title" className="record-section" data-note-body="">
      <h2 id="note-body-title">{t("record.note_body")}</h2>
      <p className="note-body">{shown}</p>
    </section>
  );
}

/** The record's ordinary fields as a form. Save sends only what changed, with the version the person was looking at,
 * and offers Undo; a refusal is shown here and the form stays open with what was typed. */
function DetailsForm(props: {
  kind: string;
  record: S["GenericRecordView"];
  fields: S["FieldView"][];
  people: S["PersonView"][];
  projects: S["ProjectView"][];
  onDone: () => void;
}) {
  const { t } = useWords();
  const labelOf = useFieldLabel();
  const client = useQueryClient();
  const write = useWrite();
  const { push } = useToasts();
  const base = useId();
  const { record, fields } = props;
  const [draft, setDraft] = useState<Draft>(() => initialDraft(fields, record.fields));
  // What the form showed when it opened, or when a refused save last refreshed it: the untouched fields are the ones
  // still equal to it.
  const [shown, setShown] = useState<Draft>(draft);
  // The record those values came from: a save sends what differs from it, against its version, so a change a later read brings in
  // is neither taken for the person's nor written over unseen.
  const [opened, setOpened] = useState({ version: record.version, fields: record.fields });
  const [refreshed, setRefreshed] = useState<{ lines: Refreshed[]; time: string }>({ lines: [], time: "" });
  const lines = useValueLines();
  const [error, setError] = useState<{ text: string; stale: boolean } | null>(null);
  // The fields the person edited that changed somewhere else too: old -> new, for them to choose between.
  const [conflicts, setConflicts] = useState<Array<ElsewhereChange & { name: string; value: string | boolean }>>([]);
  const [saving, setSaving] = useState(false);
  const changed = changedFields(fields, opened.fields, draft);
  const dirty = Object.keys(changed).length > 0;
  // A name (or a field the kind needs) with nothing in it but spaces is not saved: the record would have no name on any screen.
  const blank = (f: S["FieldView"]) => f.type === "text" && typeof draft[f.name] === "string" && !String(draft[f.name]).trim();
  const empty = fields.find((f) => blank(f) && (f.required || (NAME_FIELDS.has(f.name) && String(record.fields[f.name] ?? "").trim() !== "")));
  const set = (name: string, value: string | boolean) => setDraft((d) => ({ ...d, [name]: value }));

  const save = async () => {
    if (!dirty || empty || saving) return;
    setSaving(true);
    setError(null);
    setConflicts([]);
    try {
      const done = await write(() => api.editRecord({ kind: props.kind, id: record.id, fields: changed, read_version: opened.version }));
      push({
        message: t("record.saved"),
        undo: () => write(() => api.undo(done.changeset)),
      });
      props.onDone();
    } catch (err) {
      const stale = err instanceof ApiError && err.status === 409;
      setError({ text: problemText(err, t), stale });
      if (stale) {
        // Fields the person didn't touch take what is saved now and are listed; the ones they changed are kept.
        try {
          const now = await client.fetchQuery({ queryKey: ["record", props.kind, record.id], queryFn: () => api.record(props.kind, record.id), staleTime: 0 });
          const saved = initialDraft(fields, now.fields);
          const out = reconcile(shown, draft, saved);
          const text = (v: string | boolean | undefined) => (v === undefined || v === "" ? t("settings.empty") : String(v));
          setConflicts(out.kept.map((name) => ({ name, label: labelOf(name), was: text(shown[name]), now: text(saved[name]), mine: text(draft[name]), value: saved[name] })));
          setDraft(out.next as Draft);
          setShown(saved);
          setOpened({ version: now.version, fields: now.fields });
          const at = now.changed_at ? new Date(now.changed_at) : null;
          setRefreshed({
            lines: out.refreshed.map((name) => ({ label: labelOf(name), value: lines(now.fields[name]).join(", ") || t("settings.empty") })),
            time: at && !Number.isNaN(at.getTime()) ? time(at) : "",
          });
        } catch {
          // Without the current record the form can't be refreshed; the next look at the page finds the cause.
        }
      }
      setSaving(false);
    }
  };

  return (
    <form
      className="panel setup-form"
      aria-label={t("record.edit")}
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") props.onDone();
      }}
    >
      {fields.map((f, i) => (
        <DetailInput
          key={f.name}
          id={`${base}-${f.name}`}
          field={f}
          value={draft[f.name]}
          onChange={(v) => set(f.name, v)}
          people={props.people}
          projects={props.projects}
          autoFocus={i === 0}
          own={props.kind.includes("/")}
        />
      ))}
      {error && !error.stale && <NotSaved reason={error.text} busy={saving} onRetry={() => void save()} />}
      {error?.stale && (
        <div className="problem-note" role="alert">
          <p>{error.text}</p>
          <p>{t("record.edit_stale")}</p>
        </div>
      )}
      <ChangedElsewhere
        changes={conflicts}
        time={refreshed.time}
        onKeep={() => setConflicts([])}
        onTake={() => {
          setDraft((d) => ({ ...d, ...Object.fromEntries(conflicts.map((c) => [c.name, c.value])) }));
          setConflicts([]);
        }}
      />
      <RefreshedLines lines={refreshed.lines} time={refreshed.time} />
      <Actions align="end">
        <Button variant="quiet" onClick={props.onDone}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={!dirty || !!empty || saving} reason={empty ? t("record.name_missing", { field: labelOf(empty.name) }) : undefined}>
          {t("record.save")}
        </Button>
      </Actions>
    </form>
  );
}

function DetailInput(props: {
  id: string;
  field: S["FieldView"];
  value: string | boolean;
  onChange: (value: string | boolean) => void;
  people: S["PersonView"][];
  projects: S["ProjectView"][];
  autoFocus: boolean;
  /** A plugin's own kind: its field descriptions were written for the person. The core's are for developers, and say nothing here. */
  own: boolean;
}) {
  const { t, has } = useWords();
  const labelOf = useFieldLabel();
  const { field: f, id, value } = props;
  const description = has(`field.${f.name}.help`) ? t(`field.${f.name}.help`) : props.own ? f.description : "";
  const label = labelOf(f.name);
  const text = String(value);
  const required = f.required === true;
  const help = description ? `${id}-help` : undefined;
  const note = description ? (
    <span id={help} className="hint">
      {description}
    </span>
  ) : null;

  if (f.type === "yes_no") {
    return (
      <FormBlock>
        <label className="check-line" htmlFor={id}>
          <input id={id} type="checkbox" checked={value === true} aria-describedby={help} autoFocus={props.autoFocus} onChange={(e) => props.onChange(e.target.checked)} />
          <span>{label}</span>
        </label>
        {note}
      </FormBlock>
    );
  }
  if (f.type === "reference" && f.refers_to === "person") {
    // The person who is picked stays pickable even after they have left.
    const people = props.people.filter((p) => p.status === "active" || p.id === text);
    return <PersonPicker label={label} value={text} onChange={props.onChange} suggested={[]} people={people} autoFocus={props.autoFocus} />;
  }
  if (f.value_list) {
    return (
      <ValueSelect
        id={id}
        list={f.value_list}
        label={label}
        value={text}
        onChange={props.onChange}
        note={description || undefined}
        required={required}
        autoFocus={props.autoFocus}
      />
    );
  }
  let control;
  if (f.type === "reference" && f.refers_to === "project") {
    // A project can be added from here: the form opens in place and the new project is the one picked.
    return (
      <>
        <ProjectPicker id={id} label={label} value={text} onChange={props.onChange} empty={required ? "" : t("record.none")} required={required} describedBy={help} autoFocus={props.autoFocus} />
        {note}
      </>
    );
  }
  if (f.type === "choice" || (f.type === "number" && (f.options ?? []).length > 0)) {
    const options = (f.options ?? []).map((o) => ({ value: o, label: o }));
    control = (
      <Select id={id} value={text} required={required} aria-describedby={help} autoFocus={props.autoFocus} onChange={(e) => props.onChange(e.target.value)}>
        {!required && <option value="">{t("record.none")}</option>}
        {required && text === "" && <option value="" />}
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </Select>
    );
  } else if (f.type === "list") {
    control = <textarea id={id} className="short" value={text} aria-describedby={help} autoFocus={props.autoFocus} onChange={(e) => props.onChange(e.target.value)} />;
  } else if (f.type === "day_or_time") {
    // A day, and a time of day when one is given: a day alone stays a day, and clearing the day clears both.
    const day = text ? writtenDay(text) : "";
    const time = writtenTime(text);
    const join = (nextDay: string, nextTime: string) => (nextDay ? (nextTime ? `${nextDay}T${nextTime}` : nextDay) : "");
    control = (
      <div data-day-or-time="">
        <DateField id={id} value={day} aria-describedby={help} autoFocus={props.autoFocus} onChange={(e) => props.onChange(join(e.target.value, time))} />
        <DateField kind="time" value={time} aria-label={t("record.day_or_time.time")} disabled={!day} onChange={(e) => props.onChange(join(day, e.target.value))} />
      </div>
    );
  } else if (f.type === "date") {
    control = <DateField id={id} value={text} required={required} aria-describedby={help} autoFocus={props.autoFocus} onChange={(e) => props.onChange(e.target.value)} />;
  } else {
    const type = f.type === "number" ? "number" : "text";
    control = (
      <input
        id={id}
        type={type}
        step={f.type === "number" ? "any" : undefined}
        value={text}
        required={required}
        aria-describedby={help}
        autoFocus={props.autoFocus}
        onChange={(e) => props.onChange(e.target.value)}
      />
    );
  }
  return (
    <FormField id={id} label={<>{label} {f.type === "list" && <span className="hint">{t("record.list_hint")}</span>}</>}>
      {control}
      {note}
    </FormField>
  );
}

/** On a phone, how to reach the person is a line under the title: the first email and the first phone, each one tap from a message or a call. */
function ContactLine(props: { held: unknown }) {
  const held = heldReach(props.held);
  const first = (kind: string) => Object.entries(held).find(([k]) => k.trim().toLocaleLowerCase() === kind)?.[1][0];
  const email = first("email");
  const phone = first("phone");
  if (!email && !phone) return null;
  return (
    <p className={styles.contactLine} data-contact-line="">
      {email && <a href={`mailto:${email}`}>{email}</a>}
      {phone && <a href={`tel:${phone.replace(/[^\d+]/g, "")}`}>{phone}</a>}
    </p>
  );
}
