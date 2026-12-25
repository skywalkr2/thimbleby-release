// What a clash line opens (design 6.32): the one clash panel (`ClashPanel`) for the two entries that overlap, and any further ones of
// a run of clashes. Each entry also keeps its own acts: an entry the app keeps moves at once with Undo; a connected event drafts the
// move for the person's yes, or says why it can't be changed here (the same acts as the Schedule's details pane).
import { weekdayLong } from "../lib/dates";
import type { QueueLine } from "../lib/today";
import { useWords } from "../lib/wording";
import { entryOnDate, viewHref, recordView, EVENT_PAGE } from "../lib/views";
import { SafeLink } from "./SafeText";
import { Button } from "../ui/Button";
import { useEventActs } from "./EventActs";
import { ClashPanel, type ClashSide } from "./ClashPanel";
import styles from "./Schedule.module.css";

/** What can be done to one of the clash's entries: move it, or the plain reason it can't be changed here. */
function EntryActs(props: { entry: string | null | undefined; /** The date of it that clashes, when it repeats. */ occurrence?: string | null; page?: string | null; link?: string | null; starts?: string | null; ends?: string | null }) {
  const { t } = useWords();
  const { entry } = props;
  const acts = useEventActs(entry ?? "", { start: props.starts, end: props.ends }, !!entry, props.link, props.occurrence && props.starts ? { was: props.occurrence, start: props.starts, end: props.ends } : undefined);
  if (!entry && !(props.page && props.link) && acts.menu.length === 0 && !acts.form && !acts.note && !props.page) return null;
  return (
    <>
      {acts.menu.length > 0 && (
        <div className={styles.paneActs}>
          {acts.menu.map((action) => (
            <Button key={action.id} onClick={action.run}>
              {action.label}
            </Button>
          ))}
        </div>
      )}
      {acts.form}
      {acts.note}
      {/* A connected calendar's event the app keeps no entry for is changed in that calendar: the page says so, and links to it there. */}
      {!entry && props.page && (
        <p className="hint" data-event-why="app_only">
          {t("acts.event.why.app_only")} {props.link && <SafeLink label={t("schedule.open_calendar")} url={props.link} />}
        </p>
      )}
    </>
  );
}

type Part = { text?: string | null; entry?: string | null; occurrence?: string | null; event_page?: string | null; calendar_link?: string | null; starts?: string | null; ends?: string | null; source_name?: string | null; place?: string | null };

export function ClashDetail(props: { line: QueueLine }) {
  const { line } = props;
  const { t } = useWords();
  const parts: Part[] = [
    { text: line.text, entry: line.entry, occurrence: line.occurrence, event_page: line.event_page, calendar_link: line.calendar_link, starts: line.starts, ends: line.ends, source_name: line.source_name, place: line.place },
    { text: line.other, entry: line.other_entry, occurrence: line.other_occurrence, event_page: line.other_event_page, calendar_link: line.other_calendar_link, starts: line.other_starts, ends: line.other_ends, source_name: line.other_source_name, place: line.other_place },
    // A run of more than two clashing meetings is one line: the ones beyond the first pair are its parts.
    ...(line.items ?? []).map((part): Part => ({ text: part.text, entry: part.entry, occurrence: part.occurrence, event_page: part.event_page, calendar_link: part.calendar_link, starts: part.starts, ends: part.ends, source_name: part.source_name })),
  ];
  const sides: ClashSide[] = parts.map((p) => ({
    title: p.text ?? "",
    starts: p.starts,
    ends: p.ends,
    place: p.place,
    calendar: p.source_name || t("schedule.pane.calendar_own"),
    open: p.entry || p.event_page ? () => window.location.assign(viewHref(recordView(p.entry ? "event" : EVENT_PAGE, p.entry ? entryOnDate(p.entry, p.occurrence) : (p.event_page ?? "")))) : undefined,
    extra: <EntryActs entry={p.entry} occurrence={p.occurrence} page={p.event_page} link={p.calendar_link} starts={p.starts} ends={p.ends} />,
  }));
  const later = line.other_starts ?? line.starts ?? line.due ?? "";
  const on = line.due ?? later;
  const dayWord = on ? weekdayLong(on) : "";
  return <ClashPanel sides={sides} facts={{ state: line.state === "travel" ? "travel" : "overlap", minutes: line.minutes ?? 0, travel: line.travel_minutes ?? 0 }} dayWord={dayWord} fineKey={line.key} weight="secondary" />;
}
