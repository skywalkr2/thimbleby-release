// What each AI account can do (design 6.16, 7.16), as one grid on its own page: kinds of work down the side, one column for
// each account and model. Pass rate comes first, because a cheap wrong answer costs the person a correction; the cost of a
// right answer only matters among the models that pass, and the cheapest of those in each row is marked, which is the one
// the assistant would choose. A rate under the minimum has an icon and words, an old measurement counts as unknown, and a
// model nobody measured offers Measure with its price first, asking before a cost above the amount the person set. It
// shows the account's own name and the short model name the person chose, never the model's own name.
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, ApiError, type S } from "../lib/api";
import { HARDER, useAccountActs } from "../lib/ai-account-acts";
import { accountName, orderAccounts } from "../lib/ai-accounts";
import { bestOf, cellState, gridOf, type Column, type SkillCell } from "../lib/ai-compare";
import { useMoney } from "../lib/money";
import { problemText } from "../lib/problem";
import { useToasts } from "../lib/toasts";
import { settingsView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { BackLink } from "../ui/BackLink";
import { Button } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { Skeleton } from "../ui/Skeleton";
import styles from "./AiCompare.module.css";

import { EmptyState } from "../ui/EmptyState";
const percent = (share: number) => Math.round(share * 100);

export function AiCompare(props: { onBack: () => void; /** Opens where an account is added; the empty page offers it as a button. */ onAdd?: () => void }) {
  const { t } = useWords();
  const money = useMoney();
  const client = useQueryClient();
  const { push } = useToasts();
  const acts = useAccountActs();
  const accounts = useQuery({ queryKey: ["ai-accounts"], queryFn: api.aiAccounts });
  const endpoints = useQuery({ queryKey: ["ai-endpoints"], queryFn: api.endpoints });
  // While a measuring the person asked for runs, the grid looks again now and then, so it fills in as the numbers arrive.
  const skills = useQuery({
    queryKey: ["ai-skills"],
    queryFn: api.aiSkills,
    refetchInterval: (query) =>
      query.state.data?.accounts.some((a) => a.models.some((m) => m.measure === "waiting" || m.measure === "measuring")) ? 3000 : false,
  });
  const accountsFailure = useLoadFailure(accounts);
  const skillsFailure = useLoadFailure(skills);
  // Which column asked for a go above the amount the person set, and the header's own.
  const [asking, setAsking] = useState<string | null>(null);
  const [problems, setProblems] = useState<string[]>([]);

  const real = (accounts.data ?? []).filter((a) => a.adapter !== "stub");
  const ordered = orderAccounts(real);
  const nameOf = (account: string) => {
    const a = real.find((x) => x.name === account);
    return a ? accountName(a, endpoints.data?.find((e) => e.id === a.kind), t) : account;
  };
  const grid = skills.data ? gridOf(ordered.map((a) => a.name), skills.data.accounts) : { columns: [] as Column[], rows: [] };
  const columnKey = (c: Column) => `${c.account}/${c.model}`;
  const modelWords = (short: string) =>
    short === "everyday" ? t("ai_compare.model.everyday") : short === "harder" ? t("ai_compare.model.harder") : t("ai_compare.model.other", { short });
  const headOf = (c: Column) => t("ai_compare.column", { name: nameOf(c.account), model: modelWords(c.model) });

  // What measuring each account would cost, for "Measure again", and each model that has something unmeasured, for its cells.
  const wantsMeasure = (c: Column) => grid.rows.some((r) => ["none", "old"].includes(cellState(c.skills.find((s) => s.id === r.id))));
  const columnCost = useQueries({
    queries: grid.columns.map((c) => ({
      queryKey: ["ai-measure-estimate", c.account, c.model],
      queryFn: () => api.measureEstimate(c.account, c.model),
      enabled: wantsMeasure(c),
      retry: false,
      staleTime: 60_000,
    })),
  });
  const accountNames = ordered.map((a) => a.name);
  /** The top price of a test as a button says it: "at most $0.12", or "under 1¢" when it is under a cent. */
  const under = (usd: number) => usd > 0 && usd < 0.01;
  const priced = (usd: number, tiny: string, normal: string) => (under(usd) ? t(tiny) : t(normal, { amount: money(usd) }));
  /** The kind of work a column's model does: the harder one is the "deep" kind, any other the everyday kind. */
  const tierOf = (c: Column) => (c.model === HARDER ? "deep" : "routine");
  const [using, setUsing] = useState<string | null>(null);
  const use = async (c: Column) => {
    setProblems([]);
    setUsing(columnKey(c));
    try {
      await acts.save(
        (fingerprint) => api.changeAccount(c.account, { fingerprint, use: { [tierOf(c)]: c.model } }),
        t("ai_compare.use_done", { name: nameOf(c.account), model: modelWords(c.model) }),
      );
      await client.invalidateQueries({ queryKey: ["ai-accounts"] });
    } catch (err) {
      setProblems([err instanceof ApiError && err.detail ? err.detail : problemText(err, t)]);
    } finally {
      setUsing(null);
    }
  };
  const inUse = (c: Column) => !!real.find((a) => a.name === c.account)?.used_for.includes(tierOf(c));
  // Whether any kind of work has a result yet; until one has, the page says nothing is measured rather than showing a grid of blanks.
  const anyResult = grid.columns.some((c) => c.skills.some((s) => ["pass", "below", "old"].includes(cellState(s))));
  const accountCost = useQueries({
    queries: accountNames.map((name) => ({
      queryKey: ["ai-measure-estimate", name, "all"],
      queryFn: () => api.measureEstimate(name),
      retry: false,
      staleTime: 60_000,
    })),
  });
  const costOf = (c: Column) => columnCost[grid.columns.indexOf(c)]?.data;
  const pricingColumn = (c: Column) => columnCost[grid.columns.indexOf(c)]?.isLoading === true;
  const total = accountCost.every((q) => q.data) && accountCost.length > 0 ? accountCost.reduce((sum, q) => (sum === null || q.data?.usd == null ? null : sum + q.data.usd), 0 as number | null) : null;
  const limit = accountCost.find((q) => q.data)?.data?.confirm_above_usd ?? 0;
  // The price is on the button before anything is clicked: until it is worked out the button says so, and waits.
  const pricing = accountCost.some((q) => q.isPending);
  const known = accountCost.find((q) => q.data)?.data;
  const running = grid.columns.filter((c) => c.measure === "measuring");
  const waiting = grid.columns.filter((c) => c.measure === "waiting");
  const failed = grid.columns.filter((c) => c.measure === "failed");
  /** A test that stopped is said once: above the grid when it cost something or there is no grid yet, else in its cells. */
  const saidAbove = (c: Column) => !anyResult || (c.spent ?? 0) > 0;
  // Every account's test counts toward the same daily limit, so all of them together may pass what is left today.
  const allPassLimit = accountCost.some((q) => q.data?.passes_limit) || (total != null && known != null && total > known.left_today_usd);
  const allNeedGo = accountCost.some((q) => q.data?.needs_go) || (total != null && total > limit) || allPassLimit;

  const run = async (account: string, body: S["AiMeasureIn"]) => {
    try {
      const started = await api.measure(account, body);
      await client.invalidateQueries({ queryKey: ["ai-skills"] });
      push({ message: started.started.length ? t("ai_compare.started") : t("ai_compare.nothing") });
    } catch (err) {
      // Said with the account's name and kept beside the others', so one that started never hides one that was refused.
      const why = err instanceof ApiError && err.detail ? err.detail : problemText(err, t);
      setProblems((said) => [...said, t("ai_compare.refused_named", { name: nameOf(account), why })]);
    }
  };
  const measureColumn = async (c: Column, confirmed: boolean) => {
    const estimate = costOf(c);
    if (estimate?.needs_go && !confirmed) {
      setAsking(columnKey(c));
      return;
    }
    setAsking(null);
    setProblems([]);
    await run(c.account, { model: c.model, confirmed: !!estimate?.needs_go });
  };
  const measureAll = async (confirmed: boolean) => {
    if (allNeedGo && !confirmed) {
      setAsking("*");
      return;
    }
    setAsking(null);
    setProblems([]);
    for (const name of accountNames) await run(name, { confirmed: allNeedGo });
  };

  const [stopping, setStopping] = useState<string | null>(null);
  const stop = async (c: Column) => {
    setProblems([]);
    setStopping(columnKey(c));
    try {
      await api.stopMeasure(c.account, c.model);
      // What is finished isn't run again, so the price of the rest is worked out anew.
      await Promise.all([client.invalidateQueries({ queryKey: ["ai-skills"] }), client.invalidateQueries({ queryKey: ["ai-measure-estimate"] })]);
    } catch (err) {
      setProblems([t("ai_compare.refused_named", { name: nameOf(c.account), why: err instanceof ApiError && err.detail ? err.detail : problemText(err, t) })]);
    } finally {
      setStopping(null);
    }
  };
  /** How far a test is and what it has cost, as one sentence each; nothing before it starts. */
  const soFar = (c: Column) =>
    [c.total > 0 ? t("ai_compare.done_of", { done: c.done, total: c.total }) : "", c.costUnknown ? t("ai_compare.spent_unknown") : c.spent != null ? t("ai_compare.spent", { amount: money(c.spent) }) : ""].filter(Boolean).join(" ");
  const stopButton = (c: Column) => (
    <Button size="sm" loading={stopping === columnKey(c)} aria-label={t("ai_compare.stop_named", { name: headOf(c) })} onClick={() => void stop(c)}>
      {t("ai_compare.stop")}
    </Button>
  );

  const when = (days: number) => (days <= 0 ? t("ai_skills.age_today") : days === 1 ? t("ai_skills.age_yesterday") : t("ai_skills.age_days", { days }));

  const cell = (c: Column, skill: SkillCell | undefined, best: boolean, only: boolean) => {
    const state = cellState(skill);
    const estimate = costOf(c);
    const key = columnKey(c);
    const measuring = c.measure === "waiting" || c.measure === "measuring";
    const detail = skill
      ? [
          skill.runs > 0 ? t("ai_compare.right_of", { passes: skill.passes, runs: skill.runs }) : "",
          skill.cost_per_pass_usd != null && skill.cost_per_pass_usd > 0 ? t("ai_compare.cost", { amount: money(skill.cost_per_pass_usd) }) : "",
          when(skill.age_days ?? 0) + (state === "old" ? ` ${t("ai_compare.old")}` : ""),
        ]
          .filter(Boolean)
          .join(" · ")
      : "";
    const measureButton =
      state === "pass" || state === "below" ? null : measuring ? (
        <p className={styles.small}>{t(c.measure === "waiting" ? "ai_compare.waiting" : "ai_compare.measuring")}</p>
      ) : asking === key ? (
        <>
          <p className={styles.confirm} role="alert">
            {estimate?.passes_limit
              ? t("ai_compare.confirm_limit", { amount: money(estimate.usd ?? 0), left: money(estimate.left_today_usd) })
              : t("ai_compare.confirm", { amount: money(estimate?.usd ?? 0), limit: money(estimate?.confirm_above_usd ?? 0) })}
          </p>
          <div className={styles.actions}>
            <Button size="sm" variant="primary" onClick={() => void measureColumn(c, true)}>
              {t("ai_compare.confirm_go")}
            </Button>
            <Button size="sm" variant="quiet" onClick={() => setAsking(null)}>
              {t("ai_compare.confirm_cancel")}
            </Button>
          </div>
        </>
      ) : (
        <div className={styles.actions}>
          <Button
            size="sm"
            aria-label={t("ai_compare.measure_named", { name: nameOf(c.account), model: modelWords(c.model) })}
            disabled={pricingColumn(c)}
            onClick={() => void measureColumn(c, false)}
          >
            {pricingColumn(c) ? t("ai_compare.working_out") : estimate?.usd == null ? t("ai_compare.measure_unpriced") : priced(estimate.usd, "ai_compare.measure_tiny", "ai_compare.measure_cost")}
          </Button>
          {!pricingColumn(c) && estimate?.usd == null && <p className={styles.small}>{t("ai_compare.price_unknown")}</p>}
        </div>
      );
    return (
      <td key={key} className={best ? styles.best : undefined}>
        <div className={styles.cell}>
          {state === "none" ? (
            <p className={styles.value} data-state="none">
              <Icon name="minus" size={16} />{" "}
              {t("ai_compare.not_measured")}
            </p>
          ) : (
            <p className={styles.value} data-state={state}>
              {state === "below" && <Icon name="alert" size={16} />}
              {percent(skill?.pass_rate ?? 0)}%
            </p>
          )}
          {state !== "none" && <p className={styles.small}>{state === "below" ? `${t("ai_compare.below", { percent: percent(skills.data?.min_score ?? 0) })} · ${detail}` : detail}</p>}
          {state === "old" && <p className={styles.small}>{t("ai_compare.counts_unknown")}</p>}
          {c.measure === "failed" && !saidAbove(c) && state !== "pass" && state !== "below" && (
            <p className={styles.small} role="status">
              {t("ai_compare.failed", { why: c.measure_why ?? "" })}
            </p>
          )}
          {best && (
            <p className={styles.mark}>
              <Icon name="check" size={16} />{" "}
              {t(only ? "ai_compare.only" : "ai_compare.cheapest")}
            </p>
          )}
          {state !== "none" && inUse(c) && (
            <p className={styles.small} data-in-use="">
              <Icon name="check" size={16} /> {t("ai_compare.in_use")}
            </p>
          )}
          {best && !inUse(c) && (
            <div className={styles.actions}>
              <Button
                size="sm"
                variant="primary"
                disabled={using !== null}
                aria-label={t("ai_compare.use_named", { name: nameOf(c.account), model: modelWords(c.model) })}
                onClick={() => void use(c)}
              >
                {t("ai_compare.use")}
              </Button>
            </div>
          )}
          {measureButton}
        </div>
      </td>
    );
  };

  const header = (
    <>
      <div className="heading">
        <h2 id="ai-compare-title" tabIndex={-1} data-section-heading="">
          {t("ai_compare.title")}
        </h2>
        {accountNames.length > 0 && (
          <div className={styles.actions}>
            <Button
              variant={anyResult ? "secondary" : "primary"}
              disabled={pricing}
              aria-describedby={known ? "ai-compare-cost-note" : undefined}
              onClick={() => void measureAll(false)}
            >
              {pricing
                ? t("ai_compare.working_out")
                : anyResult
                  ? total == null
                    ? t("ai_compare.measure_all_unpriced")
                    : priced(total, "ai_compare.measure_all_tiny", "ai_compare.measure_all_cost")
                  : total == null
                    ? t("ai_compare.test_all")
                    : priced(total, "ai_compare.test_all_tiny", "ai_compare.test_all_cost")}
            </Button>
          </div>
        )}
      </div>
      <div className={styles.back}>
        <BackLink label={t("ai_compare.back")} name={t("record.back_named", { where: t("ai_compare.back") })} href={viewHref(settingsView("ai"))} onClick={props.onBack} />
      </div>
      {accountNames.length > 0 && !pricing && total == null && <p className={styles.sub}>{t("ai_compare.price_unknown")}</p>}
      {skills.data && <p className={styles.sub}>{t("ai_compare.sub", { percent: percent(skills.data.min_score) })}</p>}
      {known && (
        <p className={styles.sub} id="ai-compare-cost-note">
          {t("ai_compare.cost_note", { ask: money(known.confirm_above_usd), left: money(known.left_today_usd), day: money(known.per_day_usd) })}
        </p>
      )}
      {(running.length > 0 || waiting.length > 0) && (
        <div className={styles.progress} role="status" data-measuring="">
          {running.map((c) => (
            <div key={columnKey(c)} className={styles.running}>
              <p>
                {t("ai_compare.progress", { names: headOf(c) })} {soFar(c)}
              </p>
              {stopButton(c)}
            </div>
          ))}
          {waiting.map((c) => (
            <div key={columnKey(c)} className={styles.running}>
              <p>{t("ai_compare.progress_waiting", { names: headOf(c) })}</p>
              {stopButton(c)}
            </div>
          ))}
        </div>
      )}
      {failed.filter(saidAbove).map((c) => (
        <p key={columnKey(c)} className="problem-note" role="status">
          {t("ai_compare.failed_named", { name: headOf(c), why: c.measure_why ?? "" })} {c.costUnknown ? c.done > 0 && soFar(c) : c.spent != null && c.spent > 0 ? soFar(c) : ""}
        </p>
      ))}
      {asking === "*" && (
        <div role="alert">
          <p className={styles.confirm}>
            {allPassLimit
              ? t("ai_compare.confirm_limit", { amount: money(total ?? 0), left: money(known?.left_today_usd ?? 0) })
              : t("ai_compare.confirm", { amount: money(total ?? 0), limit: money(limit) })}
          </p>
          <div className={styles.actions}>
            <Button size="sm" variant="primary" onClick={() => void measureAll(true)}>
              {t("ai_compare.confirm_go")}
            </Button>
            <Button size="sm" variant="quiet" onClick={() => setAsking(null)}>
              {t("ai_compare.confirm_cancel")}
            </Button>
          </div>
        </div>
      )}
      {problems.map((words) => (
        <p key={words} className="problem-note" role="alert">
          {words}
        </p>
      ))}
    </>
  );

  return (
    <section className="panel-section" aria-labelledby="ai-compare-title">
      {header}
      {accountsFailure.failed || skillsFailure.failed ? (
        <LoadFailed message={t("ai_compare.load_failed")} onRetry={() => void skills.refetch()} />
      ) : !skills.data || !accounts.data ? (
        <Skeleton />
      ) : accountNames.length === 0 ? (
        <EmptyState
          text={t("ai_compare.empty")}
          action={props.onAdd ? { label: t("ai_accounts.add"), onClick: props.onAdd } : null}
        />
      ) : !anyResult ? (
        // While tests run, or when one failed (said above, in its place), the page doesn't also say nothing is measured.
        running.length > 0 || waiting.length > 0 || failed.length > 0 ? null : (
          <EmptyState data-nothing-measured="" text={t("ai_compare.nothing_measured")} />
        )
      ) : (
        <div className={styles.scroll} role="region" aria-label={t("ai_compare.title")} tabIndex={0}>
          <table className={styles.grid}>
            <thead>
              <tr>
                <th scope="col">{t("ai_compare.kind")}</th>
                {grid.columns.map((c) => (
                  <th key={columnKey(c)} scope="col">
                    {headOf(c)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {grid.rows.map((row) => {
                const cells = grid.columns.map((c) => c.skills.find((s) => s.id === row.id));
                const best = bestOf(cells);
                return (
                  <tr key={row.id}>
                    <th scope="row">
                      {row.label}
                      {row.description && (
                        <>
                          {" "}
                          <span className={styles.meaning}>{row.description}</span>
                        </>
                      )}
                    </th>
                    {grid.columns.map((c, i) => cell(c, cells[i], best?.index === i, !!best?.only))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

