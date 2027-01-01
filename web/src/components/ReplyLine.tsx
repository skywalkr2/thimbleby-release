// A reply the person owes (design 6.35, 7.7): one Today line, "Reply to Ana: Interior proofs", which opens to the drafted reply,
// marked as a draft until the person has copied, edited or written it. Once it is open Copy reply is the one button (copying marks the draft
// reviewed, with Undo); No reply needed, I already replied and Edit are in the row's menu. Each is the person's own change
// with Undo, and No reply needed is a correction the assistant learns from.
import { useQuery } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { copyMessage } from "../lib/copy";
import { useToasts } from "../lib/toasts";
import { senderShown } from "../lib/queue-words";
import { recordView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { useMessageActs } from "./MessageActs";
import { RowMenu, type MenuAction } from "./RowMenu";
import { Button } from "../ui/Button";
import { Actions } from "../ui/Actions";
import { OriginLink } from "./Origin";
import { LeftOutNote } from "./DraftNotes";
type Line = S["QueueLineView"];
type T = (key: string, vars?: Record<string, string | number>) => string;

/** The words of a reply line: who it is to (with their address when nobody known has it) and what the message was about. */
export function replyTitle(line: Line, t: T): string {
  const name = line.person_name ?? (senderShown(line.sender, line.sender_address, t) || t("queue.title.someone"));
  return t("queue.reply.title", { name, subject: line.subject ?? "" });
}

/** The choice that puts the draft on the clipboard, which also approves it as it stands. */
export const COPY_REPLY = "copy-reply";

export interface ReplyChoices {
  /** `id` tells the one that copies the draft from the others. */
  primary: { label: string; run: () => void; id?: string } | null;
  menu: MenuAction[];
  /** The form a choice opened (the words of a different answer, the person's own reply), shown under the row. */
  form: ReactNode;
}

/** The choices for a reply line; for any other kind of line it holds nothing. The hook is always called, so a row can be any
 * kind. `onClosed` runs when a form goes, so the row can take the cursor back. */
export function useReplyChoices(line: Line, onClosed?: () => void): ReplyChoices {
  const { t } = useWords();
  const act = useAct();
  const { push } = useToasts();
  const [asking, setAsking] = useState<"answered" | "edit" | null>(null);
  const action = line.kind === "reply" ? ((line.actions ?? [])[0] ?? "") : "";
  // What the account the message came in on can do about it: when it can act, the reply goes after the person's yes.
  const message = useMessageActs(action || null, line.subject ?? "", !!action);
  if (line.kind !== "reply" || !action) return { primary: null, menu: [], form: null };

  const close = () => {
    setAsking(null);
    onClosed?.();
  };
  const draft = line.reply ?? "";
  const copy = async () => {
    if ((await copyMessage(draft)) === "blocked") {
      push({ message: t("toast.copy_blocked"), tone: "warn" });
      return;
    }
    // The copy is kept as it was copied, so the message that is sent can be matched to it; a failure to keep it never
    // stops the copy.
    void api.replyCopied(action).catch(() => undefined);
    // Copying is what approves the draft as it is; one already reviewed has nothing more to approve.
    if (line.reply_reviewed) {
      push({ message: t("queue.reply.copied_toast") });
      return;
    }
    await act(
      () => api.reviewReply(action, {}),
      (result) => ({ message: t("queue.reply.copied_toast"), undo: () => api.undo(result.changeset) }),
    );
  };
  // Copied from the box the draft was read in: the words as they stand there go on the clipboard and are kept as the person's reply.
  const copyFromBox = async (text: string) => {
    if ((await copyMessage(text)) === "blocked") {
      push({ message: t("toast.copy_blocked"), tone: "warn" });
      return;
    }
    const kept = await act(
      () => api.reviewReply(action, { text }),
      (result) => ({ message: t("queue.reply.copied_toast"), undo: () => api.undo(result.changeset) }),
    );
    if (!kept) return;
    void api.replyCopied(action).catch(() => undefined);
    close();
  };
  const noReply: MenuAction = {
    id: "no-reply-needed",
    label: t("queue.reply.no_reply_needed"),
    run: () =>
      void act(
        () => api.dropAction(action, t("queue.reply.no_reply_reason")),
        (result) => ({ message: t("queue.reply.dropped_toast"), undo: () => api.undo(result.changeset) }),
      ),
  };
  const another: MenuAction = { id: "answered-another-way", label: t("queue.reply.answered_another_way"), run: () => setAsking("answered") };
  const edit: MenuAction = { id: "edit-reply", label: t("queue.reply.edit"), run: () => setAsking("edit") };

  const form =
    asking === "answered" ? (
      <AnsweredForm
        onSave={(note) =>
          void act(
            () => api.answeredAnotherWay(action, note ? { note } : {}),
            (result) => ({ message: t("queue.reply.answered_toast"), undo: () => api.undo(result.changeset) }),
          ).then((done) => done && close())
        }
        onCancel={close}
      />
    ) : asking === "edit" ? (
      <EditForm
        value={draft || (line.reply_unread ?? "")}
        message={line.reply_message ?? ""}
        onCopy={(text) => void copyFromBox(text)}
        onSave={(text) =>
          void act(
            () => api.reviewReply(action, { text }),
            (result) => ({ message: t("queue.reply.saved_toast"), undo: () => api.undo(result.changeset) }),
          ).then((done) => done && close())
        }
        onCancel={close}
      />
    ) : null;
  const shown = (
    <>
      {form}
      {message.form}
    </>
  );
  const toMessage = message.menu(["reply"]);
  const copyEntry: MenuAction = { id: COPY_REPLY, label: t("queue.reply.copy"), run: () => void copy() };
  if (draft && message.canAct) {
    return { primary: { label: t("queue.reply.send"), run: () => void message.replyNow(draft, line.secret_left_out) }, menu: [copyEntry, ...toMessage, noReply, another, edit], form: shown };
  }
  // A draft to someone nobody knows may say what the records hold: it is read, and kept or changed, before it can be copied or sent.
  if (!draft && line.reply_unread) return { primary: { label: t("queue.reply.read_draft"), run: () => setAsking("edit") }, menu: [...toMessage, noReply, another], form: shown };
  return draft
    ? { primary: { id: COPY_REPLY, label: t("queue.reply.copy"), run: () => void copy() }, menu: [...toMessage, noReply, another, edit], form: shown }
    : { primary: { label: t("queue.reply.write"), run: () => setAsking("edit") }, menu: [...toMessage, noReply, another], form: shown };
}

/** What to know of a reply before writing or sending it: an address nobody known has, one the answer goes to instead, somebody a reply to
 * everyone would leave out. It stands on the line itself, open or closed. */
export function ReplyWarnings(props: { line: Line }) {
  const { t } = useWords();
  return (
    <>
      {props.line.sender_address && (
        <p className="problem-note" data-unknown-sender="">
          {props.line.sender_alike_name
            ? t("queue.reply.unknown_alike", { person: props.line.sender_alike_name, address: props.line.sender_address })
            : t("queue.reply.unknown", { address: props.line.sender_address })}
        </p>
      )}
      {props.line.sender_unsaid && (
        <p className="problem-note" data-sender-unsaid="">
          {t("queue.reply.unsaid")}
        </p>
      )}
      {props.line.reply_address && (
        <p className="problem-note" data-reply-address="">
          {t("queue.reply.goes_to", { address: props.line.reply_address })}
        </p>
      )}
      {(props.line.reply_leaves_out ?? []).length > 0 && (
        <p className="problem-note" data-reply-leaves-out="">
          {t("queue.reply.leaves_out", { who: (props.line.reply_leaves_out ?? []).join(" · ") })}
        </p>
      )}
    </>
  );
}

/** The draft of a line that is open, marked as a draft until the person has reviewed it; with none, why there is none. */
export function ReplyDraft(props: { line: Line }) {
  const { t } = useWords();
  const draft = props.line.reply;
  const asks = props.line.reply_asks;
  const message = props.line.reply_message;
  return (
    <div className="reply-draft" data-reply-draft={(props.line.actions ?? [])[0]}>
      {/* What the message asks: the assistant's own recorded words, else the message's own first lines, marked as from
          outside; and the way to open the message where it came in. */}
      {asks ? (
        <p className="reply-asks" data-reply-asks="">
          {asks}
        </p>
      ) : (
        message && (
          <>
            <span className="hint">{t("queue.reply.message_from")}</span>
            <p className="reply-text" data-reply-message="">
              {message}
            </p>
          </>
        )
      )}
      <OriginLink origin={props.line.origin} label={t("queue.reply.open_message")} />
      {draft ? (
        <>
          <span className="hint">{t(props.line.reply_reviewed ? "queue.reply.reviewed" : "queue.reply.draft")}</span>
          <LeftOutNote show={props.line.secret_left_out} />
          <p className="reply-text">{draft}</p>
          <ComesFrom facts={props.line.reply_from ?? []} />
          {/* A reply answers an email, so the address it goes to came from one: said where the person copies or sends it. */}
          <span className="hint" data-outside-step="">
            {t("outside.step.send")}
          </span>
        </>
      ) : props.line.reply_unread ? (
        <>
          <span className="hint">{t("queue.reply.held")}</span>
          <ComesFrom facts={props.line.reply_from ?? []} />
        </>
      ) : props.line.reply_needs ? (
        <p className="reply-text" data-reply-needs="">
          {t("queue.reply.needs", { what: props.line.reply_needs.replace(/[.\s]+$/, "") })}
        </p>
      ) : (
        <span className="hint">{t("queue.reply.no_draft")}</span>
      )}
    </div>
  );
}

/** What the answer in a draft comes from, for the person alone: each fact opens its own page, and none of it is in the reply. */
function ComesFrom(props: { facts: S["ReplyFactView"][] }) {
  const { t } = useWords();
  if (props.facts.length === 0) return null;
  return (
    <p className="hint" data-reply-from="">
      {t("queue.reply.comes_from")}{" "}
      {props.facts.map((fact, i) => (
        <span key={fact.id}>
          {i > 0 && " \u00b7 "}
          <a href={viewHref(recordView("fact", fact.id))}>{fact.text}</a>
        </span>
      ))}
    </p>
  );
}

/** The reply a to-do owes, on the to-do's own page: the same draft and the same choices as its line on Today, also before it is
 * known who asked. Nothing for a to-do that owes no reply. */
export function OwedReply(props: { action: string }) {
  const { data } = useQuery({ queryKey: ["reply-owed", props.action], queryFn: () => api.replyOwed(props.action) });
  return data?.line ? <OwedReplyOf line={data.line} /> : null;
}

function OwedReplyOf(props: { line: Line }) {
  const { t } = useWords();
  const id = useId();
  const choices = useReplyChoices(props.line);
  return (
    <section aria-labelledby={id} data-owed-reply="">
      <h2 id={id}>{t("queue.reply.on_page")}</h2>
      <ReplyWarnings line={props.line} />
      <ReplyDraft line={props.line} />
      {choices.form}
      {choices.primary && (
        <Actions>
          <Button onClick={choices.primary.run}>{choices.primary.label}</Button>
          <RowMenu label={replyTitle(props.line, t)} actions={choices.menu} />
        </Actions>
      )}
    </section>
  );
}

/** A short form for how it was answered, with the cursor in the words; the words are optional. */
function AnsweredForm(props: { onSave: (note: string) => void; onCancel: () => void }) {
  const { t } = useWords();
  const id = useId();
  const [note, setNote] = useState("");
  return (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        props.onSave(note.trim());
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") props.onCancel();
      }}
    >
      <label className="hint" htmlFor={id}>
        {t("queue.reply.answered_label")}
      </label>
      <span className="hint">{t("queue.reply.answered_hint")}</span>
      <input id={id} type="text" autoFocus value={note} onChange={(e) => setNote(e.target.value)} />
      <Actions align="end">
        <Button variant="quiet" onClick={props.onCancel}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit">
          {t("queue.reply.answered_go")}
        </Button>
      </Actions>
    </form>
  );
}

/** The person's own reply, starting from the draft, with the cursor in it. Copy takes the words as they are in the box and keeps them. */
function EditForm(props: { value: string; message: string; onCopy: (text: string) => void; onSave: (text: string) => void; onCancel: () => void }) {
  const { t } = useWords();
  const id = useId();
  const [text, setText] = useState(props.value);
  return (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim()) props.onSave(text.trim());
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") props.onCancel();
      }}
    >
      {props.message && (
        <>
          <span className="hint">{t("queue.reply.message_from")}</span>
          <p className="reply-text" data-reply-message-beside="">
            {props.message}
          </p>
        </>
      )}
      <label className="hint" htmlFor={id}>
        {t("queue.reply.edit_label")}
      </label>
      <textarea id={id} rows={5} autoFocus value={text} onChange={(e) => setText(e.target.value)} />
      <Actions align="end">
        <Button variant="quiet" onClick={props.onCancel}>
          {t("action.cancel")}
        </Button>
        <Button disabled={!text.trim()} onClick={() => props.onCopy(text.trim())}>
          {t("queue.reply.copy")}
        </Button>
        <Button variant="primary" type="submit" disabled={!text.trim()}>
          {t("queue.reply.edit_save")}
        </Button>
      </Actions>
    </form>
  );
}
