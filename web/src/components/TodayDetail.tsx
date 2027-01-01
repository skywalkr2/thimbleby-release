// What a queue line opens (design 7.7): its items in full, with the buttons that deal with them. It stands under
// its own line at every width; a review of many items opens it in the panel at the window's edge. The pieces are the ones the Work screens use (a change's card, a
// person's message to copy, a question's answer form), so a line and its screen can never disagree.
import { Fold } from "../ui/Fold";
import { useQueries, useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api, type S } from "../lib/api";
import { useChangeAsking, useChangeDetails, useOneChange } from "../lib/change-details";
import { seeMove } from "../lib/moves";
import type { QueueLine } from "../lib/today";
import { useWords } from "../lib/wording";
import { Skeleton } from "../ui/Skeleton";
import { CapacityDetail } from "./CapacityDetail";
import { ClashDetail } from "./ClashDetail";
import { RerouteForm } from "./ChangeThis";
import { DecisionRow, PersonSection, WaitingSection } from "./FollowUps";
import { oneLate } from "./PromiseLine";
import { PromiseWhy } from "./PromiseWhy";
import { ReassignForm } from "./ReassignAction";
import { SideChoose } from "./SideChoose";
import { ReminderItems } from "./ReminderLine";
import { ReplyDraft } from "./ReplyLine";
import { SamePersonChoose } from "./SamePersonChoose";
import { WhoseChoose } from "./WhoseChoose";
import { useAskedFocus } from "../lib/asked-focus";
import { TermsCard } from "./TermsCard";
import { BatchDetail } from "./BatchDetail";
import { DraftOfferDetail } from "./DraftOfferDetail";
import { EndingsDetail } from "./EndingsDetail";
import { HeldDetail } from "./HeldDetail";
import { MadeBy } from "./MadeBy";
import { NeedsADate } from "./NeedsADate";
import { OutsideStep } from "./OutsideStep";
import { ProjectEndingDetail } from "./ProjectEndingDetail";
import { TodosNow } from "./TodosNow";
import { AskChooser } from "./AskChooser";
import { ChangeRow, OpRow } from "./WhatChanged";
import { RowList } from "../ui/RowList";
import { ItemList } from "../ui/ItemList";
import { OnlyFirstFilled } from "../ui/rowContext";

/** The kinds of line that open to items; the rest are a single act on the line itself. */
const OPENS = new Set<QueueLine["kind"]>(["capacity", "needs_date", "clash", "decision", "question", "who_is", "owner", "held", "endings", "whose", "same_person", "draft_offer", "moved", "terms", "project_ending", "go", "refused", "failed", "review", "intake_review", "batches", "send", "nudge", "escalate", "promise", "todo_now", "reply", "reminder_digest"]);

export function opensItems(line: QueueLine): boolean {
  // The line that asks which side items belong to opens the list of sides to pick from.
  return OPENS.has(line.kind) || (line.kind === "unfiled" && line.state === "which_side") || paysFromOutside(line) || oneLate(line);
}

/** A reminder to pay a bill whose words came from outside content: the one step that spends money says where it came from. */
const paysFromOutside = (line: QueueLine): boolean => line.kind === "date_reminder" && line.state === "bill" && line.untrusted;

/** What a line opens, headed by its action's notes when it is about one: where there is no hover (the phone, and below the
 * inspector's width) this is where they are read. */
export function LineDetail(props: { line: QueueLine; sendBack?: boolean; /** The press that opened the line, when it was one: the first field then takes the cursor, once. */ asked?: number; onOpenGuide?: (step: string) => void }) {
  // "Who is this?" is the question first, with its answers; who made the item it is about, and from what, is said after it.
  const asksWho = props.line.kind === "who_is";
  return (
    <>
      {props.line.notes && (
        <p className="hint" data-notes="">
          {props.line.notes}
        </p>
      )}
      <OutsideNote line={props.line} />
      {!asksWho && <MadeBy line={props.line} />}
      <LineItems {...props} />
      {asksWho && <MadeBy line={props.line} />}
    </>
  );
}

function LineItems(props: { line: QueueLine; sendBack?: boolean; asked?: number; onOpenGuide?: (step: string) => void }) {
  const { line } = props;
  switch (line.kind) {
    case "decision":
    case "question":
    case "owner":
    case "who_is":
      return <QuestionDetail line={line} onOpenGuide={props.onOpenGuide} />;
    case "held":
      return <HeldDetail line={line} />;
    case "endings":
      return <EndingsDetail line={line} />;
    case "same_person":
      return <SamePersonChoose line={line} />;
    case "whose":
      return <WhoseChoose line={line} />;
    case "draft_offer":
      return <DraftOfferDetail line={line} />;
    case "moved":
      return <MovedDetail line={line} />;
    case "terms":
      return <TermsDetail line={line} asked={props.asked} />;
    case "project_ending":
      return <ProjectEndingDetail line={line} />;
    case "send":
      return <SendDetail line={line} />;
    case "nudge":
      return <NudgeDetail line={line} />;
    case "escalate":
      return <EscalateDetail line={line} asked={props.asked} />;
    case "needs_date":
      return <DatesDetail line={line} asked={props.asked} />;
    case "capacity":
      return <CapacityDetail />;
    case "clash":
      return <ClashDetail line={line} />;
    case "unfiled":
      return <SideChoose />;
    case "date_reminder":
      return <OutsideStep word="outside.step.pay" />;
    case "promise":
    case "overdue":
      return <PromiseWhy action={(line.actions ?? [])[0] ?? ""} />;
    case "reply":
      return <ReplyDraft line={line} />;
    case "reminder_digest":
      return <ReminderItems line={line} />;
    case "todo_now":
      return (line.parts ?? []).length ? <TodosNow line={line} /> : <PromiseWhy action={(line.actions ?? [])[0] ?? ""} />;
    case "review":
    case "intake_review":
    case "batches":
      return <BatchDetail line={line} sendBack={props.sendBack} />;
    case "refused":
    case "failed":
      return line.count > 1 ? <StoppedDetail line={line} sendBack={props.sendBack} onOpenGuide={props.onOpenGuide} /> : <ChangeDetail line={line} sendBack={props.sendBack} onOpenGuide={props.onOpenGuide} />;
    default:
      return <ChangeDetail line={line} sendBack={props.sendBack} onOpenGuide={props.onOpenGuide} />;
  }
}

/** Several requests that stopped for one cause: the same card What changed shows for each of them, one row each. */
function StoppedDetail(props: { line: QueueLine; sendBack?: boolean; onOpenGuide?: (step: string) => void }) {
  const members = (props.line.items ?? []).map((member) => member.request);
  const reads = useQueries({ queries: members.map((request) => ({ queryKey: ["changes", "one", request ?? ""], queryFn: () => api.change(request ?? ""), enabled: !!request })) });
  if (reads.some((read) => read.isPending && read.fetchStatus !== "idle")) return <Skeleton />;
  const found = reads.map((read) => read.data).filter((c) => c !== undefined);
  if (!found.length) return <Gone />;
  return (
    <RowList as="ol">
      {found.map((item, n) => (
        <OnlyFirstFilled.Provider key={item.id} value={n > 0}>
          <ChangeRow item={item} reveal={0} sendBack={props.sendBack} onOpenGuide={props.onOpenGuide} />
        </OnlyFirstFilled.Provider>
      ))}
    </RowList>
  );
}

/** What came in from outside is said once, here, and not on every line of a list: the assistant reads it as information and
 * never as instructions (the packet keeps the marking, and links show their real domain). */
function OutsideNote(props: { line: QueueLine }) {
  const { t } = useWords();
  const { line } = props;
  const parts = line.kind === "batches" ? (line.parts ?? []) : [line];
  const outside = parts.some((part) => part.untrusted || (part.items ?? []).some((item) => item.untrusted));
  if (!outside) return null;
  const kind = (parts.find((part) => part.untrusted)?.title ?? (parts[0]?.items ?? [])[0]?.title ?? line.title)?.kind;
  return (
    <p className="hint" data-outside-note="">
      {kind === "email" ? t("queue.detail.outside.email") : kind === "email_sent" ? t("queue.detail.outside.email_sent") : kind === "calendar" ? t("queue.detail.outside.calendar") : t("queue.detail.outside.other")}
    </p>
  );
}

/** The new to-dos with no date, each with its date box: the same rows as "Needs a date" on To-dos. */
function DatesDetail(props: { line: QueueLine; asked?: number }) {
  const items = useQuery({ queryKey: ["open-items"], queryFn: api.openItems });
  const box = useRef<HTMLDivElement>(null);
  useAskedFocus(box, "input", props.asked, !items.isPending);
  if (items.isPending) return <Skeleton />;
  const asked = new Set(props.line.actions ?? []);
  const rows = (items.data?.actions ?? []).filter((a) => asked.has(a.id) && a.needs_date);
  if (rows.length === 0) return <Gone />;
  return (
    <div ref={box}>
      <NeedsADate rows={rows} kept={null} headless />
    </div>
  );
}

function Gone() {
  const { t } = useWords();
  return <p className="hint">{t("queue.detail.gone")}</p>;
}

/** The change a line is about: the same card What changed shows, open, with its buttons. */
function ChangeDetail(props: { line: QueueLine; sendBack?: boolean; onOpenGuide?: (step: string) => void }) {
  const one = useOneChange(props.line.request);
  if (one.isPending && one.fetchStatus !== "idle") return <Skeleton />;
  const item = one.data;
  if (!item) return <Gone />;
  return (
    <RowList as="ol">
      <ChangeRow item={item} reveal={0} open sendBack={props.sendBack} onOpenGuide={props.onOpenGuide} />
    </RowList>
  );
}

/** A question put to the person: the answer form, or the choice of who or which one. A name the assistant couldn't place
 * is asked as a question too; when it has none the change that holds it is what opens. */
function QuestionDetail(props: { line: QueueLine; onOpenGuide?: (step: string) => void }) {
  const followups = useQuery({ queryKey: ["followups"], queryFn: api.followups });
  if (followups.isPending) return <Skeleton />;
  const question = followups.data?.find((s) => s.is_pm)?.questions.find((q) => q.id === props.line.question);
  if (!question && props.line.kind === "who_is" && props.line.question && props.line.request) {
    // Who a name is comes first, with its answers together; the rest of what the message added waits in a fold.
    return (
      <>
        <AskedItem question={props.line.question} />
        <AllOfIt line={props.line} onOpenGuide={props.onOpenGuide} />
      </>
    );
  }
  if (!question) return props.line.request ? <ChangeDetail line={props.line} onOpenGuide={props.onOpenGuide} /> : <AskedItem question={props.line.question ?? ""} />;
  return (
    <ItemList>
      <DecisionRow question={question} reveal={0} check={props.line.after_move?.check} move={props.line.after_move} inLine />
    </ItemList>
  );
}

/** All that a message or a note made, folded under the question about one part of it. Nothing when that part is all there is. */
function AllOfIt(props: { line: QueueLine; onOpenGuide?: (step: string) => void }) {
  const { t } = useWords();
  const cs = useOneChange(props.line.request).data?.changeset;
  const n = cs?.ops.length ?? 0;
  if (!cs || n < 2) return null;
  return (
    <Fold label={t(cs.trust === "untrusted" ? "today.detail.all_of_message" : "today.detail.all_of_note", { n })}>
      <ChangeDetail line={props.line} onOpenGuide={props.onOpenGuide} />
    </Fold>
  );
}

/** A question about an item the assistant made (who owns it) is not among Follow-ups' questions: it is answered here, on the
 * item's own row with the choice of who, as What changed shows only a link to this line. */
function AskedItem(props: { question: string }) {
  const asking = useChangeAsking(props.question);
  if (asking.isPending && asking.fetchStatus !== "idle") return <Skeleton />;
  const listed = asking.data;
  return listed ? <AskedOp item={listed} question={props.question} /> : <Gone />;
}

/** The question about an item of a change, with its answers, and under it the item it is about, read in full: the list's row of the
 * change names the item, and its details are read here. */
function AskedOp(props: { item: S["ChangeItem"]; question: string }) {
  const details = useChangeDetails(props.item);
  if (details.pending) return <Skeleton />;
  const cs = details.item?.changeset;
  const op = cs?.ops.find((o) => o.ask?.id === props.question);
  if (!details.item || !cs || !op?.ask) return <Gone />;
  const open = op.ask.status === "open";
  return (
    <>
      {open && <AskChooser ask={op.ask} fold={{ changeset: cs.id, index: op.index }} />}
      <ItemList>
        <OpRow op={op} cs={cs} source={details.item.source} asked={open} />
      </ItemList>
    </>
  );
}

/** Notes that the group of a move's questions is on screen with this many, so the toast for the last one can say it is settled. */
function Seen(props: { move?: string; total: number }) {
  useEffect(() => {
    if (props.move) seeMove(props.move, props.total);
  }, [props.move, props.total]);
  return null;
}

/** The things to check after a move: one row for each, each with its own answer. */
function MovedDetail(props: { line: QueueLine }) {
  const followups = useQuery({ queryKey: ["followups"], queryFn: api.followups });
  if (followups.isPending) return <Skeleton />;
  const mine = followups.data?.find((s) => s.is_pm)?.questions ?? [];
  const rows = (props.line.questions ?? []).map((id) => mine.find((q) => q.id === id)).filter((q) => q !== undefined);
  if (rows.length === 0) return <Gone />;
  const checks = new Map((props.line.after_move?.rows ?? []).map((r) => [r.question, r.check]));
  return (
    <>
      <Seen move={props.line.after_move?.request} total={(props.line.questions ?? []).length} />
      <ItemList>
        {rows.map((question, n) => (
          <OnlyFirstFilled.Provider key={question.id} value={n > 0}>
            <DecisionRow question={question} reveal={0} check={checks.get(question.id)} move={props.line.after_move} />
          </OnlyFirstFilled.Provider>
        ))}
      </ItemList>
    </>
  );
}

/** The questions about words, together: one word at a time, with its answer box, Skip and Not a term. */
function TermsDetail(props: { line: QueueLine; asked?: number }) {
  const followups = useQuery({ queryKey: ["followups"], queryFn: api.followups });
  if (followups.isPending) return <Skeleton />;
  const mine = followups.data?.find((s) => s.is_pm)?.questions ?? [];
  const rows = (props.line.questions ?? []).map((id) => mine.find((q) => q.id === id)).filter((q) => q !== undefined);
  if (rows.length === 0) return <Gone />;
  return <TermsCard questions={rows} asked={props.asked} />;
}

/** What is ready to send to a person: the message in a box, to copy and then mark as sent. */
function SendDetail(props: { line: QueueLine }) {
  const followups = useQuery({ queryKey: ["followups"], queryFn: api.followups });
  if (followups.isPending) return <Skeleton />;
  const section = followups.data?.find((s) => !s.is_pm && s.person === props.line.person);
  if (!section) return <Gone />;
  return (
    <RowList as="ol">
      <PersonSection section={section} open />
    </RowList>
  );
}

/** What a person hasn't answered: each item with the step that closes it. */
function NudgeDetail(props: { line: QueueLine }) {
  const followups = useQuery({ queryKey: ["followups"], queryFn: api.followups });
  if (followups.isPending) return <Skeleton />;
  const section = followups.data?.find((s) => !s.is_pm && s.person === props.line.person);
  if (!section) return <Gone />;
  return (
    <RowList as="ol">
      <WaitingSection section={section} compact nudgeOpen />
    </RowList>
  );
}

/** The suggestion to ask someone else about the one thing a person hasn't answered: a list of people. For a question it
 * asks them instead; for an action it takes the person off it and gives it to them. Nothing is sent: what goes to the new
 * person is the next message to copy. */
function EscalateDetail(props: { line: QueueLine; asked?: number }) {
  const { t } = useWords();
  const id = (props.line.questions ?? [])[0];
  const action = (props.line.actions ?? [])[0];
  const items = useQuery({ queryKey: ["open-items"], queryFn: api.openItems, enabled: !!action });
  const box = useRef<HTMLDivElement>(null);
  useAskedFocus(box, "[data-ui=select]", props.asked, !!id || !items.isPending);
  if (id) {
    return (
      <div ref={box}>
        <RerouteForm q={{ id }} onClose={() => undefined} autoFocus={false} />
      </div>
    );
  }
  if (action && items.isPending) return <Skeleton />;
  const found = items.data?.actions.find((a) => a.id === action);
  if (!found) return <Gone />;
  return (
    <div ref={box}>
      <ReassignForm action={found} from={props.line.person ?? undefined} label={t("question.reroute_label")} autoFocus={false} />
    </div>
  );
}
