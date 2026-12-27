// The line on What the assistant did that says something from this list waits for the person's working hours before it shows on
// Today, until when, and a button that shows it now (design 6.35). Drawn only while something waits. Showing it sends nothing.
import { useQuery } from "@tanstack/react-query";
import { useAct } from "../lib/act";
import { api } from "../lib/api";
import { wallWhen } from "../lib/dates";
import { useSideFilter } from "../lib/sides";
import { useWords } from "../lib/wording";
import { Banner } from "../ui/Banner";
import { Button } from "../ui/Button";

export function HeldForHours() {
  const { tn } = useWords();
  const act = useAct();
  const side = useSideFilter();
  const held = useQuery({ queryKey: ["today", "held"], queryFn: api.todayHeld });
  // Under one side's filter it speaks of that side's and of what is on no side, as the list does.
  const groups = (held.data?.sides ?? []).filter((g) => side.shows(g.side));
  const count = groups.reduce((sum, g) => sum + g.count, 0);
  const until = groups.map((g) => g.until).sort((a, b) => Date.parse(a) - Date.parse(b))[0];
  if (count === 0 || !until) return null;
  const show = () => void act(api.showHeld, () => ({ message: tn("changes.for_hours.shown", count) }), undefined, { once: "held-shown" });
  return (
    <Banner tone="info" data-section="held" action={<Button onClick={show}>{tn("changes.for_hours.show", count)}</Button>}>
      {tn("changes.for_hours", count, { time: wallWhen(until) })}
    </Banner>
  );
}
