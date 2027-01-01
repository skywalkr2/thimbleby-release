// What waits to go out (design 6.12, 7.4): the outward acts as the screen and Today's lines read them. An act is one thing
// that will leave on the person's behalf (a message, a calendar entry, a file): its exact content, its target, its state.
// The words for them are the sheet's; the person never sees the word "act".
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { api, type S } from "./api";
import { useAct, type ActWrites } from "./act";
import { copyMessage, type CopyResult } from "./copy";
import { revealOrKeep } from "./reveal";
import { useToasts } from "./toasts";
import { toHash } from "./views";
import { useWords } from "./wording";
import { runWrite } from "./write";
import { settled, undone, type UndoOutcome } from "./undo-outcome";

export type Act = S["ActView"];
export type ActState = Act["status"];
export type ActRecipient = S["ActRecipientView"];
type T = (key: string, vars?: Record<string, string | number>) => string;

/** The states Waiting to go out lists: what still needs the person or the app before it has gone (design 6.12). */
export const WAITING: readonly ActState[] = ["draft", "approved", "sending", "stale", "failed", "uncertain"];
/** The states a person may take back (the engine's own list: a draft, an approved one, one gone stale or one that failed). */
const TAKE_BACK: readonly ActState[] = ["draft", "approved", "stale", "failed"];
/** The states a yes may be given from. */
const APPROVABLE: readonly ActState[] = ["draft", "stale", "failed"];

export const canTakeBack = (a: Act): boolean => TAKE_BACK.includes(a.status);
/** The part a forward carries: the message it forwards, which the person never rewords. */
export const QUOTED_PART = "quoted";
export const canApprove = (a: Act): boolean => APPROVABLE.includes(a.status);
/** Whether the person carries this one out themselves: the copy channel, whose send is their own. */
export const isByHand = (a: Act): boolean => a.channel === "copy";

/** The states Today's lines are made from: an act that failed, can't be told apart from sent, or went stale. */
const NEEDS_A_LOOK: readonly ActState[] = ["stale", "failed", "uncertain"];
/** The states the list of what went out reads: sent, and taken back after. */
const WENT_OUT: readonly ActState[] = ["sent", "undone"];

/** The acts in some states, newest first, as the server filters them (`status`, and `limit` where only the latest are shown). The
 * key starts with `acts`, so a change anywhere makes every list read again. */
function useActsIn(name: string, status: readonly ActState[], limit?: number) {
  return useQuery({ queryKey: ["acts", name], queryFn: () => api.acts({ status, limit }), select: (r) => r.acts });
}

/** The acts that wait: draft, approved, sending, stale, failed and uncertain. */
export function useWaitingActs() {
  return useActsIn("waiting", WAITING);
}

/** The acts that went out, newest first, with those taken back after: what Waiting to go out lists under what waits. */
export function useSentActs() {
  return useActsIn("sent", WENT_OUT, SENT_SHOWN);
}

/** How many of the acts that went out the list shows. */
const SENT_SHOWN = 10;

/** Open an act where it waits, in Follow-ups' To send tab: the list there opens its row, or, from another screen, the screen
 * opens with it. */
export function showInOutgoing(id: string): void {
  if (!revealOrKeep("act", id)) window.location.hash = toHash("work/followups");
}

/** What can be done about a saved message, a calendar entry or a reply owed (its action's id): the account it came in on,
 * whether acting is on for it, and what that account does. `enabled` false asks nothing. */
export function useActOptions(record: string | null, enabled = true) {
  return useQuery({
    queryKey: ["act-options", record],
    queryFn: () => api.actOptions(record ?? ""),
    enabled: enabled && !!record,
    staleTime: 30_000,
  });
}

/** The connected calendar accounts a new event can be put on after the person's yes: acting is on and the account's service
 * creates events. Empty when none can, which is when the screen offers nothing. */
export function useCalendarOptions(enabled = true) {
  return useQuery({ queryKey: ["act-calendar-options"], queryFn: api.actCalendarOptions, enabled, staleTime: 30_000 });
}

/** Whether a new message the person writes can be carried out after their yes, and by which account. */
export function useSendOptions(enabled = true) {
  return useQuery({ queryKey: ["act-send-options"], queryFn: api.actSendOptions, enabled, staleTime: 30_000 });
}

/** The person drafts an act and it opens in Waiting to go out for their yes, with Undo taking the draft back. A refusal says
 * why (the account can't do it, the message has no one to reply to). The server says when one like it already waits: that one opens, and when its words are the person's own it keeps them, with the new ones a press away. `writes` names the press, for one that must never be sent twice. Returns the act, or nothing when it was refused. */
export function useDraftAct() {
  const { t } = useWords();
  const run = useAct();
  return useCallback(
    async function draft(body: S["ActDraftIn"], writes?: ActWrites): Promise<Act | undefined> {
      const made = await run(
        () => api.draftAct(body),
        // Asked for again, the one that already waits is the answer: Undo then only takes back what this press changed.
        (a) => (a.waits ? {
          key: `act:${a.id}`,
          message: t(`acts.waits_${a.waits}`, { what: actPhrase(a, t) }),
          ...(a.changeset ? { undo: () => api.undo(a.changeset ?? "") } : {}),
          ...(a.waits === "yours" ? { action: { label: t("acts.waits_yours.replace"), run: () => draft({ ...body, over: true }) } } : {}),
        } : {
          key: `act:${a.id}`,
          message: t(a.copied_because ? "acts.drafted_copy" : "acts.drafted", { what: actPhrase(a, t) }),
          undo: () => undone(api.withdrawAct(a.id)),
        }),
        undefined,
        writes,
      );
      if (made) showInOutgoing(made.id);
      return made;
    },
    [run, t],
  );
}

// ---- words -----------------------------------------------------------------------------------------------------------

function list(words: string[]): string {
  return new Intl.ListFormat(undefined, { style: "long", type: "conjunction" }).format(words);
}

/** Who a message goes to, by name (the people it is addressed to, not those copied). */
export function recipientNames(a: Act, t: T): string {
  const to = (a.recipients ?? []).filter((r) => r.role === "to").map((r) => r.name);
  return to.length > 0 ? list(to) : t("queue.title.someone");
}

const vars = (a: Act, t: T) => ({
  names: recipientNames(a, t),
  calendar: a.calendar ?? "",
  folder: a.folder_name ?? a.folder ?? "",
  label: a.label_name ?? a.label ?? "",
  title: a.title ?? "",
  n: (a.about ?? []).length,
  event: (a.about ?? []).find((x) => x.kind === "event")?.title ?? "",
});

/** The part of the sheet's approve and confirm words that says what a yes on this act does: an answer to an invitation is
 * told to its organizer, so it is its own, and the rest follow the act's kind. */
export function actWordsKind(a: Act): "message" | "mailbox" | "calendar" | "file" | "answer" {
  return a.kind === "calendar" && a.action === "answer" ? "answer" : a.kind;
}

const REPLIES = ["reply", "reply_all", "forward"];
const MAIL_CHANGES = ["archive", "move", "label", "mark_read"];

/** The sheet's key for what this act does: its own words for a reply, a change to the mail or an answer to an invitation, else
 * the kind's. */
function wordsKey(a: Act, family: "title" | "what"): string {
  if (a.kind === "message" && REPLIES.includes(a.action)) return `outgoing.${family}.message.${a.action}`;
  if (a.kind === "mailbox" && MAIL_CHANGES.includes(a.action) && family === "title") {
    return `outgoing.title.mailbox.${a.action}.${(a.about ?? []).length === 1 ? "one" : "other"}`;
  }
  if (a.kind === "calendar" && (a.action === "create" || a.action === "move" || a.action === "cancel")) return `outgoing.${family}.calendar.${a.action}`;
  if (a.kind === "calendar" && a.action === "answer" && a.answer) {
    return family === "title" ? `outgoing.title.calendar.answer.${a.answer}` : "outgoing.what.calendar.answer";
  }
  return `outgoing.${family}.${a.kind}`;
}

/** A line's title: what the act does ("Archive 3 messages", "Answer to <event>: accept", "Message to <person>"). */
export function actTitle(a: Act, t: T): string {
  return t(wordsKey(a, "title"), vars(a, t));
}

/** The act inside a sentence: "the message to" and the recipient. */
export function actPhrase(a: Act, t: T): string {
  return t(wordsKey(a, "what"), vars(a, t));
}

/** One of the saved messages a mailbox act is about, on a line: who sent it, what it says and when. */
export function messageLine(about: S["ActAboutView"], t: T): string {
  const sender = about.sender || t("outgoing.unknown_sender");
  const subject = about.title || t("outgoing.no_subject");
  return about.when ? t("outgoing.message_line.date", { sender, subject, when: about.when }) : t("outgoing.message_line", { sender, subject });
}

/** What about it is different now, in words ("who it goes to and what will be sent"), from what the yes covered. */
export function changedWords(a: Act, t: T): string {
  const known = (a.why ?? []).filter((code) => ["channel", "target", "about", "account", "content", "template", "sides", "code"].includes(code));
  return known.length > 0 ? list(known.map((code) => t(`outgoing.changed.${code}`))) : t("outgoing.changed.unknown");
}

/** What a change in a stale act is called: a content part by its name, a thing it is about by its title, else the sheet's word for the
 * field ("Sent to", "When"). */
export function changeLabel(c: S["ActChangeView"], t: T, has: (key: string) => boolean): string {
  if (c.part === "content") return partLabel(c.field, t, has);
  if (c.part === "about") return c.name || t("outgoing.changed.about");
  const key = `outgoing.change_field.${c.part === "target" ? c.field : c.part}`;
  return has(key) ? t(key) : partLabel(c.field, t, has);
}

/** The name of a part of the content ("Subject", "Message"): the sheet's when it has one, else the part's own name. */
const OUTSIDE_ADDRESS = /https?:\/\/[^\s<>"]+/gi;

/** Every web address in what will go, once each in the order met, with the domain it really goes to (the part after any
 * "name@", as a browser reads it), so a long address or a trick before the domain can't hide where it leads. */
export function linksIn(parts: Record<string, string>): { url: string; domain: string }[] {
  const found = new Map<string, string>();
  for (const text of Object.values(parts)) {
    for (const match of text.matchAll(OUTSIDE_ADDRESS)) {
      const url = match[0].replace(/[.,;:!?)\]'"]+$/, "");
      if (found.has(url)) continue;
      try {
        found.set(url, new URL(url).host);
      } catch {
        found.set(url, url);
      }
    }
  }
  return [...found].map(([url, domain]) => ({ url, domain }));
}

export function partLabel(name: string, t: T, has: (key: string) => boolean): string {
  const key = `outgoing.part.${name}`;
  if (has(key)) return t(key);
  const plain = name.replace(/[-_]+/g, " ").trim();
  return plain.charAt(0).toUpperCase() + plain.slice(1);
}

/** Whether the act uses information from a side other than its own, which the person must tick before a yes. */
export const usesOtherSides = (a: Act): boolean => (a.uses_sides ?? []).length > 0 || a.uses_unknown_side === true;

/** The sides an act uses information from, by the person's own names for them (and a side that could not be told). */
export function sidesNamed(a: Act, t: T): string {
  const names = (a.uses_sides ?? []).map((s) => s.name);
  if (a.uses_unknown_side) names.push(t("outgoing.sides.unknown_name"));
  return list(names);
}

/** Who reads what an act holds, for the line that gives a password or a code away: everyone a message goes to by name (an
 * address for someone who isn't on file), or who sees an entry, an answer or a file. */
export function readersOf(a: Act, t: T): string {
  const names = (a.recipients ?? []).map((r) => r.name);
  if (names.length > 0) return list(names);
  if (a.kind === "file") return t("outgoing.code.file", { folder: a.folder_name ?? a.folder ?? "" });
  if (a.kind === "calendar") return t(a.action === "answer" ? "outgoing.code.answer" : "outgoing.code.calendar");
  if (a.kind === "mailbox") return t("outgoing.code.mailbox");
  return t("outgoing.code.anyone");
}

/** The person's yes on exactly what the screen shows. An act that uses other sides gets the person's tick first, which the
 * server records (and which changes what a yes covers), so the yes names the fingerprint that holds both. The tick names the
 * fingerprint the screen showed: an act that changed since (its content, recipients or addresses) is refused, so nothing is
 * allowed or approved on it. */
async function say(a: Act, acknowledged: string[]): Promise<Act> {
  const at = usesOtherSides(a) && !a.sides_allowed ? await api.allowActSides(a.id, true, a.fingerprint) : a;
  if (a.status !== "approved") await api.approveAct(a.id, { fingerprint: at.fingerprint, acknowledged });
  return at;
}

/** The recipients the person must acknowledge by name before their yes. */
export const calledOut = (a: Act): ActRecipient[] => (a.recipients ?? []).filter((r) => (r.reasons ?? []).length > 0);

/** What Copy puts on the clipboard: every part as written, the parts one after another; an act with no content of its own (a
 * change to the mail, an answer) is carried by what it does and what it is about. */
export function copyText(a: Act, t: T): string {
  const parts = Object.values(a.parts);
  if (parts.some((p) => p.trim())) return parts.join("\n\n");
  const lines = [actTitle(a, t), ...(a.about ?? []).filter((x) => x.kind === "message").map((x) => messageLine(x, t))];
  if (a.proposed_start && a.proposed_end) lines.push(t("outgoing.proposed_line", { start: a.proposed_start, end: a.proposed_end }));
  return lines.join("\n");
}

/** The act's first part that reads as a subject, for a line's second row. */
export const subjectOf = (a: Act): string => a.parts.subject ?? a.parts.title ?? "";

// ---- Today's lines ---------------------------------------------------------------------------------------------------

export type ActLineGroup = "decide" | "risk";
export interface ActLine {
  act: Act;
  group: ActLineGroup;
}

/** One Today line for each act that failed, can't be told apart from sent, or went stale. Failed and unsure ones are at risk;
 * a stale one is a decision (look again, then say yes). */
export function useActToday() {
  const acts = useActsIn("today", NEEDS_A_LOOK);
  const lines: ActLine[] = (acts.data ?? []).flatMap((act): ActLine[] =>
    act.status === "failed" || act.status === "uncertain" ? [{ act, group: "risk" }] : act.status === "stale" ? [{ act, group: "decide" }] : [],
  );
  return { count: lines.length, lines, read: acts, in: (group: ActLineGroup) => lines.filter((l) => l.group === group) };
}

// ---- the person's choices --------------------------------------------------------------------------------------------

/** What each choice does, with its toast: say yes and send, copy, mark sent, answer for one the app can't confirm, take back.
 * Each is the person's own click on that act; the server checks what the screen showed against what is there now. */
export function useOutgoing() {
  const { t, tn } = useWords();
  const run = useAct();
  const { push } = useToasts();
  const client = useQueryClient();

  /** What came of a send. A reply says what became of the to-dos that asked for it: done once it has gone, there until then. */
  const said = useCallback(
    (a: Act, r: S["ActResultView"]): string => {
      const what = actPhrase(a, t);
      const owed = r.replies?.count ?? 0;
      switch (r.status) {
        case "sent":
          return owed ? tn("outgoing.toast.sent.replies", owed, { what }) : t("outgoing.toast.sent", { what });
        case "failed":
          return t("outgoing.toast.failed", { reason: r.reason ?? t("outgoing.toast.no_reason") });
        case "stale":
          return t("outgoing.toast.stale", { what });
        case "sending":
          return owed ? tn("outgoing.toast.sending.replies", owed, { what }) : t("outgoing.toast.sending", { what });
        case "uncertain":
          return owed ? tn("outgoing.toast.uncertain.replies", owed, { what }) : t("outgoing.toast.uncertain", { what });
        default:
          return t("outgoing.toast.approved", { what });
      }
    },
    [t, tn],
  );

  /** Undo for the to-dos a sent reply ended: they are open again, and the message stays sent. */
  const repliesBack = (r: S["ActResultView"]) => {
    const cs = r.status === "sent" ? r.replies?.changeset : null;
    return cs ? () => api.undo(cs) : undefined;
  };

  /** Ask the channel to take a sent act back, and say what came of it: the server's own state of the act decides, never that it answered. */
  const takenBack = useCallback(
    (a: Act): Promise<UndoOutcome> =>
      runWrite(client, () =>
        settled(async () => {
          const r = await api.takeBackAct(a.id);
          if (r.status === "undone") push({ message: t("outgoing.take_back.done", { what: actPhrase(a, t) }) });
          return r.status === "undone" ? { undo: "done" } : { undo: "refused", reason: r.reason ?? t("outgoing.toast.no_reason"), unclear: r.unclear };
        }),
      ),
    [t, client, push],
  );

  /** Take back a sent act from its own menu: the toast says it is done, or why it is not, and then it can be tried again. */
  const takeBack = useCallback(
    async (a: Act) => {
      const came = await takenBack(a);
      if (came.undo === "done") return;
      if (came.undo === "refused" && came.unsure) push({ message: t("toast.undo_unsure"), tone: "warn" });
      else push({ message: t(came.undo === "refused" && came.unclear ? "outgoing.take_back.unclear" : "outgoing.take_back.failed", { reason: came.reason || t("outgoing.toast.no_reason") }), tone: "warn", action: { label: t("action.try_again"), run: () => takeBack(a) } });
    },
    [t, push, takenBack],
  );

  /** The yes, with the act read again when it is refused: what stands in its way, as a code stored since the screen was drawn, is
   * then there to be ticked. */
  const yes = useCallback(
    async (a: Act, acknowledged: string[]): Promise<Act> => {
      try {
        return await say(a, acknowledged);
      } catch (err) {
        void client.invalidateQueries({ queryKey: ["acts"] });
        throw err;
      }
    },
    [client],
  );

  /** Approve and send: the yes on the fingerprint the screen showed with the recipients acknowledged, then the send. An act
   * that already has the yes is only sent. A send that went out and can be taken back says so, with Undo in its toast; a
   * reply's Undo opens the to-dos it ended, and its line still offers to take the message itself back. */
  const send = useCallback(
    (a: Act, acknowledged: string[]) =>
      run(
        async () => {
          const at = await yes(a, acknowledged);
          const result = await api.sendAct(a.id, { fingerprint: at.fingerprint, acknowledged });
          const fresh = result.status === "sent" ? await api.readAct(a.id).catch(() => null) : null;
          return { result, undoable: !!fresh?.undoable };
        },
        ({ result, undoable }) => ({ key: `act:${a.id}`, message: said(a, result), undo: repliesBack(result) ?? (undoable ? () => takenBack(a) : undefined) }),
        undefined,
        { also: ["acts"] },
      ),
    [run, said, takenBack, yes],
  );

  /** An Archive its mailbox had no folder for, filed in the folder the person picked, which the mailbox keeps for the next one.
   * What went wrong with the pick is told to `failed`, beside the list it was picked from. */
  const archiveTo = useCallback(
    (a: Act, folder: string, acknowledged: string[], failed: (err: unknown) => void) =>
      run(
        async () => {
          const result = await api.archiveActTo(a.id, { folder, fingerprint: a.fingerprint, acknowledged });
          const fresh = result.status === "sent" ? await api.readAct(a.id).catch(() => null) : null;
          return { result, undoable: !!fresh?.undoable };
        },
        ({ result, undoable }) => ({
          key: `act:${a.id}`,
          message: result.status === "sent" ? t("outgoing.archive_pick.done", { folder }) : said(a, result),
          undo: undoable ? () => takenBack(a) : undefined,
        }),
        failed,
        { once: `act-archive:${a.id}`, also: ["acts", "watch", "settings"] },
      ),
    [run, said, t, takenBack],
  );

  /** Copy: the yes (when not given yet), then the yes read back as it stands now, then the exact content on the clipboard, for
   * an act the person sends themselves. A panel left open keeps the act as it was drawn: the read back is what tells whether a
   * recipient or an address changed since, and a yes that no longer covers the act copies nothing and shows it as it is now.
   * The person's own tick for other sides changes the fingerprint, so the read back is compared with the fingerprint the yes
   * named, not the one drawn. */
  const copy = useCallback(
    async (a: Act, acknowledged: string[]): Promise<CopyResult | undefined> => {
      // The clipboard write starts inside the click and waits for the yes and the read back (S-1423): a browser that allows a
      // copy only during the click refuses one made after them.
      const words = (async () => {
        const read = await run(async () => {
          const at = await yes(a, acknowledged);
          return { at, now: await api.readAct(a.id) };
        });
        if (!read) return null;
        const { at, now } = read;
        if (now.status !== "approved" || now.fingerprint !== at.fingerprint) {
          await client.invalidateQueries({ queryKey: ["acts"] });
          push({ message: t("outgoing.toast.copy_stale", { what: actPhrase(a, t) }), tone: "warn" });
          return null;
        }
        // The yes still covers the act as the screen shows it: the words on screen are the ones copied.
        return copyText(a, t);
      })();
      const result = await copyMessage(words);
      if (result === "withdrawn") return undefined;
      push({ message: t(result === "blocked" ? "outgoing.toast.copy_blocked" : "outgoing.toast.copied"), tone: result === "blocked" ? "warn" : undefined });
      return result;
    },
    [run, push, t, client, yes],
  );

  /** "It was sent" (and Mark sent for one the person carried out): Undo takes it back. */
  const markSent = useCallback(
    (a: Act) =>
      run(
        () => api.settleAct(a.id, "sent"),
        (r) => {
          const cs = r.changeset;
          const [what, owed] = [actPhrase(a, t), r.replies?.count ?? 0];
          return { message: owed ? tn("outgoing.toast.marked_sent.replies", owed, { what }) : t("outgoing.toast.marked_sent", { what }), undo: cs ? () => api.undo(cs) : undefined };
        },
      ),
    [run, t, tn],
  );

  /** "Send it again": approves it again as it is and sends it; what changed since makes it stale instead. */
  const sendAgain = useCallback(
    (a: Act) =>
      run(
        () => api.settleAct(a.id, "again"),
        (r) => ({ message: said(a, r), undo: repliesBack(r) }),
        undefined,
        { also: ["acts"] },
      ),
    [run, said],
  );

  /** Take it back: it will not go, and Undo brings it back as it was. */
  const withdraw = useCallback(
    (a: Act) =>
      run(
        () => api.withdrawAct(a.id),
        (r) => {
          const cs = r.changeset;
          return { message: t("outgoing.toast.withdrawn", { what: actPhrase(a, t) }), undo: cs ? () => api.undo(cs) : undefined };
        },
      ),
    [run, t],
  );

  return { send, archiveTo, copy, markSent, sendAgain, withdraw, takeBack };
}
