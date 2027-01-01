// An idea or a comment where the app has no form to send it to (with one, `ReportProblem` sends it): the person writes what
// happened, sees exactly what the email will say, and either opens it in their own mail program or copies it. The app sends nothing, and the only facts it adds (if the person leaves them on)
// are the name of the screen they were on and, when there were any, the last problems in plain words, with the app's
// version and the exact lines of each problem (already masked by the server) under "Details for the makers". The preview
// shows the plain part and that section; together they are exactly what is sent.
import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Heading } from "react-aria-components";
import { api, ApiError } from "../lib/api";
import { rangeOf } from "../lib/dates";
import { missedWeeks } from "../lib/missed-weeks";

import { copyMessage } from "../lib/copy";
import { mailText, mailtoLink, tooLongForLink } from "../lib/mail";
import { useToasts } from "../lib/toasts";
import { problemLines, problemSummary, sentBackLines } from "../lib/problem-lines";
import { parseView, type CoreView, type View } from "../lib/views";
import { useWords } from "../lib/wording";
import { ModalPanel, DialogFooter } from "./ModalPanel";
import { Button, ButtonLink } from "../ui/Button";
import { FormField } from "../ui/FormField";
import { CheckboxGroup } from "../ui/CheckboxGroup";
const VIEW_LABEL: Record<CoreView, string> = {
  today: "nav.home",
  briefing: "briefing.title",
  schedule: "schedule.title",
  "work/changed": "nav.changed",
  "work/since": "since.title",
  "work/handled": "nav.handled",
  "work/followups": "nav.followups",
  "work/open": "nav.open",
  "work/stages": "nav.stages",
  "records/projects": "nav.projects",
  "records/people": "nav.people",
  "records/files": "nav.files",
  "records/notes": "nav.notes",
  "records/knowledge": "nav.knowledge",
  "records/rules-review": "rules_review.title",
  settings: "nav.settings",
  "settings/ai-compare": "ai_compare.title",
  setup: "welcome.title",
  guide: "guide.title",
  handover: "handover.title",
  quality: "quality.open",
  styleguide: "nav.styleguide",
  "not-here": "not_here.title",
};

/** The name of the screen as the person sees it: the tab's name, a plugin panel's title, or a general name for a record page. */
export function useScreenLabel(view: View): string {
  const { t } = useWords();
  const panels = useQuery({ queryKey: ["panels"], queryFn: () => api.panels() });
  const parsed = parseView(view);
  if (parsed.type === "panel") return panels.data?.find((p) => p.name === parsed.name)?.title ?? parsed.name;
  if (parsed.type === "record") return t("feedback.screen.record");
  return t(VIEW_LABEL[parsed.view]);
}

export function Feedback(props: { onClose: () => void; view: View; version: string; to: string | null | undefined }) {
  const { t, tn, has } = useWords();
  const { push } = useToasts();
  const base = useId();
  const screen = useScreenLabel(props.view);
  const [message, setMessage] = useState("");
  const [include, setInclude] = useState(true);
  const [withProblems, setWithProblems] = useState(true);
  const [withSentBack, setWithSentBack] = useState(true);
  const [blocked, setBlocked] = useState(false);

  const recent = useQuery({ queryKey: ["feedback-problems"], queryFn: () => api.feedbackProblems(), gcTime: 0 });
  const found = recent.data?.problems ?? [];
  const addProblems = withProblems && found.length > 0;
  const counts = sentBackLines(recent.data, t);

  // How often "Missed something?" was used, per week across the window the Quality screen counts; when that can't be read, none.
  const quality = useQuery({ queryKey: ["quality"], queryFn: api.quality, retry: false, gcTime: 0 });
  const weeks = missedWeeks(quality.data?.missed);
  const [withMissed, setWithMissed] = useState(true);
  const hasMissed = quality.isSuccess;
  const missedLines = weeks.length === 0 ? [t("feedback.body_missed_none")] : weeks.map((w) => tn("feedback.body_missed_week", w.count, { ...rangeOf(w.week, w.end) }));

  const subject = t("feedback.subject", { app: t("app.name") });
  // The message starts with what the person wrote and a plain summary in words; the technical lines (the app's version, the
  // exact times and error codes) follow under "Details for the makers", so nothing is lost and none of it is the first thing read.
  const plain = [
    message.trim(),
    ...(include ? ["", t("feedback.body_screen", { screen })] : []),
    ...(hasMissed && withMissed ? ["", ...missedLines] : []),
    ...(addProblems ? ["", ...problemSummary(found, t, tn, has)] : []),
  ]
    .join("\n")
    // With nothing written yet the facts come first, never after blank lines.
    .replace(/^\n+/, "");
  const details = [include ? [t("feedback.body_version", { version: props.version })] : [], addProblems ? problemLines(found, t) : [], withSentBack ? counts : []]
    .filter((part) => part.length > 0)
    .map((part) => part.join("\n"))
    .join("\n\n");
  const body = details ? `${plain}\n\n${t("feedback.details")}\n${details}`.replace(/^\n+/, "") : plain;
  const ready = message.trim() !== "";
  const link = ready ? mailtoLink(props.to, subject, body) : null;
  const tooLong = ready && tooLongForLink(props.to, subject, body);
  const noAddress = !props.to?.trim();
  // The mail link is the main action when there is one; otherwise copying is.
  const mailIsMain = !tooLong && !noAddress;

  // What leaves is the text the app makes of it, as it does for a report sent to the makers: a password or a code it knows
  // is a gap in it. When the app can't be asked nothing is copied or opened, never the words as they were typed.
  const [failed, setFailed] = useState<string | null>(null);
  const leaves = () => api.copyReport({ kind: "comment", words: body, reply_to: "", problems: "", details: "", include_details: false, include_answer: false, answer_block: "", slow: [] });
  const refused = (err: unknown) => setFailed(t("report.not_copied", { reason: (err instanceof ApiError && err.status === 422 && err.detail.trim()) || t("report.not_copied.unavailable") }));
  const copy = async () => {
    const asked = leaves();
    try {
      if ((await copyMessage(asked.then((parts) => mailText(subject, parts.words)))) === "blocked") {
        setBlocked(true);
        return;
      }
      setBlocked(false);
      setFailed(null);
      push({ message: (await asked).left_out ? `${t("feedback.toast.copied")} ${t("report.left_out")}` : t("feedback.toast.copied") });
    } catch (err) {
      refused(err);
    }
  };
  const openMail = async () => {
    try {
      const parts = await leaves();
      setFailed(null);
      const to = mailtoLink(props.to, subject, parts.words);
      if (to) window.location.assign(to);
      if (parts.left_out) push({ message: t("report.left_out") });
    } catch (err) {
      refused(err);
    }
  };

  const titleId = `${base}-title`;
  const fieldId = `${base}-message`;
  const hintId = `${base}-hint`;
  const noteId = `${base}-note`;
  const problemsId = `${base}-problems`;
  const missedId = `${base}-missed`;
  const sentBackId = `${base}-sent-back`;
  const note = tooLong ? t("feedback.too_long") : noAddress ? t("feedback.no_address") : "";
  return (
    <ModalPanel titleId={titleId} onClose={props.onClose}>
      <Heading slot="title" id={titleId}>
        {t("feedback.title")}
      </Heading>
      <form onSubmit={(e) => e.preventDefault()}>
        <FormField id={fieldId} label={t("feedback.message")}>
          <textarea
            id={fieldId}
            className="short"
            autoFocus
            required
            value={message}
            aria-describedby={hintId}
            onChange={(e) => {
              setMessage(e.target.value);
              setBlocked(false);
            }}
          />
          <span id={hintId} className="hint">
            {t("feedback.message_hint")}
          </span>
        </FormField>
        <details className="more-options" data-feedback-sent="">
          <summary>{t("feedback.sent")}</summary>
          <label className="check-line">
            <input type="checkbox" checked={include} onChange={(e) => setInclude(e.target.checked)} />
            <span>{t("feedback.include")}</span>
          </label>
          {hasMissed && (
            <>
              <label className="check-line">
                <input type="checkbox" checked={withMissed} aria-describedby={missedId} onChange={(e) => setWithMissed(e.target.checked)} />
                <span>{t("feedback.missed")}</span>
              </label>
              <span id={missedId} className="hint">
                {[t("feedback.missed_hint"), ...missedLines].join(" ")}
              </span>
            </>
          )}
          {found.length > 0 && (
            <>
              <label className="check-line">
                <input type="checkbox" checked={withProblems} aria-describedby={problemsId} onChange={(e) => setWithProblems(e.target.checked)} />
                <span>{t("feedback.problems", { count: found.length })}</span>
              </label>
              <span id={problemsId} className="hint">
                {t("feedback.problems_hint")}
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
          <CheckboxGroup legend={t("feedback.preview")}>
            <FormField id={`${base}-subject`} label={t("feedback.preview_subject")}>
              <input id={`${base}-subject`} readOnly value={subject} />
            </FormField>
            <FormField id={`${base}-body`} label={t("feedback.preview_body")}>
              <textarea id={`${base}-body`} className="short" readOnly rows={Math.min(10, plain.split("\n").length + 1)} value={plain} />
            </FormField>
            {details && (
              <details className="more-options" data-feedback-details="">
                <summary>{t("feedback.details")}</summary>
                <p className="hint">{t("feedback.details_hint")}</p>
                <textarea aria-label={t("feedback.details")} className="short" readOnly rows={Math.min(14, details.split("\n").length + 1)} value={details} />
              </details>
            )}
          </CheckboxGroup>
        </details>
        {note && (
          <p id={noteId} className="hint" role="status">
            {note}
          </p>
        )}
        {blocked && (
          <p className="problem-note" role="alert">
            {t("feedback.copy_blocked")}
          </p>
        )}
        {failed && (
          <p className="problem-note" role="alert">
            {failed}
          </p>
        )}
        <DialogFooter>
          <Button variant="quiet" onClick={props.onClose}>
            {t("action.close")}
          </Button>
          <Button variant={mailIsMain ? "secondary" : "primary"} disabled={!ready} reason={ready || mailIsMain ? undefined : t("feedback.required")} onClick={() => void copy()}>
            {t("feedback.copy")}
          </Button>
          {!tooLong &&
            (link ? (
              <ButtonLink
                variant={mailIsMain ? "primary" : "secondary"}
                href={link}
                onClick={(e) => {
                  e.preventDefault();
                  void openMail();
                }}
              >
                {t("feedback.mail")}
              </ButtonLink>
            ) : (
              <Button variant="primary" disabled reason={ready ? undefined : t("feedback.required")}>
                {t("feedback.mail")}
              </Button>
            ))}
        </DialogFooter>
      </form>
    </ModalPanel>
  );
}
