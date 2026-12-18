// Report a problem: the person writes what happened, sees exactly what will be sent (their words, their reply address, the
// app's version and system, and the recent problems the app kept, already masked by the server), and presses Send. Nothing
// leaves before that. The app's own server sends it to the makers' web form; a failure says why in words and offers Try
// again and Copy the report, which puts the same text on the clipboard so the person can mail it themselves.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { Heading } from "react-aria-components";
import { api } from "../lib/api";
import { copyMessage } from "../lib/copy";
import { problemLines } from "../lib/problem-lines";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { FormField } from "../ui/FormField";
import { DialogFooter, ModalPanel } from "./ModalPanel";

/** The most characters of the problem lines the form takes. */
const PROBLEMS_MAX = 20000;
const ADDRESS = /^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$/;

/** The lines cut at a whole line when they are longer than the form takes, so the preview and the send are the same text. */
function fit(lines: string): string {
  if (lines.length <= PROBLEMS_MAX) return lines;
  const cut = lines.slice(0, PROBLEMS_MAX);
  return cut.slice(0, Math.max(0, cut.lastIndexOf("\n")));
}

export function ReportProblem(props: { onClose: () => void; /** Words to start the report with, which the person may change; they are shown in what will be sent. */ initialWords?: string }) {
  const { t, tn } = useWords();
  const { push } = useToasts();
  const base = useId();
  const [words, setWords] = useState(props.initialWords ?? "");
  const [reply, setReply] = useState("");
  const [replyTouched, setReplyTouched] = useState(false);
  const [withProblems, setWithProblems] = useState(true);
  const [withDetails, setWithDetails] = useState(true);
  // Off every time the screen opens: nothing remembers it.
  const [withAnswer, setWithAnswer] = useState(false);
  // Slow screens are offered on, one copy of each; the person may leave any out.
  const [leftOut, setLeftOut] = useState<string[]>([]);
  const [sending, setSending] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [blocked, setBlocked] = useState(false);

  const facts = useQuery({ queryKey: ["report-facts"], queryFn: () => api.reportFacts(), gcTime: 0 });
  const recent = useQuery({ queryKey: ["feedback-problems"], queryFn: () => api.feedbackProblems(), gcTime: 0 });
  const found = recent.data?.problems ?? [];

  // The person's own address is offered once it is known, unless they have already typed in the field.
  const offered = facts.data?.reply_to ?? "";
  useEffect(() => {
    if (offered && !replyTouched) setReply(offered);
  }, [offered, replyTouched]);

  const addProblems = withProblems && found.length > 0;
  const details = withDetails ? (facts.data?.details ?? "") : "";
  const offeredAnswer = facts.data?.answer ?? "";
  const answer = withAnswer ? offeredAnswer : "";
  const slow = [...new Map((facts.data?.slow_screens ?? []).map((x) => [x.fingerprint, x])).values()];
  const slowIn = slow.filter((x) => !leftOut.includes(x.fingerprint));
  const problems = addProblems ? fit(problemLines(found, t).join("\n")) : "";
  const replyTrimmed = reply.trim();
  const replyBad = replyTrimmed !== "" && !ADDRESS.test(replyTrimmed);
  // The form never waits for the facts: the app adds its own version and system when it sends.
  const ready = words.trim() !== "" && !replyBad;
  const missing = words.trim() === "" ? t("report.required") : replyBad ? t("report.reply_bad") : undefined;

  const subject = t("report.subject", { app: t("app.name"), version: facts.data?.version ?? "" }).trim();
  const lines = [
    words.trim(),
    "",
    replyTrimmed ? t("report.line_reply", { address: replyTrimmed }) : t("report.line_reply_none"),
    t("report.line_version", { version: facts.data?.version ?? t("report.line_later") }),
    t("report.line_system", { system: facts.data?.system ?? t("report.line_later") }),
    ...(problems ? ["", problems] : []),
    ...slowIn.flatMap((x) => ["", x.text]),
  ];
  const text = lines.join("\n").replace(/^\n+/, "");

  const copy = async () => {
    if ((await copyMessage(`${subject}\n\n${text}${details ? `\n\n${t("report.details_title")}\n${details}` : ""}${answer ? `\n\n${t("report.answer_title")}\n${answer}` : ""}`)) === "blocked") {
      setBlocked(true);
      return;
    }
    setBlocked(false);
    push({ message: t("report.copied") });
  };

  const send = async () => {
    if (!ready || sending) return;
    setSending(true);
    setFailed(null);
    try {
      const done = await api.sendReport({ words: words.trim(), reply_to: replyTrimmed, problems, details, include_details: withDetails, answer_block: answer, include_answer: answer !== "", slow: slowIn.map((x) => x.fingerprint) });
      if (done.ok) {
        // A line that may hold the person's material went as removed; the rest was sent, and the toast says so.
        push({ message: done.removed_lines ? tn("report.sent_removed", done.removed_lines) : t("report.sent") });
        props.onClose();
        return;
      }
      fail(t(`report.failed.${done.why ?? "unavailable"}`));
    } catch {
      fail(t("report.failed.unavailable"));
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
      more: [{ label: t("report.copy"), run: () => void copy() }],
    });
  };

  const titleId = `${base}-title`;
  const wordsId = `${base}-words`;
  const hintId = `${base}-hint`;
  const replyId = `${base}-reply`;
  const replyNoteId = `${base}-reply-note`;
  const problemsId = `${base}-problems`;
  const detailsId = `${base}-details`;
  const answerId = `${base}-answer`;
  const hasDetails = (facts.data?.details ?? "") !== "";
  return (
    <ModalPanel titleId={titleId} onClose={props.onClose}>
      <Heading slot="title" id={titleId}>
        {t("report.title")}
      </Heading>
      <form onSubmit={(e) => e.preventDefault()}>
        <FormField id={wordsId} label={t("report.words")}>
          <textarea
            id={wordsId}
            className="short"
            autoFocus
            required
            value={words}
            aria-describedby={hintId}
            onChange={(e) => {
              setWords(e.target.value);
              setBlocked(false);
            }}
          />
          <span id={hintId} className="hint">
            {t("report.words_hint")}
          </span>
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
            {t("report.facts_failed")}
          </p>
        )}
        {failed && (
          <p className="problem-note" role="alert">
            {failed}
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
            {t("report.copy")}
          </Button>
          <Button variant="primary" disabled={!ready || sending} reason={missing} onClick={() => void send()}>
            {sending ? t("report.sending") : failed ? t("report.retry") : t("report.send")}
          </Button>
        </DialogFooter>
      </form>
    </ModalPanel>
  );
}
