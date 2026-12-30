// The week's goals on Today (design 7.7): one folded line that says how many wait to be confirmed or how many are kept, and opens in place
// to confirm or change them. It is not drawn while the Monday briefing is on Today (that form holds the same goals in full), nor in a
// week with no goals. The week's days off are on the Schedule card.
import type { ReactNode } from "react";
import { onSide, useSideFilter } from "../lib/sides";
import { useWords } from "../lib/wording";
import { RailPanel } from "./RailPanel";
import { Goals, useBrief } from "./BriefCard";
import { todayOn } from "../lib/dates";

/** `hidden`: the Monday briefing is showing, so this line gives way to it. */
export function useThisWeekCard(hidden: boolean): { settled: boolean; drawn: boolean; card: ReactNode } {
  const { t, tn } = useWords();
  const filter = useSideFilter();
  const monday = useBrief("monday");
  const goals = monday.data?.goals ?? null;
  const settled = !monday.isPending;
  // The person's own goals are theirs whole; a proposed one comes from a to-do, which may be on a side.
  const count = !goals ? 0 : goals.confirmed ? goals.goals.length : goals.proposed.filter((_, n) => onSide(goals.proposed_sides?.[n], filter.choice)).length;
  if (hidden || !goals || count === 0) return { settled, drawn: false, card: null };
  return {
    settled,
    drawn: true,
    card: (
      <RailPanel
        id="this-week"
        folded
        title={t(goals.first && goals.first > todayOn(new Date()) ? "rail.goals.title.next" : "rail.goals.title")}
        summary={tn(goals.confirmed ? "rail.goals.kept" : "rail.goals.to_confirm", count)}
      >
        <Goals goals={goals} untitled />
      </RailPanel>
    ),
  };
}
