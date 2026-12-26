// Knowledge (design 7.18): what the assistant has learned about how the person works, and where they control it. One page,
// top to bottom: what is followed (in plain groups, with how often it was used), their own words with what each means, and
// behind a link what has not been used in a while and what was taken out. Nothing here waits for an approval: what was learned
// is in use, with That's wrong to take it out; what the person said themselves has Stop using. One primary action per row; the
// rest is in the row's menu. Every act is at once, with an undo toast.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api, type S } from "../lib/api";
import { useReviewTime } from "../lib/review-time";
import { useKnowledgeActs } from "../lib/knowledge-acts";
import { isLearned, itemsOf, reachWords, sectionsOf, seenWords, usedWords, type Item } from "../lib/knowledge";
import { outsideMark } from "../lib/outside-mark";
import { useReachNames } from "../lib/reach";
import { useSettingEdits } from "../lib/use-setting-edits";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { Row } from "../ui/Row";
import { Skeleton } from "../ui/Skeleton";
import { KeptDocuments, useKeptDocuments } from "./DocumentAuthor";
import { Glossary } from "./Glossary";
import { LimitForm } from "./NarrowForm";
import { OriginLink } from "./Origin";
import { RowMenu, type MenuAction } from "./RowMenu";
import styles from "./Knowledge.module.css";

import { PageHeader } from "../ui/PageHeader";
export function Knowledge(props: { onOpenReview: () => void }) {
  const words = useWords();
  const { t, tn } = words;
  useReviewTime("knowledge");
  const entries = useQuery({ queryKey: ["knowledge"], queryFn: api.knowledge });
  const rules = useQuery({ queryKey: ["knowledge", "rules"], queryFn: api.knowledgeRules });
  const review = useQuery({ queryKey: ["knowledge", "rules", "review"], queryFn: api.ruleReview });
  const reach = useReachNames();
  const settings = useSettingEdits();
  const page = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const documents = useKeptDocuments();
  const [acted, setActed] = useState(0);
  // After an act the row it was on usually leaves the list; keyboard focus moves to what is now first.
  useEffect(() => {
    if (acted === 0) return;
    (page.current?.querySelector<HTMLElement>("[data-row]") ?? heading.current)?.focus();
  }, [acted]);

  const now = new Date();
  const days = review.data?.days;
  const all = useMemo(() => (entries.data && rules.data ? itemsOf(entries.data, rules.data) : []), [entries.data, rules.data]);
  const sections = sectionsOf(all, now, days);
  const flagged = review.data ? review.data.flagged.length : 0;
  const moved = review.data?.moved ?? 0;
  const entriesFailure = useLoadFailure(entries);
  const rulesFailure = useLoadFailure(rules);
  const failed = entriesFailure.failed || rulesFailure.failed;
  const loading = entries.isPending || rules.isPending;
  const plainWords = settings.item("language.known_terms");
  // What the person said in their own words, and what came with the app or an add-on, was not learned.
  const learned = all.some(isLearned);
  // Nothing at all: no lesson, rule, word or past entry, no answer about a document, and none of the person's plain words.
  const empty =
    all.length === 0 && !documents.data?.length && !(plainWords && Array.isArray(plainWords.value) && plainWords.value.length > 0);
  const shown = (item: Item) => ({ item, now, words, reach: reachWords(item.scope, reach.names, words), projects: reach.projectList, onActed: () => setActed((n) => n + 1) });
  const list = (items: Item[], label: string, as: "follows" | "idle" | "retired" | "setAside") => {
    const mark = outsideMark(items.map((i) => i.untrusted));
    return (
      <>
        {mark === "list" && <p className={styles.quiet}>{t("knowledge.outside")}</p>}
        <ul className={styles.list} aria-label={label}>
          {items.map((item) => (
            <KnowledgeRow key={item.id} {...shown(item)} as={as} marked={mark === "rows" && item.untrusted} />
          ))}
        </ul>
      </>
    );
  };

  return (
    <section ref={page} className="panel-section" aria-labelledby="knowledge-title">
      <PageHeader id="knowledge-title" headingRef={heading} focusable title={t("knowledge.title")} />
      <p className={styles.intro}>{t("knowledge.intro")}</p>
      {/* The page leads with what has been learned, and says so when nothing has, whatever else is followed; and the rules to look over are always reachable with their count. */}
      {!failed && !loading && !learned && (
        <section className={styles.part} aria-labelledby="knowledge-learned">
          <h2 id="knowledge-learned">{t("knowledge.learned.title")}</h2>
          <p className={styles.quiet}>{t("knowledge.nothing_yet")}</p>
        </section>
      )}
      {review.data && (
        <div className={styles.review} data-rules-to-look-over="">
          <p>
            <strong>{t("knowledge.review.count", { n: flagged })}</strong>
            {flagged > 0 ? ` ${tn("knowledge.review", flagged)}` : moved > 0 ? ` ${t("knowledge.review.moved")}` : ` ${t("knowledge.review.none")}`}
          </p>
          {(flagged > 0 || moved > 0) && (
            <Button size="sm" onClick={props.onOpenReview}>
              {t("knowledge.review.open")}
            </Button>
          )}
        </div>
      )}
      {failed ? (
        <LoadFailed
          message={t("knowledge.load_failed")}
          detail={[entries.error, rules.error].map((err) => (err instanceof ApiError && err.detail ? err.detail : null)).find(Boolean) ?? null}
          onRetry={() => {
            void entries.refetch();
            void rules.refetch();
          }}
        />
      ) : loading ? (
        <Skeleton />
      ) : empty ? null : (
        <>
          {sections.follows.length > 0 && (
            <section className={styles.part} aria-labelledby="knowledge-follows">
              <h2 id="knowledge-follows">{t("knowledge.follows.title")}</h2>
              {sections.follows.map(({ group, items }) => (
                <div key={group} className={styles.group}>
                  <h3>{t(`knowledge.group.${group}`)}</h3>
                  {list(items, t(`knowledge.group.${group}`), "follows")}
                </div>
              ))}
            </section>
          )}
        </>
      )}
      <KeptDocuments onActed={() => setActed((n) => n + 1)} />
      {/* A learned-items list that could not be read does not stop a word being added. */}
      {!loading && <Glossary entries={sections.words} now={now} onActed={() => setActed((n) => n + 1)} />}
      {!failed && !loading && (sections.idle.length > 0 || sections.retired.length > 0 || sections.setAside.length > 0) && (
        <details className="more-options">
          <summary>{t("knowledge.past.title")}</summary>
          {sections.idle.length > 0 && (
            <div className={styles.group}>
              <h3>{t("knowledge.past.idle")}</h3>
              <p className="hint">{t("knowledge.past.idle_hint", { days: days ?? 0 })}</p>
              {list(sections.idle, t("knowledge.past.idle"), "idle")}
            </div>
          )}
          {sections.retired.length > 0 && (
            <div className={styles.group}>
              <h3>{t("knowledge.past.retired")}</h3>
              {list(sections.retired, t("knowledge.past.retired"), "retired")}
            </div>
          )}
          {sections.setAside.length > 0 && (
            <div className={styles.group}>
              <h3>{t("knowledge.past.set_aside")}</h3>
              {list(sections.setAside, t("knowledge.past.set_aside"), "setAside")}
            </div>
          )}
        </details>
      )}
    </section>
  );
}

function KnowledgeRow(props: {
  item: Item;
  as: "follows" | "idle" | "retired" | "setAside";
  /** The row itself says it came from outside, because others in its list didn't. */
  marked: boolean;
  now: Date;
  words: ReturnType<typeof useWords>;
  reach: string;
  projects: S["ProjectView"][];
  onActed: () => void;
}) {
  const { t } = props.words;
  const { item } = props;
  const acts = useKnowledgeActs();
  const [narrowing, setNarrowing] = useState(false);
  const done = async (run: Promise<unknown>) => {
    await run;
    props.onActed();
  };
  const inUse = props.as === "follows" || props.as === "idle";
  const meta = [
    // What is no longer used says so, so state is never color alone.
    props.as === "retired" ? t("knowledge.status.retired") : "",
    props.as === "setAside" ? t("knowledge.status.set_aside") : "",
    // And why the assistant doesn't use it, which is all a word from mail ever says about it.
    props.as === "setAside" ? (item.asideFor ?? "") : "",
    t(`knowledge.from.${item.learnedFrom}`),
    props.marked ? t("knowledge.outside.row") : "",
    seenWords(item, props.words),
    item.enforced ? t("knowledge.enforced") : "",
    props.reach,
    usedWords(item, props.now, props.words),
  ].filter(Boolean);
  const menu: MenuAction[] = inUse ? [{ id: "narrow", label: t("knowledge.narrow"), run: () => setNarrowing(true) }] : [];
  const primary = inUse && item.activated ? (
    <Button size="sm" data-key="primary" aria-label={t("knowledge.wrong_named", { text: item.text })} onClick={() => void done(acts.wrong(item))}>
      {t("knowledge.wrong")}
    </Button>
  ) : inUse ? (
    <Button size="sm" data-key="primary" aria-label={t("knowledge.stop_named", { text: item.text })} onClick={() => void done(acts.retire(item))}>
      {t("knowledge.retire")}
    </Button>
  ) : props.as === "retired" || props.as === "setAside" ? (
    <Button size="sm" data-key="primary" aria-label={t("knowledge.reuse_named", { text: item.text })} onClick={() => void done(acts.reuse(item))}>
      {t("knowledge.reuse")}
    </Button>
  ) : null;
  // A word or name says what the assistant takes it to mean, so the person can tell whether it is right.
  const means = item.term && item.meaning && item.meaning !== item.term ? t("knowledge.thinks_means", { term: item.term, meaning: item.meaning }) : "";
  const extra = narrowing || item.origin || means;
  return (
    <Row title={item.text} meta={meta.join(" · ")} primary={primary} menu={<RowMenu label={item.text} actions={menu} />}>
      {extra && (
        <>
          {means && <p className={styles.means} data-means="">{means}</p>}
          {narrowing && (
            <LimitForm
              item={item}
              scope={item.scope}
              projects={props.projects}
              onCancel={() => setNarrowing(false)}
              onSaved={() => {
                setNarrowing(false);
                props.onActed();
              }}
            />
          )}
          <OriginLink origin={item.origin} />
        </>
      )}
    </Row>
  );
}
