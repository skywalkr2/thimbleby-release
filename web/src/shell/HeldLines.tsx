// Today's lines for work that has stopped or that needs a look before it can go on (design 7.7, 8.5): work held until the
// app restarts, an AI account paused until its usage limit resets, work waiting for the network, the synced folder that
// can't be used until the person settles which copy to keep, a backup account that hasn't passed its check, a kind of
// file that isn't being read, the standing rules to look over, and a switch of account or model whose check found
// problems.
// Each is one row of the Today queue that says what to do first, with the one button that does it (a few offer a second,
// as design 7.6 allows for held lines). The lines come from the queue; a line is gone once its cause is, and only the
// person's own click ever restarts the app.
import { awaiting } from "../lib/queue-words";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type S } from "../lib/api";
import { NO_RECORD_ACTS, useAct } from "../lib/act";
import { useAccountNames } from "../lib/account-names";
import { useAddonName } from "../lib/addon-names";
import { accountHeldWords } from "../lib/ai-accounts";
import { openFile } from "../lib/authed-file";
import { useTierName } from "../lib/ai-routing";
import { withoutAddress } from "../lib/calendar";
import { whenWords } from "../lib/coverage";
import { day, noReset, wallWhen, whenText } from "../lib/dates";
import { useGoCost } from "../lib/go-cost";
import { useOpenReport } from "../lib/open-report";
import { useEstimate, useMoney } from "../lib/money";
import { listOf } from "../lib/packs";
import { useRestart, useRestartText } from "../lib/restart";
import { inOrder, useActSaved, useAfterSave, useFreshFingerprint } from "../lib/settings-save";
import { useSignInWindow } from "../lib/sign-in-window";
import { useWords } from "../lib/wording";
import { Button, ButtonLink } from "../ui/Button";
import { domainOf } from "../components/SafeText";
import { SignInWaiting } from "../components/SignInWaiting";
import { IconButton } from "../ui/IconButton";
import { MenuButton } from "../ui/MenuButton";
import { Select } from "../ui/Select";
import { Pill } from "../ui/Pill";
import { StateMark } from "../ui/StateMark";
import { Icon } from "../ui/Icon";
import { TroubleLink } from "../ui/TroubleLink";
import { HeldRow, HeldVerb } from "./HeldRow";
import { lineVerb } from "../lib/line-verb";
import { AccountMoveLine, ModelMovedLine, ModelWatchLine } from "./ModelLines";
import styles from "./HeldLines.module.css";
import { undone } from "../lib/undo-outcome";
import { requestWhatsNew } from "../lib/whats-new";

type Line = S["QueueLineView"];

/** The kinds of queue line that are a stop or a check on the assistant's own work, each drawn here with its one button. */
export const HELD_KINDS: Line["kind"][] = ["restart", "stuck", "paused", "limit", "borrow", "credential", "no_account", "pack_tier", "offline", "handover", "account_check", "switch_failed", "account_move", "sent_folder", "folder_rename", "update", "updated", "model_watch", "model_moved", "cost_gap", "cost_read_failed", "identity", "work_access", "extractor", "slow_work", "failing_step", "ended", "addon_off", "addon_update", "forget_unfinished", "source_unread", "rule_review", "catch_up_go", "intake_go", "older_read", "source_older_copy", "source_gone", "side_needed", "person_side"];

/** The held kinds that are news or a plain question, not a warning: nothing has stopped and nothing is lost while they wait. */
const NO_WARNING: ReadonlySet<Line["kind"]> = new Set<Line["kind"]>(["update", "updated", "addon_update", "model_watch", "model_moved", "account_move", "work_access", "sent_folder", "folder_rename", "pack_tier", "rule_review"]);

/** Whether a line of Today warns the person: the assistant's work has stopped or waits for them, or work of theirs is at risk (a backup
 * that fails, a restore that didn't happen). The page of what's new never opens by itself over one. */
export function isWarning(line: Line): boolean {
  if (line.kind === "backup" || line.kind === "restore") return line.group === "risk";
  return isHeld(line) && !NO_WARNING.has(line.kind);
}

export function isHeld(line: Line): boolean {
  return HELD_KINDS.includes(line.kind);
}

interface HeldLineProps {
  line: Line;
  onOpenAiAccounts: () => void;
  onOpenHandover: () => void;
  onOpenRules?: () => void;
  onOpenKnowledge?: () => void;
  onAddAccount?: () => void;
  onOpenSources?: () => void;
}

/** One held line of the Today queue, with the verb it starts with. */
export function HeldLine(props: HeldLineProps) {
  return (
    <HeldVerb.Provider value={lineVerb(props.line)}>
      <HeldLineOfKind {...props} />
    </HeldVerb.Provider>
  );
}

/** The line drawn by its kind. */
function HeldLineOfKind(props: HeldLineProps) {
  const { line } = props;
  switch (line.kind) {
    case "restart":
      return <RestartLine line={line} />;
    case "stuck":
      return <StuckLine line={line} />;
    case "handover":
      return <HandoverLine line={line} onOpen={props.onOpenHandover} />;
    case "borrow":
      return <BorrowLine line={line} />;
    case "credential":
      return <CredentialLine line={line} onOpenAiAccounts={props.onOpenAiAccounts} />;
    case "offline":
      return <OfflineLine line={line} />;
    case "account_check":
      return <AccountCheckLine line={line} />;
    case "switch_failed":
      return <SwitchFailedLine line={line} />;
    case "account_move":
      return <AccountMoveLine line={line} />;
    case "sent_folder":
      return <SentFolderLine line={line} onOpen={props.onOpenSources} />;
    case "folder_rename":
      return <FolderRenameLine line={line} />;
    case "update":
      return <UpdateLine line={line} />;
    case "updated":
      return <UpdatedLine line={line} />;
    case "model_watch":
      return <ModelWatchLine line={line} />;
    case "model_moved":
      return <ModelMovedLine line={line} />;
    case "cost_gap":
      return <CostGapLine line={line} onOpen={props.onOpenAiAccounts} />;
    case "cost_read_failed":
      return <CostReadFailedLine line={line} onOpen={props.onOpenAiAccounts} />;
    case "identity":
      return <IdentityLine line={line} onOpenAiAccounts={props.onOpenAiAccounts} />;
    case "work_access":
      return <WorkAccessLine line={line} />;
    case "extractor":
      return <ExtractorLine line={line} />;
    case "slow_work":
      return <SlowWorkLine />;
    case "failing_step":
      return <FailingStepLine line={line} />;
    case "ended":
      return <EndedLine line={line} />;
    case "addon_off":
      return <AddonOffLine line={line} />;
    case "addon_update":
      return <AddonUpdateLine line={line} />;
    case "forget_unfinished":
      return <ForgetUnfinishedLine line={line} />;
    case "source_unread":
      return <SourceUnreadLine line={line} onOpen={props.onOpenSources} />;
    case "rule_review":
      return <RuleReviewLine line={line} onOpen={props.onOpenRules} onOpenKnowledge={props.onOpenKnowledge} />;
    case "no_account":
      return <NoAccountLine line={line} onAdd={props.onAddAccount ?? props.onOpenAiAccounts} />;
    case "pack_tier":
      return <PackTierLine line={line} onOpen={props.onOpenAiAccounts} />;
    case "catch_up_go":
      return <CatchUpGoLine line={line} />;
    case "intake_go":
      return <IntakeGoLine line={line} />;
    case "older_read":
      return <OlderReadLine line={line} />;
    case "source_older_copy":
      return <OlderCopyLine line={line} />;
    case "source_gone":
      return <FilesGoneLine line={line} />;
    case "side_needed":
      return <SideNeededLine line={line} />;
    case "person_side":
      return <PersonSideLine line={line} />;
    case "limit":
      return <LimitLine line={line} onOpenAiAccounts={props.onOpenAiAccounts} />;
    default:
      return <PausedLine line={line} onOpenAiAccounts={props.onOpenAiAccounts} />;
  }
}

/** The line for work held until the app restarts, with Restart now: Today's, and the first reading's step shows the same one. */
export function RestartLine(props: { line: Pick<Line, "count"> & Partial<Pick<Line, "blocks">> }) {
  const { t, tn } = useWords();
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  const restart = useRestart();
  const progress = useRestartText();
  const canRestart = !!status.data?.can_restart;
  const label = tn("queue.restart", props.line.count);
  // While a restart is under way its own words replace the explanation, so the line follows the same flow as the header.
  const sub = progress && restart.phase !== "asking" ? progress : t(status.data && !canRestart ? "queue.restart.manual" : "queue.restart.sub");
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.restart.label")}
      data-queue-line="restart"
      pill={<Pill tone="warn">{t("queue.restart.label")}</Pill>}
      title={label}
      meta={[sub, ...awaiting({ kind: "restart", blocks: props.line.blocks }, t)].join(" · ")}
      primary={
        canRestart ? (
          <>
          <Button size="sm" variant="primary" data-key="primary" disabled={restart.busy || restart.waiting} onClick={() => void restart.now()}>
            {t("restart.now")}
          </Button>
          </>
        ) : undefined
      }
    />
  );
}

function StuckLine(props: { line: Line }) {
  const { t } = useWords();
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  const restart = useRestart();
  const canRestart = !!status.data?.can_restart;
  const time = props.line.waiting_since ? wallWhen(props.line.waiting_since) : "";
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.stuck.label")}
      data-queue-line="stuck"
      pill={<Pill tone="danger">{t("queue.stuck.label")}</Pill>}
      title={<>{t("queue.stuck.text", { time })}</>}
      meta={[t(status.data && !canRestart ? "queue.restart.manual" : "queue.stuck.sub"), ...awaiting(props.line, t)].join(" · ")}
      primary={
        canRestart ? (
          <>
          <Button size="sm" variant="primary" data-key="primary" disabled={restart.busy || restart.waiting} onClick={() => void restart.now()}>
            {t("restart.now")}
          </Button>
          </>
        ) : undefined
      }
    />
  );
}

/** Waiting work a spending limit has no room for: which limit, when it lifts, and where to raise it. */
function LimitLine(props: { line: Line; onOpenAiAccounts: () => void }) {
  const { t, tn } = useWords();
  const { line } = props;
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.limit.label")}
      data-queue-line="limit"
      pill={<Pill tone="warn">{t("queue.limit.label")}</Pill>}
      title={tn(`queue.limit.${line.text === "month" ? "month" : "day"}`, line.count, { time: line.until ? wallWhen(line.until) : "" })}
      meta={t("queue.limit.sub")}
      primary={
        <Button size="sm" variant="primary" data-key="primary" onClick={props.onOpenAiAccounts}>
          {t("queue.limit.open")}
        </Button>
      }
    />
  );
}

function PausedLine(props: { line: Line; onOpenAiAccounts: () => void }) {
  const { t, tn } = useWords();
  const nameOf = useAccountNames();
  const { line } = props;
  const credit = noReset(line.until);
  const usedUp = line.subscription ? "queue.paused_plan" : "queue.paused_credit";
  const held = line.hold_cause ? accountHeldWords(t, line.hold_cause, nameOf(line.account ?? "")) : null;
  const label = held
    ? tn("queue.held", line.count, { held: held.held })
    : tn(credit ? usedUp : "queue.paused", line.count, { account: nameOf(line.account ?? ""), time: line.until && !credit ? wallWhen(line.until) : "" });
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.paused.label")}
      data-queue-line="paused"
      pill={<Pill tone="warn">{t("queue.paused.label")}</Pill>}
      title={label}
      meta={
        held ? (
          <>
            {held.todo} <TroubleLink />
          </>
        ) : (
          t(credit ? `${usedUp}.sub` : "queue.paused.sub")
        )
      }
      primary={
        
        <>
        <Button size="sm" variant="primary" data-key="primary" onClick={props.onOpenAiAccounts}>
          {t("queue.paused.open")}
        </Button>
              </>
      }
    />
  );
}

/** Every account a kind of work can use is waiting for its limit to reset and another kind of work's account is free:
 * the question says which, until when and what it would cost, and nothing is borrowed until the person says yes. */
function BorrowLine(props: { line: Line }) {
  const { t, tn, has } = useWords();
  const act = useAct();
  const estimate = useEstimate();
  const [busy, setBusy] = useState<"yes" | "no" | null>(null);
  const nameOf = useAccountNames();
  const { line } = props;
  const accountId = line.account ?? "";
  const account = nameOf(accountId);
  const paused = nameOf(line.text ?? "");
  const time = line.until ? wallWhen(line.until) : "";
  const work = t(has(`queue.borrow.work.${line.tier}`) ? `queue.borrow.work.${line.tier}` : "queue.borrow.work.other");
  const cost = line.estimate_usd == null ? null : estimate(line.estimate_usd);
  const sub =
    cost === null
      ? tn("queue.borrow.unpriced", line.count)
      : line.unpriced > 0
        ? tn("queue.borrow.mixed", line.count, { cost })
        : tn("queue.borrow.priced", line.count, { cost });
  const answer = async (use: boolean) => {
    setBusy(use ? "yes" : "no");
    await act(
      () => api.borrowAccount({ tier: line.tier ?? "", account: accountId, model: line.model ?? "", use }),
      () => ({ message: use ? t("queue.borrow.yes_toast", { account, time }) : t("queue.borrow.no_toast", { paused }) }),
    );
    setBusy(null);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.borrow.label")}
      data-queue-line="borrow"
      pill={<Pill tone="warn">{t("queue.borrow.label")}</Pill>}
      title={<>{t("queue.borrow", { account, work, paused, time })}</>}
      meta={sub}
      primary={
        <>
        <Button size="sm" variant="primary" data-key="primary" loading={busy === "yes"} disabled={busy !== null} aria-label={t("queue.borrow.yes_named", { account, work })} onClick={() => void answer(true)}>
          {t("queue.borrow.yes")}
        </Button>
        <Button size="sm" variant="secondary" loading={busy === "no"} disabled={busy !== null} onClick={() => void answer(false)}>
          {t("queue.borrow.no")}
        </Button>
              </>
      }
    />
  );
}

/** A key or sign-in that stops working on a known day, or already has: what to renew and by when, every place the same
 * credential is used, and the one button that starts renewing it. The line is gone once the new end date is set or the
 * sign-in is made again. */
function CredentialLine(props: { line: Line; onOpenAiAccounts: () => void }) {
  const { t } = useWords();
  const { line } = props;
  const [first = "", ...others] = line.places ?? [];
  const signIn = line.credential_kind === "sign_in";
  const past = (line.waiting_days ?? 0) < 0;
  const date = line.due ? day(line.due) : "";
  const flow = useSignInWindow(line.credential_name ?? "");
  const { start, busy } = flow;
  const text = t(`queue.credential.${signIn ? "sign_in" : "account"}.${past ? "past" : "soon"}`, { thing: first, date });
  const label = t(signIn ? "queue.credential.sign_in_label" : "queue.credential.label");
  const also = signIn ? t(`queue.credential.sign_in.also.${past ? "past" : "soon"}`, { date }) : t("queue.credential.also");
  return (
    <HeldRow
      as="section"
      aria-label={label}
      data-queue-line="credential"
      pill={<Pill tone="warn">{label}</Pill>}
      title={text}
      primary={
        <>
        {signIn ? (
          <Button size="sm" variant="primary" data-key="primary" loading={busy} onClick={() => void start(line.credential_account ?? undefined)}>
            {t("queue.credential.sign_in")}
          </Button>
        ) : (
          <Button size="sm" variant="primary" data-key="primary" onClick={props.onOpenAiAccounts}>
            {t("queue.credential.open")}
          </Button>
        )}
              </>
      }
    >
        {others.length > 0 ? (
          <>
            <p className="hint">{also}</p>
            <ul className={styles.places}>
              {others.map((place) => (
                <li key={place}>{place}</li>
              ))}
            </ul>
          </>
        ) : (
          <p className="hint">{t("queue.credential.only")}</p>
        )}
        <SignInWaiting flow={flow} label={first} problem />
          </HeldRow>
  );
}

function OfflineLine(props: { line: Line }) {
  const { t, tn } = useWords();
  const { line } = props;
  const label = tn("queue.offline", line.count, { time: line.waiting_since ? wallWhen(line.waiting_since) : "" });
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.offline.label")}
      data-queue-line="offline"
      pill={<Pill tone="warn">{t("queue.offline.label")}</Pill>}
      title={label}
      meta={t("queue.offline.sub")}
    />
  );
}

function HandoverLine(props: { line: Line; onOpen: () => void }) {
  const { t } = useWords();
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  const restart = useRestart();
  const state = props.line.state ?? "diverged";
  const computer = props.line.text ?? "";
  const text =
    state === "chosen"
      ? t("queue.handover.chosen")
      : state === "newer"
        ? computer
          ? t("queue.handover.newer", { computer })
          : t("queue.handover.newer_unknown")
      : state === "unreadable"
        ? t("queue.handover.unreadable")
      : state === "taken"
        ? t("queue.handover.taken")
        : state === "elsewhere"
        ? computer
          ? t("queue.handover.elsewhere", { computer })
          : t("queue.handover.elsewhere_unknown")
        : t("queue.handover.diverged");
  // Once a copy is chosen, or a newer one has come, the one thing left is the restart, and only the person's click restarts.
  const canRestart = (state === "chosen" || state === "newer") && !!status.data?.can_restart;
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.handover.label")}
      data-queue-line="handover"
      pill={<Pill tone="warn">{t("queue.handover.label")}</Pill>}
      title={text}
      // A history that can't be read keeps the refusal's own words on the line: the line's text is those words.
      meta={[...(state === "unreadable" && computer ? [computer] : []), t(`queue.handover.${state}_sub`), ...awaiting(props.line, t)].join(" · ")}
      primary={
        <>
        {canRestart && (
          <Button size="sm" variant="primary" data-key="primary" disabled={restart.busy || restart.waiting} onClick={() => void restart.now()}>
            {t("restart.now")}
          </Button>
        )}
        <Button size="sm" variant={canRestart ? "secondary" : "primary"} data-key={canRestart ? undefined : "primary"} onClick={props.onOpen}>
          {t(`queue.handover.open_${state}`)}
        </Button>
              </>
      }
    />
  );
}

/** A backup account that hasn't passed its check for the work it would stand in for: Check now runs that test, and the
 * line is gone once it passes. */
function AccountCheckLine(props: { line: Line }) {
  const { t, has } = useWords();
  const act = useAct();
  const nameOf = useAccountNames();
  const [checking, setChecking] = useState(false);
  const { line } = props;
  const accountId = line.account ?? "";
  const account = nameOf(accountId);
  const work = t(has(`queue.account_check.work.${line.tier}`) ? `queue.account_check.work.${line.tier}` : "queue.account_check.work.other");
  const run = async () => {
    setChecking(true);
    await act(
      () => api.testAccount(accountId, line.tier ?? undefined, line.model ?? undefined),
      (results) => {
        const bad = results.find((r) => !r.ok);
        return { message: bad ? t("queue.account_check.not_passed", { account, detail: bad.detail }) : t("queue.account_check.passed", { account, work }) };
      },
      undefined,
      NO_RECORD_ACTS.checkAccount,
    );
    setChecking(false);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.account_check.label")}
      data-queue-line="account_check"
      pill={<Pill tone="warn">{t("queue.account_check.label")}</Pill>}
      title={<>{t("queue.account_check", { account, work })}</>}
      meta={t(line.check_failed ? "queue.account_check.sub_failed" : "queue.account_check.sub")}
      primary={
        <>
        <Button size="sm" variant="primary" data-key="primary" loading={checking} aria-label={t("queue.account_check.run_named", { account, work })} onClick={() => void run()}>
          {t("queue.account_check.run")}
        </Button>
              </>
      }
    />
  );
}

/** A switch of a kind of work's account or model whose check found problems, or couldn't finish: what didn't come out
 * right, and the two ways forward. Switch back puts the earlier choice back at once, with Undo; Keep it leaves the
 * switch. The line is gone once either is chosen. */
function SwitchFailedLine(props: { line: Line }) {
  const { t, tn, has } = useWords();
  const act = useAct();
  const actSaved = useActSaved();
  const fingerprint = useFreshFingerprint();
  const [busy, setBusy] = useState<"back" | "keep" | null>(null);
  const nameOf = useAccountNames();
  const { line } = props;
  const tier = line.tier ?? "";
  const account = nameOf(line.account ?? "");
  const previous = nameOf(line.text ?? "");
  const work = t(has(`queue.switch_failed.work.${tier}`) ? `queue.switch_failed.work.${tier}` : "queue.switch_failed.work.other");
  const names = line.names ?? [];
  const back = async () => {
    setBusy("back");
    await actSaved(
      async () => inOrder(async () => api.switchBack(tier, await fingerprint())),
      (saved) => saved,
      () => ({ message: t("queue.switch_failed.back_toast", { work, previous }) }),
    );
    setBusy(null);
  };
  const keep = async () => {
    setBusy("keep");
    await act(
      () => api.keepSwitch(tier),
      () => ({ message: t("queue.switch_failed.keep_toast", { account, work }) }),
    );
    setBusy(null);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.switch_failed.label")}
      data-queue-line="switch_failed"
      pill={<Pill tone="warn">{t("queue.switch_failed.label")}</Pill>}
      title={<>{t("queue.switch_failed", { account, work })}</>}
      meta={[line.check_failed ? t("queue.switch_failed.sub_unfinished") : tn("queue.switch_failed.sub", line.count), line.waiting].filter(Boolean).join(" ")}
      primary={
        <>
        <Button size="sm" variant="primary" data-key="primary" loading={busy === "back"} disabled={busy !== null} aria-label={t("queue.switch_failed.back_named", { work, previous })} onClick={() => void back()}>
          {t("queue.switch_failed.back")}
        </Button>
        <Button size="sm" variant="secondary" loading={busy === "keep"} disabled={busy !== null} aria-label={t("queue.switch_failed.keep_named", { account, work })} onClick={() => void keep()}>
          {t("queue.switch_failed.keep")}
        </Button>
              </>
      }
    >
        {names.length > 0 && (
          <ul className={styles.places}>
            {names.map((name) => (
              <li key={name}>{name}</li>
            ))}
          </ul>
        )}
          </HeldRow>
  );
}

/** An agent account whose sign-in changed (keep the new one, or sign in again), or whose sign-in isn't set for the level of
 * the work waiting on it (open the account). Work above open material waits until the person answers. */
function IdentityLine(props: { line: Line; onOpenAiAccounts: () => void }) {
  const { t, tn } = useWords();
  const act = useAct();
  const [busy, setBusy] = useState(false);
  const nameOf = useAccountNames();
  const { line } = props;
  const account = nameOf(line.account ?? "");
  const identity = line.text ?? "";
  if (line.state === "level") {
    const levels = (line.names ?? []).map((level) => t(`changes.level.${level}`)).join(", ");
    return (
      <HeldRow
        as="section"
        aria-label={t("queue.identity.label")}
        data-queue-line="identity"
        pill={<Pill tone="warn">{t("queue.identity.label")}</Pill>}
        title={<>{t(identity ? "queue.identity.level" : "queue.identity.level_unknown", { account, identity, levels })}</>}
        meta={tn("queue.identity.level.sub", line.count)}
        primary={
          <>
          <Button size="sm" variant="primary" data-key="primary" aria-label={t("queue.identity.open_named", { account })} onClick={props.onOpenAiAccounts}>
            {t("queue.identity.open")}
          </Button>
                  </>
        }
      />
    );
  }
  const keep = async () => {
    setBusy(true);
    await act(
      () => api.keepIdentity(line.account ?? ""),
      () => ({ message: t("queue.identity.keep_toast", { account, identity }) }),
    );
    setBusy(false);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.identity.label")}
      data-queue-line="identity"
      pill={<Pill tone="warn">{t("queue.identity.label")}</Pill>}
      title={<>{t("queue.identity", { account, identity })}</>}
      meta={t("queue.identity.sub")}
      primary={
        <>
        <Button size="sm" variant="primary" data-key="primary" disabled={busy} aria-label={t("queue.identity.sign_in_named", { account })} onClick={props.onOpenAiAccounts}>
          {t("queue.identity.sign_in")}
        </Button>
        <Button size="sm" variant="secondary" loading={busy} disabled={busy} aria-label={t("queue.identity.keep_named", { account, identity })} onClick={() => void keep()}>
          {t("queue.identity.keep")}
        </Button>
              </>
      }
    />
  );
}

/** An account the person said Not now about reading their work mail and notes: one line with Allow, which gives the yes as one
 * settings change with Undo. Allow changes what the account may read, not the assistant's output, so it has no signal. */
function WorkAccessLine(props: { line: Line }) {
  const { t } = useWords();
  const actSaved = useActSaved();
  const fingerprint = useFreshFingerprint();
  const [busy, setBusy] = useState(false);
  const nameOf = useAccountNames();
  const account = nameOf(props.line.account ?? "");
  const allow = async () => {
    setBusy(true);
    await actSaved(
      async () => inOrder(async () => api.allowWork(props.line.account ?? "", await fingerprint())),
      (saved) => saved,
      () => ({ message: t("queue.work_access.toast", { account }) }),
    );
    setBusy(false);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.work_access.label")}
      data-queue-line="work_access"
      pill={<Pill tone="neutral">{t("queue.work_access.label")}</Pill>}
      title={<>{t("queue.work_access", { account })}</>}
      meta={t("queue.work_access.sub")}
      primary={
        <>
        <Button size="sm" variant="primary" data-key="primary" loading={busy} disabled={busy} aria-label={t("queue.work_access.allow_named", { account })} onClick={() => void allow()}>
          {t("queue.work_access.allow")}
        </Button>
              </>
      }
    />
  );
}

/** The days when an account's service charged well above the app's own figure. Open shows the comparison in Settings; Not now
 * is remembered for exactly those days, so a new day in the gap brings the line back. */
function CostGapLine(props: { line: Line; onOpen: () => void }) {
  const { t, tn } = useWords();
  const act = useAct();
  const money = useMoney();
  const nameOf = useAccountNames();
  const { line } = props;
  const account = nameOf(line.account ?? "");
  const notNow = () =>
    void act(
      () => api.aiCostsNotNow(line.account ?? ""),
      () => ({ message: t("queue.cost_gap.put_off", { account }) }),
    );
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.cost_gap.label")}
      data-queue-line="cost_gap"
      pill={<Pill tone="warn">{t("queue.cost_gap.label")}</Pill>}
      title={t("queue.cost_gap", { account })}
      meta={tn("queue.cost_gap.sub", line.count, { charged: money(line.provider_usd ?? 0), worked_out: money(line.app_usd ?? 0), app: t("app.name") })}
      primary={
        <Button size="sm" variant="primary" data-key="primary" aria-label={t("queue.cost_gap.open_named", { account })} onClick={props.onOpen}>
          {t("queue.cost_gap.open")}
        </Button>
      }
      menu={
        <MenuButton
          groups={[{ id: "cost-gap", entries: [{ id: "not-now", label: t("queue.cost_gap.not_now"), note: t("queue.cost_gap.not_now_note"), run: notNow }] }]}
          trigger={<IconButton icon="more" size="sm" label={t("menu.more", { what: t("queue.cost_gap.what") })} tooltip={false} />}
        />
      }
    />
  );
}

/** An account's report of what its service charged that failed three reads in a row: why, and what to do. */
function CostReadFailedLine(props: { line: Line; onOpen: () => void }) {
  const { t, has } = useWords();
  const nameOf = useAccountNames();
  const { line } = props;
  const account = nameOf(line.account ?? "");
  const key = `queue.cost_read_failed.sub.${line.state ?? "other"}`;
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.cost_read_failed.label")}
      data-queue-line="cost_read_failed"
      pill={<Pill tone="warn">{t("queue.cost_read_failed.label")}</Pill>}
      title={t("queue.cost_read_failed", { account })}
      meta={t(has(key) ? key : "queue.cost_read_failed.sub.other")}
      primary={
        <Button size="sm" variant="primary" data-key="primary" aria-label={t("queue.cost_read_failed.open_named", { account })} onClick={props.onOpen}>
          {t("queue.cost_read_failed.open")}
        </Button>
      }
    />
  );
}

/** A connected mailbox that reads no sent folder: the one button opens where the mailbox's folders are chosen, and the
 * menu ends the line for good. The line goes by itself once a sent folder is read. */
function SentFolderLine(props: { line: Line; onOpen?: () => void }) {
  const { t, tn } = useWords();
  const act = useAct();
  const { line } = props;
  const sources = line.count > 1 && (line.sources ?? []).length ? line.sources ?? [] : [line.source ?? ""];
  const many = sources.length > 1;
  const names = line.names ?? [];
  const account = many ? (names[0] ?? "") : (line.subject ?? "");
  const dismiss = () =>
    void act(
      () => api.dismissSentFolder(sources),
      () => ({
        message: many ? t("queue.sent_folder.dismissed_all") : t("queue.sent_folder.dismissed", { account }),
        undo: () => undone(api.dismissSentFolderUndo(sources)),
      }),
    );
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.sent_folder.label")}
      data-queue-line="sent_folder"
      pill={<Pill tone="neutral">{t("queue.sent_folder.label")}</Pill>}
      title={many ? tn("queue.sent_folder.many", sources.length) : t("queue.sent_folder", { account })}
      meta={many ? t("queue.sent_folder.many_sub", { names: names.join(", ") }) : t("queue.sent_folder.sub")}
      primary={
        props.onOpen && (
          <Button size="sm" variant="primary" data-key="primary" aria-label={t("queue.sent_folder.open_named", { account })} onClick={props.onOpen}>
            {t("queue.sent_folder.open")}
          </Button>
        )
      }
      menu={
        <MenuButton
          groups={[{ id: "sent-folder", entries: [{ id: "dismiss", label: many ? t("queue.sent_folder.dismiss_all") : t("queue.sent_folder.dismiss"), note: t("queue.sent_folder.dismiss_note"), run: dismiss }] }]}
          trigger={<IconButton icon="more" size="sm" label={t("menu.more", { what: t("queue.sent_folder.what") })} tooltip={false} />}
        />
      }
    />
  );
}

/** A folder made under the product's earlier name, offered a rename once. Rename is the person's own change (the backup
 * folder is renamed at once, the workspace folder the next time the app starts); Keep ends the offer for good. */
function FolderRenameLine(props: { line: Line }) {
  const { t } = useWords();
  const act = useAct();
  const afterSave = useAfterSave();
  const fingerprint = useFreshFingerprint();
  const [busy, setBusy] = useState(false);
  const { line } = props;
  const which = line.state ?? "";
  const old = line.subject ?? "";
  const next = line.text ?? "";
  const app = t("app.name");
  const rename = async () => {
    setBusy(true);
    const done = await act(
      async () => inOrder(async () => api.renameFolder(which, await fingerprint())),
      () => (which === "workspace" ? { message: t("queue.folder_rename.renamed_later", { new: next, app }), undo: () => undone(api.renameFolderUndo()) } : { message: t("queue.folder_rename.renamed", { new: next }) }),
    );
    if (done?.saved) await afterSave(done.saved, { message: t("queue.folder_rename.renamed", { new: next }), quiet: true });
    setBusy(false);
  };
  const keep = () =>
    void act(
      () => api.keepFolderName(which),
      () => ({ message: t("queue.folder_rename.kept", { old }), undo: () => undone(api.keepFolderNameUndo(which)) }),
    );
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.folder_rename.label")}
      data-queue-line="folder_rename"
      pill={<Pill tone="neutral">{t("queue.folder_rename.label")}</Pill>}
      title={t("queue.folder_rename", { old, new: next })}
      meta={t(which === "workspace" ? "queue.folder_rename.workspace.sub" : "queue.folder_rename.backups.sub", { app })}
      primary={
        <>
          <Button size="sm" variant="primary" data-key="primary" loading={busy} disabled={busy} aria-label={t("queue.folder_rename.rename_named", { old, new: next })} onClick={() => void rename()}>
            {t("queue.folder_rename.rename")}
          </Button>
          <Button size="sm" variant="secondary" disabled={busy} aria-label={t("queue.folder_rename.keep_named", { old })} onClick={keep}>
            {t("queue.folder_rename.keep")}
          </Button>
        </>
      }
    />
  );
}

/** A newer version of the app is ready: its date, up to five lines of what changed, and three choices (Update and restart,
 * Later, and Everything that changed, which opens the release's page in the person's own browser). Later hides that
 * version until a newer one comes. */
function UpdateLine(props: { line: Line }) {
  const { t } = useWords();
  const act = useAct();
  const [busy, setBusy] = useState<"install" | "later" | null>(null);
  const { line } = props;
  const version = line.subject ?? "";
  const app = t("app.name");
  const page = line.text ?? "";
  const domain = page ? domainOf(page) : null;
  const when = line.at ? day(line.at) : "";
  // A copy that isn't the installed app can't update itself: it points to the page and offers Later.
  const canInstall = line.state !== "manual";
  const install = async () => {
    setBusy("install");
    await act(() => api.updateInstall(version));
    setBusy(null);
  };
  const later = async () => {
    setBusy("later");
    await act(
      () => api.updateLater(version),
      () => ({ message: t("queue.update.later_toast", { version }), undo: () => undone(api.updateLaterUndo(version)) }),
    );
    setBusy(null);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.update.label")}
      data-queue-line="update"
      pill={<Pill tone="neutral">{t("queue.update.label")}</Pill>}
      title={t("queue.update", { app, version })}
      metaLines={[when ? t("queue.update.sub", { when }) : null, line.reason === "other_key" ? t("queue.update.other_key", { app }) : line.reason === "early" ? t("queue.update.early") : null, ...(line.names ?? []).slice(0, 5)]}
      primary={
        <>
          {canInstall ? (
            <Button size="sm" variant="primary" data-key="primary" loading={busy === "install"} disabled={busy !== null} aria-label={t("queue.update.install_named", { app, version })} onClick={() => void install()}>
              {t("queue.update.install")}
            </Button>
          ) : null}
          <Button size="sm" variant={canInstall ? "secondary" : "primary"} loading={busy === "later"} disabled={busy !== null} aria-label={t("queue.update.later_named", { version })} onClick={() => void later()}>
            {t("queue.update.later")}
          </Button>
          {domain ? (
            <ButtonLink size="sm" variant="quiet" href={page} target="_blank" rel="noopener noreferrer" aria-label={`${t("queue.update.changes_named", { version })}, ${t("queue.update.opens", { domain })}`}>
              {t("queue.update.changes")} <Icon name="external" size={14} />
            </ButtonLink>
          ) : null}
        </>
      }
    />
  );
}

/** The app was updated: the version it is now and up to five lines of what changed, until the person has seen it (Got it). What's new
 * opens the page of its highlights; a version with none has the web page of everything that changed instead. */
function UpdatedLine(props: { line: Line }) {
  const { t } = useWords();
  const act = useAct();
  const [busy, setBusy] = useState(false);
  const { line } = props;
  const version = line.subject ?? "";
  const page = line.text ?? "";
  const domain = page ? domainOf(page) : null;
  const seen = async () => {
    setBusy(true);
    await act(() => api.updateSeen(), undefined, undefined, NO_RECORD_ACTS.sawWhatsNew);
    setBusy(false);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.updated.label")}
      data-queue-line="updated"
      pill={<Pill tone="neutral">{t("queue.updated.label")}</Pill>}
      title={t("queue.updated", { version })}
      metaLines={(line.names ?? []).slice(0, 5)}
      primary={
        <>
          <Button size="sm" variant="primary" data-key="primary" loading={busy} disabled={busy} aria-label={t("queue.updated.seen_named", { version })} onClick={() => void seen()}>
            {t("queue.updated.seen")}
          </Button>
          {line.state === "highlights" ? (
            <Button size="sm" variant="quiet" aria-label={t("queue.updated.changes_named", { version })} onClick={requestWhatsNew}>
              {t("queue.updated.changes")}
            </Button>
          ) : domain ? (
            <ButtonLink size="sm" variant="quiet" href={page} target="_blank" rel="noopener noreferrer" aria-label={`${t("queue.updated.changes_named", { version })}, ${t("queue.update.opens", { domain })}`}>
              {t("queue.updated.changes")} <Icon name="external" size={14} />
            </ButtonLink>
          ) : null}
        </>
      }
    />
  );
}

/** A kind of file that isn't being read: it says which and why. It has no button; it goes once a file of that kind reads
 * well. One file that couldn't be read for a cause of its own is a line about that file. */
function ExtractorLine(props: { line: Line }) {
  const { t, has } = useWords();
  const { line } = props;
  if (line.unread?.length) return <UnreadFileLine line={line} files={line.unread} />;
  const kind = line.file_kind ?? "";
  const named = has(`queue.extractor.kind.${kind}`) ? t(`queue.extractor.kind.${kind}`) : kind;
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.extractor.label")}
      data-queue-line="extractor"
      pill={<Pill tone="warn">{t("queue.extractor.label")}</Pill>}
      title={<>{t("queue.extractor", { kind: named, reason: line.text ?? "" })}</>}
      meta={t("queue.extractor.sub")}
    />
  );
}

/** A file that couldn't be read: its name and why, opened from here and put away with Undo; or, past the ones named, how
 * many more there are. */
function UnreadFileLine(props: { line: Line; files: string[] }) {
  const { t, tn } = useWords();
  const act = useAct();
  const { line, files } = props;
  const name = line.subject ?? "";
  const kept = line.file ? api.fileContent(line.file) : null;
  const putAway = () =>
    void act(
      () => api.putUnreadFilesAway(files),
      () => ({
        message: name ? t("queue.unread_file.put_away.done", { name }) : tn("queue.unread_file.put_away.done_more", files.length),
        undo: () => undone(api.putUnreadFilesBack(files)),
      }),
    );
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.extractor.label")}
      data-queue-line="extractor"
      pill={<Pill tone="warn">{t("queue.extractor.label")}</Pill>}
      title={<>{name ? t("queue.unread_file", { name, reason: line.text ?? "" }) : tn("queue.unread_file.more", line.count)}</>}
      meta={name ? t("queue.unread_file.sub") : t("queue.unread_file.more_sub")}
      primary={
        kept ? (
          <ButtonLink size="sm" variant="primary" data-key="primary" href={kept} onClick={openFile(kept, name, false)} aria-label={t("files.open_named", { name })}>
            {t("files.open")}
          </ButtonLink>
        ) : (
          <Button size="sm" variant="primary" data-key="primary" onClick={putAway} aria-label={name ? t("queue.unread_file.put_away.named", { name }) : undefined}>
            {t("queue.unread_file.put_away")}
          </Button>
        )
      }
      menu={
        kept ? (
          <MenuButton
            groups={[{ id: "unread-file", entries: [{ id: "put-away", label: t("queue.unread_file.put_away"), run: putAway }] }]}
            trigger={<IconButton icon="more" size="sm" label={t("menu.more", { what: name })} tooltip={false} />}
          />
        ) : undefined
      }
    />
  );
}

/** Background work that runs in the app itself, more slowly: it says so and what may fix it. It has no button; it goes
 * after a restart or when the settings change. */
function SlowWorkLine() {
  const { t } = useWords();
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.slow_work.label")}
      data-queue-line="slow_work"
      pill={<Pill tone="warn">{t("queue.slow_work.label")}</Pill>}
      title={t("queue.slow_work.title")}
      meta={t("queue.slow_work.sub")}
    />
  );
}

/** What the person can do about a fault that is the app's own: Report a problem opens the report form, where nothing goes
 * until Send, with words to start from; Not now sets the line aside. A report that goes takes the line away too. */
function ReportLine(props: { kind: "ended" | "failing_step"; label: string; title: string; meta: string; what: string; reportWords: string; notNowNote: string; seen: () => Promise<unknown> }) {
  const { t } = useWords();
  const act = useAct();
  const openReport = useOpenReport();
  const notNow = () => void act(props.seen, () => ({ message: t("queue.report.put_off") }));
  return (
    <HeldRow
      as="section"
      aria-label={props.label}
      data-queue-line={props.kind}
      pill={<Pill tone="warn">{props.label}</Pill>}
      title={props.title}
      meta={props.meta}
      primary={
        openReport ? (
          <Button size="sm" variant="primary" data-key="primary" onClick={() => openReport(props.reportWords)}>
            {t("queue.report.report")}
          </Button>
        ) : (
          <Button size="sm" variant="primary" data-key="primary" onClick={notNow}>
            {t("queue.report.not_now")}
          </Button>
        )
      }
      menu={
        openReport ? (
          <MenuButton
            groups={[{ id: props.kind, entries: [{ id: "not-now", label: t("queue.report.not_now"), note: props.notNowNote, run: notNow }] }]}
            trigger={<IconButton icon="more" size="sm" label={t("menu.more", { what: props.what })} tooltip={false} />}
          />
        ) : undefined
      }
    />
  );
}

/** The last run of the app ended and nothing asked it to: it crashed, was killed, or the power went, which can't be told
 * apart, so the words never say that it closed by itself. */
function EndedLine(props: { line: Line }) {
  const { t } = useWords();
  const time = props.line.waiting_since ? wallWhen(props.line.waiting_since) : "";
  return (
    <ReportLine
      kind="ended"
      label={t("queue.ended.label")}
      title={t("queue.ended.title")}
      meta={t(time ? "queue.ended.sub" : "queue.ended.sub_no_time", { time, build: props.line.subject ?? "" })}
      what={t("queue.ended.what")}
      reportWords={t("queue.ended.report_words")}
      notNowNote={t("queue.ended.not_now_note")}
      seen={() => api.endedSeen()}
    />
  );
}

/** Parts of the background work that keep failing while the rest goes on. A restart mends nothing, so none is offered. */
function FailingStepLine(props: { line: Line }) {
  const { t } = useWords();
  const parts = props.line.names ?? [];
  const what = parts.length > 1 ? t("queue.failing_step.several", { count: parts.length }) : t(FAILING_PART[parts[0] ?? ""] ?? "queue.failing_step.other");
  return (
    <ReportLine
      kind="failing_step"
      label={t("queue.failing_step.label")}
      title={t(parts.length > 1 ? "queue.failing_step.title_many" : "queue.failing_step.title", { what })}
      meta={t("queue.failing_step.sub", { time: props.line.waiting_since ? wallWhen(props.line.waiting_since) : "" })}
      what={what}
      reportWords={t(parts.length > 1 ? "queue.failing_step.report_words_many" : "queue.failing_step.report_words", { what })}
      notNowNote={t("queue.failing_step.not_now_note")}
      seen={() => api.failingSeen()}
    />
  );
}

/** The words for each part of the background work the person has a name for. */
const FAILING_PART: Record<string, string> = {
  backup: "queue.failing_step.backup",
  reading: "queue.failing_step.reading",
  synced_folder: "queue.failing_step.synced_folder",
  export: "queue.failing_step.export",
  notices: "queue.failing_step.notices",
  requests: "queue.failing_step.requests",
};

/** An add-on the app turned off while it runs because it kept failing, or a part of one it turned off: which and why, and
 * Start again, the person's own act, runs it again. One turned off as the app started is retried by the app replacing
 * itself in place, or after the restart the person chooses; the toast says which. The line goes once it runs. */
function AddonOffLine(props: { line: Line }) {
  const { t } = useWords();
  const act = useAct();
  const nameOf = useAddonName();
  const [busy, setBusy] = useState(false);
  const plugin = props.line.subject ?? "";
  const name = nameOf(plugin);
  const go = async () => {
    setBusy(true);
    await act(
      () => api.startAgainPack(plugin),
      (done) => ({
        message: t(done.running ? "queue.addon_off.started" : done.applying ? "queue.addon_off.applying" : "queue.addon_off.after_restart", { name }),
      }),
    );
    setBusy(false);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.addon_off.label")}
      data-queue-line="addon_off"
      pill={<Pill tone="warn">{t("queue.addon_off.label")}</Pill>}
      title={t("queue.addon_off.title", { name })}
      meta={t("queue.addon_off.sub", { reason: props.line.text ?? "" })}
      primary={
        <Button size="sm" variant="primary" data-key="primary" loading={busy} disabled={busy} aria-label={t("queue.addon_off.run_named", { name })} onClick={() => void go()}>
          {t("queue.addon_off.run")}
        </Button>
      }
    />
  );
}

/** A newer version of an add-on that is on, one line for the file it comes in: Update puts it in place (the app takes it in by
 * itself where it can, else after the restart the person chooses) and Not now hides that version until a newer one. */
function AddonUpdateLine(props: { line: Line }) {
  const { t } = useWords();
  const act = useAct();
  const restart = useRestart();
  const [busy, setBusy] = useState<"install" | "later" | null>(null);
  const { line } = props;
  const plugin = line.subject ?? "";
  const version = line.version ?? "";
  const name = listOf(line.names ?? [], t("addons.group.and"));
  const install = async () => {
    setBusy("install");
    const done = await act(
      () => api.installPack(plugin),
      (result) => ({ message: t(result.applying ? "restart.updating" : "addons.updated_note", { name, version }) }),
      undefined,
      { also: ["packs", "status", "today"] },
    );
    if (done?.applying) restart.begin(name, { id: plugin, version });
    setBusy(null);
  };
  const later = async () => {
    setBusy("later");
    await act(
      () => api.addonUpdateLater(plugin),
      () => ({ message: t("queue.addon_update.later_toast", { name, version }), undo: () => undone(api.addonUpdateLaterUndo(plugin)) }),
    );
    setBusy(null);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.addon_update.label")}
      data-queue-line="addon_update"
      pill={<Pill tone="neutral">{t("queue.addon_update.label")}</Pill>}
      title={t("queue.addon_update.title", { name })}
      meta={t("queue.addon_update.sub", { from: line.text ?? "", to: version })}
      primary={
        <>
          <Button size="sm" variant="primary" data-key="primary" loading={busy === "install"} disabled={busy !== null || restart.waiting} aria-label={t("addons.update_named", { name, version })} onClick={() => void install()}>
            {t(busy === "install" ? "addons.updating" : "addons.update_now")}
          </Button>
          <Button size="sm" loading={busy === "later"} disabled={busy !== null} aria-label={t("queue.addon_update.later_named", { name, version })} onClick={() => void later()}>
            {t("queue.addon_update.later")}
          </Button>
        </>
      }
    />
  );
}

/** Copies of a forgotten person that couldn't be deleted yet (another program holds them): what to do, and that the next
 * start tries again. Each person has their own line, told apart by when they were forgotten; it goes once theirs are gone. */
function ForgetUnfinishedLine(props: { line: Line }) {
  const { t, tn } = useWords();
  const since = props.line.waiting_since;
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.forget_unfinished.label")}
      data-queue-line="forget_unfinished"
      pill={<Pill tone="warn">{t("queue.forget_unfinished.label")}</Pill>}
      title={t("queue.forget_unfinished.title")}
      meta={[since && t("queue.forget_unfinished.since", { time: wallWhen(since) }), tn("queue.forget_unfinished.sub", props.line.count, {})]
        .filter(Boolean)
        .join(" ")}
    />
  );
}

/** A source that has failed for longer than its usual gap: what to do about it, since when it hasn't been read, and why;
 * one button, to the screen where it is signed in again or changed. It goes once the source is read again. */
function SourceUnreadLine(props: { line: Line; onOpen?: () => void }) {
  const { t, tn, has } = useWords();
  const { line } = props;
  const old = line.problem_kind === "old_data" && !!line.days_old;
  const kind = `queue.source_unread.${line.problem_kind ?? ""}`;
  const key = line.problem_kind && has(kind) ? kind : "queue.source_unread.other";
  const since = line.waiting_since ? whenWords(line.waiting_since, new Date(), t, true) : "";
  // The line never says an address, or part of one: an account's name is its connection's own wording, else its service.
  const watch = useQuery({ queryKey: ["watch"], queryFn: api.watchSources });
  const source = (watch.data ?? []).find((s) => s.id === line.source);
  const named = withoutAddress(line.subject ?? "", source?.account) || (source?.connector_label ?? "") || t("account_today.fallback");
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.source_unread.label")}
      data-queue-line="source_unread"
      state="warn"
      title={<>{old ? tn("queue.source_unread.old_data", line.days_old ?? 0, { label: named }) : t(key, { label: named, when: since })}</>}
      meta={<StateMark tone="warn">{t("queue.source_unread.label")}</StateMark>}
      primary={props.onOpen ? (
          <>
          <Button size="sm" variant="primary" data-key="primary" onClick={props.onOpen}>
            {t("queue.source_unread.open")}
          </Button>
          </>
        ) : undefined
      }
    >
        {line.text && <p className="hint">{line.text}</p>}
          </HeldRow>
  );
}

/** The learning runs for the corrections made before the assistant could learn from them, held together for one go: the
 * count and what they would cost together, and the one Go that starts them all. */
function CatchUpGoLine(props: { line: Line }) {
  const { t, tn } = useWords();
  const act = useAct();
  const goCost = useGoCost();
  const [busy, setBusy] = useState(false);
  const { line } = props;
  const text = t("go_cost.line", { what: tn("queue.catch_up_go.items", line.count), cost: goCost(line) });
  const go = async () => {
    setBusy(true);
    await act(api.catchUpGo, () => ({ message: t("queue.catch_up_go.started") }));
    setBusy(false);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.catch_up_go.label")}
      data-queue-line="catch_up_go"
      pill={<Pill tone="warn">{t("queue.catch_up_go.label")}</Pill>}
      title={text}
      meta={t("queue.catch_up_go.sub")}
      primary={
        <>
        <Button size="sm" variant="primary" data-key="primary" loading={busy} onClick={() => void go()}>
          {t("queue.catch_up_go.run")}
        </Button>
              </>
      }
    />
  );
}

/** A newly added source taken in quietly, held for one go: how many items (from how many days of mail, when it has mail),
 * what they would cost together (`useGoCost`), and the one Go that starts them all. */
function IntakeGoLine(props: { line: Line }) {
  const { t, tn } = useWords();
  const act = useAct();
  const goCost = useGoCost();
  const [busy, setBusy] = useState(false);
  const { line } = props;
  const source = line.subject ?? line.source ?? "";
  const text =
    line.days != null
      ? tn("queue.intake_go.mail", line.count, { source, since: tn("queue.intake_go.days", line.days) })
      : tn("queue.intake_go.items", line.count, { source });
  const sub = t("go_cost.then", { cost: line.more_coming ? t("go_cost.more", { cost: goCost(line) }) : goCost(line) });
  const go = async () => {
    setBusy(true);
    await act(
      () => api.intakeGo(line.source ?? ""),
      () => ({ message: t("queue.intake_go.started", { source }) }),
    );
    setBusy(false);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.intake_go.label")}
      data-queue-line="intake_go"
      pill={<Pill tone="warn">{t("queue.intake_go.label")}</Pill>}
      title={text}
      meta={sub}
      primary={
        <>
        <Button size="sm" variant="primary" data-key="primary" loading={busy} onClick={() => void go()}>
          {t("queue.intake_go.run")}
        </Button>
              </>
      }
    />
  );
}

/** A read of a source's older mail that stopped and ran out of tries: the one button reads the rest from where it stopped,
 * now. Nothing is hidden: what was taken in already is said. */
function OlderReadLine(props: { line: Line }) {
  const { t, tn } = useWords();
  const act = useAct();
  const [busy, setBusy] = useState(false);
  const { line } = props;
  const source = line.subject ?? line.source ?? "";
  const go = async () => {
    setBusy(true);
    await act(
      () => api.continueOlderRead(line.source ?? ""),
      () => ({ message: t("queue.older_read.started", { source }) }),
    );
    setBusy(false);
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.older_read.label")}
      data-queue-line="older_read"
      pill={<Pill tone="warn">{t("queue.older_read.label")}</Pill>}
      title={t("queue.older_read.title", { source })}
      meta={tn("queue.older_read.sub", line.count, {})}
      primary={
        <Button size="sm" variant="primary" data-key="primary" loading={busy} onClick={() => void go()}>
          {t("queue.older_read.run")}
        </Button>
      }
    />
  );
}

/** A source serving a copy older than one it served before: nothing is compared until it catches up. Says which copy and when the
 * newer one was seen; the one button uses this copy from now on (a recorded choice with Undo, which brings the old state back). */
function OlderCopyLine(props: { line: Line }) {
  const { t } = useWords();
  const act = useAct();
  const [busy, setBusy] = useState(false);
  const { line } = props;
  const source = line.subject ?? line.source ?? "";
  const use = async () => {
    setBusy(true);
    await act(
      () => api.acceptCopy(line.source ?? ""),
      (done) => ({ message: t("queue.source_older_copy.done", { source }), undo: () => api.undo(done.changeset) }),
    );
    setBusy(false);
  };
  const copy = line.at ? day(line.at) : "";
  const newer = line.waiting_since ? whenWords(line.waiting_since, new Date(), t) : "";
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.source_older_copy.label")}
      data-queue-line="source_older_copy"
      pill={<Pill tone="warn">{t("queue.source_older_copy.label")}</Pill>}
      title={t("queue.source_older_copy.title", { source, date: copy })}
      meta={newer ? t("queue.source_older_copy.sub", { when: newer }) : t("queue.source_older_copy.sub_unknown")}
      primary={
        <Button size="sm" variant="primary" data-key="primary" loading={busy} onClick={() => void use()}>
          {t("queue.source_older_copy.use")}
        </Button>
      }
    />
  );
}

/** A folder whose read lacked every file it held, or nearly all, or a calendar every event (`file_kind` is `event`): it kept what
 * it knew and asks, once. "They were removed" hands the removals in; "Wait for them to come back" keeps the hold and says no more. */
function FilesGoneLine(props: { line: Line }) {
  const { t, tn } = useWords();
  const act = useAct();
  const [busy, setBusy] = useState(false);
  const { line } = props;
  const source = line.subject ?? line.source ?? "";
  // A calendar's own words where it has them; the folder's words otherwise.
  const own = `queue.source_gone${line.file_kind === "event" ? ".event" : ""}`;
  const removed = async () => {
    setBusy(true);
    await act(
      () => api.confirmRemovals(line.source ?? ""),
      () => ({ message: t("queue.source_gone.removed_done", { source }) }),
    );
    setBusy(false);
  };
  const wait = () =>
    void act(
      () => api.waitForFiles(line.source ?? ""),
      () => ({ message: t(`${own}.waiting_done`, { source }) }),
    );
  return (
    <HeldRow
      as="section"
      aria-label={t(`${own}.label`)}
      data-queue-line="source_gone"
      pill={<Pill tone="warn">{t(`${own}.label`)}</Pill>}
      title={t("queue.source_gone.title", { source })}
      meta={tn(`${own}.sub`, line.count, {})}
      primary={
        <Button size="sm" variant="primary" data-key="primary" loading={busy} onClick={() => void removed()}>
          {t("queue.source_gone.removed")}
        </Button>
      }
      menu={
        <MenuButton
          groups={[{ id: "source-gone", entries: [{ id: "wait", label: t("queue.source_gone.wait"), note: t("queue.source_gone.wait_note"), run: wait }] }]}
          trigger={<IconButton icon="more" size="sm" label={t("menu.more", { what: t(`${own}.what`) })} tooltip={false} />}
        />
      }
    />
  );
}

/** Outward work asked in a note on no side: the one question of which side it is for, the person's own sides to pick from
 * by name. The pick drafts it on that side with the words already handed in; "Leave it" ends the line with nothing drafted. */
function SideNeededLine(props: { line: Line }) {
  const { t } = useWords();
  const act = useAct();
  const { line } = props;
  const request = line.request ?? "";
  const names = line.names ?? [];
  const sides = line.choices ?? [];
  const pick = (side: string | null) => {
    const name = side ? (names[sides.indexOf(side)] ?? side) : "";
    void act(
      () => api.pickSide(request, side),
      () => ({ message: side ? t("queue.side_needed.picked", { side: name }) : t("queue.side_needed.left") }),
    );
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.side_needed.label")}
      data-queue-line="side_needed"
      pill={<Pill tone="warn">{t("queue.side_needed.label")}</Pill>}
      title={t("queue.side_needed.title", { wants: line.text ?? "" })}
      meta={t("queue.side_needed.sub")}
      primary={
        <Select aria-label={t("queue.side_needed.pick")} value="" onChange={(e) => e.target.value && pick(e.target.value)}>
          <option value="">{t("queue.side_needed.pick")}</option>
          {sides.map((side, n) => (
            <option key={side} value={side}>
              {names[n] ?? side}
            </option>
          ))}
        </Select>
      }
      menu={
        <MenuButton
          groups={[{ id: "side-needed", entries: [{ id: "leave", label: t("queue.side_needed.leave"), note: t("queue.side_needed.leave_note"), run: () => pick(null) }] }]}
          trigger={<IconButton icon="more" size="sm" label={t("menu.more", { what: t("queue.side_needed.what") })} tooltip={false} />}
        />
      }
    />
  );
}

/** Someone on two or more sides whose role, organization, team or stance doesn't say which side it holds for: the one
 * question of which side, the sides they are on by name and "Every side". Until it is answered those details apply to
 * no side's work. */
function PersonSideLine(props: { line: Line }) {
  const { t } = useWords();
  const act = useAct();
  const { line } = props;
  const person = line.person ?? "";
  const names = line.names ?? [];
  const sides = line.choices ?? [];
  const pick = (side: string) => {
    const name = side === "all" ? t("queue.person_side.all") : (names[sides.indexOf(side)] ?? side);
    void act(
      () => api.personFactsSide(person, side),
      () => ({ message: t("queue.person_side.picked", { side: name }) }),
    );
  };
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.person_side.label")}
      data-queue-line="person_side"
      pill={<Pill tone="warn">{t("queue.person_side.label")}</Pill>}
      title={t("queue.person_side.title", { name: line.subject ?? "" })}
      meta={t("queue.person_side.sub")}
      primary={
        <Select aria-label={t("queue.person_side.pick")} value="" onChange={(e) => e.target.value && pick(e.target.value)}>
          <option value="">{t("queue.person_side.pick")}</option>
          {sides.map((side, n) => (
            <option key={side} value={side}>
              {names[n] ?? side}
            </option>
          ))}
          <option value="all">{t("queue.person_side.all")}</option>
        </Select>
      }
    />
  );
}

/** The standing rules given to runs and never shown applying: the line opens the review, and "Not now" puts it off for
 * its week without deciding anything. */
function RuleReviewLine(props: { line: Line; onOpen?: () => void; onOpenKnowledge?: () => void }) {
  const { t, tn } = useWords();
  const act = useAct();
  const { line } = props;
  const text = tn("queue.rule_review", line.count, { days: line.days ?? "" });
  // Not now puts the line off; it doesn't answer it, so it is in the menu with what it does, not a button beside the answer.
  const notNow = () =>
    void act(api.ruleReviewNotNow, (put) => ({
      message: t("queue.rule_review.not_now_done", { day: day(put.until) }),
      undo: () => undone(api.ruleReviewNotNowUndo(put.signal)),
    }));
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.rule_review.label")}
      data-queue-line="rule_review"
      pill={<Pill tone="neutral">{t("queue.rule_review.label")}</Pill>}
      title={text}
      meta={t("queue.rule_review.sub")}
      primary={
        props.onOpen && (
          <Button size="sm" variant="primary" data-key="primary" onClick={props.onOpen}>
            {t("queue.rule_review.open")}
          </Button>
        )
      }
      menu={
        <MenuButton
          groups={[
            {
              id: "rule-review",
              entries: [
                {
                  id: "not-now",
                  label: t("queue.rule_review.not_now"),
                  note: line.until ? t("queue.rule_review.not_now_back", { day: day(line.until) }) : undefined,
                  run: notNow,
                },
                ...(props.onOpenKnowledge ? [{ id: "knowledge", label: t("queue.rule_review.open_knowledge"), run: props.onOpenKnowledge }] : []),
              ],
            },
          ]}
          trigger={<IconButton icon="more" size="sm" label={t("menu.more", { what: t("queue.rule_review.label") })} tooltip={false} />}
        />
      }
    />
  );
}

/** A tier an add-on declared for its own work that the person hasn't mapped: its work uses the core's kind of work it
 * named meanwhile, which the line says. Nothing is chosen for the person; the one button opens where they choose. */
function PackTierLine(props: { line: Line; onOpen: () => void }) {
  const { t } = useWords();
  const tierName = useTierName();
  const { line } = props;
  return (
    <HeldRow
      as="section"
      aria-label={t("queue.pack_tier.label")}
      data-queue-line="pack_tier"
      pill={<Pill tone="neutral">{t("queue.pack_tier.label")}</Pill>}
      title={<>{t("queue.pack_tier", { subject: line.subject ?? "", fallback: tierName(line.text ?? "routine") })}</>}
      meta={t("queue.pack_tier.sub")}
      primary={
        <>
        <Button size="sm" variant="primary" data-key="primary" onClick={props.onOpen}>
          {t("queue.pack_tier.open")}
        </Button>
              </>
      }
    />
  );
}

/** Work with no AI account at all: it waits until one is added, so the line says so and offers the one step that fixes it. What the
 * person handed in meanwhile is counted on the line and listed under it, each with its first words, when, and Remove, so nothing
 * given to it is out of sight. */
function NoAccountLine(props: { line: Line; onAdd: () => void }) {
  const { t, tn } = useWords();
  const act = useAct();
  const waiting = useQuery({ queryKey: ["handin-waiting"], queryFn: api.handInsWaiting });
  const handed = waiting.data ?? [];
  const remove = (item: S["HandInWaitingView"]) =>
    void act(
      () => api.dismiss(item.request, item.version),
      (done) => ({ message: t("queue.no_account.handed_in.removed"), undo: () => undone(api.undismiss(item.request, done.version)) }),
      undefined,
      { key: item.request, kinds: ["request"] },
    );
  return (
    <HeldRow
      as="section"
      aria-label={t(props.line.group === "risk" ? "queue.no_account.stopped_label" : "queue.no_account.label")}
      data-queue-line="no_account"
      pill={<Pill tone={props.line.group === "risk" ? "danger" : "warn"}>{t(props.line.group === "risk" ? "queue.no_account.stopped_label" : "queue.no_account.label")}</Pill>}
      // An assistant that worked and then lost its account has stopped; one that never had an account is a gap in setup.
      title={t(props.line.group === "risk" ? "queue.no_account.stopped" : "queue.no_account")}
      meta={handed.length > 0 ? tn("queue.no_account.handed_in", handed.length) : t("queue.no_account.sub")}
      keepActions
      primary={
        <>
        <Button size="sm" variant="primary" data-key="primary" onClick={props.onAdd}>
          {t("queue.no_account.open")}
        </Button>
              </>
      }
    >
      {handed.length > 0 && (
        <ul className={styles.handedIn} aria-label={t("queue.no_account.handed_in.list")} data-handed-in-waiting="">
          {handed.map((item) => (
            <li key={item.request} className={styles.handedInRow} data-handed-in={item.request}>
              <span className={styles.handedInWords}>{item.words}</span>{" "}
              <span className={styles.handedInWhen}>{whenText(item.at)}</span>{" "}
              <Button size="sm" variant="quiet" onClick={() => remove(item)}>
                {t("queue.no_account.handed_in.remove")} <span className="sr">{item.words}</span>
              </Button>
            </li>
          ))}
        </ul>
      )}
    </HeldRow>
  );
}
