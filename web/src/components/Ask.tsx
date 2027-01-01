// Asking the assistant (design 6.25): a box for a question, and under it the recent questions with what came of them.
// An answer shows the words it rests on. A suggested setting is applied by the person with one click (and Undo, from
// the read-back toast); a drafted report is theirs to copy and send. On a wide screen it is a pane over the right edge
// (`pane`, never moving the page), so answers with lists have room and the work stays in view; on a narrower one it is a dialog.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { Heading } from "react-aria-components";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { copyMessage } from "../lib/copy";
import { whenText } from "../lib/dates";
import { mailText, mailtoLink, tooLongForLink } from "../lib/mail";
import { problemText } from "../lib/problem";
import { useSettingWordsFromCache } from "../lib/setting-words";
import { formatValue, labelOf } from "../lib/settings";
import { freshSettings, useAfterSave } from "../lib/settings-save";
import { useSideFilter } from "../lib/sides";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import styles from "./AskPane.module.css";
import { ModalPanel, DialogFooter } from "./ModalPanel";
import { SafeText } from "./SafeText";
import { Skeleton } from "../ui/Skeleton";
import { Button, ButtonLink } from "../ui/Button";
import { Fold } from "../ui/Fold";
import { FormField } from "../ui/FormField";
import { Select } from "../ui/Select";
import { AskAboutThis } from "../ui/AskAboutThis";
import { OwnKindsOffer } from "./Templates";
import { NoAccountNotice, SubmitDisclosure, useDisclosureGate } from "../ui/SubmitDisclosure";
import { Actions } from "../ui/Actions";
import { StillWaiting } from "../ui/StillWaiting";
import { RowList } from "../ui/RowList";
import { Row } from "../ui/Row";
import { Pill, type PillTone } from "../ui/Pill";
import { RowBody } from "../ui/RowBody";
import { Cites } from "../ui/Cites";
import { NoAnswer, askState, askedSince } from "./NoAnswer";
import { PointedParts } from "./PointedParts";
import { requestPasteIt, type PasteIt } from "../lib/paste-it";
import { useHandedToast, useWaitsForStart, type Waits } from "../lib/handed-toast";
import { undone } from "../lib/undo-outcome";
type AskItem = S["AskView"];
const SHOWN = 10;

/** The name of a record, from its page (the one the person came from is already kept), for a line that says where Ask was opened. */
function useRecordName(ref: S["RecordRef"] | null | undefined): string {
  const { t } = useWords();
  const page = useQuery({ queryKey: ["record-page", ref?.kind, ref?.id], queryFn: () => api.recordPage(ref!.kind, ref!.id), enabled: !!ref });
  return page.data?.name ?? t("ask.record_fallback");
}

export function Ask(props: {
  onClose: () => void;
  initial?: string;
  /** The question it opens on was already sent for (Enter in the search field): it goes as soon as the line saying who answers and what it
   * may cost is on screen, once. The server asks first above the person's amount, as for any question. */
  send?: boolean;
  reveal?: string;
  feedbackTo?: string | null;
  pane?: boolean;
  /** The record page or search the person opened Ask from; none when it was opened from the header on a screen. */
  from?: S["RecordRef"] | null;
  /** Opens a record's page, for Return to it and for the conversation Continue starts there. */
  onOpenRecord?: (kind: string, id: string) => void;
}) {
  const { t } = useWords();
  const act = useAct();
  const base = useId();
  const field = useRef<HTMLTextAreaElement>(null);
  const [question, setQuestion] = useState(props.initial ?? "");
  // Whether Ask was pressed with nothing written: only then does the box say what is missing, never after a question went.
  const [missing, setMissing] = useState(false);
  const [busy, setBusy] = useState(false);
  const gate = useDisclosureGate();
  const waitsForStart = useWaitsForStart();
  const toast = useHandedToast();
  // The side the person picked on screen: the answer then draws only on that side's items (the server binds it).
  const filter = useSideFilter();
  const screenSide = filter.offered && filter.choice !== "all" && filter.choice !== "unassigned" ? filter.choice : null;
  // The person may change the side Ask covers without changing the screen's: undefined follows the screen, null is every side.
  const [picked, setPicked] = useState<string | null | undefined>(undefined);
  const side = picked === undefined ? screenSide : picked;
  const fromName = useRecordName(props.from);
  const asks = useQuery({ queryKey: ["asks"], queryFn: api.asks });
  const client = useQueryClient();
  const { dismissAll } = useToasts();
  // "Asked. {assistant} is on it." says nothing once the answer it was about is on the screen: it goes then.
  const askedId = useRef<string | null>(null);
  useEffect(() => {
    const everyAsk = asks.data?.flatMap((item) => [item, ...(item.follow_ups ?? [])]);
    const mine = askedId.current ? everyAsk?.find((item) => item.id === askedId.current) : undefined;
    if (mine?.answer || mine?.unanswered) {
      askedId.current = null;
      dismissAll();
      // The answer is being read right here, so Today holds no line for it to read (it would count one more thing for the person).
      void api.readAnswer(mine.id).then(() => client.invalidateQueries({ queryKey: ["today"] }));
    }
  }, [asks.data, dismissAll, client]);
  // Opened at an answer from Today: reading it is what clears its line.
  useEffect(() => {
    if (!props.reveal) return;
    void api.readAnswer(props.reveal).then(() => client.invalidateQueries({ queryKey: ["today"] }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.reveal]);

  const submit = async () => {
    const text = question.trim();
    if (!text && !busy && !gate.noAccount) {
      setMissing(true);
      field.current?.focus();
    }
    if (!text || busy || gate.blocked || gate.noAccount) return;
    setBusy(true);
    let waits: Waits = false;
    const asked = await act(
      async () => {
        const made = await api.ask(text, side, undefined, { openedFrom: props.from });
        askedId.current = made.id;
        waits = await waitsForStart();
        return made;
      },
      () => toast(waits, t("ask.toast.asked"), t("ask.toast.asked_waiting"), t("ask.toast.asked_account")),
    );
    setBusy(false);
    if (asked) {
      setQuestion("");
      field.current?.focus();
    }
  };

  const toSend = useRef(!!props.send);
  useEffect(() => {
    if (!toSend.current || gate.blocked) return;
    toSend.current = false;
    void submit();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gate.blocked]);

  // Picking one of several same-named files asks the same question again with that file, by its id; it is estimated and waits for
  // the person's go like any question.
  const askAgain = async (earlier: AskItem, picked: S["PointedPick"][]) => {
    if (busy) return;
    setBusy(true);
    let waits: Waits = false;
    await act(
      async () => {
        const made = await api.ask(earlier.question, earlier.pointed?.side ?? side, { ask: earlier.id, picked });
        askedId.current = made.id;
        waits = await waitsForStart();
        return made;
      },
      () => toast(waits, t("ask.toast.asked"), t("ask.toast.asked_waiting"), t("ask.toast.asked_account")),
    );
    setBusy(false);
  };

  // A reply in a thread kept in Ask is the next ask of that thread: it stays on the thread's side and is estimated and waits for the
  // person's go like any question.
  const reply = async (head: AskItem, text: string, again?: string) => {
    if (busy) return false;
    setBusy(true);
    let waits: Waits = false;
    const sentReply = await act(
      async () => {
        const made = await api.ask(text, null, again ? { ask: again, picked: [] } : undefined, { thread: head.id });
        askedId.current = made.id;
        waits = await waitsForStart();
        return made;
      },
      () => toast(waits, t("ask.toast.asked"), t("ask.toast.asked_waiting"), t("ask.toast.asked_account")),
    );
    setBusy(false);
    return !!sentReply;
  };

  // Continue in a conversation: nothing is sent. On the record the ask was opened from, the conversation is on that record's page;
  // with none, the thread stays here as one row.
  const carryOn = async (item: AskItem) => {
    const done = await act(
      () => api.continueAsk(item.id),
      (made) => ({ message: t(made.about ? "ask.toast.continued_on" : "ask.toast.continued") }),
    );
    if (!done) return;
    void client.invalidateQueries({ queryKey: ["asks"] });
    if (done.about) {
      void client.invalidateQueries({ queryKey: ["conversation", done.about.kind, done.about.id] });
      props.onClose();
      props.onOpenRecord?.(done.about.kind, done.about.id);
    }
  };

  // Paste it opens Hand in; a dialog gives way to it, while the pane stays beside it.
  const pasteIt = (request: PasteIt) => {
    if (!props.pane) props.onClose();
    requestPasteIt(request);
  };

  const titleId = `${base}-title`;
  const body = (
    <>
      {props.pane ? (
        <h2 id={titleId} className={styles.title}>
          {t("ask.title")}
        </h2>
      ) : (
        <Heading slot="title" id={titleId}>
          {t("ask.title")}
        </Heading>
      )}
      {props.from && (
        <div className="ask-from" data-ask-from="">
          {props.from && (
            <p className="ask-from-line">
              {t("ask.from_line", { record: fromName })}
              {props.onOpenRecord && (
                <>
                  {" "}
                  <Button
                    variant="quiet"
                    onClick={() => {
                      props.onClose();
                      props.onOpenRecord?.(props.from!.kind, props.from!.id);
                    }}
                  >
                    {t("ask.return", { record: fromName })}
                  </Button>
                </>
              )}
            </p>
          )}
        </div>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <FormField id={`${base}-question`} label={t("ask.question")}>
          <textarea
            id={`${base}-question`}
            ref={field}
            className="short"
            autoFocus
            value={question}
            aria-describedby={missing ? `${base}-missing ${base}-hint` : `${base}-hint`}
            aria-invalid={missing || undefined}
            placeholder={t("ask.placeholder")}
            onChange={(e) => {
              setQuestion(e.target.value);
              setMissing(false);
            }}
            onKeyDown={(e) => {
              // Enter asks; Shift+Enter starts a new line.
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void submit();
              }
            }}
          />
          {missing && (
            <span id={`${base}-missing`} className="hint" role="alert">
              {t("ask.reason")}
            </span>
          )}
          <span id={`${base}-hint`} className="hint">
            {t("ask.hint")}
          </span>
        </FormField>
        {filter.offered && (
          <FormField id={`${base}-side`} label={t("ask.side")}>
            <Select id={`${base}-side`} value={side ?? ""} onChange={(e) => setPicked(e.target.value || null)}>
              <option value="">{t("ask.side_every")}</option>
              {filter.options.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </Select>
          </FormField>
        )}
        <SubmitDisclosure kind="ask" side={side} words={question} {...gate.bind} />
        {gate.noAccount && <NoAccountNotice onAdd={props.onClose} />}
        <DialogFooter>
          <Button variant="quiet" onClick={props.onClose}>
            {t("action.close")}
          </Button>
          <Button variant="primary" type="submit" disabled={busy || gate.noAccount || (gate.blocked && !!question.trim())} reason={gate.noAccount ? t("disclosure.reason_no_account") : gate.reason}>
            {t(busy ? "ask.sending" : "ask.go")}
          </Button>
        </DialogFooter>
      </form>
      <section aria-labelledby={`${base}-recent`} className="asks" hidden={asks.isSuccess && asks.data.length === 0}>
        <h3 id={`${base}-recent`} className="what">
          {t("ask.recent")}
        </h3>
        {asks.isPending ? (
          <Skeleton rows={1} />
        ) : asks.isError ? (
          <p className="hint">
            {t("ask.load_failed")}{" "}
            <Button onClick={() => void asks.refetch()}>
              {t("action.try_again")}
            </Button>
          </p>
        ) : asks.data.length === 0 ? null : (
          <RowList>
            {asks.data.slice(0, SHOWN).map((item) => (
              <AskRow
                key={item.id}
                reveal={props.reveal}
                item={item}
                onApplied={props.onClose}
                onPick={askAgain}
                onPaste={pasteIt}
                onContinue={(x) => void carryOn(x)}
                onReply={reply}
                busy={busy}
                mailTo={props.feedbackTo}
              />
            ))}
          </RowList>
        )}
      </section>
      <OwnKindsOffer />
    </>
  );
  if (!props.pane) {
    return (
      <ModalPanel titleId={titleId} onClose={props.onClose}>
        {body}
      </ModalPanel>
    );
  }
  return (
    <aside
      className={styles.pane}
      aria-labelledby={titleId}
      data-ask-pane=""
      onKeyDown={(e) => {
        // Escape closes the pane unless something inside it (a menu, a field's own use of the key) took it.
        if (e.key === "Escape" && !e.defaultPrevented) props.onClose();
      }}
    >
      {body}
    </aside>
  );
}

const TONE: Record<string, PillTone> = {
  queued: "need",
  running: "need",
  review: "neutral",
  done: "need",
  needs_you: "warn",
  failed: "danger",
  unanswered: "warn",
};

function AskRow(props: {
  reveal?: string;
  item: AskItem;
  onApplied: () => void;
  onPick: (item: AskItem, picked: S["PointedPick"][]) => void;
  onPaste: (request: PasteIt) => void;
  onContinue: (item: AskItem) => void;
  onReply: (head: AskItem, text: string, again?: string) => Promise<boolean>;
  busy: boolean;
  mailTo?: string | null;
}) {
  const { t, tn } = useWords();
  const { item } = props;
  const followUps = item.follow_ups ?? [];
  const earlier = item.earlier_tries ?? [];
  const inEarlier = earlier.some((x) => x.id === props.reveal);
  const revealed = !!props.reveal && (inEarlier || [item, ...followUps].some((x) => x.id === props.reveal));
  const lastAsks = followUps.length > 0 ? followUps[followUps.length - 1].answer?.asks : item.answer?.asks;
  const pointed = item.pointed && (item.pointed.read.length > 0 || item.pointed.unread.length > 0) ? item.pointed : null;
  const titleId = `ask-${item.id}`;
  const state = askState(item);
  const answered = state === "done";
  const when = whenText(item.created_at);
  const proposals = item.proposals ?? [];
  const reports = item.reports ?? [];
  return (
    <Row
      aria-labelledby={titleId}
      loop={false}
      data-revealed={revealed || undefined}
      ref={(el) => {
        if (revealed) el?.scrollIntoView?.({ block: "nearest" });
      }}
      title={item.question}
      titleId={titleId}
      meta={
        <>
          <Pill tone={TONE[state] ?? "neutral"}>{t(`ask.state.${state}`)}</Pill>
          {!answered && item.waiting ? ` ${item.waiting}` : ""}
          {when ? ` · ${when}` : ""}
        </>
      }
    >
      {(item.answer || item.unanswered || proposals.length > 0 || reports.length > 0 || pointed || earlier.length > 0) && (
        <RowBody>
          {pointed && (
            <PointedParts
              pointed={pointed}
              onPaste={(words) => props.onPaste({ project: pointed.side, words })}
              onPick={(words, choice) => props.onPick(item, [{ words, file: choice.file }])}
            />
          )}
          {item.answer && <AnswerBody answer={item.answer} ops={item.ops} />}
          {item.unanswered && <NoAnswer why={item.unanswered} busy={props.busy} onAgain={() => props.onPick(item, [])} />}
          {item.answer?.asks && !item.thread && (
            <Actions>
              <Button onClick={() => props.onContinue(item)}>{t("ask.continue")}</Button>
              <span className="hint">{t("ask.continue_hint")}</span>
            </Actions>
          )}
          {item.answer && <SayOfAnswer request={item.id} verdict={item.verdict ?? null} />}
          {item.thread && (
            <div className="ask-thread" data-ask-thread="">
              {followUps.length > 0 && (
                <>
                  <span className="what">{t("ask.thread_replies")}</span>
                  <ol className="plain-list">
                    {followUps.map((turn) => (
                      <li key={turn.id}>
                        <strong>{turn.question}</strong>
                        {turn.answer ? (
                          <AnswerBody answer={turn.answer} ops={turn.ops} />
                        ) : turn.unanswered ? (
                          <NoAnswer why={turn.unanswered} busy={props.busy} onAgain={askedSince(followUps, turn) ? undefined : () => void props.onReply(item, turn.question, turn.id)} />
                        ) : (
                          <span className="hint">{turn.waiting ?? t(`ask.state.${turn.state}`)}</span>
                        )}
                      </li>
                    ))}
                  </ol>
                </>
              )}
              <ThreadReply head={item} asks={lastAsks ?? null} busy={props.busy} onReply={props.onReply} />
            </div>
          )}
          {proposals.map((p) => (
            <Proposal key={p.id} proposal={p} onApplied={props.onApplied} />
          ))}
          {reports.map((r) => (
            <Report key={r.id} report={r} mailTo={props.mailTo} />
          ))}
          {earlier.length > 0 && (
            <Fold label={tn("ask.earlier_tries", earlier.length)} startOpen={inEarlier}>
              <ul className="plain-list" data-earlier-tries="">
                {earlier.map((one) => (
                  <EarlierTry key={one.id} item={one} onApplied={props.onApplied} mailTo={props.mailTo} />
                ))}
              </ul>
            </Fold>
          )}
        </RowBody>
      )}
    </Row>
  );
}

// An earlier try at a question that was asked again: when it was, and what came of it. The way to ask again is the latest try's alone.
function EarlierTry(props: { item: AskItem; onApplied: () => void; mailTo?: string | null }) {
  const { t } = useWords();
  const { item } = props;
  return (
    <li>
      <span className="meta">{[whenText(item.created_at), t(`ask.state.${askState(item)}`)].filter(Boolean).join(" · ")}</span>
      {item.answer ? <AnswerBody answer={item.answer} ops={item.ops} /> : item.unanswered ? <NoAnswer why={item.unanswered} /> : item.waiting ? <span className="hint">{item.waiting}</span> : null}
      {(item.proposals ?? []).map((p) => (
        <Proposal key={p.id} proposal={p} onApplied={props.onApplied} />
      ))}
      {(item.reports ?? []).map((r) => (
        <Report key={r.id} report={r} mailTo={props.mailTo} />
      ))}
    </li>
  );
}

// An answer, with the words it rests on, and what it asks the person shown apart from it.
function AnswerBody(props: { answer: S["AnswerView"]; ops: S["OpView"][] | undefined }) {
  const { t } = useWords();
  const { answer } = props;
  return (
    <>
      <div className="ask-answer">
        <SafeText text={answer.text} />
        <StillWaiting ops={props.ops} />
        {answer.cites.length > 0 && (
          <div className="because">
            <span className="what">{t("ask.based_on")}</span>
            <Cites cites={answer.cites} />
          </div>
        )}
        {answer.part_unbacked && <p className="hint">{t("ask.part_unbacked")}</p>}
      </div>
      {answer.asks && (
        <div className="ask-back" data-ask-back="">
          <span className="what">{t("ask.asks")}</span>
          <SafeText text={answer.asks} />
        </div>
      )}
    </>
  );
}

// The person's reply in a thread kept in Ask: the next message of the same thread.
function ThreadReply(props: { head: AskItem; asks: string | null; busy: boolean; onReply: (head: AskItem, text: string) => Promise<boolean> }) {
  const { t } = useWords();
  const [text, setText] = useState("");
  const gate = useDisclosureGate();
  const send = async () => {
    const said = text.trim();
    if (!said || gate.blocked) return;
    if (await props.onReply(props.head, said)) setText("");
  };
  return (
    <>
      {/* A reply is sent like any message: the line says where it goes first, for the side the thread was started on. */}
      <SubmitDisclosure kind="ask" side={props.head.side} words={text} {...gate.bind} />
      <AskAboutThis
        label={t("ask.reply_label")}
        placeholder={props.asks ? t("ask.reply_placeholder") : undefined}
        value={text}
        onChange={setText}
        onSend={() => void send()}
        busy={props.busy}
        blocked={gate.blocked}
        sendLabel={t("ask.reply_send")}
      />
    </>
  );
}

// What the person says of an answer, in one row of buttons: Helpful and Not helpful, one click each, the standing one pressed, with
// an Undo toast, and the other replaces it; and Correct it, which opens a box for what was wrong under the row.
function SayOfAnswer(props: { request: string; verdict: "helpful" | "not_helpful" | null }) {
  const { t } = useWords();
  const act = useAct();
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const field = useRef<HTMLTextAreaElement>(null);
  const say = (helpful: boolean) => {
    if (props.verdict === (helpful ? "helpful" : "not_helpful")) return;
    void act(
      () => api.answerVerdict(props.request, helpful),
      (made) => ({
        message: t(helpful ? "ask.toast.helpful" : "ask.toast.not_helpful"),
        undo: () => undone(api.undoAnswerVerdict(made.id)),
      }),
    );
  };
  const send = async () => {
    if (!note.trim()) return;
    const done = await act(
      () => api.correctAnswer(props.request, note.trim()),
      () => ({ message: t("ask.toast.corrected") }),
    );
    if (done) {
      setNote("");
      setOpen(false);
    }
  };
  return (
    <>
      <Actions role="group" aria-label={t("ask.verdict_group")}>
        <Button variant="quiet" aria-pressed={props.verdict === "helpful"} onClick={() => say(true)}>
          {t("ask.helpful")}
        </Button>
        <Button variant="quiet" aria-pressed={props.verdict === "not_helpful"} onClick={() => say(false)}>
          {t("ask.not_helpful")}
        </Button>
        <Button
          variant="quiet"
          aria-expanded={open}
          onClick={() => {
            setOpen(!open);
            if (!open) setTimeout(() => field.current?.focus(), 0);
          }}
        >
          {t("ask.correct")}
        </Button>
      </Actions>
      {open && (
        <div className="correct-it">
          <label>
            <span className="what">{t("ask.correct_label")}</span>
            <textarea ref={field} rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
          </label>
          <Actions>
            <Button variant="primary" disabled={!note.trim()} onClick={() => void send()}>
              {t("ask.correct_send")}
            </Button>
            <Button variant="quiet" onClick={() => setOpen(false)}>
              {t("ask.correct_cancel")}
            </Button>
          </Actions>
        </div>
      )}
    </>
  );
}

function Proposal(props: { proposal: S["SettingProposalView"]; onApplied: () => void }) {
  const { t, has } = useWords();
  const act = useAct();
  const client = useQueryClient();
  const afterSave = useAfterSave();
  const settingWords = useSettingWordsFromCache();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const { proposal: p } = props;
  const open = p.status === "open";
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings, enabled: open });
  const item = settings.data?.items.find((i) => i.key === p.key);
  const label = item ? labelOf(item, t, has) : has(`settings.key.${p.key}`) ? t(`settings.key.${p.key}`) : t("ask.setting_unnamed");

  // The question names the setting, what it is now and what it would be, and each answer names its result.
  const said = (value: unknown) => (item ? settingWords.value(item, value) : formatValue(value, t));
  const value = said(p.value);
  const from = item && item.value !== null && item.value !== undefined && item.value !== "" ? said(item.value) : null;
  const question = from ? t("ask.suggestion_from", { label, from, value }) : t("ask.suggestion", { label, value });

  const apply = async () => {
    setBusy(true);
    setProblem("");
    try {
      // The fingerprint of the settings as they are now, so a change made meanwhile is noticed rather than overwritten.
      const current = await freshSettings(client);
      const saved = await api.applyProposal(p.id, { fingerprint: current.fingerprint, read_version: p.version });
      await afterSave(saved);
      // The dialog closes so the read-back's Undo can be reached from the keyboard.
      props.onApplied();
    } catch (err) {
      setProblem(problemText(err, t));
    } finally {
      setBusy(false);
    }
  };
  const notNow = () =>
    void act(
      () => api.dismissProposal(p.id, p.version),
      () => ({ message: t("ask.toast.not_now") }),
    );

  return (
    <div className="ask-item">
      <strong>{question}</strong>
      {p.why && <span className="hint">{p.why}</span>}
      {open && <span className="hint">{t("queue.held.stays")}</span>}
      {open ? (
        <Actions>
          <Button variant="primary"
            disabled={busy}
            onClick={() => void apply()}
          >
            {t("ask.apply", { value })}
          </Button>
          <Button variant="quiet" disabled={busy} onClick={notNow}>
            {from ? t("ask.not_now_from", { from }) : t("ask.not_now")}
          </Button>
        </Actions>
      ) : (
        <span className="hint">{t(`ask.proposal.${p.status}`)}</span>
      )}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
    </div>
  );
}

function Report(props: { report: S["ReportView"]; mailTo?: string | null }) {
  const { t } = useWords();
  const act = useAct();
  const { push } = useToasts();
  const { report: r } = props;
  const draft = r.status === "draft";

  // Set once the person has copied the report or opened it in their mail program.
  const [shared, setShared] = useState(false);
  const mail = mailtoLink(props.mailTo, r.title, r.text);
  const tooLong = tooLongForLink(props.mailTo, r.title, r.text);

  // Copying only puts the report on the clipboard; the person sends it outside the app, then marks it sent.
  const copy = async () => {
    if ((await copyMessage(mailText(r.title, r.text))) === "blocked") {
      push({ message: t("ask.copy_blocked"), tone: "warn" });
      return;
    }
    setShared(true);
    push({ message: t("ask.toast.copied") });
  };
  const markSent = () =>
    void act(
      () => api.reportSent(r.id, r.version),
      () => ({ message: t("ask.toast.report_sent") }),
    );
  const setAside = () =>
    void act(
      () => api.dismissReport(r.id, r.version),
      () => ({ message: t("ask.toast.set_aside") }),
    );

  const copyButton = (style: "primary" | "quiet", label: string) => (
    <Button key="copy" variant={style} aria-label={t("ask.copy_named", { title: r.title })} onClick={() => void copy()}>
      {t(label)}
    </Button>
  );
  const markSentButton = (style: "primary" | "quiet") => (
    <Button key="sent" variant={style} aria-label={t("ask.mark_sent_named", { title: r.title })} onClick={markSent}>
      {t("ask.mark_sent")}
    </Button>
  );
  // Opening the mail program counts as sharing it, as copying does: the person sends it there, then marks it sent.
  const mailLink = (style: "primary" | "quiet") =>
    mail && (
      <ButtonLink key="mail" variant={style} href={mail} aria-label={t("ask.mail_named", { title: r.title })} onClick={() => setShared(true)}>
        {t("ask.mail")}
      </ButtonLink>
    );

  return (
    <div className="ask-item">
      <span className="what">{t("ask.report")}</span>
      <strong>{r.title}</strong>
      <SafeText text={r.text} />
      {draft ? (
        <>
          <span className="hint">{t("ask.report_hint")}</span>
          {tooLong && <span className="hint">{t("ask.report_too_long")}</span>}
          <Actions>
            {/* Keyed, so the control the person just used keeps its place (and the focus) when the order changes. */}
            {shared
              ? [markSentButton("primary"), mailLink("quiet"), copyButton("quiet", "ask.copy_again")]
              : [mail ? mailLink("primary") : copyButton("primary", "ask.copy"), mail && copyButton("quiet", "ask.copy"), markSentButton("quiet")]}
            <Button variant="quiet" aria-label={t("ask.set_aside_named", { title: r.title })} onClick={setAside}>
              {t("ask.set_aside")}
            </Button>
          </Actions>
        </>
      ) : (
        <span className="hint">{t(`ask.report_status.${r.status}`)}</span>
      )}
    </div>
  );
}
