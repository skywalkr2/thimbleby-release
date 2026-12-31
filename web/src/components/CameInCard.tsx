// The Came in card of Today (design 7.7): one folded line that says how many messages came in today, or which mailbox couldn't be read.
// It opens in place on the latest three messages and See all; what is past them, the automatic mail with nothing for the person and what
// the last check found, comes with all of them. It is drawn when a message came in today, a mailbox couldn't be read, or found
// mail is still being read; a day with none of these has no line for it.
import { withoutAddress } from "../lib/calendar";
import { keepNumber } from "../lib/keep-number";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useState, useSyncExternalStore, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { listOf } from "../lib/packs";
import { addDays, clockDay, clockTime, momentOf, todayOn, wallWhen, weekday } from "../lib/dates";
import { useSetAside } from "../lib/set-aside";
import { useSideFilter, useSides } from "../lib/sides";
import { useRailRows } from "../lib/today";
import { recordView, viewHref } from "../lib/views";
import { senderShown } from "../lib/queue-words";
import { useWords } from "../lib/wording";
import { Skeleton } from "../ui/Skeleton";
import { Empty, Failed, MoreButton, RailPanel } from "./RailPanel";
import { SourceProblems, useNow, useSourceNames, useSourceState } from "./RailSources";
import { FailedSaveLine } from "../ui/NotSaved";
import { inYourMail } from "./mail-link";
import { RowMenu, type MenuAction } from "./RowMenu";
import { domainOf } from "./SafeText";
import { failedReads } from "../lib/sources";
import styles from "./CameInCard.module.css";

type T = ReturnType<typeof useWords>["t"];

/** One source a check couldn't read, as a sentence: its kind and label, and why for a failed one; then when it is tried again
 * and when it was last read, where known. */
function problemText(p: S["CheckProblem"], t: T): string {
  const base = p.kind === "failed" ? (p.why ? t("today.arrived.problem.failed", { source: p.source, why: p.why }) : t("today.arrived.problem.failed_plain", { source: p.source })) : t(`today.arrived.problem.${p.kind}`, { source: p.source });
  const tails = [p.until ? t("today.arrived.problem.next_try", { when: wallWhen(p.until) }) : "", p.last_read ? t("today.arrived.problem.last_read", { when: wallWhen(p.last_read) }) : ""];
  return [base.replace(/\.$/, ""), ...tails.filter(Boolean)].join(". ");
}

type Counts = { read: number; failed: number; offline: number; throttled: number; busy: number };

/** What a check says about the sources it did not read: each held source named with why and when (or, with no detail kept,
 * a count). Busy ones are counted apart. */
function heldParts(problems: S["CheckProblem"][], c: Counts, t: T, tn: ReturnType<typeof useWords>["tn"]): string[] {
  const parts: string[] = [];
  if (problems.length > 0) parts.push(...problems.map((p) => problemText(p, t)));
  else {
    if (c.failed > 0) parts.push(tn("today.arrived.check_failed", c.failed));
    if (c.offline > 0) parts.push(tn("today.arrived.check_offline", c.offline));
    if (c.throttled > 0) parts.push(tn("today.arrived.check_throttled", c.throttled));
  }
  if (c.busy > 0) parts.push(tn("today.arrived.check_busy", c.busy));
  return parts;
}

/** The opening of a check's result: the counts of what arrived; "Nothing new" only when a source was read; and, when no source
 * was read and some were held, that nothing could be checked, never an all-clear. */
function leadParts(c: Counts, arrived: string[], t: T): string[] {
  const held = c.failed + c.offline + c.throttled > 0;
  const noneRead = c.read === 0 && (held || c.busy > 0);
  if (arrived.length > 0) return arrived;
  if (!noneRead) return [t("today.arrived.check_none")];
  return held ? [t("today.arrived.check_cant")] : [];
}

/** What a check says in a toast: what arrived, then any source that couldn't be read or was already being read. Older
 * mail a first read found is said apart, never as new. */
export function checkedText(result: S["InboxCheckView"], t: T, tn: ReturnType<typeof useWords>["tn"]): string {
  const counts = { read: result.sources_read, failed: result.sources_failed, offline: result.sources_offline, throttled: result.sources_throttled, busy: result.sources_busy };
  const parts = leadParts(counts, result.new_items > 0 ? [tn("today.arrived.check_new", result.new_items)] : [], t);
  if (result.older_found > 0) parts.push(tn("today.arrived.last.older", result.older_found));
  parts.push(...heldParts(result.problems ?? [], counts, t, tn));
  return parts.join(". ") + (parts.length > 1 ? "." : "");
}

/** The kept result of the last check: when it ran and what it found, so it stays after the toast has gone. Found mail
 * that is still waiting for the assistant says so; finding it is never shown as the reading being done. A source that
 * couldn't be checked is named, never covered by "Nothing new". */
export function LastCheckLine(props: { check: S["LastCheckView"]; stillReading: boolean }) {
  const { t, tn } = useWords();
  const c = props.check;
  const found = leadParts(c, c.new > 0 ? [tn("today.arrived.last.new", c.new)] : [], t);
  if (c.changed > 0) found.push(tn("today.arrived.last.changed", c.changed));
  if (c.removed > 0) found.push(tn("today.arrived.last.removed", c.removed));
  if (c.older_found > 0) found.push(tn("today.arrived.last.older", c.older_found));
  const held = heldParts(c.problems ?? [], c, t, tn).map((p) => ` ${p.replace(/\.$/, "")}.`).join("");
  return (
    <p className="tb-meta" data-last-check="">
      {t("today.arrived.last.when", { when: wallWhen(c.at) })}: {found.join(", ")}.{held}
      {props.stillReading && <> {t("today.arrived.last.reading")}</>}
    </p>
  );
}

// Whether a check of every connection is out, held outside any one screen: the status menu starts it and Came in says it is running.
let checkingNow = false;
const checkListeners = new Set<() => void>();
const setCheckingNow = (on: boolean) => {
  checkingNow = on;
  checkListeners.forEach((l) => l());
};
function useCheckingNow(): boolean {
  return useSyncExternalStore(
    (l) => {
      checkListeners.add(l);
      return () => void checkListeners.delete(l);
    },
    () => checkingNow,
    () => false,
  );
}

/** Reads every source now and shows what arrived; it never replaces the sources' own schedule. The one control that does it is in the
 * status menu (beside the time of the last reading); Came in says when it last looked and while a check runs. */
export function useCheckConnections(): { checking: boolean; run: () => Promise<void> } {
  const { t, tn } = useWords();
  const act = useAct();
  const client = useQueryClient();
  const checking = useCheckingNow();
  const run = async () => {
    // A second press while a check runs does nothing.
    if (checkingNow) return;
    setCheckingNow(true);
    try {
      await act(
        async () => {
          const result = await api.checkArrived();
          // Show the new list at once, without waiting for it to be fetched again.
          const { items, total, mailboxes, left_out, set_aside, quiet } = result;
          client.setQueryData<S["InboxView"]>(["today", "arrived", "", "", ""], { items, total, mailboxes, left_out, set_aside, quiet });
          return result;
        },
        (result) => ({ message: checkedText(result, t, tn) }),
      );
      // The kept result and the reading's progress are the snapshot's: ask for it again.
      void client.invalidateQueries({ queryKey: ["today", "acquisition"] });
    } finally {
      setCheckingNow(false);
    }
  };
  return { checking, run };
}

/** The site an address writes from ("example.com"). */
const siteOf = (address: string | null | undefined): string | null => address?.split("@").pop()?.replace(/[>\s]+$/, "") || null;

/** The moment a day begins on the person's clock. */
const startOf = (day: string): string => (momentOf(`${day}T00:00`) ?? new Date(`${day}T00:00`)).toISOString();

/** What the folded line says is wrong, in place of its count: the one mailbox that couldn't be read by its name, or how many. */
function wrongText(failed: string[], stale: string[], loadFailed: boolean, { t, tn }: ReturnType<typeof useWords>): string {
  if (loadFailed) return t("today.arrived.folded.load_failed");
  if (failed.length > 1) return tn("today.arrived.folded.failed_many", failed.length);
  if (failed.length === 1) return t("today.arrived.folded.failed", { source: failed[0] });
  return stale.length > 0 ? t("today.arrived.folded.stale", { source: listOf(stale) }) : "";
}

/** The Came in card and whether to draw it; `settled` is true once what it asks has answered. Connecting a mailbox is offered by setup and
 * by Connections, never here, so what opens the add form is taken and not used. */
export function useCameInCard(): { settled: boolean; drawn: boolean; card: ReactNode } {
  const wording = useWords();
  const { t, tn } = wording;
  const { problems } = useSourceState(undefined, "", "mail");
  const watch = useQuery({ queryKey: ["watch"], queryFn: api.watchSources });
  // The side filter is asked for, so the count is of everything they hold and not of a list that was cut.
  // Mail from a mailbox that serves no side comes under every choice.
  const filter = useSideFilter();
  const side = filter.choice === "all" ? undefined : filter.choice;
  const arrived = useQuery({ queryKey: ["today", "arrived", side ?? "", "", ""], queryFn: () => api.arrived(side), placeholderData: keepPreviousData });
  const acquisition = useQuery({ queryKey: ["today", "acquisition"], queryFn: api.acquisition });
  const checking = useCheckingNow();
  // Sources the snapshot says can't be read (or haven't been for a long while): a quiet list is told apart from an unread one.
  const unreadable = (acquisition.data?.sources ?? []).filter((p) => ["failed", "offline", "throttled", "stale"].includes(p.read_state));
  const unreadableText = unreadable.map((p) => t(`today.arrived.unreadable.${p.read_state}`, { source: p.label, when: p.last_read_at ? wallWhen(p.last_read_at) : "" })).join(" ");
  // Mailboxes with new messages still to be read in: the newest are here already, so the list looks complete when it isn't.
  const moreComing = acquisition.data?.new_mail.more ?? [];
  // Mail the last check found that is still waiting for the assistant: found is not read.
  const stillReading = !!acquisition.data && (acquisition.data.new_mail.waiting + acquisition.data.first_window.waiting + acquisition.data.history.counts.waiting > 0);
  const now = useNow();
  const today = todayOn(now);
  const items = arrived.data?.items ?? [];
  const total = arrived.data?.total ?? items.length;
  // Automatic mail that gave the person nothing is counted on one line, which opens exactly those messages.
  const quiet = arrived.data?.quiet ?? 0;
  const [quietOpen, setQuietOpen] = useState(false);
  const quietMail = useQuery({ queryKey: ["today", "arrived", side ?? "", "", "", "quiet"], queryFn: () => api.arrived(side, null, true), enabled: quietOpen && quiet > 0 });

  // The card holds a few messages and one line for everything else, so the rail is never longer than the queue beside it.
  const [all, setAll] = useState(false);
  const railRows = useRailRows();
  const shown = all ? items : items.slice(0, railRows);
  const whole = all || items.length <= railRows;
  // A check that couldn't read a mailbox is said at once, never behind See all.
  const check = acquisition.data?.last_check;
  const held = !!check && check.failed + check.offline + check.throttled > 0;
  // The line counts today's messages. A list that was cut before it reached yesterday can't tell, so the count of the whole day is asked for.
  const listedToday = items.filter((m) => clockDay(m.received) === today).length;
  const cut = total > items.length && listedToday === items.length;
  const wholeDay = useQuery({
    queryKey: ["today", "arrived", side ?? "", today, "", "count"],
    queryFn: () => api.arrived(side, { from: startOf(today), to: startOf(addDays(today, 1)) }),
    enabled: cut,
  });
  const cameToday = cut ? (wholeDay.data?.total ?? listedToday) : listedToday;
  // The list goes back past midnight, so the button says how many of what it opens are not among today's, which the line above counts.
  const earlier = total - cameToday;
  const seeAll = earlier <= 0 || (cut && !wholeDay.data) ? t("today.arrived.all", { n: total }) : t(cameToday === 0 ? "today.arrived.all_before" : "today.arrived.all_earlier", { n: total, today: cameToday, earlier });
  // The messages past the most the list holds are counted by mailbox, so a quiet one the busy one crowded out is still named.
  const unlisted = (arrived.data?.mailboxes ?? []).map((m) => ({ source: m.source, count: m.count - items.filter((i) => i.source === m.source).length })).filter((m) => m.count > 0);
  const { setAside: moveToFolder, isPersonal, isSideCorrection } = useSetAside();
  const { justMe, personal, sides } = useSides();
  // Treat as: brought in under a side by name, as Handled for you offers it for mail read with nothing to do. With only
  // Personal there is one choice; with nothing beside Personal and no work words, none.
  const named = sides.map((side) => ({ id: side.project, name: side.name }));
  const asSides = [...(personal ? [{ id: personal, name: t("sides.filter.personal") }] : []), ...named];
  const treatAs = (message: S["ArrivedView"]): MenuAction[] => {
    const mail = { id: message.snapshot, title: message.title, version: message.version ?? 0, tab: "read" as const };
    if (justMe) return [];
    return named.length > 0
      ? asSides.map((side) => ({ id: `side-${side.id}`, label: t("setaside.treat_as", { side: side.name }), run: () => void isSideCorrection(side)(mail) }))
      : [{ id: "personal", label: t("setaside.personal"), run: () => void isPersonal(mail) }];
  };
  const sourceName = useSourceNames([...[...items, ...(quietMail.data?.items ?? [])].flatMap((m) => [m.source, ...(m.also_in ?? [])]), ...unlisted.map((m) => m.source)]);
  const received = (iso: string) => (clockDay(iso) === today ? clockTime(iso) : weekday(clockDay(iso)));
  const settled = !arrived.isPending && !watch.isPending && !acquisition.isPending;
  const connected = !!watch.data && watch.data.some((s) => s.enabled && (s.reads ?? ["mail"]).includes("mail"));
  const beingRead = connected && (stillReading || moreComing.length > 0);
  const mailboxName = (label: string, account?: string | null) => withoutAddress(label, account) || t("today.arrived.folded.mailbox");
  const failed = [...new Set([...failedReads(watch.data ?? [], "mail").map((s) => mailboxName(s.label, s.account)), ...unreadable.filter((p) => p.read_state !== "stale").map((p) => mailboxName(p.label))])];
  const stale = unreadable.filter((p) => p.read_state === "stale").map((p) => mailboxName(p.label));
  const wrong = wrongText(failed, stale, arrived.isError, wording);
  const drawn = wrong !== "" || cameToday > 0 || beingRead;

  const messageRow = (message: S["ArrivedView"], i: number) => {
    // What it is called, and under it when it came and who it is from: the name, with the site they write from when nobody known has the
    // address. The whole address, the side, the mailbox and the others that hold the thread are that line's tooltip.
    const also = (message.also_in ?? []).map(sourceName).filter(Boolean);
    const sender = senderShown(message.sender, message.sender_known === false ? siteOf(message.sender_address) : null, t);
    const on = (message.sides ?? []).map((id) => asSides.find((side) => side.id === id)?.name).filter((name): name is string => !!name);
    const from = [message.sender_address, listOf(on), sourceName(message.source), also.length > 0 ? t("today.arrived.also_in", { names: listOf(also) }) : ""].filter(Boolean).join(" · ");
    const site = !message.saved && message.link ? domainOf(message.link) : null;
    return (
      <Fragment key={`${message.snapshot}:${i}`}>
      <li className={styles.row} data-message="">
        <span className={styles.title} data-title="" title={site ? `${message.title} (${site})` : message.title}>
          {message.saved ? (
            <a href={viewHref(recordView("source", message.saved))}>{keepNumber(message.title)}</a>
          ) : site && message.link ? (
            <a href={message.link} target="_blank" rel="noopener noreferrer">
              {keepNumber(message.title)}
            </a>
          ) : (
            keepNumber(message.title)
          )}
        </span>
        <RowMenu
          label={message.title}
          actions={[
            ...treatAs(message),
            { id: "sales", label: t("setaside.menu_sales"), run: () => void moveToFolder({ id: message.snapshot, title: message.title }, "sales") },
            ...(message.saved ? inYourMail(message.link, t) : []),
          ]}
        />
        <span className={styles.sender} title={from || undefined}>
          <time dateTime={message.received}>{received(message.received)}</time>
          {sender && ` · ${sender}`}
        </span>
      </li>
      <FailedSaveLine failedId={message.snapshot} asItem className="tb-failed" />
      </Fragment>
    );
  };

  const card = (
    <>
    <RailPanel
      id="arrived"
      title={t("today.arrived.title")}
      folded
      problem={wrong || undefined}
      summary={
        !arrived.data || arrived.isPlaceholderData
          ? ""
          : cameToday > 0
            ? tn("today.arrived.today", cameToday)
            : beingRead
              ? t("today.arrived.folded.reading")
              : t("today.arrived.folded.none")
      }
    >
      {checking && (
        <p className="tb-meta" role="status" data-checking="">
          {t("today.arrived.checking_status")}
        </p>
      )}
      {moreComing.length > 0 && (
        <p className="tb-meta" role="status" data-more-coming="">
          {t("today.arrived.more_coming", { source: listOf(moreComing) })}
        </p>
      )}
      {(unreadable.length > 0 || problems.length > 0) && (
        <Empty inline text={unreadableText || t("today.arrived.not_read")}>
          <SourceProblems problems={problems} />
        </Empty>
      )}
      {arrived.isPending || arrived.isPlaceholderData ? (
        <Skeleton />
      ) : arrived.isError ? (
        <Failed text={t("today.arrived.load_failed")} retry={() => void arrived.refetch()} />
      ) : items.length === 0 ? (
        // With a mailbox that couldn't be read, nothing in the list is no news of the mail.
        !wrong && <Empty inline text={t(quiet > 0 ? "today.arrived.only_quiet" : "today.arrived.empty")} />
      ) : (
        <>
          <ul className={styles.list}>
            {shown.map(messageRow)}
            {all && total > items.length && (
              <li className={styles.note} data-not-listed="">
                {tn("today.arrived.not_listed", total - items.length)}
                {unlisted.length > 1 && `: ${listOf(unlisted.map((m) => t("today.arrived.not_listed.of", { source: withoutAddress(sourceName(m.source)), n: m.count })))}`}
              </li>
            )}
          </ul>
          {items.length > railRows && (
            <MoreButton open={all} onPress={() => setAll(!all)}>
              {all ? t("today.arrived.fewer") : seeAll}
            </MoreButton>
          )}
        </>
      )}
      {whole && quiet > 0 && arrived.data && !arrived.isPlaceholderData && (
        <div data-came-in-quiet="">
          <MoreButton open={quietOpen} onPress={() => setQuietOpen(!quietOpen)}>
            {tn("today.arrived.quiet", quiet)}
          </MoreButton>
          {quietOpen &&
            (quietMail.isError ? (
              <Failed text={t("today.arrived.load_failed")} retry={() => void quietMail.refetch()} />
            ) : quietMail.data ? (
              <ul className={styles.list}>{quietMail.data.items.map(messageRow)}</ul>
            ) : (
              <Skeleton />
            ))}
        </div>
      )}
      {check && (whole || held) && <LastCheckLine check={check} stillReading={stillReading} />}
    </RailPanel>
    </>
  );
  return { settled, drawn, card };
}
