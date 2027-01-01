// Coverage (design 6.32, 7.7): what the assistant read and when, and which sources it couldn't read, so an empty Today is
// never mistaken for "couldn't check". Read sources are said in the quiet style; a source that couldn't be read is said
// in its own words and style, never as "nothing new".
import type { ReactNode } from "react";
import { notReadBack, olderWaiting, useCoverage, whenWords, type Coverage, type Unread } from "../lib/coverage";
import { olderKind } from "../lib/connection-cards";
import { day, todayOn } from "../lib/dates";
import { revealOrKeep } from "../lib/reveal";
import { settingsView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { ButtonLink } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import styles from "./Today.module.css";

export interface Part {
  kind: "read" | "looked" | "unread" | "throttled" | "stale" | "quiet" | "older" | "pending";
  text: string;
  key: string;
  /** The source whose older mail can be read now, which the part then offers. */
  lookBack?: string;
  account?: string;
}

/** The coverage as the parts of one line: what was read, how far back each new mail source looked, then each source that
 * couldn't be read, then each not read yet. */
function useParts(found: Coverage): Part[] {
  const { t, tn } = useWords();
  const now = new Date();
  const parts: Part[] = [];
  if (found.read.length > 0 && found.last) {
    const when = whenWords(found.last, now, t);
    const today = todayOn(new Date(found.last)) === todayOn(now);
    parts.push({ kind: "read", key: "read", text: today ? tn("coverage.read", found.read.length, { when }) : tn("coverage.read_earlier", found.read.length, { when }) });
  }
  // Mail the person chose to leave out (From now on) is said for its account, with the day the choice began; it is never "not read
  // yet", because it is never going to be. One line for each account, and the earliest day any of its sources began on, so the
  // line is true for every one of them.
  const chosen = new Map<string, string>();
  for (const source of found.read) {
    if (!source.from_now_on) continue;
    const who = source.account || source.label;
    const kept = chosen.get(who);
    if (kept === undefined || source.from_now_on < kept) chosen.set(who, source.from_now_on);
  }
  for (const [who, from] of chosen) parts.push({ kind: "looked", key: `from-now:${who}`, text: t("coverage.from_now", { account: who, date: day(from) }) });
  // Older mail that waits for the person's answer to how far back is said so, naming the account: it is not "not read yet", because
  // nothing reads it until they choose.
  for (const { key, name, sources } of olderWaiting(found))
    parts.push({ kind: "looked", key: `waits:${key}`, text: t(olderKind(sources) === "sent" ? "coverage.older_waits_sent" : "coverage.older_waits", { account: name }) });
  // Older mail that was not read is said once for each account, with the button that reads it, or that it is being read, or that it
  // can't be: a line that says something is missing never leaves the person with nothing to do about it.
  for (const back of notReadBack(found)) {
    const key = { offer: "coverage.not_looked_at", held: "coverage.not_looked_at", reading: "coverage.reading_back", cannot: "coverage.cannot_look_back" }[back.state];
    const vars = { date: day(back.from) };
    const text = back.account ? t(`${key}.account`, { ...vars, account: back.account }) : t(key, vars);
    parts.push({ kind: "looked", key: `looked:${back.key}`, text, lookBack: back.source, account: back.account ?? undefined });
  }
  // The sources of one account that couldn't be read are one part naming the account, not one part for each of them.
  const byAccount = new Map<string, Unread[]>();
  for (const unread of found.unread) {
    if (unread.source.account && unread.kind !== "offline") byAccount.set(unread.source.account, [...(byAccount.get(unread.source.account) ?? []), unread]);
  }
  const grouped = new Set<string>();
  for (const { source, kind } of found.unread) {
    const label = source.label;
    const mine = source.account ? byAccount.get(source.account) : undefined;
    if (mine) {
      if (grouped.has(source.account!)) continue;
      grouped.add(source.account!);
      // An account that is signed out says so; one that failed says since when its sources were last read (the earliest).
      const reads = mine.flatMap((u) => (u.source.read_at ? [u.source.read_at] : []));
      const since = mine.every((u) => u.source.read_at) ? reads.sort()[0] : null;
      const text = mine.every((u) => u.kind === "signed_out")
        ? t("coverage.account.signed_out", { account: source.account! })
        : since
          ? t("coverage.account.failed_since", { account: source.account!, when: whenWords(since, now, t) })
          : t("coverage.account.failed_never", { account: source.account! });
      parts.push({ kind: "unread", key: `unread:${source.account}`, text });
      continue;
    }
    if (kind === "signed_out") {
      parts.push({ kind: "unread", key: `unread:${source.id}`, text: t("coverage.signed_out", { label }) });
      continue;
    }
    const text = source.read_at
      ? t(`coverage.${kind}.since`, { label, when: whenWords(source.read_at, now, t) })
      : t(`coverage.${kind}.never`, { label });
    parts.push({ kind: "unread", key: `unread:${source.id}`, text });
  }
  // A service that asked the app to slow down says so, with when it tries again when that is known: waiting is never "read".
  for (const source of found.throttled) {
    const retry = source.last?.retry_at;
    const text = retry ? t("coverage.throttled.until", { label: source.label, when: whenWords(retry, now, t) }) : t("coverage.throttled.untimed", { label: source.label });
    parts.push({ kind: "throttled", key: `throttled:${source.id}`, text });
  }
  for (const source of found.stale) parts.push({ kind: "stale", key: `stale:${source.id}`, text: t("coverage.stale.since", { label: source.label, when: whenWords(source.read_at!, now, t) }) });
  // A folder with no new file, and a source serving an older copy, are said as they are: never "read, nothing new".
  for (const source of found.quiet) parts.push({ kind: "quiet", key: `quiet:${source.id}`, text: t("coverage.quiet.since", { label: source.label, date: day(source.quiet_since!) }) });
  for (const source of found.older) parts.push({ kind: "older", key: `older:${source.id}`, text: t("coverage.older_copy", { label: source.label }) });
  for (const source of found.pending) parts.push({ kind: "pending", key: `pending:${source.id}`, text: t("coverage.pending", { label: source.label }) });
  return parts;
}

/** Read older mail: opens the source's own look further back on Connections, with the cursor on its list of days; nothing is read before
 * the person has seen what it would take in and cost, and confirmed it there. */
function ReadOlder(props: { part: Part; /** Runs the way there, where something has to close first (the status menu). */ through?: (go: () => void) => void }) {
  const { t } = useWords();
  const { lookBack, account } = props.part;
  if (!lookBack) return null;
  return (
    <ButtonLink
      size="sm"
      variant="quiet"
      href={viewHref(settingsView("connections"))}
      data-look-back-open={lookBack}
      aria-label={account ? t("coverage.read_older_named", { account }) : undefined}
      onClick={(event) => {
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        const go = () => void revealOrKeep("look_back", lookBack);
        if (props.through) props.through(go);
        else go();
      }}
    >
      {t("coverage.read_older")}
    </ButtonLink>
  );
}

export function Parts(props: { found: Coverage; /** Kinds of part left out: the header's popover lists each account that couldn't be read as a row of its own. */ without?: Part["kind"][] }) {
  const parts = useParts(props.found).filter((part) => !props.without?.includes(part.kind));
  return (
    <>
      {parts.map((part, i) => (
        <span key={part.key}>
          {i > 0 && " · "}
          <span data-coverage={part.kind} className={styles.coverageSource}>
            {part.text}
          </span>
          {part.lookBack && " "}
          <ReadOlder part={part} />
        </span>
      ))}
    </>
  );
}

/** The one line in Today's header: what was read and when, and what couldn't be. Nothing while no source is on. */
export function CoverageLine(props: { as?: "p" | "span"; without?: Part["kind"][] }) {
  const found = useCoverage();
  if (!found) return null;
  const Tag = props.as ?? "p";
  return (
    <Tag className={styles.coverage} data-coverage-line="">
      <Parts found={found} without={props.without} />
    </Tag>
  );
}

/** The same facts as a list, one row for each part (the header's status popover: a run-on line of several clauses is not read there). */
export function CoverageRows(props: { without?: Part["kind"][]; className?: string; through?: (go: () => void) => void }) {
  const found = useCoverage();
  if (!found) return null;
  return <PartRows found={found} without={props.without} className={props.className} through={props.through} />;
}

function PartRows(props: { found: Coverage; without?: Part["kind"][]; className?: string; through?: (go: () => void) => void }) {
  const parts = useParts(props.found).filter((part) => !props.without?.includes(part.kind));
  if (parts.length === 0) return null;
  return (
    <ul className={props.className} data-coverage-rows="">
      {parts.map((part) => (
        <li key={part.key} data-coverage={part.kind}>
          {part.text}
          {part.lookBack && " "}
          <ReadOlder part={part} through={props.through} />
        </li>
      ))}
    </ul>
  );
}

/** What the heading says when nothing needs the person: "nothing needs you" only when every source was read. */
export function useNoneText(): string {
  const { t } = useWords();
  const found = useCoverage();
  return t(found && !found.complete ? "today.needs.none_unchecked" : "today.needs.none");
}

/** The empty queue: that nothing needs the person, together with what was read; with a source that couldn't be read, or
 * not read yet, it says only that nothing was found. */
export function NothingNeedsYou(props: { className?: string; children?: ReactNode }) {
  const { t } = useWords();
  const found = useCoverage();
  const none = useNoneText();
  return (
    <EmptyState
      className={props.className}
      data-queue-empty=""
      text={
        found ? (
          <>
            {none} · <Parts found={found} />
          </>
        ) : (
          t("queue.empty")
        )
      }
    >
      {props.children}
    </EmptyState>
  );
}
