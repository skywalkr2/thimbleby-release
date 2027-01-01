// The status chip and its popover (design 7.1). The chip says the worst state in a word; the popover lists every state
// with its action: when the screen last updated and Refresh, the backup and Back up now, a restart waiting for the person's
// Restart now (the app never restarts on its own), the assistant when it can't do its work yet, and the spend near a limit.
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { DialogTrigger } from "react-aria-components";
import { RestartNotice, useRestart } from "../lib/restart";
import { useRestartWhat } from "../lib/restart-for";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { runBackup, useBackingUp } from "../lib/backup-now";
import { backupState, backupText, backupWord, backupSaid } from "../lib/backup";
import { time, whenText } from "../lib/dates";
import type { LiveState } from "../lib/live";
import type { PageStatus } from "../lib/page-status";
import { useTotal } from "../lib/money";
import { useIsNarrow } from "../lib/media";
import { useWords } from "../lib/wording";
import { Button, ButtonLink } from "../ui/Button";
import { HoldAction } from "../components/HoldAction";
import { Icon } from "../ui/Icon";
import { Popover } from "../ui/Popover";
import { Sheet } from "../ui/Sheet";
import { RowList } from "../ui/RowList";
import { StatusChip } from "../ui/StatusChip";
import { AccountRow } from "../components/AccountRow";
import { CoverageRows } from "../components/Coverage";
import { accountStates, accountsNeedingYou } from "../lib/connections";
import { olderKind } from "../lib/connection-cards";
import { olderWaiting, useCoverage } from "../lib/coverage";
import { revealOrKeep } from "../lib/reveal";
import { readinessOf } from "../lib/ai-ready";
import { wallWhen } from "../lib/dates";
import { settingsView, viewHref } from "../lib/views";
import { afterClose } from "../ui/afterClose";
import { phaseWords, standingEntries } from "../lib/olderRead";
import { listOf } from "../lib/packs";
import { useAlive } from "./AssistantLine";
import { RunFailed } from "./RunFailed";
import { useCheckConnections } from "../components/CameInCard";
import { anyReading } from "../lib/sources";
import { ASSISTANT_OWN, connectionState, readingState, toneOf, worstState, type StatusKind } from "./status";
import styles from "./StatusMenu.module.css";

type T = (key: string, vars?: Record<string, string | number>) => string;

/** The assistant's cost so far, with the limit it is near said in words; nothing until a run has cost something. */
function spendText(sp: S["SpendStatus"], t: T, total: (usd: number) => string): { text: string; near: boolean } | null {
  const estimated = (sp.equivalent_today_usd ?? 0) > 0 || (sp.equivalent_month_usd ?? 0) > 0;
  const estimate = { today: total(sp.equivalent_today_usd ?? 0), month: total(sp.equivalent_month_usd ?? 0) };
  // Subscription use is an estimate of what it would cost on a key: said as one, and never part of the counted totals.
  if (sp.today_usd <= 0 && sp.month_usd <= 0) return estimated ? { text: t("spend.equivalent", estimate), near: false } : null;
  const counted = estimated
    ? t("spend.equivalent_with_line", { line: t("spend.line", { today: total(sp.today_usd), month: total(sp.month_usd) }), ...estimate })
    : t("spend.line", { today: total(sp.today_usd), month: total(sp.month_usd) });
  // A call that got no answer counts its estimate: the line says how much of the totals that is.
  const today = (sp.maybe_today_usd ?? 0) >= 0.005;
  const maybe = (today ? sp.maybe_today_usd : sp.maybe_month_usd) ?? 0;
  // Under half a cent would read "$0.00 may have been charged", which says nothing.
  const line = maybe >= 0.005 ? t(today ? "spend.with_maybe_today" : "spend.with_maybe_month", { line: counted, maybe: total(maybe) }) : counted;
  if (!sp.warn) return { text: line, near: false };
  const hit = (state?: string) => state === "reached" || state === "exceeded";
  if (hit(sp.day_state) || hit(sp.month_state)) {
    const dayHit = hit(sp.day_state);
    const state = t(`spend.state_${dayHit ? sp.day_state : sp.month_state}`);
    const near = t(dayHit ? "spend.reached_day" : "spend.reached_month", {
      state,
      used: total(dayHit ? sp.today_usd : sp.month_usd),
      limit: total(dayHit ? sp.per_day_usd : sp.per_month_usd),
      time: wallWhen((dayHit ? sp.day_resets_at : sp.month_resets_at) ?? ""),
    });
    return { text: t("spend.with_near", { line, near }), near: true };
  }
  const both = sp.warn_today && sp.warn_month;
  const near = t(both ? "spend.near_both" : sp.warn_today ? "spend.near_day" : "spend.near_month", {
    used: total(sp.today_usd),
    limit: total(sp.per_day_usd),
    month_used: total(sp.month_usd),
    month_limit: total(sp.per_month_usd),
    ...(sp.warn_today ? {} : { used: total(sp.month_usd), limit: total(sp.per_month_usd) }),
  });
  return { text: t("spend.with_near", { line, near }), near: true };
}

/** Closes the popover, then runs an action that takes focus somewhere of its own. */
function leave(close: () => void, run: () => void) {
  close();
  afterClose(run);
}

const CHIP_WORD: Record<StatusKind, string> = {
  connecting: "live.connecting",
  checking: "status.chip_checking",
  opening: "status.chip_opening",
  refreshing: "status.chip_refreshing",
  refresh_failed: "status.chip_refresh_failed",
  offline: "live.offline",
  network: "status.chip_network",
  restart: "status.chip_restart",
  restarting: "status.chip_restarting",
  restart_failed: "status.chip_restart_failed",
  assistant_stopped: "status.chip_assistant_stopped",
  assistant_held: "status.chip_assistant_held",
  connection_failed: "status.chip_connection_failed",
  connection_signed_out: "status.chip_connection_signed_out",
  connection_retrying: "status.chip_connection_retrying",
  reading_waiting: "status.chip_reading_waiting",
  reading_choice: "status.chip_reading_choice",
  reading_behind: "status.chip_reading_behind",
  reading_older: "status.chip_reading_older",
  reading_gap: "status.chip_reading_gap",
  backup: "backup.word.failed",
  spend: "status.chip_spend",
  live: "status.chip_live",
};

/** A state's name with a dot, and in words when it needs a look (the dot's colour is never the only sign). */
function StateName(props: { name: string; warn?: boolean; /** The name already says the state ("Backup failed"). */ said?: boolean }) {
  const { t } = useWords();
  return (
    <p className={styles.name}>
      {props.name}
      {props.warn && !props.said && <span className={styles.needs}> · {t("status.needs_look")}</span>}
    </p>
  );
}

export function StatusMenu(props: {
  live: { state: LiveState; lastUpdate: Date | null; refresh: () => void; /** The person's own Refresh is out. */ refreshing?: boolean; /** The last refresh left a read failed. */ failed?: boolean };
  /** What the screen's own reads are doing (`usePageStatus`). */
  page?: PageStatus;
  demo: boolean;
  /** Opens the setup guide, at a step when one is named. */
  onOpenGuide: (step?: string) => void;
  /** A phone or a mid-width window: the header has no room for the assistant's own line, so the popover says its state. The popover also says it whenever the assistant has a problem, as the chip then carries it. */
  narrow?: boolean;
}) {
  const { t, tn } = useWords();
  const act = useAct();
  const phone = useIsNarrow();
  const [sheet, setSheet] = useState(false);
  const [fineOpen, setFineOpen] = useState(false);
  const restart = useRestart();
  const what = useRestartWhat();
  const total = useTotal();
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  const alive = useAlive();
  const found = useCoverage();
  // The accounts are read from the same sources as Connections and say the same thing there: each is listed once, whatever
  // number of its connections can't be read, and the chip counts the ones that need the person to sign in.
  const watch = useQuery({ queryKey: ["watch"], queryFn: api.watchSources });
  const accounts = accountStates(watch.data ?? [], (name, n) => t("sources.name.numbered", { name, n }));
  const needing = accountsNeedingYou(accounts);
  const assistant = alive && alive.tone !== "ok" && ASSISTANT_OWN.includes(alive.kind) ? alive.tone : undefined;
  const kind = worstState({ live: props.live.state, status: status.data, restartPhase: restart.phase, connections: connectionState(found), assistant, reading: readingState(found, status.data?.assistant.reading), page: props.page?.phase ?? null, refreshing: props.live.refreshing, refreshFailed: props.live.failed });
  const ai = status.data?.ai;
  // The assistant's own section below says an account that is missing or failing; the line above it would say the same twice.
  const accountSaid = !!ai && ai.state !== "ok" && (alive?.kind === "not_set_up" || alive?.kind === "failing" || alive?.kind === "stand_in" || alive?.kind === "untested");
  const assistantShown = !!alive && (props.narrow || assistant !== undefined) && !accountSaid;
  // Where the assistant's own line is not drawn (a narrow window), the chip says what it is doing while all is well, in place of "Live".
  const doing = props.narrow && kind === "live" ? (alive?.doing ?? null) : null;
  const backupWordNow = status.data ? backupWord(backupState(status.data.backup), t) : "";
  const older = found ? olderWaiting(found) : [];
  const chipWord = kind === "reading_choice" && olderKind(older.flatMap((a) => a.sources)) === "sent" ? "status.chip_reading_choice_sent" : CHIP_WORD[kind];
  const wordBase = doing ?? (kind === "opening" && props.page?.today ? t("status.chip_opening_today") : kind === "backup" ? backupWordNow : (kind === "connection_failed" || kind === "connection_signed_out") && needing.length > 0 ? tn("status.chip_accounts_need", needing.length) : t(chipWord));
  const b = status.data?.backup;
  const spend = status.data ? spendText(status.data.spend, t, total) : null;
  const wait = status.data?.network_wait;
  const restartShown = restart.phase !== "idle" || !!status.data?.restart_needed;
  // The one refresh control: it reads the screen again and, where a mail or calendar connection is read, checks those now too, so the
  // button says what it re-reads and there is no second "Check now" beside it.
  const check = useCheckConnections();
  const reads = anyReading(watch.data ?? []);
  const refreshAndCheck = () => {
    props.live.refresh();
    if (reads) void check.run();
  };
  const backupNow = () => void act(runBackup, (made) => backupSaid(made, t));
  const backingUp = useBackingUp();
  // One answer for the dot and the words beside it, so they never disagree.
  const updatesWarn = props.live.state === "offline" || !!props.live.failed;
  const refreshedAt = props.live.lastUpdate ? time(props.live.lastUpdate) : null;
  const updates = props.live.failed
    ? refreshedAt
      ? t("status.refresh_failed", { time: refreshedAt })
      : t("status.refresh_failed_never")
    : props.live.refreshing
      ? t("status.refreshing")
      : props.live.state === "live" && refreshedAt
        ? t("live.on", { time: refreshedAt })
        : t(`live.${props.live.state}`);
  const aiText =
    ai && ai.state !== "ok"
      ? ai.state === "failing"
        ? ai.detail
          ? t("ai.failing.what", { reason: ai.detail })
          : t("ai.failing.what_unknown")
        : t(`ai.${ai.state}.what`)
      : "";
  // What the reading of the person's sources is doing when something is held or partly read: the lines every screen says.
  const readingLines = standingEntries(status.data?.assistant.reading, t, (names) => listOf(names, t("walkthrough.mail.reads_join").trim()));
  // A source whose older mail is being read says how far it is; with nothing held the standing has no line of its own for it.
  const movingLines = (watch.data ?? []).flatMap((source) => {
    const phase = source.reading?.phase;
    if (!source.enabled || !source.reading || !["reading", "discovering", "queued"].includes(phase ?? "")) return [];
    const words = phaseWords(source.label, source.reading, t, tn);
    return words ? [words] : [];
  });
  // Older mail still being read is progress, not a fault: the reading line says how far it is, and the connections stay as they are.
  const connectionsWarn = ["connection_failed", "connection_signed_out", "connection_retrying", "reading_choice", "reading_older", "reading_gap"].includes(kind);
  // Mail that is held (for a restart, a choice, a limit) is a state that needs a look, so its dot and words agree.
  // Older mail held for a restart is said once, in the restart's own row, with its one button; the reading row keeps the rest.
  const restartReading = restartShown ? readingLines.find((line) => line.why === "restart") : undefined;
  const readingRest = restartShown ? readingLines.filter((line) => line.why !== "restart") : readingLines;
  const readingHeld = kind === "reading_waiting" || readingRest.some((line) => !!line.why);
  // With something to look at, what is fine is one line ("Mail and backups are fine") and its Details open the rows. With nothing
  // wrong every row is drawn as it is.
  // A backup kept only on this computer is not folded away as fine: it is the state Today asks the person to act on.
  const fineBackup = !!b && !b.needs_attention && b.configured;
  // With no AI account of the person's own, what is fetched isn't read: mail is not "fine", and its row says why, as Today's brief does.
  const unreadForAccount = !!found && readinessOf(ai) === "none";
  const fineConnections = !!found && !connectionsWarn && !kind.startsWith("reading_") && found.complete && !unreadForAccount;
  const fineSpend = !!spend && !spend.near;
  const problem = restartShown || (assistantShown && alive?.tone !== "ok") || readingHeld || (wait?.count ?? 0) > 0 || (!!ai && ai.state !== "ok") || (!!b && b.needs_attention) || (!!found && !fineConnections) || (!!spend && spend.near);
  const fineNames = [fineConnections ? t("status.fine.connections") : "", fineBackup ? t("status.fine.backup") : "", fineSpend ? t("status.fine.spend") : ""].filter(Boolean);
  const folded = problem && fineNames.length > 0 && !fineOpen;
  const fineLine = problem && fineNames.length > 0 ? listOf(fineNames) : "";
  // A restart that is waiting for older mail says so on the chip; any other says it applies changes.
  const word = kind === "restart" && doing === null ? t(restartReading ? "status.chip_restart_older" : "status.chip_restart") : wordBase;
  const body = (close: () => void) => (
    <>
      <div className={styles.scroll}>
          <ul className={styles.states}>
            {restartShown && (
              <li className={[styles.state, styles.warn].join(" ")} data-state="restart">
                <StateName name={t("status.restart")} warn />
                {restart.phase === "idle" ? (
                  <>
                    <p className={`${styles.text} ${styles.full}`}>{t(status.data?.can_restart ? "restart.needed" : "restart.needed_manual")}</p>
                    {what && (
                      <p className={styles.note} data-restart-for>
                        {what}
                      </p>
                    )}
                    {restartReading && <p className={styles.note}>{restartReading.words}</p>}
                    {status.data?.can_restart && (
                      <Button size="sm" disabled={restart.busy || restart.waiting} onClick={() => void restart.now()}>
                        {t("restart.now")}
                      </Button>
                    )}
                  </>
                ) : (
                  <div className={styles.full}>
                    <RestartNotice what={what} live={false} />
                  </div>
                )}
              </li>
            )}
            {assistantShown && alive && (
              <li className={[styles.state, alive.tone === "ok" ? "" : styles.warn].join(" ")} data-state="alive" data-tone={alive.tone}>
                <StateName name={t("alive.name")} warn={alive.tone !== "ok"} />
                <p className={`${styles.text} ${styles.full}`}>
                  <span className={styles.sayIcon}>
                    <Icon name={alive.icon} size={16} label={t(`alive.icon.${alive.tone}`)} />
                  </span>
                  <span>{alive.say}</span>
                </p>
                {alive.kind === "run_failed" && status.data && <RunFailed assistant={status.data.assistant} className={styles.note} onGo={close} />}
                {alive.kind === "stuck" && status.data?.can_restart && (
                  <Button size="sm" disabled={restart.busy || restart.waiting} onClick={() => void restart.now()}>
                    {t("restart.now")}
                  </Button>
                )}
              </li>
            )}
            {(readingRest.length > 0 || (readingLines.length === 0 && movingLines.length > 0)) && (
              <li className={[styles.state, readingHeld ? styles.warn : ""].join(" ")} data-state="reading">
                <StateName name={t("alive.reading")} warn={readingHeld} />
                {readingLines.length === 0 &&
                  movingLines.map((words) => (
                    <p key={words} className={`${styles.text} ${styles.full}`}>
                      {words}
                    </p>
                  ))}
                {readingRest.map(({ words, why, sources }) => (
                  <div key={words} className={styles.full}>
                    <p className={`${styles.text} ${styles.full}`}>{words}</p>
                    {/* The restart's own state above already offers Restart now. */}
                    {!(why === "restart" && restartShown) &&
                      sources.map((source) => <HoldAction key={source.id} why={why} source={source} onAct={close} />)}
                  </div>
                ))}
              </li>
            )}
            {wait && wait.count > 0 && (
              <li className={[styles.state, styles.warn].join(" ")} data-state="network">
                <StateName name={t("status.network")} warn />
                <p className={`${styles.text} ${styles.full}`}>
                  {tn("status.network_waiting", wait.count, { time: whenText(wait.since) })}
                </p>
                <p className={styles.note}>{t("status.network_todo")}</p>
              </li>
            )}
            {ai && ai.state !== "ok" && (
              <li className={[styles.state, styles.warn].join(" ")} data-state="assistant" data-ai-state={ai.state}>
                <StateName name={t("status.assistant")} warn />
                <p className={`${styles.text} ${styles.full}`}>{t(`ai.${ai.state}.title`)}</p>
                <p className={styles.note}>{aiText}</p>
                <p className={styles.note}>{t(`ai.${ai.state}.todo`)}</p>
                <Button size="sm" onClick={() => leave(close, () => props.onOpenGuide("ai"))}>
                  {t(ai.state === "not_set_up" || ai.state === "stand_in" ? "status.assistant_add" : "status.assistant_open")}
                </Button>
              </li>
            )}
            {b && !(folded && fineBackup) && (
              <li className={[styles.state, b.needs_attention ? styles.warn : ""].join(" ")} data-state="backup">
                <StateName name={b.needs_attention ? backupWord(backupState(b), t) : t("status.backup")} warn={b.needs_attention} said />
                <p className={styles.text}>{backupText(b, t)}</p>
                {b.configured ? (
                  <Button size="sm" loading={backingUp} aria-disabled={backingUp || undefined} onClick={backupNow}>
                    {t(backingUp ? "backup.running" : "backup.now")}
                  </Button>
                ) : (
                  <Button size="sm" onClick={() => leave(close, () => props.onOpenGuide("backup"))}>
                    {t("status.backup_set_up")}
                  </Button>
                )}
              </li>
            )}
            {found && !(folded && fineConnections) && (
              <li className={[styles.state, styles.wide, connectionsWarn || unreadForAccount ? styles.warn : ""].join(" ")} data-state="connections">
                <StateName name={t("status.connections")} warn={connectionsWarn || unreadForAccount} />
                {unreadForAccount && (
                  <p className={`${styles.text} ${styles.full}`} data-unread-no-account="">
                    {t("brief.sentence.gap_no_account")}
                  </p>
                )}
                <CoverageRows without={["unread"]} className={`${styles.full} ${styles.coverageRows}`} through={(go) => leave(close, go)} />
                {/* Where older mail waits for the person's choice, the way to that very choice stands right under the lines that say so: it
                    opens the account's card on Connections with the cursor on the list. */}
                {older.map((account) => (
                  <ButtonLink
                    key={account.key}
                    size="sm"
                    href={viewHref(settingsView("connections"))}
                    data-older-choose={account.key}
                    onClick={(event) => {
                      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                      leave(close, () => revealOrKeep("older_mail", account.key));
                    }}
                  >
                    {t(older.length > 1 ? "status.older_choose_named" : "status.older_choose", { account: account.name })}
                  </ButtonLink>
                ))}
                {!found.complete && (
                  <ButtonLink size="sm" href={viewHref(settingsView("connections"))} onClick={() => close()}>
                    {t("status.connections_open")}
                  </ButtonLink>
                )}
                {accounts.length > 0 && (
                  <RowList className={`${styles.full} ${styles.accounts}`} aria-label={t("account.list")} data-accounts="">
                    {[...needing, ...accounts.filter((a) => a.need === null)].map((account) => (
                      <AccountRow key={account.key} account={account} />
                    ))}
                  </RowList>
                )}
              </li>
            )}
            {spend && !(folded && fineSpend) && (
              <li className={[styles.state, spend.near ? styles.warn : ""].join(" ")} data-state="spend" data-spend>
                <StateName name={t("status.spend")} warn={spend.near} />
                <p className={`${styles.text} ${styles.full}`}>{spend.text}</p>
              </li>
            )}
            {fineLine && (
              <li className={styles.state} data-state="fine">
                <p className={styles.text}>{t("status.fine", { what: fineLine })}</p>
                <Button size="sm" variant="quiet" aria-expanded={fineOpen} onClick={() => setFineOpen((on) => !on)}>
                  {t(fineOpen ? "status.fine_hide" : "status.fine_details")}
                </Button>
              </li>
            )}
            {props.demo && (
              <li className={styles.state} data-state="demo">
                <p className={styles.name}>{t("madeup.region")}</p>
                <p className={`${styles.text} ${styles.full}`}>{t("madeup.text")}</p>
              </li>
            )}
          </ul>
      </div>
      <div className={[styles.state, updatesWarn ? styles.warn : ""].join(" ")} data-state="updates">
            <StateName name={t("status.updates")} warn={updatesWarn} />
            <p className={styles.text}>{updates}</p>
            <Button size="sm" icon="refresh" loading={!!props.live.refreshing || check.checking} onClick={refreshAndCheck} data-refresh="">
              {t(props.live.refreshing || check.checking ? "status.refreshing" : reads ? "status.refresh_reads" : "status.refresh")}
            </Button>
          </div>
    </>
  );
  const chip = (
    <StatusChip tone={toneOf(kind)} busy={doing !== null} aria-label={t("status.chip_named", { state: word })} data-status={kind} {...(phone ? { onPress: () => setSheet(true) } : {})}>
      {word}
    </StatusChip>
  );
  // On a phone the states are a sheet from the bottom edge, with a title and a Close that is easy to hit; elsewhere, a popover.
  if (phone) {
    return (
      <>
        {chip}
        {sheet && (
          <Sheet title={t("status.title")} onClose={() => setSheet(false)} className={styles.sheet}>
            {body(() => setSheet(false))}
          </Sheet>
        )}
      </>
    );
  }
  return (
    <DialogTrigger>
      {chip}
      <Popover label={t("status.title")} className={styles.dialog} scrim>
        {(close) => body(close)}
      </Popover>
    </DialogTrigger>
  );
}
