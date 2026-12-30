// The week (design 7.7), across projects: what is due by its end, who is waiting on the person and which meetings to hold. Today has no
// card for it; an empty Today says from it when the next to-do is due.
import { useQuery } from "@tanstack/react-query";
import { api, type S } from "../lib/api";
import { onSide, type SideChoice } from "../lib/sides";

type Week = S["ThisWeekView"];

export function useThisWeek() {
  return useQuery({ queryKey: ["today", "week"], queryFn: api.thisWeek });
}

/** The week as one side's: what is on that side or on none. A person waiting from several sides has a row for each side, so
 * under All their rows are one (the counts added, the earliest day kept) and under a side only that side's count shows. */
export function weekOn(week: Week, choice: SideChoice): Week {
  const waiting = new Map<string, Week["waiting"][number]>();
  for (const w of week.waiting) {
    if (!onSide(w.side, choice, w.views)) continue;
    const held = waiting.get(w.person);
    waiting.set(w.person, held ? { ...held, count: held.count + w.count, due: [held.due, w.due].filter((d): d is string => !!d).sort()[0] ?? null } : w);
  }
  return {
    ...week,
    due: week.due.filter((d) => onSide(d.side, choice, d.views, !!d.project_name)),
    waiting: [...waiting.values()],
    meetings: week.meetings.filter((m) => onSide(m.side, choice, m.views)),
  };
}
