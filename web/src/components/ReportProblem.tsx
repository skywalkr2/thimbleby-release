// The one form that sends something to the makers: a problem report, an idea or a comment, or the alpha's numbers. The person
// writes it, sees exactly what will be sent (their words, their reply address, the app's version and system, and, for a problem
// only, the recent problems and log lines the app kept, already masked by the server), and presses Send. For the other kinds
// none of those lines are asked for. Nothing leaves before Send. The app's own server sends it to the makers' web form; a failure says why in words and offers Try
// again and a copy, which puts the same text on the clipboard so the person can mail it themselves.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { Heading } from "react-aria-components";
import { api, ApiError, type S } from "../lib/api";
import { copyMessage } from "../lib/copy";
import { problemLines, sentBackLines } from "../lib/problem-lines";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { FormField } from "../ui/FormField";
import { DialogFooter, ModalPanel } from "./ModalPanel";

/** The most characters of the problem lines the form takes. */
const PROBLEMS_MAX = 20000;
export type ToMakers = S["ReportSend"]["kind"];

/** What each kind is called on the form. */
const WORDS: Record<ToMakers, { title: string; words: string; subject: string; what: string; copy: string; sent: string; factsFailed: string }> = {
  problem: {
    title: "report.title",
    words: "report.words",
    subject: "report.subject",
    what: "report.what",
    copy: "report.copy",
    sent: "report.sent",
    factsFailed: "report.facts_failed",
  },
  comment: {
    title: "feedback.title",
    words: "feedback.message",
    subject: "report.comment.subject",
    what: "report.comment.what",
    copy: "report.comment.copy",
    sent: "report.comment.sent",
    factsFailed: "report.facts_failed_later",
  },
  numbers: {
    title: "report.numbers.title",
    words: "report.numbers.words",
    subject: "report.numbers.subject",
    what: "report.numbers.what",
    copy: "report.numbers.copy",
    sent: "report.numbers.sent",
    factsFailed: "report.facts_failed_later",
  },
};
const ADDRESS = /^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$/;

/** The lines cut at a whole line when they are longer than there is room for, so the preview and the send are the same text. */
function fit(lines: string, room = PROBLEMS_MAX): string {
  if (lines.length <= room) return lines;
  const cut = lines.slice(0, Math.max(0, room));
  return cut.slice(0, Math.max(0, cut.lastIndexOf("\n")));
}

export function ReportProblem(props: {
  onClose: () => void;
  /** What is being sent; a problem report unless said. */
  kind?: ToMakers;
  /** Words to start with, which the person may change; they are shown in what will be sent. */
  initialWords?: string;
}) {
  const { t, tn } = useWords();
  const { push } = useToasts();
  const base = useId();
  const kind = props.kind ?? "problem";
  const isProblem = kind === "problem";
  const said = WORDS[kind];
  const [words, setWords] = useState(props.initialWords ?? "");
  const [reply, setReply] = useState("");
  const [replyTouched, setReplyTouched] = useState(false);
  const [withProblems, setWithProblems] = useState(true);
  const [withSentBack, setWithSentBack] = useState(true);
  const [withDetails, setWithDetails] = useState(true);
  // Off every time the screen opens: nothing remembers it.
  const [withAnswer, setWithAnswer] = useState(false);
  // Slow screens are offered on, one copy of each; the person may leave any out.
  const [leftOut, setLeftOut] = useState<string[]>([]);
  const [sending, setSending] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [blocked, setBlocked] = useState(false);
  const [notCopied, setNotCopied] = useState<string | null>(null);

  const facts = useQuery({ queryKey: ["report-facts", kind], queryFn: () => api.reportFacts(kind), gcTime: 0 });
  const recent = useQuery({ queryKey: ["feedback-problems"], queryFn: () => api.feedbackProblems(), gcTime: 0, enabled: isProblem });
  // What only a problem report carries: for the other kinds there is none of it, whatever the app holds.
  const found = isProblem ? (recent.data?.problems ?? []) : [];
  const logLines = isProblem ? (facts.data?.details ?? "") : "";
  const offeredAnswer = isProblem ? (facts.data?.answer ?? "") : "";
  const slowOffered = isProblem ? (facts.data?.slow_screens ?? []) : [];

  // The person's own address is offered once it is known, unless they have already typed in the field.
  const offered = facts.data?.reply_to ?? "";
  useEffect(() => {
    if (offered && !replyTouched) setReply(offered);
  }, [offered, replyTouched]);

  const addProblems = withProblems && found.length > 0;
  const details = withDetails ? logLines : "";
  const answer = withAnswer ? offeredAnswer : "";
  const slow = [...new Map(slowOffered.map((x) => [x.fingerprint, x])).values()];
  const slowIn = slow.filter((x) => !leftOut.includes(x.fingerprint));
  // The counts are short, so they are kept whole and the problem lines are cut to the room that is left.
  const counts = isProblem ? sentBackLines(recent.data, t) : [];
  const sentBack = withSentBack ? fit(counts.join("\n")) : "";
  const listed = addProblems ? fit(problemLines(found, t).join("\n"), PROBLEMS_MAX - (sentBack ? sentBack.length + 2 : 0)) : "";
  const problems = [listed, sentBack].filter(Boolean).join("\n\n");
  const replyTrimmed = reply.trim();
  const replyBad = replyTrimmed !== "" && !ADDRESS.test(replyTrimmed);
  // The form never waits for the facts: the app adds its own version and system when it sends.
  // The form takes at most this many characters of words (as the browser counts them, the same as the form); near it, a
  // counter says how many are left.
  const wordsMax = facts.data?.words_max;
  const wordsLeft = wordsMax != null ? wordsMax - words.length : null;
  const nearMax = wordsMax != null && wordsLeft != null && wordsLeft <= Math.max(1, Math.floor(wordsMax / 10));
  const ready = words.trim() !== "" && !replyBad && (wordsLeft == null || wordsLeft >= 0);
  const missing = words.trim() === "" ? t("report.required") : replyBad ? t("report.reply_bad") : undefined;

  const subject = t(said.subject, { app: t("app.name"), version: facts.data?.version ?? "" }).trim();
  /** The report as one text: what the preview shows, and what the clipboard holds. */
  const worded = (part: { words: string; reply: string; version?: string; system?: string; problems: string }) =>
    [
      part.words,
      "",
      part.reply ? t("report.line_reply", { address: part.reply }) : t("report.line_reply_none"),
      t("report.line_version", { version: part.version ?? t("report.line_later") }),
      t("report.line_system", { system: part.system ?? t("report.line_later") }),
      ...(part.problems ? ["", part.problems] : []),
    ]
      .join("\n")
      .replace(/^\n+/, "");
  const text = worded({ words: words.trim(), reply: replyTrimmed, version: facts.data?.version, system: facts.data?.system, problems: [problems, ...slowIn.map((x) => x.text)].filter(Boolean).join("\n\n") });
  const body: S["ReportSend"] = { kind, words: words.trim(), reply_to: replyTrimmed, problems, details, include_details: isProblem && withDetails, answer_block: answer, include_answer: answer !== "", slow: slowIn.map((x) => x.fingerprint) };
  const what = t(said.what);
  // The app's own refusal (too long, or an answer that is no longer the newest) says why in its own words.
  const refusal = (err: unknown) => (err instanceof ApiError && (err.status === 422 || err.status === 409) ? err.detail.trim() : "");

  // The app makes the copied text as it makes the sent one, so a password or a code has the same gap in both. When the app
  // can't be asked nothing is copied: what was typed is never put on the clipboard as it is.
  const copy = async () => {
    const asked = api.copyReport(body);
    try {
      const copied = await copyMessage(
        asked.then((parts) => `${subject}\n\n${worded({ ...parts, reply: parts.reply_to, problems: parts.problems ?? "" })}${parts.details ? `\n\n${t("report.details_title")}\n${parts.details}` : ""}`),
      );
      if (copied === "blocked") {
        setBlocked(true);
        return;
      }
      const parts = await asked;
      setBlocked(false);
      setNotCopied(null);
      const gone = parts.removed_lines ? `${t("report.copied")} ${tn("report.copied_removed", parts.removed_lines)}` : t("report.copied");
      push({ message: parts.left_out ? `${gone} ${t("report.left_out")}` : gone });
    } catch (err) {
      setNotCopied(t("report.not_copied", { reason: refusal(err) || t("report.not_copied.unavailable") }));
    }
  };

  const send = async () => {
    if (!ready || sending) return;
    setSending(true);
    setFailed(null);
    try {
      const done = await api.sendReport(body);
      if (done.ok) {
        // A line that may hold the person's material went as removed; the rest was sent, and the toast says so.
        const gone = done.removed_lines ? tn("report.sent_removed", done.removed_lines) : t(said.sent);
        push({ message: done.left_out ? `${gone} ${t("report.left_out")}` : gone });
        props.onClose();
        return;
      }
      fail(t(`report.failed.${done.why ?? "unavailable"}`, { what }));
    } catch (err) {
      // Only a form that can't be reached is "not answering".
      const reason = refusal(err);
      fail(reason ? t("report.failed.said", { what, reason }) : t("report.failed.unavailable", { what }));
    } finally {
      setSending(false);
    }
  };
  // The toast's Try again runs the latest send, with whatever the form holds now.
  const again = useRef(send);
  again.current = send;
  const fail = (message: string) => {
    setFailed(message);
    push({
      message,
      tone: "warn",
      key: "report-failed",
      action: { label: t("report.retry"), run: () => again.current() },
      more: [{ label: t(said.copy), run: () => void copy() }],
    });
  };

  const titleId = `${base}-title`;
  const wordsId = `${base}-words`;
  const hintId = `${base}-hint`;
  const leftId = `${base}-left`;
  const replyId = `${base}-reply`;
  const replyNoteId = `${base}-reply-note`;
  const problemsId = `${base}-problems`;
  const sentBackId = `${base}-sent-back`;
  const detailsId = `${base}-details`;
  const answerId = `${base}-answer`;
  const hasDetails = logLines !== "";
  return (
    <ModalPanel titleId={titleId} onClose={props.onClose}>
      <Heading slot="title" id={titleId}>
        {t(said.title)}
      </Heading>
      <form onSubmit={(e) => e.preventDefault()}>
        <FormField id={wordsId} label={t(said.words)}>
          <textarea
            id={wordsId}
            className="short"
            autoFocus
            required
            value={words}
            maxLength={wordsMax}
            aria-describedby={nearMax ? `${hintId} ${leftId}` : hintId}
            onChange={(e) => {
              setWords(e.target.value);
              setBlocked(false);
            }}
          />
          <span id={hintId} className="hint">
            {t("report.words_hint")}
          </span>
          {nearMax && wordsLeft != null && (
            <span id={leftId} className="hint" role="status">
              {tn("report.words_left", Math.max(0, wordsLeft))}
            </span>
          )}
        </FormField>
        <FormField id={replyId} label={t("report.reply")}>
          <input
            id={replyId}
            type="email"
            autoComplete="email"
            value={reply}
            aria-invalid={replyBad || undefined}
            aria-describedby={replyBad ? replyNoteId : undefined}
            onChange={(e) => {
              setReply(e.target.value);
              setReplyTouched(true);
            }}
          />
          {replyBad && (
            <span id={replyNoteId} className="hint" role="status">
              {t("report.reply_bad")}
            </span>
          )}
        </FormField>
        {found.length > 0 && (
          <>
            <label className="check-line">
              <input type="checkbox" checked={withProblems} aria-describedby={problemsId} onChange={(e) => setWithProblems(e.target.checked)} />
              <span>{t("report.include", { count: found.length })}</span>
            </label>
            <span id={problemsId} className="hint">
              {t("report.include_hint")}
            </span>
          </>
        )}
        {counts.length > 0 && (
          <>
            <label className="check-line">
              <input type="checkbox" checked={withSentBack} aria-describedby={sentBackId} onChange={(e) => setWithSentBack(e.target.checked)} />
              <span>{t("report.sent_back_include")}</span>
            </label>
            <span id={sentBackId} className="hint">
              {t("report.sent_back_hint")}
            </span>
          </>
        )}
        {slow.map((x) => (
          <label key={x.fingerprint} className="check-line">
            <input
              type="checkbox"
              checked={!leftOut.includes(x.fingerprint)}
              onChange={(e) => setLeftOut((was) => (e.target.checked ? was.filter((f) => f !== x.fingerprint) : [...was, x.fingerprint]))}
            />
            <span>{t("report.slow_include", { screen: x.name, seconds: x.seconds.toFixed(1) })}</span>
          </label>
        ))}
        {hasDetails && (
          <>
            <label className="check-line">
              <input type="checkbox" checked={withDetails} aria-describedby={`${detailsId}-hint`} onChange={(e) => setWithDetails(e.target.checked)} />
              <span>{t("report.details_include")}</span>
            </label>
            <span id={`${detailsId}-hint`} className="hint">
              {t("report.details_hint")}
            </span>
          </>
        )}
        {offeredAnswer !== "" && (
          <>
            <label className="check-line">
              <input type="checkbox" checked={withAnswer} aria-describedby={`${answerId}-hint`} onChange={(e) => setWithAnswer(e.target.checked)} />
              <span>{t("report.answer_include")}</span>
            </label>
            <span id={`${answerId}-hint`} className="hint">
              {t("report.answer_hint")}
            </span>
          </>
        )}
        <CheckboxGroup legend={t("report.preview")} legendHidden>
          <FormField id={`${base}-body`} label={t("report.preview")}>
            <textarea id={`${base}-body`} className="short" readOnly rows={Math.min(14, text.split("\n").length + 1)} value={text} />
          </FormField>
          {details && (
            <FormField id={detailsId} label={t("report.details_title")}>
              <textarea id={detailsId} className="short" readOnly rows={8} value={details} />
            </FormField>
          )}
          {details && (facts.data?.removed_lines ?? 0) > 0 && (
            <p className="hint" data-removed-lines="">
              {tn("report.removed_note", facts.data?.removed_lines ?? 0)}
            </p>
          )}
          {answer && (
            <FormField id={answerId} label={t("report.answer_title")}>
              <textarea id={answerId} className="short" readOnly rows={8} value={answer} />
            </FormField>
          )}
        </CheckboxGroup>
        {facts.isError && (
          <p className="problem-note" role="status">
            {t(said.factsFailed)}
          </p>
        )}
        {failed && (
          <p className="problem-note" role="alert">
            {failed}
          </p>
        )}
        {notCopied && (
          <p className="problem-note" role="alert">
            {notCopied}
          </p>
        )}
        {blocked && (
          <p className="problem-note" role="alert">
            {t("report.copy_blocked")}
          </p>
        )}
        <DialogFooter>
          <Button variant="quiet" onClick={props.onClose}>
            {t("action.close")}
          </Button>
          <Button variant="secondary" disabled={!ready} onClick={() => void copy()}>
            {t(said.copy)}
          </Button>
          <Button variant="primary" disabled={!ready || sending} reason={missing} onClick={() => void send()}>
            {sending ? t("report.sending") : failed ? t("report.retry") : t("report.send")}
          </Button>
        </DialogFooter>
      </form>
    </ModalPanel>
  );
}
