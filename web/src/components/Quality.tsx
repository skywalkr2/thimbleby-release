// The Quality screen: outcome measures, weekly totals, grouped missed items, and the person's own count form.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useSettingEdits } from "../lib/use-setting-edits";
import { viewHref } from "../lib/views";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { todayOn, monthDay, rangeOf } from "../lib/dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { DateField } from "../ui/DateField";
import { EmptyState } from "../ui/EmptyState";
import { FormField } from "../ui/FormField";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { PageHeader } from "../ui/PageHeader";
import { ButtonLink } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { QualityTrend } from "./QualityTrend";
import { Panel } from "../ui/Panel";
import { Skeleton } from "../ui/Skeleton";
import styles from "./Quality.module.css";
import { undone } from "../lib/undo-outcome";

type View = S["QualityView"];

/** A whole number typed in a field, or null when it isn't one. */
function whole(text: string): number | null {
  return /^\d+$/.test(text.trim()) ? Number(text.trim()) : null;
}

/** The setting that allows the sample of messages to be drawn. */
const CONSENT = "dispatch.knowledge.sample_consent";

function Section(props: { id: string; title: string; hint?: string; children: React.ReactNode; collapsed?: boolean; empty?: boolean }) {
  const { t } = useWords();
  if (props.collapsed) {
    return (
      <details className={`${styles.section} ${styles.collapsed}`} data-quality-section={props.id} data-empty={props.empty ? "" : undefined}>
        <summary>
          <span>{props.title}</span>
          {props.empty && <span className={styles.emptyCount}>0</span>}
          {props.empty && <span className={styles.emptySummary}>{t("quality.section.empty")}</span>}
          {props.hint && <span className={styles.summaryHint}>{props.hint}</span>}
        </summary>
        <div className={styles.detailBody}>{props.children}</div>
      </details>
    );
  }
  return (
    <section className={styles.section} aria-labelledby={`${props.id}-title`} data-quality-section={props.id}>
      <h2 id={`${props.id}-title`}>{props.title}</h2>
      {props.hint && <p className="hint">{props.hint}</p>}
      {props.children}
    </section>
  );
}

function Empty(props: { text: string }) {
  return <EmptyState inline text={props.text} />;
}

/** Seconds as whole minutes, never below one for any time at all. */
function minutesOf(seconds: number): number {
  return seconds <= 0 ? 0 : Math.max(1, Math.round(seconds / 60));
}

function Days(props: { label: string; rows: string[] }) {
  if (props.rows.length === 0) return null;
  return (
    <ul className={styles.list} aria-label={props.label}>
      {props.rows.map((row) => (
        <li key={row}>{row}</li>
      ))}
    </ul>
  );
}

/** Whether a change is for the better: more is better for what was closed, fewer for false alerts and for time spent looking over;
 * what was found is neither (finding more may only mean there was more to find). */
type Better = "more" | "fewer" | null;

function StatTile(props: { title: string; caption?: string; value: string; change?: string; delta?: number; better?: Better; trend?: { values: number[]; label: string }; next?: { label: string; href: string } }) {
  const id = useId();
  const { t } = useWords();
  const dir = props.delta === undefined || props.delta === 0 ? null : props.delta > 0 ? "up" : "down";
  const judged = dir && props.better ? ((props.better === "more") === (dir === "up") ? "better" : "worse") : null;
  return (
    <article className={styles.tile} aria-labelledby={id}>
      <h2 id={id}>{props.title}</h2>
      <p className={styles.value}>{props.value}</p>
      {props.caption && <p className={styles.caption}>{props.caption}</p>}
      {props.change && (
        <p className={styles.change} data-judged={judged ?? undefined}>
          {dir && (
            <span className={styles.arrow} aria-hidden="true">
              {dir === "up" ? "▲" : "▼"}
            </span>
          )}
          <span>{props.change}</span>
          {judged && (
            <span className={styles.judged} data-judgement={judged}>
              {t(`quality.stat.${judged}`)}
            </span>
          )}
        </p>
      )}
      {props.trend && <QualityTrend values={props.trend.values} label={props.trend.label} />}
      {props.next && (
        <a className={styles.next} href={props.next.href}>
          {props.next.label}
          <Icon name="chevron" size={14} />
        </a>
      )}
    </article>
  );
}

function outcomeChange(
  t: (key: string) => string,
  tn: (key: string, count: number, values?: Record<string, string | number>) => string,
  change: number,
  time = false,
): string {
  if (change === 0) return t("quality.stat.no_change");
  const amount = Math.abs(change);
  if (time) {
    const minutes = minutesOf(amount);
    return tn(`quality.stat.time.${change > 0 ? "more" : "fewer"}`, minutes, { minutes });
  }
  return tn(`quality.stat.count.${change > 0 ? "more" : "fewer"}`, amount, { n: amount });
}

function CountForm(props: { view: View }) {
  const { t } = useWords();
  const act = useAct();
  const base = useId();
  const today = props.view.until || todayOn(new Date());
  const [date, setDate] = useState("");
  const [present, setPresent] = useState("");
  const [missed, setMissed] = useState("");
  const [busy, setBusy] = useState(false);
  const day = date || today;
  const entry = props.view.counts.days.find((d) => d.day === day);
  // A day that has a count shows it, so saving again corrects it.
  useEffect(() => {
    setPresent(entry ? String(entry.present) : "");
    setMissed(entry ? String(entry.missed) : "");
  }, [day, entry?.present, entry?.missed]); // eslint-disable-line react-hooks/exhaustive-deps

  const counted = whole(present);
  const gone = whole(missed);
  const tooMany = counted !== null && gone !== null && gone > counted;
  // One slip of a few digits would skew every figure on the page: a count past what a day's list can hold is not saved.
  const tooBig = counted !== null && counted > props.view.counts.limit;
  const ready = counted !== null && gone !== null && !tooMany && !tooBig && !busy;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (counted === null || gone === null || !ready) return;
    setBusy(true);
    await act(
      () => api.saveCount(day, { present: counted, missed: gone }),
      (saved) => ({
        message: t(saved.previous ? "quality.counts.corrected" : "quality.counts.saved", { day: monthDay(day), missed: gone, present: counted }),
        undo: () => undone(api.undoCount(day, saved.previous ?? null)),
      }),
    );
    setBusy(false);
  };

  return (
    <form className={styles.form} onSubmit={(e) => void submit(e)} aria-label={t("quality.counts.form")}>
      <FormField id={`${base}-date`} label={t("quality.counts.date")}>
        <DateField id={`${base}-date`} value={day} max={today} onChange={(e) => setDate(e.target.value)} required />
      </FormField>
      <FormField id={`${base}-present`} label={t("quality.counts.present")}>
        <input
          id={`${base}-present`}
          type="number"
          inputMode="numeric"
          min={0}
          max={props.view.counts.limit}
          step={1}
          value={present}
          aria-invalid={tooBig || undefined}
          aria-describedby={tooBig ? `${base}-problem` : undefined}
          onChange={(e) => setPresent(e.target.value)}
        />
      </FormField>
      <FormField id={`${base}-missed`} label={t("quality.counts.missed")}>
        <input
          id={`${base}-missed`}
          type="number"
          inputMode="numeric"
          min={0}
          step={1}
          value={missed}
          aria-invalid={tooMany || undefined}
          aria-describedby={tooMany ? `${base}-problem` : undefined}
          onChange={(e) => setMissed(e.target.value)}
        />
      </FormField>
      <div className={styles.act}>
        <Button type="submit" variant="primary" disabled={!ready} reason={busy || tooMany || tooBig ? undefined : t("quality.counts.why_disabled")}>
          {t(busy ? "quality.counts.saving" : "quality.counts.save")}
        </Button>
      </div>
      {(tooMany || tooBig) && (
        <p id={`${base}-problem`} className="problem-note" role="alert">
          {tooBig ? t("quality.counts.too_big", { limit: props.view.counts.limit }) : t("quality.counts.too_many")}
        </p>
      )}
    </form>
  );
}

/** The person's own count, folded closed: what has been counted so far, and the form to count a day. */
function OwnCount(props: { view: View; tn?: (key: string, count: number, values?: Record<string, string | number>) => string }) {
  const { t } = useWords();
  const { view, tn } = props;
  return (
    <details className={styles.fold} data-own-count="">
      <summary>{t("quality.counts.fold")}</summary>
      <div className={styles.foldBody}>
        {tn &&
          (view.counts.entered === 0 ? (
            <Empty text={t("quality.counts.empty")} />
          ) : (
            <>
              <p className={styles.sum}>{tn("quality.counts.sum", view.counts.present, { missed: view.counts.missed })}</p>
              <Days label={t("quality.day_list")} rows={view.counts.days.map((d) => tn("quality.counts.day", d.present, { day: monthDay(d.day), missed: d.missed }))} />
            </>
          ))}
        <CountForm view={view} />
      </div>
    </details>
  );
}

function SampleRow(props: { sample: NonNullable<View["sample"]>; item: NonNullable<View["sample"]>["items"][number]; limit: number }) {
  const { t } = useWords();
  const act = useAct();
  const base = useId();
  const { item, sample } = props;
  const [present, setPresent] = useState(item.present == null ? "" : String(item.present));
  const [missed, setMissed] = useState(item.missed == null ? "" : String(item.missed));
  const [busy, setBusy] = useState(false);
  // What the screen holds after a save or an Undo shows in the fields.
  useEffect(() => {
    setPresent(item.present == null ? "" : String(item.present));
    setMissed(item.missed == null ? "" : String(item.missed));
  }, [item.present, item.missed]);
  const counted = whole(present);
  const gone = whole(missed);
  const tooMany = counted !== null && gone !== null && gone > counted;
  const tooBig = counted !== null && counted > props.limit;
  const ready = counted !== null && gone !== null && !tooMany && !tooBig && !busy;
  const subject = item.title;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (counted === null || gone === null || !ready) return;
    setBusy(true);
    await act(
      () => api.readSampleMessage(sample.id, item.source, { present: counted, missed: gone }),
      (saved) => ({
        message: t("quality.sample.saved", { missed: gone, present: counted, subject }),
        undo: () => undone(api.undoSampleMessage(sample.id, item.source, saved.previous ?? null)),
      }),
    );
    setBusy(false);
  };
  return (
    <li data-sample-item={item.source}>
      <form className={styles.form} onSubmit={(e) => void submit(e)}>
        <p>{t("quality.sample.received", { subject, day: monthDay(todayOn(new Date(item.received_at))) })}</p>
        <FormField id={`${base}-present`} label={t("quality.sample.present", { subject })}>
          <input id={`${base}-present`} type="number" inputMode="numeric" min={0} step={1} value={present} onChange={(e) => setPresent(e.target.value)} />
        </FormField>
        <FormField id={`${base}-missed`} label={t("quality.sample.missed", { subject })}>
          <input
            id={`${base}-missed`}
            type="number"
            inputMode="numeric"
            min={0}
            step={1}
            value={missed}
            aria-invalid={tooMany || undefined}
            aria-describedby={tooMany ? `${base}-problem` : undefined}
            onChange={(e) => setMissed(e.target.value)}
          />
        </FormField>
        <div className={styles.act}>
          <Button type="submit" aria-label={t("quality.sample.save_named", { subject })} disabled={!ready} reason={busy || tooMany || tooBig ? undefined : t("quality.counts.why_disabled")}>
            {t("quality.sample.save")}
          </Button>
        </div>
        {(tooMany || tooBig) && (
          <p id={`${base}-problem`} className="problem-note" role="alert">
            {tooBig ? t("quality.counts.too_big", { limit: props.limit }) : t("quality.sample.too_many")}
          </p>
        )}
      </form>
    </li>
  );
}

/** The independent reading: draw the sample once the person has allowed it, then read each message in one's own mail and
 * enter what was found. */
function Sample(props: { view: View }) {
  const { t } = useWords();
  const act = useAct();
  const [busy, setBusy] = useState(false);
  const { sample, sample_allowed: allowed } = props.view;
  const client = useQueryClient();
  const edit = useSettingEdits();
  // The consent is the person's own setting; this is the one place it is asked for, saved with Undo like any setting.
  const allow = async () => {
    setBusy(true);
    const saved = await edit.save(CONSENT, true, t("quality.sample.allowed"));
    setBusy(false);
    if (saved) void client.invalidateQueries({ queryKey: ["quality"] });
  };
  const draw = async () => {
    setBusy(true);
    await act(
      () => api.drawSample(),
      (drawn) => ({ message: t("quality.sample.drawn", { n: drawn.items.length }) }),
    );
    setBusy(false);
  };
  if (!sample) {
    return allowed ? (
      <>
        <Empty text={t("quality.sample.empty")} />
        <div className={styles.act}>
          <Button variant="primary" onClick={() => void draw()} disabled={busy}>
            {t(busy ? "quality.sample.drawing" : "quality.sample.draw")}
          </Button>
        </div>
      </>
    ) : (
      <>
        <Empty text={t("quality.sample.not_allowed")} />
        <div className={styles.act}>
          <Button variant="primary" onClick={() => void allow()} disabled={busy}>
            {t("quality.sample.allow")}
          </Button>
        </div>
        {edit.problems[CONSENT] && (
          <p className="problem-note" role="alert">
            {edit.problems[CONSENT]}
          </p>
        )}
      </>
    );
  }
  return (
    <>
      <p className={styles.sum}>{t("quality.sample.sum", { read: sample.read, size: sample.size, present: sample.present, missed: sample.missed })}</p>
      <ul className={styles.list} aria-label={t("quality.sample.list")}>
        {sample.items.map((item) => (
          <SampleRow key={item.source} sample={sample} item={item} limit={props.view.counts.limit} />
        ))}
      </ul>
    </>
  );
}

export function Quality(props: { onBack: () => void }) {
  const { t, tn, has } = useWords();
  const page = useQuery({ queryKey: ["quality"], queryFn: api.quality });
  const failure = useLoadFailure(page);
  const view = page.data;
  const work = (kind: string) => (has(`task.${kind}`) ? t(`task.${kind}`) : t("task.other"));
  const weeks = view?.outcome.weeks ?? [];
  const previous = weeks.length > 1 ? weeks[weeks.length - 2] : undefined;
  const latest = weeks[weeks.length - 1];
  const delta = (current: number | undefined, before: number | undefined, time = false) =>
    current === undefined || before === undefined ? undefined : outcomeChange(t, tn, current - before, time);
  const change = (current: number | undefined, before: number | undefined) => (current === undefined || before === undefined ? undefined : current - before);
  // A line for each measure, week by week, oldest first, with the numbers said in its text alternative.
  const trendOf = (title: string, values: number[], time = false) => ({
    values,
    label: t("quality.trend.label", { what: title, values: values.map((v) => (time ? t("quality.stat.minutes", { minutes: minutesOf(v) }) : String(v))).join(", ") }),
  });
  const alertCount = view ? view.outcome.dismissed + view.outcome.corrected : 0;
  // The tiles are the latest week against the week before, the same figures as that row of the table; the totals are said once, above them.
  const latestAlerts = latest ? latest.dismissed + latest.corrected : undefined;
  const previousAlerts = previous ? previous.dismissed + previous.corrected : undefined;
  const missedItems = view?.missed ?? [];
  // The week still under way ends today: it reads "to now" and is marked as the current one.
  const underWay = (week: { week_end: string }) => !!view && week.week_end >= view.until;
  // The first week starts on the day the count starts, never on the Monday before it, so the table and the line above it agree.
  const weekLabel = (week: { week: string; week_end: string }) => {
    const from = view && week.week < view.since ? view.since : week.week;
    return underWay(week) ? t("quality.weeks.range_now", { from: monthDay(from) }) : t("quality.weeks.range", rangeOf(from, week.week_end));
  };
  // The measures with nothing in them: said once as a count, and kept out of the way until asked for.
  const none = view
    ? {
    closes: view.closes.total === 0,
    endings: view.endings.made === 0,
    lost: view.lost.existed === 0,
    sources: view.sources.checked === 0,
    review: view.review.days_reviewed === 0 || view.review.median_seconds == null,
    sample: !view.sample && view.sample_allowed,
    total: view.missed_total.present === 0,
    apart: view.apart.missed + view.apart.declined + view.apart.dropped === 0,
    answers: view.answers.helpful + view.answers.not_helpful === 0,
    replays: view.replays.count === 0,
    knowledge: view.knowledge_used.length === 0,
    repeats: view.repeat_corrections.length === 0,
    lacking: view.missing.length === 0,
      }
    : ({} as Record<string, boolean>);
  const nothing = Object.values(none).filter(Boolean).length;
  const [showNothing, setShowNothing] = useState(false);
  // The screen opens with the cursor on its heading.
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus({ preventScroll: true }), []);

  return (
    <section className="panel-section" aria-labelledby="quality-title">
      <PageHeader
        id="quality-title"
        headingRef={heading}
        focusable
        title={t("quality.open")}
        back={{ label: t("quality.crumb"), name: t("quality.back"), href: viewHref("today"), onClick: props.onBack }}
      />
      {!failure.failed && page.isPending ? (
        <Skeleton />
      ) : failure.failed || !view ? (
        <LoadFailed message={t("quality.load_failed")} onRetry={() => void page.refetch()} />
      ) : view.outcome.promises_found < view.min_promises ? (
        // Too few promises found to say anything: one card says so and what it waits for, in place of a page of zeros.
        <div className={styles.tooEarly} data-quality-too-early="">
          <Panel title={t("quality.early.title")}>
            <p>{tn("quality.early.text", view.min_promises, { found: view.outcome.promises_found })}</p>
            <p className={styles.windowMeta}>{t("quality.window", { ...rangeOf(view.since, view.until) })}</p>
            <p className="hint" data-quality-next="">{t("quality.early.next")}</p>
            {/* Their own count is one fold inside this card, not a second panel under it. */}
            <OwnCount view={view} />
          </Panel>
        </div>
      ) : (
        <>
          <div className={styles.soWhat} data-quality-sowhat="">
            <p className={styles.soWhatMain}>
              {view.outcome.promises_found === 0
                ? t("quality.sowhat.none", { from: monthDay(view.since) })
                : tn("quality.sowhat.kept", view.outcome.promises_found, { kept: view.outcome.promises_kept, from: monthDay(view.since) })}
            </p>
            <p className={styles.soWhatMore}>{tn("quality.sowhat.alerts", alertCount)}</p>
          </div>
          <p className={styles.window} data-quality-window="">
            {t("quality.window", { ...rangeOf(view.since, view.until) })}
          </p>
          <div className={styles.tiles} role="region" aria-label={t("quality.tiles.title")} data-quality-section="quality-outcome">
            <StatTile
              title={t("quality.stat.found")}
              caption={latest ? t(underWay(latest) ? "quality.stat.period.now" : "quality.stat.period.past", { range: weekLabel(latest) }) : undefined}
              value={String(latest ? latest.promises_found : view.outcome.promises_found)}
              change={delta(latest?.promises_found, previous?.promises_found)}
              delta={change(latest?.promises_found, previous?.promises_found)}
              trend={trendOf(t("quality.stat.found"), weeks.map((w) => w.promises_found))}
              next={{ label: t("quality.stat.found.next"), href: viewHref("work/followups") }}
            />
            <StatTile
              title={t("quality.stat.kept")}
              value={String(latest ? latest.promises_kept : view.outcome.promises_kept)}
              change={delta(latest?.promises_kept, previous?.promises_kept)}
              delta={change(latest?.promises_kept, previous?.promises_kept)}
              better="more"
              trend={trendOf(t("quality.stat.kept"), weeks.map((w) => w.promises_kept))}
            />
            <StatTile
              title={t("quality.stat.alerts")}
              value={String(latestAlerts ?? alertCount)}
              change={delta(latestAlerts, previousAlerts)}
              delta={change(latestAlerts, previousAlerts)}
              better="fewer"
              trend={trendOf(t("quality.stat.alerts"), weeks.map((w) => w.dismissed + w.corrected))}
              next={(latestAlerts ?? alertCount) > 0 ? { label: t("quality.stat.alerts.next"), href: viewHref("work/changed") } : undefined}
            />
            <StatTile
              title={t("quality.stat.review")}
              value={latest ? t("quality.stat.minutes", { minutes: minutesOf(latest.review_seconds) }) : view.review.median_seconds == null ? t("quality.stat.no_days") : t("quality.stat.minutes", { minutes: minutesOf(view.review.median_seconds) })}
              change={delta(latest?.review_seconds, previous?.review_seconds, true)}
              delta={change(latest?.review_seconds, previous?.review_seconds)}
              better="fewer"
              trend={trendOf(t("quality.stat.review"), weeks.map((w) => w.review_seconds), true)}
            />
          </div>
          <div className={styles.sections}>
            <Panel title={t("quality.weeks.title")} className={styles.weekPanel}>
              <div className={styles.tableWrap} data-week-table="">
                <table className={styles.table} aria-label={t("quality.weeks.title")}>
                  <thead>
                    <tr>
                      <th scope="col">{t("quality.weeks.week")}</th>
                      <th scope="col">{t("quality.weeks.found")}</th>
                      <th scope="col">{t("quality.weeks.kept")}</th>
                      <th scope="col">{t("quality.weeks.alerts")}</th>
                      <th scope="col">{t("quality.weeks.review")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {weeks.map((week) => (
                      <tr key={week.week} aria-current={underWay(week) ? "date" : undefined} data-current={underWay(week) ? "" : undefined}>
                        <th scope="row">{weekLabel(week)}</th>
                        <td>{week.promises_found}</td>
                        <td>{week.promises_kept}</td>
                        <td>{week.dismissed + week.corrected}</td>
                        <td>{t("quality.stat.minutes", { minutes: minutesOf(week.review_seconds) })}</td>
                      </tr>
                    ))}
                    {weeks.length === 0 && (
                      <tr>
                        <td colSpan={5}>{t("quality.weeks.empty")}</td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
              {/* On a phone the same weeks are a list, each week a block with its numbers beside their names. */}
              <ul className={styles.weekList} aria-label={t("quality.weeks.title")} data-week-list="">
                {weeks.map((week) => (
                  <li key={week.week} className={styles.weekItem} data-current={underWay(week) ? "" : undefined}>
                    <strong>{weekLabel(week)}</strong>
                    <dl>
                      <div>
                        <dt>{t("quality.stat.found")}</dt>
                        <dd>{week.promises_found}</dd>
                      </div>
                      <div>
                        <dt>{t("quality.stat.kept")}</dt>
                        <dd>{week.promises_kept}</dd>
                      </div>
                      <div>
                        <dt>{t("quality.stat.alerts")}</dt>
                        <dd>{week.dismissed + week.corrected}</dd>
                      </div>
                      <div>
                        <dt>{t("quality.weeks.review")}</dt>
                        <dd>{t("quality.stat.minutes", { minutes: minutesOf(week.review_seconds) })}</dd>
                      </div>
                    </dl>
                  </li>
                ))}
                {weeks.length === 0 && <li>{t("quality.weeks.empty")}</li>}
              </ul>
            </Panel>

            <div className={styles.side}>
              <div data-quality-section="quality-missed">
                <Panel title={t("quality.mistakes.title")} count={missedItems.length}>
                  {missedItems.length === 0 ? (
                    <Empty text={t("quality.missed.empty")} />
                  ) : (
                    <ul className={styles.mistakeList}>
                      {missedItems.map((item) => (
                        <li key={`${item.person}-${item.week}`} className={styles.mistake}>
                          <Icon name="alert" size={16} className={styles.mistakeMark} />
                          <div className={styles.mistakeBody}>
                            <div className={styles.mistakeTitle}>
                              {item.person ? <a href={`#records/person/${encodeURIComponent(item.person)}`}>{item.person_name}</a> : <span>{item.person_name}</span>}
                            </div>
                            <p>{tn("quality.mistakes.week", item.count, { ...rangeOf(item.week, item.week_end) })}</p>
                          </div>
                          {item.person && (
                            <ButtonLink size="sm" href={`#records/person/${encodeURIComponent(item.person)}`} aria-label={t("quality.mistakes.review_named", { name: item.person_name })}>
                              {t("quality.mistakes.review")}
                            </ButtonLink>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </Panel>
              </div>

              <div data-quality-section="quality-counts">
                <Panel title={t("quality.counts.own_title")}>
                  <p className={styles.cardHint}>{t("quality.counts.own_hint")}</p>
                  <OwnCount view={view} tn={tn} />
                </Panel>
              </div>
            </div>

            <div className={styles.more} data-show-empty={showNothing ? "" : undefined}>
              {nothing > 0 && (
                <div className={styles.nothing} data-quality-nothing="">
                  <span>{tn("quality.nothing", nothing)}</span>
                  <button type="button" className={styles.nothingToggle} aria-expanded={showNothing} onClick={() => setShowNothing((v) => !v)}>
                    {t(showNothing ? "quality.nothing.hide" : "quality.nothing.show")}
                  </button>
                </div>
              )}
              <Section id="quality-closes" title={t("quality.closes.title")} hint={t("quality.closes.hint")} collapsed empty={none.closes}>
                {view.closes.total === 0 ? (
                  <Empty text={t("quality.closes.empty")} />
                ) : (
                  <>
                    <p className={styles.sum}>{tn("quality.closes.sum", view.closes.total, { silent: view.closes.silent })}</p>
                    {view.closes.silent > 0 && (
                      <p>
                        <a href={viewHref("work/changed")}>{t("quality.closes.next")}</a>
                      </p>
                    )}
                    <Days
                      label={t("quality.day_list")}
                      rows={view.closes.days.map((d) => tn("quality.closes.day", d.total, { day: monthDay(d.day), silent: d.silent }))}
                    />
                  </>
                )}
              </Section>

              <Section id="quality-endings" title={t("quality.endings.title")} hint={t("quality.endings.hint")} collapsed empty={none.endings}>
                {view.endings.made === 0 ? (
                  <Empty text={t("quality.endings.empty")} />
                ) : (
                  <>
                    <p className={styles.sum}>{tn("quality.endings.sum", view.endings.made, { wrong: view.endings.wrong })}</p>
                    {view.endings.wrong > 0 && (
                      <p>
                        <a href={viewHref("work/changed")}>{t("quality.endings.next")}</a>
                      </p>
                    )}
                    <p>{t("quality.endings.how", { declined: view.endings.declined, undone: view.endings.undone, reopened: view.endings.reopened })}</p>
                    <Days
                      label={t("quality.day_list")}
                      rows={view.endings.days.map((d) => tn("quality.endings.day", d.made, { day: monthDay(d.day), wrong: d.wrong }))}
                    />
                  </>
                )}
              </Section>

              <Section id="quality-lost" title={t("quality.lost.title")} hint={t("quality.lost.hint")} collapsed empty={none.lost}>
                {view.lost.existed === 0 ? (
                  <Empty text={t("quality.lost.empty")} />
                ) : (
                  <>
                    <p className={styles.sum}>{tn("quality.lost.sum", view.lost.existed, { lost: view.lost.lost })}</p>
                    <Days label={t("quality.day_list")} rows={view.lost.days.map((d) => tn("quality.lost.day", d.existed, { day: monthDay(d.day), lost: d.lost }))} />
                    <Days label={t("quality.lost.items")} rows={view.lost.items.map((i) => t("quality.lost.item", { day: monthDay(i.day), text: i.text }))} />
                  </>
                )}
              </Section>

            <Section id="quality-sources" title={t("quality.sources.title")} hint={t("quality.sources.hint")} collapsed empty={none.sources}>
              {view.sources.checked === 0 ? (
                <Empty text={t("quality.sources.empty")} />
              ) : (
                <>
                  <p className={styles.sum}>{tn("quality.sources.sum", view.sources.checked, { over: view.sources.over_a_day, silent: view.sources.silent })}</p>
                  <Days
                    label={t("quality.day_list")}
                    rows={view.sources.days.filter((d) => d.over_a_day > 0).map((d) => tn("quality.sources.day", d.checked, { day: monthDay(d.day), over: d.over_a_day, silent: d.silent }))}
                  />
                </>
              )}
            </Section>

            <Section id="quality-review" title={t("quality.review.title")} hint={t("quality.review.hint")} collapsed empty={none.review}>
              {view.review.days_reviewed === 0 || view.review.median_seconds == null ? (
                <Empty text={t("quality.review.empty")} />
              ) : (
                <>
                  <p className={styles.sum}>{tn("quality.review.sum", view.review.days_reviewed, { minutes: minutesOf(view.review.median_seconds) })}</p>
                  <Days
                    label={t("quality.day_list")}
                    rows={view.review.days.map((d) => tn("quality.review.day", d.visits, { day: monthDay(d.day), minutes: minutesOf(d.seconds) }))}
                  />
                </>
              )}
            </Section>

            <Section id="quality-sample" title={t("quality.sample.title")} hint={t("quality.sample.hint")} collapsed empty={none.sample}>
              <Sample view={view} />
            </Section>

            <Section id="quality-total" title={t("quality.total.title")} hint={t("quality.total.hint")} collapsed empty={none.total}>
              {view.missed_total.present === 0 ? (
                <Empty text={t("quality.total.empty")} />
              ) : (
                <p className={styles.sum}>
                  {tn("quality.total.sum", view.missed_total.present, { missed: view.missed_total.missed, days: view.missed_total.days, messages: view.missed_total.messages })}
                </p>
              )}
            </Section>

            <Section id="quality-apart" title={t("quality.apart.title")} hint={t("quality.apart.hint")} collapsed empty={none.apart}>
              {view.apart.missed + view.apart.declined + view.apart.dropped === 0 ? (
                <Empty text={t("quality.apart.empty")} />
              ) : (
                <>
                  <Days
                    label={t("quality.apart.title")}
                    rows={[
                      tn("quality.apart.missed", view.apart.missed, {}),
                      tn("quality.apart.declined", view.apart.declined, {}),
                      tn("quality.apart.dropped", view.apart.dropped, {}),
                    ]}
                  />
                  <Days
                    label={t("quality.day_list")}
                    rows={view.apart.weeks
                      .filter((w) => w.missed + w.declined + w.dropped > 0)
                      .map((w) => t("quality.apart.week", { ...rangeOf(w.week, w.week_end), missed: w.missed, declined: w.declined, dropped: w.dropped }))}
                  />
                </>
              )}
            </Section>

            <Section id="quality-answers" title={t("quality.answers.title")} hint={t("quality.answers.hint")} collapsed empty={none.answers}>
              {view.answers.helpful + view.answers.not_helpful === 0 ? (
                <Empty text={t("quality.answers.empty")} />
              ) : (
                <>
                  <Days
                    label={t("quality.answers.title")}
                    rows={[tn("quality.answers.helpful", view.answers.helpful, {}), tn("quality.answers.not_helpful", view.answers.not_helpful, {})]}
                  />
                  <Days
                    label={t("quality.day_list")}
                    rows={view.answers.weeks
                      .filter((w) => w.helpful + w.not_helpful > 0)
                      .map((w) => t("quality.answers.week", { ...rangeOf(w.week, w.week_end), helpful: w.helpful, not_helpful: w.not_helpful }))}
                  />
                </>
              )}
            </Section>

            <Section id="quality-replays" title={t("quality.replays.title")} hint={t("quality.replays.hint")} collapsed empty={none.replays}>
              {view.replays.count === 0 ? (
                <Empty text={t("quality.replays.empty")} />
              ) : (
                <>
                  <p className={styles.sum}>{tn("quality.replays.count", view.replays.count)}</p>
                  {view.replays.last_run && <p>{t("quality.replays.last", { when: monthDay(view.replays.last_run) })}</p>}
                </>
              )}
            </Section>

            <Section id="quality-knowledge" title={t("quality.knowledge.title")} hint={t("quality.knowledge.hint")} collapsed empty={none.knowledge}>
              {view.knowledge_used.length === 0 ? (
                <Empty text={t("quality.knowledge.empty")} />
              ) : (
                <Days
                  label={t("quality.knowledge.title")}
                  rows={view.knowledge_used.map((k) => tn("quality.knowledge.row", k.runs_given, { work: work(k.task), applied: k.runs_applied }))}
                />
              )}
            </Section>

            <Section id="quality-repeats" title={t("quality.repeats.title")} hint={t("quality.repeats.hint")} collapsed empty={none.repeats}>
              {view.repeat_corrections.length === 0 ? (
                <Empty text={t("quality.repeats.empty")} />
              ) : (
                <Days
                  label={t("quality.repeats.title")}
                  rows={view.repeat_corrections.map((w) =>
                    w.enough
                      ? tn("quality.repeats.row", w.corrections, { week: monthDay(w.week), work: work(w.task), repeats: w.repeats })
                      : tn("quality.repeats.few", w.corrections, { week: monthDay(w.week), work: work(w.task) }),
                  )}
                />
              )}
            </Section>

            <Section id="quality-lacking" title={t("quality.lacking.title")} hint={t("quality.lacking.hint")} collapsed empty={none.lacking}>
              {view.missing.length === 0 ? (
                <Empty text={t("quality.lacking.empty")} />
              ) : (
                view.missing.map((w) => (
                  <div key={w.week}>
                    <p className={styles.sum}>{t("quality.lacking.week", { week: monthDay(w.week) })}</p>
                    <Days label={t("quality.lacking.title")} rows={w.groups.map((g) => tn("quality.lacking.row", g.count, { wording: g.wording }))} />
                  </div>
                ))
              )}
            </Section>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
