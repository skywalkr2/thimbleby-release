// One thing waiting to go out, in full (design 6.12, 7.4): its exact content as plain text, its target (each recipient by name
// with the address as it resolves now), the recipients called out with a box to acknowledge each by name, and the one primary:
// Approve and send, which confirms and then says yes on exactly what is shown and sends. A message the person sends themselves
// (the copy channel) has Copy and Mark sent instead. An act that went stale says what changed and asks to be looked at again
// before the yes is offered. Taking it back is in the menu, with Undo.
import { useId, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  actPhrase,
  actTitle,
  actWordsKind,
  calledOut,
  canApprove,
  canTakeBack,
  changeLabel,
  changedWords,
  isByHand,
  linksIn,
  messageLine,
  partLabel,
  readersOf,
  sidesNamed,
  useOutgoing,
  usesOtherSides,
  type Act,
} from "../lib/acts";
import { dayAndTime } from "../lib/dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { ActPill } from "./ActPill";
import { ArchiveFolderPick } from "./ArchiveFolderPick";
import { ConfirmSend } from "./ConfirmSend";
import { ExactSendReview, reviewBinding, useReviewTick, type ReviewRecipient } from "./ExactSendReview";
import { RewordAct } from "./RewordAct";
import { BehindNote, LeftOutNote } from "./DraftNotes";
import { useAct } from "../lib/act";
import { api, type S } from "../lib/api";
import { recordView, viewHref } from "../lib/views";
import { RowMenu, type MenuAction } from "./RowMenu";
import { restoreFocus } from "./ModalPanel";
import styles from "./Outgoing.module.css";
import { CheckboxGroup } from "../ui/CheckboxGroup";

/** Which source the week's message is written without, read where the week's own reading says it. */
function WeekBehind() {
  const week = useQuery({ queryKey: ["week-ahead"], queryFn: api.weekAhead });
  return <BehindNote coverage={week.data?.coverage} />;
}

export function OutgoingDetail(props: {
  act: Act;
  /** The person has looked at this one again since it went stale (kept by the list, so a fresh read doesn't lose it). */
  looked: boolean;
  onLook: () => void;
}) {
  const { t, tn, has } = useWords();
  const out = useOutgoing();
  const client = useQueryClient();
  const run = useAct();
  const base = useId();
  const { act } = props;
  // A yes already given covered the recipients called out; one still to be given must name each of them.
  const called = act.status === "approved" ? [] : calledOut(act);
  // The passwords and codes it holds, each ticked for exactly this content and these readers: a change to either asks again.
  const codes = (act.status === "approved" ? [] : (act.codes ?? [])).map((c) => ({ ...c, tick: `${act.fingerprint} ${c.key}` }));
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [sidesTicked, setSidesTicked] = useState(false);
  const [confirm, setConfirm] = useState<null | "send" | "again">(null);
  const [busy, setBusy] = useState(false);
  const [rewording, setRewording] = useState(false);
  // One tick that every recipient and address was checked, for exactly this content, these recipients and this way of going.
  const reviewRecipients: ReviewRecipient[] = (act.recipients ?? []).map((r) => ({
    key: r.key,
    name: r.name,
    address: r.address || t("outgoing.review.no_address"),
    addHref: !r.address && r.person ? viewHref(recordView("person", r.person)) : undefined,
    role: r.role,
    where: [...(r.side_names ?? []), ...(r.org_name ? [r.org_name] : [])].join(", ") || null,
  }));
  const attachments = act.attachments ?? [];
  const [reviewed, setReviewed] = useReviewTick(
    reviewBinding({ text: JSON.stringify(act.parts), recipients: reviewRecipients, side: act.side_name, channel: act.channel, attachments }),
  );
  // Information from another side goes only with the person's own tick: Approve waits for it.
  const needsSides = usesOtherSides(act) && !act.sides_allowed;
  const sidesOk = !needsSides || sidesTicked;
  const linesTicked = called.every((r) => ticked.has(r.key)) && codes.every((c) => ticked.has(c.tick));
  const calledTicked = linesTicked && sidesOk;
  // A yes already given was given on a ticked check of this exact content; what stands is not asked for again.
  const allTicked = calledTicked && (reviewed || act.status === "approved");
  const acknowledged = [...called.filter((r) => ticked.has(r.key)), ...codes.filter((c) => ticked.has(c.tick))].map((x) => x.key);
  const byHand = isByHand(act);
  const stale = act.status === "stale";
  const mustLook = stale && !props.looked;
  // An Archive with no folder to go to is answered by picking one, which is the yes: approving it again would only be refused again.
  const picking = !!act.pick_folder;
  const offered = (canApprove(act) && !picking) || act.status === "approved";
  const blocked = !!act.withheld;
  const noSubject = act.kind === "message" && ["send", "reply", "reply_all", "forward"].includes(act.action) && !(act.parts.subject ?? "").trim();
  const canReword = canApprove(act) && act.kind === "message";
  const title = actTitle(act, t);
  const approveId = `${base}-approve`;
  const messages = (act.about ?? []).filter((x) => x.kind === "message");
  const events = (act.about ?? []).filter((x) => x.kind === "event");

  const look = async () => {
    setBusy(true);
    await client.invalidateQueries({ queryKey: ["acts"] });
    props.onLook();
    setBusy(false);
  };
  const guard = async (run: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await run();
    } finally {
      setBusy(false);
    }
  };

  // Any change makes it a draft again under a new fingerprint: what goes out is always what the last yes covered.
  const change = (changes: Omit<S["ActEditIn"], "read_version">) =>
    void guard(async () => {
      const saved = await run(() => api.editAct(act.id, { read_version: act.version, ...changes }), () => ({ message: t("outgoing.changed") }), undefined, { once: `act-edit:${act.id}` });
      if (saved) setRewording(false);
    });
  const isAPerson = () =>
    void guard(async () => {
      await api.nameIsAPerson(act.id);
      await Promise.all([client.invalidateQueries({ queryKey: ["acts"] }), client.invalidateQueries({ queryKey: ["people"] })]);
      setConfirm("send");
    });

  const toggle = (key: string, on: boolean) => {
    const next = new Set(ticked);
    if (on) next.add(key);
    else next.delete(key);
    setTicked(next);
  };

  const links = linksIn(act.parts);
  const menu: MenuAction[] = canTakeBack(act) ? [{ id: "withdraw", label: t("outgoing.withdraw"), run: () => void out.withdraw(act) }] : [];
  const reasonAck = !allTicked
    ? t(!linesTicked ? "outgoing.reason.acknowledge" : !sidesOk ? "outgoing.reason.sides" : "outgoing.review.reason")
    : undefined;

  return (
    <div className={styles.detail} data-row="" tabIndex={-1} data-act={act.id}>
      <div className={styles.status}>
        <ActPill status={act.status} byItself={!!act.goes_at} />
        <p>{act.goes_at ? t("outgoing.goes_by_itself", { when: dayAndTime(act.goes_at) }) : t(`outgoing.state_long.${act.status}`)}</p>
      </div>
      {/* Its turn among several came and it couldn't be done: approved still, and nothing tries it again by itself. */}
      {act.status === "approved" && act.failure && (
        <div role="alert" className="problem-note">
          <p>{t("outgoing.failure.text", { reason: act.failure.reason })}</p>
        </div>
      )}
      {act.status === "failed" && act.failure && (
        <div role="alert" className="problem-note">
          <p>{t("outgoing.failure.text", { reason: act.failure.reason })}</p>
          <p>{t(`outgoing.failure.${act.failure.kind}`)}</p>
        </div>
      )}
      {picking && act.pick_folder && <ArchiveFolderPick act={act} pick={act.pick_folder} acknowledged={acknowledged} waits={linesTicked ? undefined : t("outgoing.reason.acknowledge")} />}
      {mustLook && <p role="status">{t("outgoing.stale.text", { what: actPhrase(act, t), changed: changedWords(act, t) })}</p>}
      {stale && props.looked && <p role="status">{t("outgoing.stale.looked")}</p>}
      {stale && (
        <section className={styles.section} aria-label={t("outgoing.changes.title")} data-changes="">
          <h3>{t("outgoing.changes.title")}</h3>
          {!act.changes_known && <p className="hint">{t("outgoing.changes.not_kept")}</p>}
          {(act.changes ?? []).map((c) => (
            <div key={`${c.part}:${c.field}`} className={styles.part} data-change={`${c.part}:${c.field}`}>
              <p className={styles.partName}>{changeLabel(c, t, has)}</p>
              <p className={styles.text} data-before="">
                <span className="hint">{t("outgoing.changes.before")}: </span>
                {c.before ?? t("outgoing.changes.nothing")}
              </p>
              <p className={styles.text} data-after="">
                <span className="hint">{t("outgoing.changes.now")}: </span>
                {c.after ?? t("outgoing.changes.nothing")}
              </p>
            </div>
          ))}
        </section>
      )}
      {act.status === "uncertain" && <p>{t("outgoing.uncertain.text")}</p>}
      {act.status === "uncertain" && act.uncertain_reason && <p>{t("outgoing.uncertain.part_done", { reason: act.uncertain_reason })}</p>}
      {act.status === "sending" && <p>{t("outgoing.sending.text")}</p>}
      {blocked && (
        <p className="problem-note" role="alert">
          {act.withheld}
        </p>
      )}
      {noSubject && !blocked && (
        <p className="problem-note" role="alert" data-no-subject="">
          {t("outgoing.no_subject_note")}
        </p>
      )}
      {!blocked && act.mention && (
        <p className="hint" role="note" data-mention="">
          {act.mention}
        </p>
      )}

      {!rewording && <LeftOutNote show={act.secret_left_out} again />}
      {act.week && act.status !== "sent" && <WeekBehind />}
      {act.copied_because === "acting_off" && (
        <p className="hint" role="note">
          {t("outgoing.copied_because.acting_off", { account: act.account_label ?? act.account ?? "" })}
        </p>
      )}

      {rewording && <RewordAct act={act} busy={busy} onSave={change} onCancel={() => setRewording(false)} />}
      {!rewording && Object.keys(act.parts).length > 0 && (
        <section className={styles.section} aria-label={t("outgoing.section.content")}>
          <h3>{t("outgoing.section.content")}</h3>
          {Object.entries(act.parts).map(([name, text]) => (
            <div key={name} className={styles.part}>
              <p className={styles.partName}>{partLabel(name, t, has)}</p>
              <p className={styles.text} data-part={name}>
                {text}
              </p>
            </div>
          ))}
        </section>
      )}

      {links.length > 0 && (
        <section className={styles.section} aria-label={t("outgoing.section.links")}>
          <h3>{t("outgoing.section.links")}</h3>
          <ul className={styles.target}>
            {links.map((link) => (
              <li key={link.url} data-link="">
                <strong>{link.domain}</strong> <span>{link.url}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {act.kind === "mailbox" && (
        <section className={styles.section} aria-label={t("outgoing.section.messages")}>
          <h3>{t("outgoing.section.messages")}</h3>
          <p data-count="">{tn("outgoing.count", messages.length)}</p>
          <ul className={styles.target}>
            {messages.map((m) => (
              <li key={m.id} data-message={m.id}>
                {messageLine(m, t)}
              </li>
            ))}
          </ul>
        </section>
      )}

      {act.kind === "calendar" && (
        <section className={styles.section} aria-label={t("outgoing.section.event")}>
          <h3>{t("outgoing.section.event")}</h3>
          <ul className={styles.target}>
            {events.map((e) => (
              <li key={e.id}>{e.end ? t("outgoing.invitation_line.range", { title: e.title, when: e.when ?? "", end: e.end }) : t("outgoing.invitation_line", { title: e.title, when: e.when ?? "" })}</li>
            ))}
            {act.answer && <li>{t(`outgoing.answer_line.${act.answer}`)}</li>}
            {act.proposed_start && act.proposed_end && <li>{t("outgoing.proposed_line", { start: act.proposed_start, end: act.proposed_end })}</li>}
            {act.action === "create" && act.title && <li>{t("outgoing.event_title_line", { title: act.title })}</li>}
            {act.action === "create" && act.start && act.end && <li>{t("outgoing.event_when_line", { start: act.start, end: act.end })}</li>}
            {act.action === "move" && act.start && <li>{act.end ? t("outgoing.move_line", { start: act.start, end: act.end }) : t("outgoing.move_line.start", { start: act.start })}</li>}
            {act.action === "cancel" && <li>{t("outgoing.cancel_line")}</li>}
            {act.alarm_minutes != null && <li>{t("outgoing.alarm_line", { minutes: act.alarm_minutes })}</li>}
          </ul>
        </section>
      )}

      <ExactSendReview
        title={t(act.kind === "message" ? "outgoing.section.who" : "outgoing.section.where")}
        recipients={reviewRecipients}
        side={act.side_name}
        attachments={attachments}
        via={t("outgoing.via", { channel: act.channel_label })}
        check={offered && !mustLook && !byHand && act.status !== "approved" ? { ticked: reviewed, onTick: setReviewed } : undefined}
      >
        {act.calendar && <li>{act.calendar === "own" ? t("outgoing.calendar_own", { account: act.account_label ?? "" }) : t("outgoing.calendar_line", { calendar: act.calendar })}</li>}
        {act.reply_address && (
          <li data-reply-address="">{t("outgoing.reply_address", { sender: act.reply_from ?? "", address: act.reply_address })}</li>
        )}
        {(act.left_out ?? []).length > 0 && <li data-left-out="">{t("outgoing.left_out", { who: (act.left_out ?? []).join(" · ") })}</li>}
        {act.when && <li>{t("outgoing.when_line", { when: act.when })}</li>}
        {act.folder && <li>{t("outgoing.folder_line", { folder: act.folder_name ?? act.folder })}</li>}
        {act.label && <li>{t("outgoing.label_line", { label: act.label_name ?? act.label })}</li>}
        {act.template && <li>{t("outgoing.template_line", { template: act.template })}</li>}
        {/* An address taken from an email is said so where it is about to be used. */}
        {(act.recipients ?? []).some((r) => (r.reasons ?? []).includes("untrusted")) && (
          <li className="hint" data-outside-step="">
            {t("outside.step.send")}
          </li>
        )}
      </ExactSendReview>

      {(offered || picking) && !mustLook && called.length + codes.length > 0 && (
        <CheckboxGroup legend={t("outgoing.callouts.title")} className={styles.callouts}>
          <p className="hint">{t("outgoing.callouts.hint")}</p>
          {called.map((r) => {
            const id = `${base}-${r.key}`.replace(/[^A-Za-z0-9_-]/g, "-");
            return (
              <div key={r.key} className={styles.callout}>
                <label className="check-line" htmlFor={id}>
                  <input
                    id={id}
                    type="checkbox"
                    checked={ticked.has(r.key)}
                    aria-describedby={`${id}-why`}
                    onChange={(e) => toggle(r.key, e.target.checked)}
                  />
                  <span>{t(r.name === r.address ? "outgoing.callout.ack_bare" : "outgoing.callout.ack", { name: r.name, address: r.address || t("outgoing.review.no_address") })}</span>
                </label>
                <ul className={styles.reasons} id={`${id}-why`}>
                  {(r.reasons ?? []).map((why) => (
                    <li key={why}>{t(`outgoing.callout.${why}`, { source: r.limited_by ?? "" })}</li>
                  ))}
                </ul>
              </div>
            );
          })}
          {codes.map((c, i) => {
            const id = `${base}-code-${i}`;
            return (
              <div key={c.key} className={styles.callout} data-code={c.key}>
                <label className="check-line" htmlFor={id}>
                  <input id={id} type="checkbox" checked={ticked.has(c.tick)} aria-describedby={`${id}-why`} onChange={(e) => toggle(c.tick, e.target.checked)} />
                  <span>{t("outgoing.code.ack", { code: c.name, who: readersOf(act, t) })}</span>
                </label>
                <p className={`hint ${styles.reasons}`} id={`${id}-why`}>
                  {t("outgoing.code.why")}
                </p>
              </div>
            );
          })}
        </CheckboxGroup>
      )}

      {usesOtherSides(act) && !mustLook && (
        <section className={styles.section} aria-label={t("outgoing.sides.legend")} data-sides="">
          {act.sides_allowed || act.status === "approved" ? (
            <p className="hint" data-sides-allowed="">
              {t("outgoing.sides.allowed", { sides: sidesNamed(act, t) })}
            </p>
          ) : (
            <CheckboxGroup legend={t("outgoing.sides.legend")} className={styles.callouts}>
              <p>{t("outgoing.sides.title", { sides: sidesNamed(act, t) })}</p>
              <p className="hint">{t("outgoing.sides.hint")}</p>
              <label className="check-line" htmlFor={`${base}-sides`}>
                <input id={`${base}-sides`} type="checkbox" checked={sidesTicked} onChange={(e) => setSidesTicked(e.target.checked)} />
                <span>{t("outgoing.sides.ack", { sides: sidesNamed(act, t) })}</span>
              </label>
            </CheckboxGroup>
          )}
        </section>
      )}

      <div className={styles.actions}>
        {mustLook && (
          <Button variant="primary" disabled={busy} onClick={() => void look()}>
            {t("outgoing.look_again")}
          </Button>
        )}
        {act.status === "uncertain" && (
          <>
            <Button variant="primary" disabled={busy} onClick={() => void guard(() => out.markSent(act))}>
              {t("outgoing.uncertain.sent")}
            </Button>
            <Button id={approveId} disabled={busy} onClick={() => setConfirm("again")}>
              {t("outgoing.uncertain.again")}
            </Button>
          </>
        )}
        {canReword && !rewording && !mustLook && (
          <Button variant={blocked || noSubject ? "primary" : "secondary"} disabled={busy} onClick={() => setRewording(true)}>
            {t("outgoing.reword")}
          </Button>
        )}
        {blocked && act.credited_name && !mustLook && (
          <Button variant="secondary" disabled={busy} onClick={isAPerson}>
            {t("outgoing.name_is_person", { name: act.credited_name })}
          </Button>
        )}
        {offered && !mustLook && !byHand && (
          <Button
            id={approveId}
            variant="primary"
            disabled={busy || blocked || noSubject || !allTicked}
            reason={blocked || noSubject ? undefined : reasonAck}
            onClick={() => setConfirm("send")}
          >
            {t(`outgoing.approve.${actWordsKind(act)}`)}
          </Button>
        )}
        {offered && !mustLook && byHand && (
          <>
            <Button
              variant={act.status === "approved" ? "secondary" : "primary"}
              disabled={busy || blocked || !calledTicked}
              reason={blocked ? undefined : reasonAck}
              onClick={() => void guard(() => out.copy(act, acknowledged))}
            >
              {t("outgoing.copy")}
            </Button>
            <Button
              variant={act.status === "approved" ? "primary" : "secondary"}
              disabled={busy || act.status !== "approved"}
              reason={act.status !== "approved" ? t("outgoing.reason.copy_first") : undefined}
              onClick={() => void guard(() => out.markSent(act))}
            >
              {t("outgoing.mark_sent")}
            </Button>
          </>
        )}
        <RowMenu label={title} actions={menu} />
      </div>
      {byHand && offered && !mustLook && <p className="hint">{t("outgoing.by_hand")}</p>}

      {confirm && (
        <ConfirmSend
          act={act}
          again={confirm === "again"}
          onCancel={() => {
            setConfirm(null);
            restoreFocus(() => document.getElementById(approveId));
          }}
          onGo={() => {
            const again = confirm === "again";
            setConfirm(null);
            void guard(() => (again ? out.sendAgain(act) : out.send(act, acknowledged)));
          }}
        />
      )}
    </div>
  );
}
