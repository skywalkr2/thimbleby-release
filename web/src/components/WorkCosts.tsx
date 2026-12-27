// What each kind of work costs a day (design 7.9), with the spending on Settings' AI page: a table of what the assistant did in
// the last days, grouped by how hard the work was, with how many calls it took and what they cost on a day there was work.
// The dearest work of a group comes first. A call with no known price is said, so the amount is read as the least it cost.
import { useQuery } from "@tanstack/react-query";
import { useId } from "react";
import { api, type S } from "../lib/api";
import { useKindName, useTierName } from "../lib/ai-routing";
import { useSmallMoney } from "../lib/money";
import { useWords } from "../lib/wording";
import styles from "./WorkCosts.module.css";

type Tier = S["AiTierCost"];

export function WorkCosts() {
  const { t, tn, has } = useWords();
  const id = useId();
  const money = useSmallMoney();
  const count = (n: number) => n.toLocaleString();
  const tierName = useTierName();
  const kindName = useKindName();
  const accounts = useQuery({ queryKey: ["ai-accounts"], queryFn: api.aiAccounts });
  const view = useQuery({ queryKey: ["ai-routing"], queryFn: api.aiRouting });
  const costs = view.data?.costs;
  // Before there is an account there is nothing that costs anything; when the costs can't be read, the part below says so.
  if (!costs || (costs.days === 0 && !accounts.data?.length)) return null;
  const used = costs.tiers.filter((x) => x.runs > 0);
  const nameOf = (x: Tier) => (has(`work_costs.tier.${x.name}`) ? t(`work_costs.tier.${x.name}`) : (x.label ?? tierName(x.name)));
  const all = { runs: used.reduce((n, x) => n + x.runs, 0), unpriced_runs: used.reduce((n, x) => n + x.unpriced_runs, 0), cost_per_day_usd: used.reduce((n, x) => n + (x.cost_per_day_usd ?? 0), 0) };
  const amount = (x: { runs: number; unpriced_runs: number; cost_per_day_usd?: number | null }) =>
    x.unpriced_runs === x.runs ? t("work_costs.unknown") : money(x.cost_per_day_usd ?? 0);
  return (
    <section className="settings-group" aria-labelledby={id} data-work-costs="">
      <h3 id={id}>{t("work_costs.title")}</h3>
      <p className="hint">
        {costs.days === 0 ? t("work_costs.none", { window: costs.window_days }) : tn("work_costs.hint", costs.days, { window: costs.window_days })}
      </p>
      {used.length > 0 && (
        <table className={styles.table} aria-labelledby={id}>
          <thead>
            <tr>
              <th scope="col">{t("work_costs.col.work")}</th>
              <th scope="col">{t("work_costs.col.calls")}</th>
              <th scope="col">{t("work_costs.col.day")}</th>
            </tr>
          </thead>
          {used.map((x) => (
            <tbody key={x.name} data-tier-cost={x.name}>
              <tr className={styles.group}>
                <th scope="rowgroup">{nameOf(x)}</th>
                <td>{count(x.runs)}</td>
                <td>{amount(x)}</td>
              </tr>
              {/* Work that has no kinds of its own (checking an account) is the one line above. */}
              {(x.kinds ?? [])
                .filter((k) => k.name !== x.name)
                .map((k) => (
                  <tr key={k.name} data-kind-cost={k.name}>
                    <th scope="row">{kindName(k)}</th>
                    <td>{count(k.runs)}</td>
                    <td>{amount(k)}</td>
                  </tr>
                ))}
            </tbody>
          ))}
          <tfoot>
            <tr className={styles.group}>
              <th scope="row">{t("work_costs.all")}</th>
              <td>{count(all.runs)}</td>
              <td>{amount(all)}</td>
            </tr>
          </tfoot>
        </table>
      )}
      {all.unpriced_runs > 0 && <p className="hint">{tn("work_costs.unpriced", all.unpriced_runs)}</p>}
    </section>
  );
}
