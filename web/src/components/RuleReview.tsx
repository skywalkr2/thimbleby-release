// The rules review (design 6.22, 7.18): the standing rules the assistant was given and never showed applying, with how often
// each was given, how large what every run is sent is against its budget, and Stop using or Narrow on each. A rule left alone stays
// in use, and opening the list is enough: its line leaves Today until the next review.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, type S } from "../lib/api";
import { useKnowledgeActs } from "../lib/knowledge-acts";
import { reachWords } from "../lib/knowledge";
import { useReachNames } from "../lib/reach";
import { viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { Row } from "../ui/Row";
import { Skeleton } from "../ui/Skeleton";
import { LimitForm } from "./NarrowForm";
import { RowMenu } from "./RowMenu";
import styles from "./Knowledge.module.css";

import { EmptyState } from "../ui/EmptyState";
import { PageHeader } from "../ui/PageHeader";
/** The share of the budget from which the size of what every task is sent is shown. */
const SIZE_SHOWN_FROM = 0.8;

export function RuleReview(props: { onBack: () => void }) {
  const words = useWords();
  const { t, tn } = words;
  const review = useQuery({ queryKey: ["knowledge", "rules", "review"], queryFn: api.ruleReview });
  const failure = useLoadFailure(review);
  const reach = useReachNames();
  const list = useRef<HTMLUListElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const [acted, setActed] = useState(0);
  // After an act the row it was on leaves the list; keyboard focus moves to what is now first.
  useEffect(() => {
    if (acted === 0) return;
    (list.current?.querySelector<HTMLElement>("[data-row]") ?? heading.current)?.focus();
  }, [acted]);
  const found = review.data;
  // The list was opened, so it was looked over: nothing here has to be decided for its line to leave Today.
  const due = found?.due === true && found.flagged.length > 0;
  useEffect(() => {
    if (due) void api.ruleReviewNotNow().catch(() => undefined);
  }, [due]);
  return (
    <section className="panel-section" aria-labelledby="rules-review-title">
      <PageHeader
        id="rules-review-title"
        headingRef={heading}
        focusable
        title={t("rules_review.title")}
        back={{ label: t("rules_review.back"), href: viewHref("records/knowledge"), onClick: props.onBack }}
      />
      {failure.failed ? (
        <LoadFailed message={t("rules_review.load_failed")} onRetry={() => void review.refetch()} />
      ) : !found ? (
        <Skeleton />
      ) : (
        <div className={styles.lookOver} data-wide-rows="">
          {found.flagged.length > 0 && (
            <p className={styles.intro}>{t("rules_review.intro", { days: found.days })}</p>
          )}
          {/* The size of what every task is sent is a number to act on only when it is near its limit. */}
          {(found.stable_chars >= found.stable_budget * SIZE_SHOWN_FROM || found.moved > 0) && (
            <div className={styles.sizes}>
              {found.stable_chars >= found.stable_budget * SIZE_SHOWN_FROM && <p>{t("rules_review.size", { size: found.stable_chars, budget: found.stable_budget })}</p>}
              {found.moved > 0 && <p>{tn("rules_review.moved", found.moved)}</p>}
            </div>
          )}
          {found.flagged.length === 0 ? (
            <EmptyState text={t("rules_review.empty")} />
          ) : (
            <ul ref={list} className={styles.list} aria-label={t("rules_review.list_label")}>
              {found.flagged.map((rule) => (
                <ReviewRow
                  key={rule.id}
                  rule={rule}
                  words={words}
                  reach={reachWords(rule.applies_to, reach.names, words)}
                  projects={reach.projectList}
                  onActed={() => setActed((n) => n + 1)}
                />
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

function ReviewRow(props: {
  rule: S["RuleReviewRule"];
  words: ReturnType<typeof useWords>;
  reach: string;
  projects: S["ProjectView"][];
  onActed: () => void;
}) {
  const { t, tn } = props.words;
  const { rule } = props;
  const acts = useKnowledgeActs();
  const [narrowing, setNarrowing] = useState(false);
  const text = rule.text || rule.name;
  const done = async (run: Promise<unknown>) => {
    await run;
    props.onActed();
  };
  return (
    <Row
      title={text}
      meta={[rule.present > 0 ? tn("rules_review.counts", rule.present) : "", props.reach].filter(Boolean).join(" · ")}
      primary={
        <Button size="sm" data-key="primary" aria-label={t("knowledge.stop_named", { text })} onClick={() => void done(acts.retire(rule))}>
          {t("knowledge.retire")}
        </Button>
      }
      menu={<RowMenu label={text} actions={[{ id: "narrow", label: t("knowledge.narrow"), run: () => setNarrowing(true) }]} />}
    >
      {narrowing && (
        <LimitForm
          item={{ ...rule, kind: "rule" }}
          scope={rule.applies_to}
          projects={props.projects}
          onCancel={() => setNarrowing(false)}
          onSaved={() => {
            setNarrowing(false);
            props.onActed();
          }}
        />
      )}
    </Row>
  );
}
