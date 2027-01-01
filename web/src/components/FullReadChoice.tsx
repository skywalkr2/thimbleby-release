// The question a first sign-in asks on the Mail step (design 6.32): how far back to read mail in full. Each reach shows
// what it would take in and about what it costs; nothing is chosen until the person picks one, "Not now" is one of the
// choices, and nothing is read before they do. The read goes through the look further back, which holds the work for
// the person's go. One compact line inside each account's row, answered for every one of its sources that still has it open.
import { useQueries, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { api, type S } from "../lib/api";
import { olderKind, olderWaits } from "../lib/connection-cards";
import { useAct } from "../lib/act";
import { alreadyOut } from "../lib/write";
import { useToasts } from "../lib/toasts";
import { useEstimate, useMoney } from "../lib/money";
import { skippedWords } from "../lib/skipped";
import { onceEach, stopWords } from "../lib/olderRead";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { atMost, costWords, headWords } from "./LookBack";
import { Select } from "../ui/Select";
import styles from "./FullReadChoice.module.css";

type Source = S["WatchSourceView"];
type Option = S["FullReadOptionView"];

const NOT_NOW = 0;
/** The pick that reads nothing older than the source's first read (no number of days). */
const FROM_NOW = -1;

/** One reach summed over the sources that offer it. `partial` is true when some source's count is unknown or still being
 * asked, so the count is only what the others hold; `most_items` and `most_usd` are then the most all of them could take in
 * and cost together (no cost when any of them has no known price). */
type Reach = Omit<Option, "reaches"> & { partial: boolean };

/** A reach in the person's words: whole weeks under four, whole months where they divide, else days. */
export function reachWords(days: number, tn: (key: string, n: number) => string): string {
  if (days % 7 === 0 && days < 28) return tn("walkthrough.mail.full_read.weeks", days / 7);
  if (days % 30 === 0) return tn("walkthrough.mail.full_read.months", days / 30);
  return tn("walkthrough.mail.full_read.days", days);
}

/** What each reach would take in and cost, summed over the sources the account has open. Reaches are matched by their days (the
 * union over every source), never by their place in a list. The count is the sum of the counts that are known; a source whose
 * count is unknown, or not asked yet (`counting`), makes the total partial. */
export function summed(views: S["FullReadView"][], counting = false): Reach[] {
  const days = [...new Set(views.flatMap((v) => v.options.map((o) => o.days)))].sort((a, b) => a - b);
  return days.map((d) => {
    const same = views.flatMap((v) => v.options.filter((o) => o.days === d));
    const priced = same.filter((x) => x.estimate_usd != null);
    return {
      days: d,
      count: same.reduce((n, x) => n + x.count, 0),
      estimate_usd: priced.length > 0 ? priced.reduce((n, x) => n + (x.estimate_usd ?? 0), 0) : null,
      estimate_max_usd: priced.length > 0 ? priced.reduce((n, x) => n + (x.estimate_max_usd ?? x.estimate_usd ?? 0), 0) : null,
      // A source with a count but no price, or a priced one with some work unpriced, leaves part of the work with no known price.
      unpriced: same.reduce((n, x) => n + x.unpriced, 0) + same.filter((x) => taking(x) > 0 && x.estimate_usd == null).length,
      held: same.reduce((n, x) => n + (x.held ?? 0), 0),
      capped: same.some((x) => x.capped),
      estimate: same.some((x) => x.estimate),
      unknown: same.some((x) => x.unknown),
      most_items: same.reduce((n, x) => n + (x.unknown ? x.most_items : taking(x)), 0),
      most_usd: same.some((x) => mostOf(x) === null) ? null : same.reduce((n, x) => n + (mostOf(x) ?? 0), 0),
      partial: counting || same.some((x) => x.unknown),
    };
  });
}

/** How many messages choosing a reach has read: the older ones, and those the first read found and holds for this word. */
const taking = (o: Pick<Option, "count" | "held">): number => o.count + (o.held ?? 0);

/** The most one source's part of a reach could cost: null when it has work with no known price. */
function mostOf(o: Option): number | null {
  if (o.unknown) return o.most_usd ?? null;
  if (taking(o) === 0) return 0;
  return o.unpriced > 0 ? null : (o.estimate_max_usd ?? o.estimate_usd ?? null);
}

/** Whether the cursor is still where the way here left it: on nothing, on this line, or on a heading the screen gave it. */
function restsOn(line: HTMLElement): boolean {
  const at = document.activeElement;
  return !at || at === document.body || at === line || at.matches("h1, h2, h3");
}

type T = (key: string, vars?: Record<string, string | number>) => string;

/** What a reach would cost, in words. A price that isn't known is said so (never free, zero or covered); a total with an unknown
 * part is the known part plus that some work has no known price; the daily limit is the app's own limit on what it starts. */
export function reachCost(o: Reach, estimate: (usd: number | null | undefined) => string | null, t: T, money: (usd: number) => string, dayStop: number): string {
  const amount = estimate(o.estimate_usd);
  if (amount === null) return t("walkthrough.mail.full_read.cost.unknown");
  if (o.unpriced > 0) return t("walkthrough.mail.full_read.cost.partly", { cost: amount });
  const most = atMost(o, money);
  if (most !== null && dayStop > 0 && o.estimate_max_usd != null && o.estimate_max_usd > dayStop) {
    return t("walkthrough.mail.full_read.cost.max_day", { cost: amount, most, stop: money(dayStop) });
  }
  return costWords({ ...o, capped: o.capped || o.partial }, estimate, t, money);
}

/** The most a reach with no full count could cost, in words: what the person agrees to by choosing it. */
export function ceilingCost(o: Reach, t: T, money: (usd: number) => string, dayStop: number): string {
  if (o.most_usd == null) return t("walkthrough.mail.full_read.cost.unknown");
  const most = money(o.most_usd);
  return dayStop > 0 && o.most_usd > dayStop
    ? t("walkthrough.mail.full_read.cost.ceiling_day", { most, stop: money(dayStop) })
    : t("walkthrough.mail.full_read.cost.ceiling", { most });
}

/** `later` is the choice as it stands in Settings: also for a source answered "not now", and for any other whose older mail waits for
 * the answer. `cursor` grows each time the person asks for the choice from somewhere else: it comes into view and takes the cursor. */
export function FullReadChoice(props: { sources: Source[]; account: string; later?: boolean; cursor?: number }) {
  const { t, tn } = useWords();
  const act = useAct();
  const { push } = useToasts();
  const client = useQueryClient();
  const estimate = useEstimate();
  const money = useMoney();
  const open = props.sources.filter((s) => s.full_read_open || (props.later && (s.full_read_later || olderWaits(s))));
  const [picked, setPicked] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const saidId = useId();
  // The counts are the mail service's to give and cost it requests: asked once for a source's state (its full read answered, started
  // or finished changes the key), never again on window focus or on a change to something else.
  const views = useQueries({
    queries: open.map((s) => ({
      queryKey: ["full-read", s.id, s.looked_back_to ?? null, s.older_read?.at ?? null, s.full_read_choices ?? []],
      queryFn: () => api.fullRead(s.id),
      staleTime: Infinity,
      refetchOnWindowFocus: false,
      refetchOnReconnect: false,
      // When the first read lands the counts are asked: the choices stay on screen meanwhile, with what they said before.
      placeholderData: (previous: S["FullReadView"] | undefined) => previous,
    })),
  });
  const line = useRef<HTMLDivElement>(null);
  const listShown = views.some((v) => v.data !== undefined);
  // The cursor the person was sent here with: the line has it while the choices are counted, then the list, unless they moved on.
  const owed = useRef(0);
  const cursor = props.cursor ?? 0;
  useEffect(() => {
    const at = line.current;
    if (!at || cursor === 0) return;
    const fresh = owed.current !== cursor;
    const list = at.querySelector<HTMLElement>("[data-ui=select]");
    if (fresh) at.scrollIntoView?.({ block: "center" });
    if (list && (fresh || restsOn(at))) list.focus({ preventScroll: true });
    else if (fresh) at.focus({ preventScroll: true });
    owed.current = cursor;
  }, [cursor, listShown]);
  if (open.length === 0) return null;
  // The choices show as soon as any source has counts, and stay: a source that joins later (or whose counts are asked again) is
  // added to the sums when its answer lands, so the list the person is picking from is never swapped out under them.
  const answered = views.map((v) => v.data).filter((d): d is S["FullReadView"] => d !== undefined);
  const ready = answered.length > 0;
  const counting = answered.length < views.length;
  // A reach is agreed to only with its count or the most it could take in on screen for every source: until the last of them has
  // answered, only the picks that read nothing older can be confirmed.
  const asking = views.some((v) => v.isPending);
  const dayStop = ready ? Math.max(...answered.map((d) => d.day_stop_usd ?? 0)) : 0;
  const options = ready ? summed(answered, counting) : [];
  const fromNow = answered.some((d) => d.can_start_from_now);
  // What the read did for one source, in words: what is being taken in, then what it skipped (nothing is said of skipping when
  // none was), then, when the service gave far fewer than it said it held, how many it gave of how many.
  const readWords = (r: S["LookBackView"], source: string): string => {
    const head = headWords(r, source, t, tn, "walkthrough.mail.full_read.nothing");
    const skipped = skippedWords(r.skipped, tn);
    const short = r.short ? tn(r.expected_estimate ? "walkthrough.mail.full_read.short_about" : "walkthrough.mail.full_read.short", r.gave, { expected: r.expected }) : "";
    return [head, skipped, short, stopWords(r, t)].filter(Boolean).join(" ");
  };
  // Every source of the account that is open is answered (the inbox, the sent mail, any other), and what they did is said in one line
  // that names each, since a newer message would replace an older one.
  const confirm = async () => {
    if (picked === null) return;
    // A second press while the read is out does nothing: the read goes through once, and its answer is the one shown.
    if (open.some((s) => alreadyOut(client, `full-read:${s.id}`))) return;
    setBusy(true);
    const said: string[] = [];
    // A source that fails does not stop the others: each is answered, the failure is shown by its own toast, and what the others did is said.
    for (const [i, s] of open.entries()) {
      // A source whose count failed to load showed nothing to agree to: its question stays open rather than being answered here.
      if (picked > 0 && views[i]?.data === undefined) continue;
      // From now on is for a source not read yet; one already read has nothing older to skip, so it is answered Not now.
      const now = picked === FROM_NOW;
      const startNow = now && views[i]?.data?.can_start_from_now === true;
      const days = now ? NOT_NOW : picked;
      const done = await act(() => api.answerFullRead(s.id, days, startNow), undefined, undefined, { once: `full-read:${s.id}` });
      if (done !== undefined && days !== NOT_NOW) said.push(readWords(done, s.label));
    }
    // Sources that did the same say the same words: each line is said once.
    if (said.length > 0) push({ message: onceEach(said).join(" ") });
    setBusy(false);
    await client.invalidateQueries({ queryKey: ["watch"] });
  };
  const label = t(olderKind(open) === "sent" ? "walkthrough.mail.full_read.label_sent" : "walkthrough.mail.full_read.label");
  // What a reach would take in and cost: the words of its line in the list, and of the line under the list once it is picked.
  const foundWords = (o: Reach): string => {
    const cost = o.unknown ? ceilingCost(o, t, money, dayStop) : taking(o) === 0 ? "" : reachCost(o, estimate, t, money, dayStop);
    const count = taking(o);
    if (count === 0) {
      if (o.unknown) return tn("walkthrough.mail.full_read.found_ceiling", o.most_items, { cost });
      return t(o.partial ? "walkthrough.mail.full_read.counting" : "walkthrough.mail.full_read.covered");
    }
    if (o.partial) return tn("walkthrough.mail.full_read.found_some", count, { cost });
    return tn(o.capped ? "walkthrough.mail.full_read.found_capped" : o.estimate ? "walkthrough.mail.full_read.found_about" : "walkthrough.mail.full_read.found", count, { cost });
  };
  // The closed list has room for the start of its line only, so what the person is agreeing to is said whole under it.
  const chosen = options.find((o) => o.days === picked);
  return (
    <div ref={line} tabIndex={cursor > 0 ? -1 : undefined} className={styles.line} data-full-read="" data-account={props.account}>
      <span className={styles.label}>
        {label}
      </span>
      {!ready ? (
        <span className="hint" role="status">
          {t("walkthrough.mail.full_read.counting")}
        </span>
      ) : (
        <>
          <Select className={styles.pick} aria-label={t("walkthrough.mail.full_read.name", { account: props.account })} value={picked === null ? "" : String(picked)} aria-describedby={chosen || picked === NOT_NOW ? saidId : undefined} disabled={busy} onChange={(e) => setPicked(e.target.value === "" ? null : Number(e.target.value))}>
            <option value="">{t("walkthrough.mail.full_read.choose")}</option>
            {options.map((o) => (
              <option key={o.days} value={String(o.days)}>
                {reachWords(o.days, tn)}: {foundWords(o)}
              </option>
            ))}
            {fromNow && <option value={String(FROM_NOW)}>{t("walkthrough.mail.full_read.from_now")}</option>}
            <option value={String(NOT_NOW)}>{t("walkthrough.mail.full_read.not_now")}</option>
          </Select>
          <Button variant="primary" size="sm" disabled={picked === null || (picked > 0 && asking)} loading={busy} onClick={() => void confirm()}>
            {t(picked === NOT_NOW ? "walkthrough.mail.full_read.skip" : picked === FROM_NOW ? "walkthrough.mail.full_read.from_now_go" : "walkthrough.mail.full_read.go")}
          </Button>
          {chosen && (
            <p id={saidId} className={styles.chosen} data-full-read-chosen="">
              {foundWords(chosen)}
            </p>
          )}
          {picked === null && !props.later && (
            <p className={styles.chosen} data-full-read-new="">
              {t("walkthrough.mail.full_read.new_mail")}
            </p>
          )}
          {picked === NOT_NOW && (
            <p id={saidId} className={styles.chosen} data-full-read-chosen="">
              {t("walkthrough.mail.full_read.not_now_note")}
            </p>
          )}
          {counting && (
            <span className="hint" role="status">
              {t("walkthrough.mail.full_read.counting")}
            </span>
          )}
        </>
      )}
    </div>
  );
}
