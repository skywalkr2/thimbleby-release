// A clash in the Schedule's side pane (design 7.7): the one clash panel (`ClashPanel`) for the entries the engine paired, from a card,
// a list row, a month's mark, a lane of the Timeline or an open entry's own line. Opening either entry moves the pane to its details.
import type { ClashGroup } from "../lib/calendar";
import { weekdayLong } from "../lib/dates";
import { useQueue } from "../lib/today";
import type { S } from "../lib/api";
import { ClashPanel, type ClashSide } from "./ClashPanel";
import type { Calendars, Entry } from "./ScheduleEntry";

type Pair = S["ScheduleClashView"];
const idOf = (e: { snapshot: string; start: string }): string => `${e.snapshot}#${e.start}`;

/** The key of the clash line Today holds for these entries: the engine names a run of clashes by its earliest pair. */
export function clashLineKey(pairs: readonly Pair[], items: readonly Entry[]): string | null {
  const ids = new Set(items.map((e) => `${e.snapshot}#${e.start}`));
  const mine = pairs.filter((p) => ids.has(idOf(p.first)) && ids.has(idOf(p.second))).sort((a, b) => a.second.start.localeCompare(b.second.start) || `${a.first.snapshot}${a.second.snapshot}`.localeCompare(`${b.first.snapshot}${b.second.snapshot}`));
  const lead = mine[0];
  return lead ? `clash:${lead.first.snapshot}:${lead.second.snapshot}:${lead.day}` : null;
}

export function ScheduleClash(props: { items: Entry[]; group: Pick<ClashGroup<Entry>, "overlap" | "travel" | "short">; date: string; pairs: readonly Pair[]; calendars: Calendars; onOpen: (entry: Entry, date: string | null) => void; onFine?: () => void }) {
  const queue = useQueue();
  // "It's fine" is the record Today's clash line makes, so it is offered only for a clash that line exists for (the days the assistant watches).
  const key = clashLineKey(props.pairs, props.items);
  const fineKey = key && (queue.data ?? []).some((l) => l.kind === "clash" && l.key === key) ? key : null;
  const sides: ClashSide[] = props.items.map((e) => ({
    title: e.title,
    starts: e.begins,
    ends: e.ends,
    place: e.where,
    calendar: e.own ? undefined : props.calendars.name(e.source),
    open: () => props.onOpen(e, props.date),
  }));
  const overlap = props.group.overlap > 0;
  return <ClashPanel sides={sides} facts={{ state: overlap ? "overlap" : "travel", minutes: overlap ? props.group.overlap : props.group.short, travel: props.group.travel }} dayWord={weekdayLong(props.date)} fineKey={fineKey} onFine={props.onFine} />;
}
