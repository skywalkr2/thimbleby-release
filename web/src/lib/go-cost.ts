// What work the person starts with one go would cost, in one set of words for every such go: Today's source intake, first go and
// catch-up lines, and the confirmation a held reading opens. An estimate covers only the work that has one, so a batch where some
// work has no estimate says its subtotal is for the priced work and the rest has no known price, and a maximum is only ever the
// priced work's. Work with no estimate is "Price unknown". It is said to use the plan's allowance only when every AI account is a
// flat-rate subscription (`useFlatPlan`), the one case where that coverage is established; a check, a sign-in or a missing price
// never establishes it.
import { atMost } from "../components/LookBack";
import { useFlatPlan } from "./flat-plan";
import { useEstimate, useMoney } from "./money";
import { useWords } from "./wording";

/** The pricing fields a go's line carries: the priced work's estimate and its maximum, and how many items have no estimate. */
export interface GoPrice {
  estimate_usd?: number | null;
  estimate_max_usd?: number | null;
  unpriced: number;
}

/** The cost in words: "About $0.20 in all.", "About $0.20 for the priced work. Price unknown for the rest.", "Price unknown." */
export function useGoCost(): (price: GoPrice) => string {
  const { t } = useWords();
  const estimate = useEstimate();
  const money = useMoney();
  const flat = useFlatPlan();
  return (price) => {
    const cost = estimate(price.estimate_usd);
    if (cost === null) return t(flat ? "go_cost.plan" : "go_cost.unknown");
    const most = atMost(price, money);
    const kind = price.unpriced > 0 ? (flat ? "plan_partly" : "partly") : "priced";
    return t(most !== null ? `go_cost.${kind}_max` : `go_cost.${kind}`, { cost, most: most ?? "" });
  };
}
