// The briefing page (design 6.32, 7.7): the brief in full, opened from Today's Briefing card. It connects what changed to what it
// means for the day and what the person can prepare next, says what the brief rests on, and never decides for the person: a
// proposal or a decision opens Today's own line, the one place its control is. Opening it, and opening it again, reads the
// brief the server already holds: no AI call and no write.
//
// The page keeps still. The brief the person opened is the one shown until they ask for a newer one ("Show updated
// briefing", in a slot that always holds its room), so a background update never moves what they are reading or typing.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type RefObject } from "react";
import { api, type S } from "../lib/api";
import { checkedWhen, gapSources, lastCheckWords, listOf, quietWords, restsOn, statusWords, whyWords } from "../lib/briefing-words";
import { clockTime, day, dayLong, wallTime } from "../lib/dates";
import { useMediaQuery } from "../lib/media";
import { waitWhen } from "../lib/olderRead";
import { shortTitle } from "../lib/title-dates";
import { onSide, sideOfChoice, useSideFilter } from "../lib/sides";
import { useWords } from "../lib/wording";
import { LoadFailed } from "../ui/LoadFailed";
import { NotShown } from "./NotShown";
import { PageHeader } from "../ui/PageHeader";
import { Pill } from "../ui/Pill";
import { Skeleton } from "../ui/Skeleton";
import { BriefWrites, Goals, Message, WhoFor, briefQuery, lineView, useBrief, useLineWords } from "./BriefCard";
import { HoldAction } from "./HoldAction";
import { useQueue } from "../lib/today";
import { viewHref, type BriefingForm, type View } from "../lib/views";
import { WeekAhead } from "./WeekAhead";
import styles from "./Briefing.module.css";

type Brief = S["BriefView"];
type Line = S["BriefLineView"];
type Form = NonNullable<Brief["form"]>;

/** Lines that say what arrived and might have been missed; the rest of a brief's lines are what matters today. */
const MISSED = new Set(["news", "requested_action"]);

/** A brief's lines sorted into the page's parts, in the order its sections gave them. */
function parts(brief: Brief, keep: (line: Line) => boolean) {
  const out = { matters: [] as Line[], missed: [] as Line[], coming: [] as Line[], done: [] as Line[], doubted: [] as Line[] };
  for (const section of brief.sections) {
    for (const line of section.lines) {
      if (!keep(line)) continue;
      if (line.kind === "doubted_claim") out.doubted.push(line);
      else if (line.kind === "prepare") out.coming.push(line);
      else if (line.statement === "done") out.done.push(line);
      else if (MISSED.has(line.kind)) out.missed.push(line);
      else out.matters.push(line);
    }
  }
  return out;
}

type Open = {
  record: (kind: string, id: string) => void;
  line: (key: string) => void;
  view: (view: View) => void;
};

/** A proposal or a decision: its one control opens Today's own line, and the page has none of its own. */
const isDecision = (line: Line): boolean => line.statement === "proposed" || line.kind === "yes";

/** The line that leads the page: the first changed line, in the engine's own order, that carries a consequence. */
const consequenceOf = (line: Line): Line | undefined => (line.related ?? []).find((r) => r.kind === "consequence");
const leadOf = (lines: Line[]): Line | undefined => lines.find((l) => !isDecision(l) && l.kind !== "prepare" && !!consequenceOf(l));

/** The one control of a line: a proposal or a decision opens Today's line, a meeting its preparation, the rest their record. */
function useControl(line: Line, open: Open): { label: string; run: () => void } | null {
  const { t } = useWords();
  const link = line.link;
  const list = line.kind === "carried_late" ? lineView(line) : undefined;
  if (list) return { label: t("brief.show_lines"), run: () => list(open.view) };
  if (line.queue) return { label: isDecision(line) ? t("briefing.open.decision") : t("briefing.open.today"), run: () => open.line(line.queue as string) };
  if (line.statement === "done") return { label: t("briefing.open.handled"), run: () => open.view("work/handled") };
  const target = link ?? consequenceOf(line)?.link;
  if (!target) return null;
  const label = line.kind === "prepare" ? t("briefing.open.prep") : consequenceOf(line) ? t("briefing.open.evidence") : t("briefing.open.record");
  return { label, run: () => open.record(target.kind, target.id) };
}

function useSay(): (line: Line) => string {
  const words = useLineWords();
  const queue = useQueue();
  const byKey = new Map((queue.data ?? []).map((q) => [q.key, q]));
  return (l) => words(l, l.queue ? byKey.get(l.queue) : undefined);
}

function Control(props: { line: Line; open: Open }) {
  const say = useSay();
  const control = useControl(props.line, props.open);
  if (!control) return null;
  return (
    <p className={styles.control}>
      <button type="button" className="link-button" onClick={control.run} aria-label={`${control.label}: ${say(props.line)}`}>
        {control.label}
      </button>
    </p>
  );
}

/** The kind of statement a line is, said in a word: a pill, never color alone. */
function Kind(props: { statement: string }) {
  const { t } = useWords();
  return (
    <span className={styles.chip} data-statement-label={props.statement}>
      <Pill>{t(`briefing.kind.${props.statement}`)}</Pill>
    </span>
  );
}

function Commitments(props: { line: Line }) {
  const { t } = useWords();
  const say = useSay();
  const commitments = (props.line.related ?? []).filter((r) => r.kind === "commitment");
  if (commitments.length === 0) return null;
  return (
    <ul className={styles.commitments} data-commitments="">
      {commitments.map((c) => (
        <li key={c.key} data-commitment={c.change ?? ""}>
          <span>{say(c)}</span>
          {c.day && <span className={styles.meta}>{t("meeting.items.due", { date: day(c.day) })}</span>}
        </li>
      ))}
    </ul>
  );
}

function Evidence(props: { line: Line; open: Open }) {
  const { t } = useWords();
  const say = useSay();
  const evidence = (props.line.related ?? []).filter((r) => r.kind === "evidence");
  if (evidence.length === 0) return null;
  return (
    <div className={styles.evidence} data-evidence="">
      <p className={styles.sub}>{t("briefing.doubt.evidence")}</p>
      {evidence.map((e) => (
        <p key={e.key} className={styles.consequence}>
          <span>{say(e)}</span>
          {e.when && <span className={styles.meta}>{t("briefing.doubt.changed", { day: day(e.when) })}</span>}
          {e.link && (
            <button type="button" className="link-button" onClick={() => props.open.record(e.link!.kind, e.link!.id)}>
              {t("briefing.open.evidence")}
            </button>
          )}
        </p>
      ))}
    </div>
  );
}

/** What a meeting's prep note stands at, when one was asked for: said as it stands, and nothing is started by saying it. */
function PrepNoteState(props: { entry: string }) {
  const { t } = useWords();
  const prep = useQuery({ queryKey: ["meeting-prep", props.entry], queryFn: () => api.meetingPrep(props.entry) });
  const state = prep.data?.note.state;
  if (state !== "working" && state !== "needs_go" && state !== "draft") return null;
  return (
    <p className="hint" data-prep-note={state}>
      {t(`meeting.note.${state}`)}
    </p>
  );
}

/** One thing that changed or arrived. It leads with its consequence in plain words when it has one, with the confirmed change and its
 * evidence under it, smaller; a change with no consequence is shown as the confirmed change itself. */
function LineItem(props: { line: Line; open: Open }) {
  const { t } = useWords();
  const say = useSay();
  const { line, open } = props;
  const consequence = consequenceOf(line);
  return (
    <li className={styles.line} data-kind={line.kind} data-statement={line.statement} data-line={line.key}>
      {consequence && (
        <p className={styles.consequence} data-consequence={consequence.change ?? ""}>
          <span className={styles.kind}>{t("briefing.kind.consequence")}</span>
          <span className={styles.consequenceText}>{say(consequence)}</span>
        </p>
      )}
      <p className={consequence ? styles.under : styles.what}>
        <Kind statement={line.statement} />
        <span>{say(line)}</span>
      </p>
      <Evidence line={line} open={open} />
      <Control line={line} open={open} />
    </li>
  );
}

/** The one thing to know first: its consequence as the headline, the confirmed change under it, and the way to its evidence. */
function Lead(props: { line: Line; titleId: string; open: Open }) {
  const { t } = useWords();
  const say = useSay();
  const { line, open } = props;
  const consequence = consequenceOf(line) as Line;
  return (
    <div className={styles.lead} data-lead="" data-line={line.key} data-kind={line.kind} data-statement={line.statement}>
      <h2 id={props.titleId} className={styles.eyebrow}>
        {t("briefing.section.matters")}
      </h2>
      <p className={styles.headline} data-consequence={consequence.change ?? ""}>
        <span className="sr">{t("briefing.kind.consequence")}: </span>
        {say(consequence)}
      </p>
      <p className={styles.under}>
        <Kind statement={line.statement} />
        <span>{say(line)}</span>
      </p>
      <Evidence line={line} open={open} />
      <Control line={line} open={open} />
    </div>
  );
}

/** A meeting to prepare for: its time beside its title, its open commitments, and the way to its preparation. A drafted prep note shows as it stands. */
function PrepareItem(props: { line: Line; open: Open }) {
  const { line, open } = props;
  const title = shortTitle(line.text ?? "", line.day);
  return (
    <li className={styles.prepare} data-kind="prepare" data-line={line.key}>
      {line.at && <p className={styles.time}>{wallTime(`T${line.at}`)}</p>}
      <div className={styles.prepareBody}>
        <p className={styles.prepareTitle}>{title}</p>
        <Commitments line={line} />
        {line.link && <PrepNoteState entry={line.link.id} />}
        <Control line={line} open={open} />
      </div>
    </li>
  );
}

/** A proposal waiting on the person: said with its kind, and its one control opens Today's own line for it. */
function DecisionItem(props: { line: Line; open: Open }) {
  const say = useSay();
  const { line, open } = props;
  return (
    <li className={styles.decision} data-kind={line.kind} data-statement={line.statement} data-line={line.key}>
      <p className={styles.what}>
        <Kind statement={line.statement} />
        <span className={styles.decisionText}>{say(line)}</span>
      </p>
      <Control line={line} open={open} />
    </li>
  );
}

function Part(props: { id: string; title: string; lines: Line[]; open: Open; name: string; lead?: Line }) {
  if (props.lines.length === 0) return null;
  const rest = props.lead ? props.lines.filter((l) => l !== props.lead) : props.lines;
  return (
    <section className={styles.part} aria-labelledby={props.id} data-part={props.name}>
      {props.lead ? (
        <Lead line={props.lead} titleId={props.id} open={props.open} />
      ) : (
        <h2 id={props.id} className={styles.heading}>
          {props.title}
        </h2>
      )}
      {rest.length > 0 && (
        <ul className={styles.lines}>
          {rest.map((line) =>
            line.kind === "prepare" ? <PrepareItem key={line.key} line={line} open={props.open} /> : isDecision(line) ? <DecisionItem key={line.key} line={line} open={props.open} /> : <LineItem key={line.key} line={line} open={props.open} />,
          )}
        </ul>
      )}
    </section>
  );
}

/** On a phone, a source that is behind is said once near the top, in one short line, with the way to its details at the end of the page. */
function GapSummary(props: { data: Brief; onDetails: () => void }) {
  const { t, tn } = useWords();
  const gaps = gapSources(props.data.coverage);
  if (gaps.length === 0) return null;
  const waiting = gaps.every((g) => g.status === "waiting");
  const sources = listOf(gaps.map((g) => g.label));
  const next = gaps
    .map((g) => g.until)
    .filter((u): u is string => !!u)
    .sort((a, b) => new Date(a).getTime() - new Date(b).getTime())[0];
  return (
    <div className={styles.gap} data-gap-summary="">
      <span className={styles.dot} aria-hidden="true" />
      <p className={styles.gapText}>
        <strong>{tn(waiting ? "briefing.gap.waiting" : "briefing.gap.behind", gaps.length, { sources })}</strong>
        {next && <span className="hint">{t("read.hold.until", { when: waitWhen(next, t) })}</span>}
      </p>
      <button type="button" className={`link-button ${styles.details}`} onClick={props.onDetails}>
        {t("briefing.gap.details")}
      </button>
    </div>
  );
}

/** The rail: when the brief was put together, apart from when each source was last checked; each source with how it stands in words;
 * for one that is behind, why and when it is tried again (or the action the person can take); and what the rest rests on. A day is
 * never read as quiet while a source is behind. */
function State(props: { data: Brief; headingRef: RefObject<HTMLHeadingElement | null> }) {
  const { t, tn } = useWords();
  const id = useId();
  const { data } = props;
  const sources = data.coverage?.sources ?? [];
  const gaps = new Set(gapSources(data.coverage).map((s) => s.source));
  const rests = restsOn(data.coverage);
  const preparing = data.coverage?.state === "preparing";
  return (
    <aside className={styles.rail} aria-labelledby={id} data-briefing-state="" data-coverage-gap={gaps.size > 0 ? "" : undefined}>
      <h2 id={id} ref={props.headingRef} tabIndex={-1} className={styles.heading}>
        {t("briefing.rail.title")}
      </h2>
      {sources.length === 0 ? (
        <p className="hint">{t("briefing.rail.no_sources")}</p>
      ) : (
        <ul className={styles.sources}>
          {sources.map((s) => {
            const gap = gaps.has(s.source);
            return (
              <li key={s.source} className={styles.source} data-source={s.source} data-status={s.status} data-gap={gap ? "" : undefined}>
                <p className={styles.sourceHead}>
                  <strong>{s.label}</strong>
                  <span className={styles.state}>{statusWords(s.status, t)}</span>
                </p>
                <p className="hint">{lastCheckWords(s, t)}</p>
                {gap && whyWords(s, t, tn) && <p className="hint">{whyWords(s, t, tn)}</p>}
                {!gap && s.status === "processing" && s.unprocessed > 0 && <p className="hint">{tn("briefing.source.unprocessed", s.unprocessed)}</p>}
                {gap && <HoldAction why={s.why} source={{ id: s.source, label: s.label, item: s.item }} />}
              </li>
            );
          })}
        </ul>
      )}
      {preparing && (data.coverage?.new_unprocessed ?? 0) > 0 && (
        <p className="hint" data-new-mail="">
          {tn("briefing.coverage.new_mail", data.coverage?.new_unprocessed ?? 0)}
        </p>
      )}
      {preparing && (
        <p className="hint" data-rests-on="">
          {rests.by ? t("briefing.coverage.based", { sources: listOf(rests.names), time: checkedWhen(rests.by, t) }) : t("briefing.coverage.based_none")}
        </p>
      )}
    </aside>
  );
}

export function Briefing(props: {
  /** The form of the brief the address names; none shows the one that is due when the page opens. */
  form?: BriefingForm | null;
  onBack: () => void;
  onOpenRecord: (kind: string, id: string) => void;
  onOpenView: (view: View) => void;
  /** Opens Today with the line of that key open (a proposal or a decision lives there). */
  onOpenLine: (key: string) => void;
}) {
  const { t } = useWords();
  const railHeading = useRef<HTMLHeadingElement>(null);
  // Below 1024px the state of the briefing is the last part of the page, and a gap is said near the top with a way down to it.
  const stacked = useMediaQuery("(max-width: 1023.98px)");
  const filter = useSideFilter();
  const side = sideOfChoice(filter.choice) ?? "all";
  // The brief the person is reading stays as it is: it is the first one that settled for the side picked, and only "Show updated
  // briefing", or something the person did on this page, replaces it. A brief kept for another side is never shown under this one.
  const named = props.form ?? null;
  const [kept, setKept] = useState<{ named: Form | null; side: string; brief: Brief } | null>(null);
  // An address that names no form keeps the form it opened with: saving the week's goals ends the offer of the Monday briefing, and
  // the page must not turn into the morning's under the person.
  const form = named ?? (kept && kept.named === named ? kept.brief.form : null);
  const found = useBrief(form);
  const live = found.data;
  const pinned = kept && kept.named === named && kept.side === side ? kept.brief : null;
  const setPinned = (brief: Brief) => setKept({ named, side, brief });
  useEffect(() => {
    if (!pinned && live && !found.isFetching) setKept({ named, side, brief: live });
  }, [pinned, live, found.isFetching, side, named]);
  // What the person did here (the goals, the message, who it is for, or taking one back) comes onto the page with the next brief read
  // after it. `owed` is how many reads that brief had answered when the write did, so a read from before the write never stands for it.
  const client = useQueryClient();
  const [owed, setOwed] = useState<{ key: string; reads: number } | null>(null);
  const { queryKey } = briefQuery(form, sideOfChoice(filter.choice));
  const reads = client.getQueryState(queryKey)?.dataUpdateCount ?? 0;
  const wrote = () => {
    setOwed({ key: JSON.stringify(queryKey), reads: client.getQueryState(queryKey)?.dataUpdateCount ?? 0 });
    void client.refetchQueries({ queryKey, exact: true });
  };
  const arrived = !!owed && owed.key === JSON.stringify(queryKey) && reads > owed.reads && !found.isFetching;
  useEffect(() => {
    if (!arrived || !live) return;
    setKept({ named, side, brief: live });
    setOwed(null);
  }, [arrived, live, named, side]);
  const data = pinned ?? live;
  const newer = !!live && !!pinned && live.revision !== pinned.revision;
  const open: Open = { record: props.onOpenRecord, line: props.onOpenLine, view: props.onOpenView };

  const slot = (
    <span className={styles.slot} data-update-slot="">
      {" "}
      {newer ? (
        <>
          {"· "}
          <button type="button" className={`link-button ${styles.update}`} data-update="" onClick={() => live && setPinned(live)}>
            {t("briefing.update.show")}
          </button>
        </>
      ) : (
        <span className={styles.held} aria-hidden="true" data-update-room="">
          {t("briefing.update.show")}
        </span>
      )}
    </span>
  );
  const title = data?.form === "evening" ? t("brief.title.evening") : data?.form === "monday" ? t("brief.title.monday") : t("briefing.title");
  const header = (
    <PageHeader
      title={title}
      back={{ label: t("quality.crumb"), name: t("briefing.back"), href: viewHref("today"), onClick: props.onBack }}
      subtitle={
        data ? (
          <>
            {dayLong(data.day)}
            {data.prepared_at ? ` · ${t("briefing.rail.prepared", { time: clockTime(data.prepared_at) })}` : ""}
            {slot}
          </>
        ) : undefined
      }
    />
  );
  if (!data) {
    return (
      <div className={styles.page} data-briefing="">
        {header}
        {found.isError ? <LoadFailed message={t("briefing.load_failed")} onRetry={() => void found.refetch()} /> : <Skeleton rows={4} />}
      </div>
    );
  }
  if (data.form === null) {
    return (
      <div className={styles.page} data-briefing="">
        {header}
        <p className="hint" data-briefing-empty="">
          {t("briefing.not_yet")}
        </p>
      </div>
    );
  }
  const all = parts(data, () => true);
  const shown = parts(data, (line) => onSide(line.side, filter.choice));
  const lineCount = shown.matters.length + shown.missed.length + shown.coming.length + shown.done.length + shown.doubted.length;
  const total = all.matters.length + all.missed.length + all.coming.length + all.done.length + all.doubted.length;
  const preparing = data.coverage?.state === "preparing";
  const gaps = gapSources(data.coverage).map((s) => s.label);
  // What waits on the person is its own part after what to prepare; the rest of what matters keeps the engine's order.
  const decisions = shown.matters.filter(isDecision);
  const matters = shown.matters.filter((l) => !isDecision(l));
  const lead = leadOf(matters);
  const toDetails = () => {
    railHeading.current?.focus();
    railHeading.current?.scrollIntoView?.({ block: "start" });
  };
  // Nothing to say is said plainly, and only on what it rests on; while a source is behind it says what it waits for instead.
  let empty: string | null = null;
  if (lineCount === 0 && !data.goals && !data.message) {
    if (total > 0) empty = t("sides.today.none", { side: filter.named });
    else if (preparing) empty = gaps.length > 0 ? t("briefing.coverage.waiting", { sources: listOf(gaps) }) : t("briefing.coverage.waiting_new_mail");
    else if (data.form === "morning") empty = quietWords(data.coverage, t);
    // The Monday form has no lines of its own: the week ahead below is what it says, and says itself when nothing is dated.
    else if (data.form === "evening") empty = t("brief.quiet.evening");
  }
  return (
    <div className={styles.page} data-briefing={data.form} data-revision={data.revision}>
      {header}
      <span role="status" className="sr">
        {newer ? t("briefing.update.status") : ""}
      </span>
      <div className={styles.layout}>
        <div className={styles.main}>
          <NotShown list="brief" read={found.dataUpdatedAt} />
          {stacked && <GapSummary data={data} onDetails={toDetails} />}
          {data.form === "monday" && <WeekAhead leaveOutAgenda />}
          <BriefWrites.Provider value={wrote}>
            {data.goals && <Goals goals={data.goals} />}
            {data.message && (data.message.state === "ask" ? <WhoFor message={data.message} /> : <Message message={data.message} coverage={data.coverage} />)}
          </BriefWrites.Provider>
          <Part id="briefing-matters" name="matters" title={t("briefing.section.matters")} lines={matters} lead={lead} open={open} />
          <Part id="briefing-coming" name="coming" title={t("briefing.section.coming")} lines={shown.coming} open={open} />
          <Part id="briefing-decision" name="decision" title={t("briefing.section.decision")} lines={decisions} open={open} />
          <Part id="briefing-missed" name="missed" title={t("briefing.section.missed")} lines={shown.missed} open={open} />
          <Part id="briefing-done" name="done" title={t("briefing.section.done")} lines={shown.done} open={open} />
          <Part id="briefing-doubted" name="doubted" title={t("briefing.section.doubted")} lines={shown.doubted} open={open} />
          {empty && (
            <p className={styles.quiet} data-briefing-quiet={preparing ? "waiting" : "quiet"}>
              {empty}
            </p>
          )}
        </div>
        <State data={data} headingRef={railHeading} />
      </div>
    </div>
  );
}
