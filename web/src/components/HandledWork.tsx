// What the assistant did, the first view of Handled for you (design 7.20, 7.7): one row for each thing that came in or that the person
// asked for, under its day, newest first: what it was, a plain sentence of what was done, the time and how it stands now. A row
// opens in place into every single step: the input saved, each fact with the item it is on, each field with what it held before,
// each item made, each thing learned and each question with how it ended. What was done has its own way back on the step; nothing
// here asks for an approval. Beside the rows: the items of a new connection that are not read yet.
import { useQuery } from "@tanstack/react-query";
import { Fragment, useId, useState, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { useOneChange } from "../lib/change-details";
import { clockTime, day } from "../lib/dates";
import { useKnowledgeActs } from "../lib/knowledge-acts";
import { cut, cutGroups, usePages, type Pages } from "../lib/pages";
import { revealOrKeep } from "../lib/reveal";
import { useSides } from "../lib/sides";
import { toHash, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { FilteredEmpty } from "../ui/FilteredEmpty";
import { ItemList } from "../ui/ItemList";
import { Paged } from "../ui/Pager";
import { Pill, type PillTone } from "../ui/Pill";
import { Row, RowItem } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { Skeleton } from "../ui/Skeleton";
import { SourceReader } from "../ui/SourceReader";
import styles from "./Handled.module.css";
import { RightInstead } from "./RightInstead";
import { RowMenu } from "./RowMenu";
import { SaidRecords } from "./SaidRecords";
import { OpRow, type StepEnd } from "./WhatChanged";
import { undone } from "../lib/undo-outcome";

/** How many steps of one row are drawn before "{n} more". */
const STEPS_SHOWN = 10;

const STANDING: Record<S["HandledWorkRow"]["standing"], PillTone> = {
  done: "ok",
  asks: "warn",
  part_undone: "neutral",
  undone: "neutral",
  not_done: "neutral",
};

/** A side's name as the row says it: nothing when the person has only their own life, Not assigned for what no side serves. */
function useSideName(): (side: string | null | undefined) => string {
  const { t } = useWords();
  const { justMe, personal, sides } = useSides();
  return (side) => {
    if (!side || justMe) return "";
    if (side === "unassigned") return t("sides.filter.unassigned");
    if (side === personal) return t("sides.filter.personal");
    return sides.find((s) => s.project === side)?.name ?? "";
  };
}

/** How many results the list holds, for its pages. */
export const resultsIn = (data: S["HandledWorkView"] | undefined): number => (data?.days ?? []).reduce((n, d) => n + d.items.length, 0);

export function HandledWork(props: { data: S["HandledWorkView"]; pages: Pages; query: string; onClear: () => void; showAll: () => void; sideNamed: string | null }) {
  const { t, tn } = useWords();
  const { data, query } = props;
  const unread = data.unread;
  const total = data.days.reduce((n, d) => n + d.count, 0);
  if (total === 0 && unread.length === 0) {
    return query ? (
      <FilteredEmpty role="status" text={t("handled.work.none_match")} onClear={props.onClear} />
    ) : props.sideNamed ? (
      <FilteredEmpty role="status" text={t("sides.empty.handled", { side: props.sideNamed })} label={t("sides.empty.show_all")} onClear={props.showAll} />
    ) : (
      <EmptyState card role="status" text={t("handled.empty.work")} />
    );
  }
  return (
    <div className={styles.work} data-handled-work="" data-wide-rows="">
      {unread.length > 0 && <Unread rows={unread} />}
      <Paged by={props.pages} label={t("handled.tab.work")} className={styles.work}>
        {cutGroups(data.days.map((d) => ({ day: d.day, count: d.count, rows: d.items })), props.pages).map((d) => (
          <section key={d.day} className={styles.workGroup} data-day={d.day}>
            <h2>{t("handled.group_name", { name: day(d.day), n: d.count })}</h2>
            <RowList>
              {d.rows.map((row) => (
                <ResultRow key={row.id} item={row} />
              ))}
            </RowList>
          </section>
        ))}
      </Paged>
      <span className="sr">{tn("handled.work.listed", total, { n: total })}</span>
    </div>
  );
}

/** Items of a new connection that are not read yet: one line that says how many (and why), the items behind "Show them", so
 * a long first read is not a page of rows that all say the same thing. */
function Unread(props: { rows: S["HandledUnreadRow"][] }) {
  const { t, tn } = useWords();
  const sideName = useSideName();
  const [open, setOpen] = useState(false);
  const pages = usePages({ total: props.rows.length, name: null });
  return (
    <section className={styles.workGroup} aria-labelledby="handled-unread-title" data-handled-unread="">
      <h2 id="handled-unread-title">{t("handled.unread.title")}</h2>
      <p className={`hint ${styles.workIntro}`}>{t("handled.unread.intro")}</p>
      <RowList>
        <Row
          title={tn("handled.unread.summary", props.rows.length)}
          data-unread-summary=""
          primary={
            <Button size="sm" aria-expanded={open} onClick={() => setOpen((now) => !now)}>
              {t(open ? "handled.unread.hide" : "handled.unread.show")}
            </Button>
          }
        />
      </RowList>
      {open && (
        <Paged by={pages} label={t("handled.unread.title")}>
          <RowList>
            {cut(props.rows, pages).map((row) => (
              <Row
                key={row.id}
                aria-label={row.title}
                title={row.title}
                metaLines={[[row.source, sideName(row.side)].filter(Boolean).join(" · ")]}
              />
            ))}
          </RowList>
        </Paged>
      )}
    </section>
  );
}

/** Whether two sentences say the same, whatever their case and closing mark. */
const same = (a: string, b: string) => a.trim().replace(/[.!?…]+$/, "").toLowerCase() === b.trim().replace(/[.!?…]+$/, "").toLowerCase();

function ResultRow(props: { item: S["HandledWorkRow"] }) {
  const { t } = useWords();
  const sideName = useSideName();
  const [open, setOpen] = useState(false);
  const body = useId();
  const { item } = props;
  const titleId = `handled-result-${item.id}`;
  const facts = [clockTime(item.at), item.source || (item.came === "in" ? "" : t(`handled.work.came.${item.came}`)), sideName(item.side)].filter(Boolean);
  return (
    <Row
      aria-labelledby={titleId}
      data-standing={item.standing}
      title={item.title}
      titleId={titleId}
      pill={<Pill tone={STANDING[item.standing]}>{t(`handled.work.standing.${item.standing}`)}</Pill>}
      metaLines={[facts.join(" · "), same(item.sentence, item.title) ? "" : <SaidRecords text={item.sentence} named={item.named} />]}
      primary={
        <Button
          variant="primary"
          data-key="primary"
          aria-expanded={open}
          aria-controls={open ? body : undefined}
          aria-label={t(open ? "handled.work.hide_named" : "handled.work.view_named", { title: item.title, n: item.steps })}
          onClick={() => setOpen((on) => !on)}
        >
          {t(open ? "handled.work.hide" : "handled.work.view", { n: item.steps })}
        </Button>
      }
      menu={<RowMenu label={item.title} actions={[{ id: "changed", label: t("handled.work.see_changed"), run: () => seeInChanged(item.changeset) }]} />}
    >
      {open && <ResultDetail id={body} request={item.id} title={item.title} />}
    </Row>
  );
}

/** Opens the change in What changed: on this screen when the list is here, else on that screen. */
function seeInChanged(changeset: string) {
  if (!revealOrKeep("changeset", changeset)) window.location.hash = toHash("work/changed");
}

/** How a step ended, in words; nothing for one that is simply done. What waits for the person is answered on Today, one press away. */
function useEnded(): (step: S["HandledWorkItem"]) => ReactNode {
  const { t } = useWords();
  return (step) => {
    if (!step.ended) return null;
    if (step.ended === "waiting")
      return (
        <>
          {t("handled.step.waiting")} <a href={viewHref("today")}>{t("changes.open_today")}</a>
        </>
      );
    if (step.ended === "answered") return step.answer ? t("handled.step.answered_with", { answer: step.answer }) : t("handled.step.answered");
    return t(`handled.step.${step.ended}`);
  };
}

function ResultDetail(props: { id: string; request: string; title: string }) {
  const { t, tn } = useWords();
  const act = useAct();
  const acts = useKnowledgeActs();
  const ended = useEnded();
  const [source, setSource] = useState(false);
  const [all, setAll] = useState(false);
  const [busy, setBusy] = useState(false);
  // The rerun this press asked for, until it is taken back: a second press asks nothing more.
  const [asked, setAsked] = useState<string | null>(null);
  // The steps whose learning was said to be wrong here, each with what the person said instead.
  const [taken, setTaken] = useState<Record<number, { id: string; kind?: string; title: string; said: S["KnowledgeView"] | null }>>({});
  const detail = useQuery({ queryKey: ["handled", "work-detail", props.request], queryFn: () => api.handledWorkDetail(props.request) });
  const change = useOneChange(props.request);
  if (detail.isPending || change.isPending) return <Skeleton rows={1} />;
  const cs = change.data?.changeset;
  if (!detail.data || !cs) return <p className="hint">{t("handled.work.detail_failed")}</p>;
  const found = detail.data;
  const reconsider = async () => {
    setBusy(true);
    const made = await act(
      () => api.handledReconsider(props.request),
      (done) =>
        done.already
          ? { message: t("handled.work.reconsider_already", { title: done.title }) }
          : {
              message: t("handled.work.reconsider_toast", { title: done.title }),
              undo: async () => {
                const came = await undone(api.handledReconsiderUndo(done.request));
                setAsked(null);
                return came;
              },
            },
      undefined,
      { once: `reconsider:${props.request}` },
    );
    if (made) setAsked(made.request);
    setBusy(false);
  };
  const takeOut = async (step: S["HandledWorkItem"], entry: { id: string; version: number; kind?: string }, title: string) => {
    if (await acts.wrong(entry)) setTaken((now) => ({ ...now, [step.index]: { id: entry.id, kind: entry.kind, title, said: null } }));
  };
  // What was learned is taken out of use, or brought back, by its own words; every other step has Undo.
  const back = (step: S["HandledWorkItem"], title: string, kind?: string): StepEnd["back"] => {
    if (!step.learned || !step.record || !step.version) return undefined;
    const entry = { id: step.record, version: step.version, kind };
    if (step.ended === "not_used") return { label: t("knowledge.use"), named: t("knowledge.use_named", { text: title }), run: () => void acts.reuse(entry, true) };
    return step.ended === "taken_out"
      ? { label: t("knowledge.reuse"), named: t("knowledge.reuse_named", { text: title }), run: () => void acts.reuse(entry) }
      : { label: t("knowledge.wrong"), named: t("knowledge.wrong_named", { text: title }), run: () => void takeOut(step, entry, title) };
  };
  const steps = found.items.flatMap((step) => {
    const op = cs.ops.find((o) => o.index === step.index);
    return op ? [{ step, op }] : [];
  });
  const drawn = all ? steps : steps.slice(0, STEPS_SHOWN);
  return (
    <div id={props.id} className={styles.result} role="region" aria-label={t("handled.work.detail", { title: props.title })} data-handled-result="">
      {found.source && (
        <div className={styles.resultActions}>
          <strong>{t("handled.work.input")}</strong>
          <Button size="sm" aria-expanded={source} onClick={() => setSource((on) => !on)}>
            {t(source ? "handled.work.hide_source" : "handled.work.view_source")}
          </Button>
        </div>
      )}
      {source && found.source && (
        <div className={styles.resultSource} data-handled-source="">
          <SourceReader id={found.source} quote={found.quote ?? ""} />
        </div>
      )}
      <ItemList className={styles.steps} aria-label={t("handled.work.items")}>
        {drawn.map(({ step, op }) => {
          const wrong = step.ended === "taken_out" ? taken[step.index] : undefined;
          return (
            <Fragment key={op.index}>
              <OpRow op={op} cs={cs} source={found.source ?? null} history step={{ back: back(step, op.title, op.record?.kind), ended: ended(step) }} />
              {wrong && (
                <RowItem>
                  <RightInstead entry={wrong} text={wrong.title} said={wrong.said} onSaid={(said) => setTaken((now) => ({ ...now, [step.index]: { ...wrong, said } }))} />
                </RowItem>
              )}
            </Fragment>
          );
        })}
      </ItemList>
      {steps.length > drawn.length && (
        <Button size="sm" variant="quiet" onClick={() => setAll(true)}>
          {tn("handled.work.more", steps.length - drawn.length)}
        </Button>
      )}
      {found.can_reconsider && (
        <Button size="sm" disabled={busy || !!asked || !!found.reconsidering} aria-label={t("handled.work.reconsider_named", { title: props.title })} onClick={() => void reconsider()}>
          {t("handled.work.reconsider")}
        </Button>
      )}
      {(found.reconsidering || asked) && (
        <p className="hint" role="status">
          {t("handled.work.reconsidering")}
        </p>
      )}
    </div>
  );
}
