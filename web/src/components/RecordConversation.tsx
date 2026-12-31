// A conversation on a record (design 6.25, 6.32): a box on every record that has a page, and in the pane or drawer that shows
// one, to ask the assistant about it or to ask for something to be done to it. The conversation is kept on the record, oldest first. An
// answer is prose that shows the words it rests on; when it proposes changes they are listed under it, each kept or
// dropped here (an applied one is dropped with Undo, one that waits is asked as its question, with its own answers). Work above the amount
// the person asked to be asked about waits for their go, shown with its estimate.
import { useQuery } from "@tanstack/react-query";
import { useId, useRef, useState } from "react";
import { api, ApiError, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { useHeldAnswers } from "../lib/held-answers";
import { heldYes, heldTold } from "../lib/queue-words";
import { whenText } from "../lib/dates";
import { useTotal } from "../lib/money";
import { useWords } from "../lib/wording";
import { SafeText } from "./SafeText";
import { Cites } from "../ui/Cites";
import { Button } from "../ui/Button";
import { Actions } from "../ui/Actions";
import { StillWaiting } from "../ui/StillWaiting";
import { RowList } from "../ui/RowList";
import { Row } from "../ui/Row";
import { Pill } from "../ui/Pill";
import { RowBody } from "../ui/RowBody";
import { AskAboutThis } from "../ui/AskAboutThis";
import { NoAccountNotice, SubmitDisclosure, useDisclosureGate } from "../ui/SubmitDisclosure";
import { clearIfUnchanged } from "../lib/clear-if-unchanged";
import { useStagedFiles, type StagedRow } from "../lib/staged-files";
import { useSideFilter } from "../lib/sides";
import { StagedFileList } from "../ui/StagedFileList";
import { Select } from "../ui/Select";
import { FormField } from "../ui/FormField";
import { HeldDecision, RewordRule, ruleWords } from "./HeldDecision";
import { ConversationSources } from "./ConversationSources";
import { ConversationWork } from "./ConversationWork";
import { NoAnswer, askState, askedSince } from "./NoAnswer";
type Turn = S["AskView"];
/** What became of a file or picture sent with a message. */
type SentStatus = S["AttachedView"]["status"];
type Op = S["OpView"];

/** The kinds of record a conversation can be about: every kind that has a page of its own (the engine's list). */
export const CONVERSATION_KINDS: ReadonlySet<string> = new Set([
  "action",
  "question",
  "person",
  "organization",
  "team",
  "project",
  "event",
  "series",
  "source",
  "fact",
  "note",
  "rule",
  "lesson",
  "glossary_entry",
]);

/** `about` names who or what the card on the page's rail is about: it then shows its title ("Ask about <name>") and a short
 * prompt, instead of the title kept for a screen reader and the longer one. */
export function RecordConversation(props: { kind: string; id: string; about?: string }) {
  const { t, has } = useWords();
  const act = useAct();
  const base = useId();
  const field = useRef<HTMLTextAreaElement>(null);
  const [message, setMessage] = useState("");
  const gate = useDisclosureGate();
  const [busy, setBusy] = useState(false);
  const { rows: files, stage, setRow, remove, clear } = useStagedFiles<SentStatus>();
  const fileInput = useRef<HTMLInputElement>(null);
  const filter = useSideFilter();
  const [workSide, setWorkSide] = useState<string>("");
  const [working, setWorking] = useState<{ side: string; name: string } | null>(null);
  const talk = useQuery({
    queryKey: ["conversation", props.kind, props.id],
    queryFn: () => api.conversation(props.kind, props.id),
    // While the assistant is working on a message, look again for the answer.
    refetchInterval: (query) => (query.state.data?.turns.some((x) => x.state === "queued" || x.state === "running") ? 3000 : false),
  });

  // Each staged file or picture is saved on the conversation's side only now, as the message is sent. One that can't be used is
  // named under the message, and the message still goes.
  const saveStaged = async (row: StagedRow<SentStatus>) => {
    try {
      const saved = await api.attachToConversation(props.kind, props.id, row.file);
      setRow(row.id, { status: saved.status, reason: saved.reason ?? undefined, sent: true });
      return saved;
    } catch (error) {
      const reason = error instanceof ApiError ? error.detail : undefined;
      setRow(row.id, { status: "refused", reason, sent: true });
      return { name: row.name, status: "kept" as const, source: null, file: null, reason: reason ?? t("handin.file.refused", { reason: "" }) };
    }
  };

  const send = async () => {
    const text = message.trim();
    if (!text || busy || gate.blocked || gate.noAccount) return;
    setBusy(true);
    const saved: S["AttachedView"][] = [];
    for (const row of files.filter((r) => r.status === "staged")) saved.push(await saveStaged(row));
    const more: Partial<Omit<S["ConversationIn"], "message">> = {};
    const attached = saved.flatMap((a) => (a.status === "read" && a.source ? [a.source] : []));
    const pictures = saved.flatMap((a) => (a.status === "picture" && a.file ? [a.file] : []));
    const unused = [...saved.filter((a) => a.status === "kept"), ...files.filter((r) => r.status === "refused").map((r) => ({ name: r.name, reason: r.reason ?? "" }))].map((a) => ({ name: a.name, reason: a.reason ?? "" }));
    if (attached.length) more.attached = attached;
    if (pictures.length) more.pictures = pictures;
    if (unused.length) more.unused = unused;
    const sent = await act(
      () => api.say(props.kind, props.id, text, more),
      () => ({ message: t("conversation.toast.sent") }),
    );
    setBusy(false);
    if (sent) {
      clearIfUnchanged(setMessage, message);
      clear();
      field.current?.focus();
    }
  };

  // The same words, sent once more, for a message that ended with nothing to read.
  const again = async (words: string) => {
    if (busy) return;
    setBusy(true);
    await act(
      () => api.say(props.kind, props.id, words, {}),
      () => ({ message: t("conversation.toast.sent") }),
    );
    setBusy(false);
  };

  const turns = talk.data?.turns ?? [];
  // The latest answer asks the person something: what they write next is the reply, in this same thread.
  const replying = !!turns[turns.length - 1]?.answer?.asks;
  return (
    <section aria-labelledby={`${base}-title`} className="conversation" data-conversation="" title={props.about ? t("conversation.hint") : undefined}>
      <h2 id={`${base}-title`} className="conversation-title">
        {props.about ? t("conversation.about", { name: props.about }) : t(has(`conversation.heading.${props.kind}`) ? `conversation.heading.${props.kind}` : "conversation.heading")}
      </h2>
      {turns.length > 0 && (
        <RowList>
          {turns.map((turn) => (
            <TurnRow key={turn.id} turn={turn} busy={busy} onAgain={askedSince(turns, turn) ? undefined : () => void again(turn.question)} />
          ))}
        </RowList>
      )}
      <ConversationSources kind={props.kind} id={props.id} version={turns.map((x) => `${x.id}:${x.state}:${x.attachments?.length ?? 0}`).join(",")} />
      <AskAboutThis
        label={t(replying ? "conversation.reply_label" : "conversation.label")}
        placeholder={replying ? t("conversation.reply_placeholder") : props.about ? t("conversation.about_placeholder", { name: props.about }) : t(has(`conversation.placeholder.${props.kind}`) ? `conversation.placeholder.${props.kind}` : "conversation.placeholder")}
        hint={props.about ? undefined : t("conversation.hint")}
        value={message}
        onChange={setMessage}
        onSend={() => void send()}
        busy={busy}
        blocked={gate.blocked || gate.noAccount}
        sendLabel={t("conversation.send")}
        inputRef={field}
        onFiles={stage}
      />
      <SubmitDisclosure kind="conversation" record={{ kind: props.kind, id: props.id }} named={files.filter((r) => r.status === "staged").length} words={message} {...gate.bind} />
      {gate.noAccount && <NoAccountNotice />}
      <div className="file-pick">
        <Button type="button" icon="upload" disabled={busy} onClick={() => fileInput.current?.click()}>
          {t("conversation.attach.choose")}
        </Button>
      </div>
      <input
        ref={fileInput}
        hidden
        type="file"
        multiple
        aria-label={t("conversation.attach.choose")}
        onChange={(event) => {
          const picked = Array.from(event.target.files ?? []);
          event.target.value = "";
          stage(picked);
        }}
      />
      <StagedFileList
        rows={files}
        label={t("conversation.attach.list")}
        waits={t("conversation.attach.waits")}
        onRemove={remove}
        result={(row) => t(`conversation.attach.result.${row.status === "read" || row.status === "picture" ? row.status : "kept"}`)}
      />
      {turns.length > 0 && filter.options.length > 0 && (
        <div className="work-from" data-conversation-work-open="">
          {filter.options.length > 1 && (
            <FormField id={`${base}-work-side`} label={t("conversation.work.side")}>
              <Select id={`${base}-work-side`} value={workSide || filter.options[0].id} onChange={(e) => setWorkSide(e.target.value)}>
                {filter.options.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.name}
                  </option>
                ))}
              </Select>
            </FormField>
          )}
          <Button
            onClick={() => {
              const pick = filter.options.find((o) => o.id === (workSide || filter.options[0].id)) ?? filter.options[0];
              setWorking({ side: pick.id, name: pick.name });
            }}
          >
            {t("conversation.work.open", { side: (filter.options.find((o) => o.id === workSide) ?? filter.options[0]).name })}
          </Button>
        </div>
      )}
      {working && <ConversationWork kind={props.kind} id={props.id} side={working.side} sideName={working.name} onClose={() => setWorking(null)} />}
    </section>
  );
}

/** A change that waits, as the question it asks everywhere (Today's line, What changed): the item with its value now and the new
 * one, what a yes does, what happens unanswered, and answers that name the result. */
function HeldChange(props: { changeset: string; op: Op }) {
  const { t, tn } = useWords();
  const { changeset, op } = props;
  const answers = useHeldAnswers(changeset, op.index, op.held);
  const ask = op.held;
  if (!ask || !answers) return null;
  return (
    <li data-held-change="">
      <strong>{answers.title}</strong>
      <HeldDecision
        label={answers.title}
        effect={heldYes(ask, t, tn)}
        told={heldTold(ask, t)}
        quote={ask.quote}
        reporter={ask.reporter}
        against={ask.against ?? []}
        unanswered={t("queue.held.stays")}
        rule={ruleWords(ask)}
        answers={[
          ...(answers.other ? [{ id: "other", ...answers.other }] : []),
          { id: "primary", ...answers.primary, primary: true },
          ...answers.menu.filter((m) => m.id !== "note"),
          ...(answers.reword ? [{ id: "reword", ...answers.reword }] : []),
        ]}
      >
        {answers.rewording && <RewordRule words={ask.item} answers={answers} />}
      </HeldDecision>
    </li>
  );
}

function TurnRow(props: { turn: Turn; busy: boolean; onAgain?: () => void }) {
  const { t, tn } = useWords();
  const total = useTotal();
  const act = useAct();
  const { turn } = props;
  const state = askState(turn);
  const answered = state === "done" || state === "unanswered";
  const when = whenText(turn.created_at);
  const ops = turn.ops ?? [];
  const cs = turn.changeset;
  const titleId = `turn-${turn.id}`;

  const drop = (op: Op) => {
    if (!cs) return;
    void act(
      async () => (op.status === "held" ? await api.declineOp(cs, op.index) : await api.undo(cs, [op.index])),
      () => ({ message: t("conversation.toast.dropped") }),
    );
  };
  const keep = (op: Op) => {
    if (!cs) return;
    void act(
      () => api.release(cs, op.index),
      () => ({ message: t("conversation.toast.kept") }),
    );
  };
  return (
    <Row
      aria-labelledby={titleId}
      loop={false}
      title={turn.question}
      titleId={titleId}
      meta={
        <>
          <Pill>{t(`ask.state.${state}`)}</Pill>
          {!answered && turn.waiting ? ` ${turn.waiting}` : ""}
          {when ? ` · ${when}` : ""}
        </>
      }
    >
      <RowBody>
        {turn.waiting_for_go && (
          <div className="ask-item">
            <span className="hint">{turn.estimate_usd != null ? t("conversation.waiting_go_cost", { cost: total(turn.estimate_usd) }) : t("conversation.waiting_go")}</span>
            <Actions>
              <Button variant="primary" onClick={() => void act(() => api.stageGo(turn.id, turn.version), () => ({ message: t("toast.go") }))}>
                {t("conversation.go")}
              </Button>
            </Actions>
          </div>
        )}
        {turn.answer && (
          <div className="ask-answer">
            <SafeText text={turn.answer.text} />
            <StillWaiting ops={turn.ops} />
            {turn.answer.cites.length > 0 && (
              <div className="because">
                <span className="what">{t("ask.based_on")}</span>
                <Cites cites={turn.answer.cites} />
              </div>
            )}
            {turn.answer.part_unbacked && <p className="hint">{t("ask.part_unbacked")}</p>}
          </div>
        )}
        {turn.unanswered && ops.length === 0 && <NoAnswer why={turn.unanswered} busy={props.busy} onAgain={props.onAgain} />}
        {(turn.attachments ?? []).length > 0 && (
          <div className="ask-item" data-turn-attachments="">
            <span className="what">{t("conversation.attachments.title")}</span>
            <ul className="plain-list">
              {(turn.attachments ?? []).map((a, i) => (
                <li key={i}>
                  <span>{a.name}</span> <span className="hint">{a.state === "not_used" ? t("conversation.attachment.not_used", { reason: a.reason ?? "" }) : t(`conversation.attachment.${a.state}`)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {turn.answer?.asks && (
          <div className="ask-back" data-ask-back="">
            <span className="what">{t("conversation.asks")}</span>
            <SafeText text={turn.answer.asks} />
          </div>
        )}
        {ops.length > 0 && (
          <div className="ask-item">
            <span className="what">{tn("conversation.changes", ops.length)}</span>
            <ul className="plain-list">
              {ops.map((op) => op.status === "held" && op.held && cs ? (
                <HeldChange key={op.index} changeset={cs} op={op} />
              ) : (
                <li key={op.index}>
                  <span>{op.title}</span> <span className="hint">{t(`conversation.op.${op.status}`)}</span>
                  {op.status === "held" && (
                    <Button aria-label={t("conversation.keep_named", { what: op.title })} onClick={() => keep(op)}>
                      {t("conversation.keep")}
                    </Button>
                  )}
                  {(op.status === "held" || op.status === "applied") && (
                    <Button variant="quiet" aria-label={t("conversation.drop_named", { what: op.title })} onClick={() => drop(op)}>
                      {t("conversation.drop")}
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
      </RowBody>
    </Row>
  );
}
