// The first go (design 7.8): until the person's first go in a workspace, AI runs wait, and Today shows them as one line
// with how many there are and what they would cost together (the engine counts them, with the sorting run the go also makes).
import { useGoCost } from "./go-cost";
import { useWords } from "./wording";

export interface FirstGo {
  /** How many runs wait for the first go. */
  count: number;
  /** What the runs that have a price would cost together, or null when none has one. */
  estimate: number | null;
  /** The most the priced runs could cost, when it is more than the estimate. */
  estimate_max?: number | null;
  /** How many of the runs have no price. */
  unpriced: number;
}

/** The line's words: "Start the assistant: 12 items. About $0.30 in all.", with the cost said as every go says it
 * (`useGoCost`): a subtotal for the priced work, and "Price unknown" for work with no estimate. */
export function useFirstGoText(): (first: FirstGo) => string {
  const { t, tn } = useWords();
  const goCost = useGoCost();
  return (first) =>
    t("go_cost.line", {
      what: tn("first_go.items", first.count),
      cost: goCost({ estimate_usd: first.estimate, estimate_max_usd: first.estimate_max, unpriced: first.unpriced }),
    });
}
