// A connected calendar's event the app keeps no entry for (design 7.7): a read-only page with what the calendar says (its
// title, when, where, who is coming and which calendar it came from) and a link to open it there, with the address' real
// domain. It uses the record page's layout. Everything on it is the calendar's own words, so it is shown as text only.
import { useQuery } from "@tanstack/react-query";
import { api, type S } from "../lib/api";
import { clockDay, day, wallTime } from "../lib/dates";
import { useQueue } from "../lib/today";
import { viewHref, type View } from "../lib/views";
import { useWords } from "../lib/wording";
import { ClashDetail } from "./ClashDetail";
import { Skeleton } from "../ui/Skeleton";
import { Attendees } from "./Attendees";
import { domainOf } from "./SafeText";
import { AddressText } from "../ui/AddressText";
import { ButtonLink } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { PageHeader } from "../ui/PageHeader";
import { DefinitionList, Definition } from "../ui/DefinitionList";
type T = ReturnType<typeof useWords>["t"];

/** The page's address names the event and the date of it that was opened: the snapshot, an at sign, then the date's start. */
const split = (id: string): { snapshot: string; start?: string } => {
  const at = id.indexOf("@");
  return at < 0 ? { snapshot: id } : { snapshot: id.slice(0, at), start: id.slice(at + 1) };
};

/** When the event is, in words: a day for an all-day event (a range of days when it has several), else the day and the
 * time, with the end after it. */
function whenText(event: S["ConnectedEventView"], t: T): string {
  if (event.all_day) {
    return event.end ? t("schedule.event.all_day_range", { start: day(event.start), end: day(event.end) }) : t("schedule.event.all_day", { date: day(event.start) });
  }
  if (!event.end) return t("schedule.event.day_and_time", { date: day(event.start), time: wallTime(event.start) });
  if (clockDay(event.end) === clockDay(event.start)) {
    return t("schedule.event.range_same_day", { date: day(event.start), start: wallTime(event.start), end: wallTime(event.end) });
  }
  return t("schedule.event.range_other_day", {
    start: t("schedule.event.day_and_time", { date: day(event.start), time: wallTime(event.start) }),
    end: t("schedule.event.day_and_time", { date: day(event.end), time: wallTime(event.end) }),
  });
}

export function ConnectedEventPage(props: { id: string; onBack: () => void; backView?: View; backLabel?: string }) {
  const { t } = useWords();
  const { snapshot, start } = split(props.id);
  const found = useQuery({ queryKey: ["schedule-event", snapshot, start ?? ""], queryFn: () => api.scheduleEvent(snapshot, start), retry: false });
  const watch = useQuery({ queryKey: ["watch"], queryFn: api.watchSources });
  const event = found.data;
  // A clash line of Today that names this event: what it clashes with is shown here, so the page opened from it has something to decide on.
  const queue = useQueue();
  const clash = (queue.data ?? []).find((l) => l.kind === "clash" && (l.event_page === props.id || l.other_event_page === props.id || (l.items ?? []).some((part) => part.event_page === props.id)));
  // An event that is gone keeps the name the clash line gave it, so the page still says which meeting it was.
  const named = clash
    ? clash.event_page === props.id
      ? clash.text
      : clash.other_event_page === props.id
        ? clash.other
        : (clash.items ?? []).find((part) => part.event_page === props.id)?.text
    : undefined;
  const goneAt = found.isError && start ? t("schedule.event.day_and_time", { date: day(start), time: wallTime(start) }) : "";
  const calendar = event ? ((watch.data ?? []).find((s) => s.id === event.source)?.label ?? t("schedule.event.calendar_unknown")) : "";
  const rows: Array<{ name: string; label: string; value: string }> = event
    ? [
        { name: "when", label: t("schedule.event.when"), value: whenText(event, t) },
        ...(event.where ? [{ name: "where", label: t("schedule.event.where"), value: event.where }] : []),
        { name: "calendar", label: t("schedule.event.calendar"), value: calendar },
        ...(event.repeats ? [{ name: "repeats", label: t("schedule.event.repeats"), value: event.repeats }] : []),
        ...(event.cancelled ? [{ name: "status", label: t("schedule.event.status"), value: t("today.agenda.called_off") }] : []),
      ]
    : [];
  return (
    <section className="panel-section record-page" aria-labelledby="record-title">
      <PageHeader
        id="record-title"
        title={event?.title ?? (found.isError && named ? named : t("schedule.event.kind"))}
        subtitle={
          event ? (
            <>
              <span>{t("schedule.event.kind")}</span> · <span>{t("schedule.event.note")}</span>
            </>
          ) : undefined
        }
        back={{ label: (props.backLabel ?? t("nav.home")), name: t("record.back_named", { where: (props.backLabel ?? t("nav.home")) }), href: viewHref(props.backView ?? "today"), onClick: props.onBack }}
        primary={
          event?.link && domainOf(event.link) ? (
            <span className="link">
              <ButtonLink variant="primary" href={event.link} target="_blank" rel="noopener noreferrer">
                {t("schedule.open_calendar")}
              </ButtonLink>{" "}
              <span className="domain">{t("link.domain", { domain: domainOf(event.link) ?? "" })}</span>
            </span>
          ) : undefined
        }
      />
      {found.isPending && <Skeleton />}
      {found.isError && <EmptyState text={goneAt ? t("schedule.event.gone_at", { when: goneAt }) : t("schedule.event.gone")} />}
      {event && (
        <div className="record-main">
          <section aria-labelledby="record-details">
            <div className="heading">
              <h2 id="record-details">{t("record.details")}</h2>
            </div>
            <DefinitionList>
              {rows.map((row) => (
                <Definition key={row.name} data-detail={row.name}>
                  <dt>{row.label}</dt>
                  <dd><AddressText text={row.value} /></dd>
                </Definition>
              ))}
            </DefinitionList>
          </section>
          {clash && (
            <section aria-labelledby="record-clash" data-event-clash="">
              <div className="heading">
                <h2 id="record-clash">{t("schedule.event.clash")}</h2>
              </div>
              <ClashDetail line={clash} />
            </section>
          )}
          <Attendees fields={{ organizer: event.organizer, attendees: event.attendees, invitation: false }} names={new Map()} />
        </div>
      )}
    </section>
  );
}
