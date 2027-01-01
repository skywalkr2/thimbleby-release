// The header's line that says the assistant is alive (design 7.1): a dot and its name. The dot is the state; when work is
// held up or the assistant can't do its work the dot is an icon of another shape (amber or red), so the color is never
// alone, and the button's name says the state in words. Its popover says the last task and what is wrong, then today's
// runs by account, what waits for the assistant and the order the accounts are tried in. It sits beside the status chip,
// whose own states it reuses and does not repeat. While work runs the dot is a moving ring (still, with reduced motion)
// and the line says in words what is being done; the popover also lists work held until working hours and when it arrives.
import { useQuery } from "@tanstack/react-query";
import { Button as AriaButton, DialogTrigger } from "react-aria-components";
import { Popover } from "../ui/Popover";
import { useAccountNames } from "../lib/account-names";
import { api, type S } from "../lib/api";
import { accountHeldWords } from "../lib/ai-accounts";
import { noReset, wallWhen } from "../lib/dates";
import { standingEntries } from "../lib/olderRead";
import { listOf } from "../lib/packs";
import { useRestart } from "../lib/restart";
import { useWords } from "../lib/wording";
import { Button, ButtonLink } from "../ui/Button";
import { settingsView, viewHref } from "../lib/views";
import { HoldAction } from "../components/HoldAction";
import { Icon, type IconName } from "../ui/Icon";
import { afterClose } from "../ui/afterClose";
import { RunFailed } from "./RunFailed";
import { aliveState, type AliveKind, type AliveTone } from "./status";
import styles from "./AssistantLine.module.css";

const ICON: Record<AliveTone, IconName> = { ok: "check", warn: "alert", bad: "close" };

type Words = (key: string, vars?: Record<string, string | number>) => string;

/** What the assistant is doing now, in plain words from the wording sheet; null while nothing runs. */
export function workingWords(a: S["AssistantStatus"], t: Words, tn: (key: string, n: number, vars?: Record<string, string | number>) => string, has: (key: string) => boolean): string | null {
  if (!a.working_on) return null;
  const key = `alive.working.${a.working_on}`;
  const words = has(`${key}.other`) ? tn(key, a.working_count, { n: a.working_count }) : t(key);
  // Older mail counts its own waiting messages; any other work counts the rest, so older mail is never added to "new".
  const behind = a.working_on === "older" ? a.older_waiting : Math.max(0, a.queued - a.older_waiting);
  return behind > 0 ? `${words}${t("alive.working_join")}${tn("alive.working_behind", behind, { n: behind })}` : words;
}

/** Work held until working hours and when it arrives: one line, shown only while something is held. It reads when the
 * popover is open, so the status the header keeps live stays cheap. */
function HeldWork() {
  const { t, tn } = useWords();
  const held = useQuery({ queryKey: ["today", "held"], queryFn: api.todayHeld });
  if (!held.data || held.data.count === 0 || !held.data.until) return null;
  // With the lines on a named side, each side says what waits for its own hours.
  const named = (held.data.sides ?? []).some((group) => group.name);
  return (
    <li className={styles.section} data-section="held">
      <p className={styles.heading}>{t("alive.held")}</p>
      {named ? (
        (held.data.sides ?? []).map((group) => (
          <p key={group.side ?? "none"} className={styles.text}>
            {group.name
              ? tn("alive.held_side", group.count, { side: group.name, time: wallWhen(group.until) })
              : tn("alive.held_some", group.count, { time: wallWhen(group.until) })}
          </p>
        ))
      ) : (
        <p className={styles.text}>{tn("alive.held_some", held.data.count, { time: wallWhen(held.data.until) })}</p>
      )}
    </li>
  );
}

/** What the reading of the person's sources is doing when something is held or partly read: the same lines Today's notice,
 * setup and the account card say, from the one snapshot. Shown only then, and it is never counted as work waiting. */
function ReadingStanding(props: { reading: S["AssistantStatus"]["reading"] }) {
  const { t } = useWords();
  const lines = standingEntries(props.reading, t, (names) => listOf(names, t("walkthrough.mail.reads_join").trim()));
  if (lines.length === 0) return null;
  return (
    <li className={styles.section} data-section="reading">
      <p className={styles.heading}>{t("alive.reading")}</p>
      {lines.map(({ words, why, sources }) => (
        <div key={words}>
          <p className={styles.text}>{words}</p>
          {sources.map((source) => (
            <HoldAction key={source.id} why={why} source={source} />
          ))}
        </div>
      ))}
    </li>
  );
}

/** The words after the icon: the problem when there is one, otherwise when the assistant last ran. */
function sayText(kind: AliveKind, a: S["AssistantStatus"], t: (key: string, vars?: Record<string, string | number>) => string, nameOf: (id: string) => string, account?: string): string {
  const when = a.last_run_at ? wallWhen(a.last_run_at) : "";
  switch (kind) {
    case "fine":
      return a.last_run_at ? t("alive.last_run", { time: when }) : t("alive.no_runs");
    case "run_failed":
      return t("alive.say.run_failed", { time: when });
    case "carrying":
      return t("alive.say.carrying", { account: nameOf(account ?? "") });
    case "paused": {
      const first = a.paused[0];
      if (first.hold_cause) return accountHeldWords(t, first.hold_cause, nameOf(first.account)).held;
      if (noReset(first.until)) return t(first.subscription ? "alive.say.paused_plan" : "alive.say.paused_credit", { account: nameOf(first.account) });
      return t("alive.say.paused", { account: nameOf(first.account), time: wallWhen(first.until) });
    }
    case "stuck":
      return t("alive.say.stuck", { time: a.loop_stuck_since ? wallWhen(a.loop_stuck_since) : "" });
    case "loop_restarted":
      return t("alive.say.loop_restarted", { time: a.loop_restarted_at ? wallWhen(a.loop_restarted_at) : "" });
    default:
      return t(`alive.say.${kind}`);
  }
}

/** The assistant's alive state in words, for the line beside the status chip and for the chip's popover on a phone; null
 * until the status has answered. */
export function useAlive(): { kind: AliveKind; tone: AliveTone; say: string; icon: IconName; doing: string | null } | null {
  const { t, tn, has } = useWords();
  const restart = useRestart();
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  const nameOf = useAccountNames();
  if (!status.data) return null;
  const { kind, tone, account } = aliveState({ status: status.data, restartPhase: restart.phase });
  // What is being done now, while all is well: the words a narrow window's status chip says in place of "Live".
  // Working through a backup stays that sentence while the work runs.
  const doing = tone === "ok" && kind !== "carrying" ? workingWords(status.data.assistant, t, tn, has) : null;
  return { kind, tone, say: doing ?? sayText(kind, status.data.assistant, t, nameOf, account), icon: ICON[tone], doing };
}

export function AssistantLine(props: { onOpenGuide: (step?: string) => void }) {
  const { t, tn, has } = useWords();
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  const nameOf = useAccountNames();
  const alive = useAlive();
  const restart = useRestart();
  if (!status.data || !alive) return null;
  const a = status.data.assistant;
  const { kind, tone, say } = alive;
  const working = workingWords(a, t, tn, has);
  // Busy shows only while all is well: a problem keeps its own mark, and its words stay what the line says.
  const doing = alive.doing;
  const busy = doing !== null;
  const work = (tier: string) => (has(`welcome.ai.tier.${tier}`) ? t(`welcome.ai.tier.${tier}`) : tier);
  const toGuide = (close: () => void) => {
    close();
    afterClose(() => props.onOpenGuide("ai"));
  };
  return (
    <DialogTrigger>
      <AriaButton
        className={styles.line}
        data-tone={tone}
        data-alive={kind}
        data-busy={busy ? "" : undefined}
        data-line-slot=""
        aria-label={t("alive.line_named", { name: t("alive.name"), state: busy ? doing : t(`alive.icon.${tone}`) })}
      >
        {busy ? <span className={styles.working} data-working="" aria-hidden="true" /> : tone === "ok" ? <span className={styles.dot} data-indicator="" aria-hidden="true" /> : <Icon name={ICON[tone]} size={16} />}
        <span className={styles.name} title={t("alive.name")}>
          {t("alive.name")}
        </span>
        {busy && (
          <span className={styles.doing} data-doing="" title={doing}>
            {doing}
          </span>
        )}
      </AriaButton>
      <Popover label={t("alive.title")}>
        {(close) => (
            <ul className={styles.sections}>
              {tone !== "ok" && (
                <li className={[styles.section, styles.problem].join(" ")} data-section="problem" data-tone={tone}>
                  <p className={styles.heading}>{t("alive.name")}</p>
                  <p className={styles.text}>
                    <span className={styles.sayIcon}>
                      <Icon name={ICON[tone]} size={16} />
                    </span>
                    <span>{say}</span>
                  </p>
                  {kind === "stuck" && status.data.can_restart && (
                    <Button size="sm" variant="primary" disabled={restart.busy || restart.waiting} onClick={() => void restart.now()}>
                      {t("restart.now")}
                    </Button>
                  )}
                  {kind === "run_failed" && <RunFailed assistant={a} className={styles.text} onGo={close} />}
                  {(kind === "failing" || kind === "not_set_up" || kind === "stand_in" || kind === "untested") && (
                    <Button size="sm" onClick={() => toGuide(close)}>
                      {t(kind === "not_set_up" || kind === "stand_in" ? "status.assistant_add" : "status.assistant_open")}
                    </Button>
                  )}
                </li>
              )}
              {working && (
                <li className={styles.section} data-section="working">
                  <p className={styles.heading}>{t("alive.working")}</p>
                  <p className={styles.text}>{working}</p>
                </li>
              )}
              <li className={styles.section} data-section="last">
                <p className={styles.heading}>{t("alive.last")}</p>
                <p className={styles.text}>{a.last_run_at ? wallWhen(a.last_run_at) : t("alive.last_none")}</p>
              </li>
              <li className={styles.section} data-section="runs">
                <p className={styles.heading}>{t("alive.runs")}</p>
                {a.runs_today.length === 0 ? (
                  <p className={styles.text}>{t("alive.runs_none")}</p>
                ) : (
                  <ul className={styles.rows}>
                    {a.runs_today.filter((r) => r.count > 0).map((r) => (
                      <li key={r.account} className={styles.text}>
                        {tn("alive.runs_row", r.count, { account: nameOf(r.account), failed: r.failed ? t("alive.runs_failed", { failed: r.failed }) : "" })}
                      </li>
                    ))}
                  </ul>
                )}
              </li>
              <li className={styles.section} data-section="queue">
                <p className={styles.heading}>{t("alive.queue")}</p>
                <p className={styles.text}>
                  {a.queued > 0 && a.oldest_queued_since
                    ? tn("alive.queue_some", a.queued, { time: wallWhen(a.oldest_queued_since) })
                    : t("alive.queue_none")}
                </p>
              </li>
              <ReadingStanding reading={a.reading} />
              <HeldWork />
              <li className={styles.section} data-section="chains">
                <p className={styles.heading}>{t("alive.chains")}</p>
                {a.chains.length === 0 ? (
                  <p className={styles.text}>{t("alive.chain_none")}</p>
                ) : (
                  <ul className={styles.rows}>
                    {a.chains.map((c) => (
                      <li key={c.tier} className={styles.text}>
                        {t("alive.chain_row", { work: work(c.tier), accounts: c.accounts.length > 1 ? c.accounts.map(nameOf).join(t("alive.chain_join")) : t("alive.chain_no_backup") })}
                      </li>
                    ))}
                  </ul>
                )}
                {a.chains.some((c) => c.accounts.length <= 1) && (
                  <ButtonLink size="sm" data-chain-add-backup="" href={viewHref(settingsView("ai"))} onClick={() => close()}>
                    {t("alive.chain_add_backup")}
                  </ButtonLink>
                )}
                {a.paused.map((p) => (
                  <p key={p.account} className={styles.note}>
                    {p.hold_cause ? t("alive.account_held", accountHeldWords(t, p.hold_cause, nameOf(p.account))) : noReset(p.until) ? t(p.subscription ? "alive.paused_plan" : "alive.paused_credit", { account: nameOf(p.account) }) : t("alive.paused_until", { account: nameOf(p.account), time: wallWhen(p.until) })}
                  </p>
                ))}
              </li>
            </ul>
        )}
      </Popover>
    </DialogTrigger>
  );
}
