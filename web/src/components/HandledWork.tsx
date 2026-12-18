// Work taken care of, the first view of Handled for you (design 7.20, 7.7): what the assistant did with what came in, as results
// under the day they were taken care of, with the time, the source and the side on each. A result opens to what was taken care of
// in one sentence, the items made, View source (the input it cites, read-only, at the quote), See in What changed and Ask to
// reconsider (one rerun, named in its receipt, with Undo until it starts). Beside the results: the batches that need no decision,
// which are not lines of Today (look over or Dismiss, the review sheet opening here), and the items of a new connection that are not
// read yet. Nothing here changes a record until the person presses one of those buttons.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { clockTime, day } from "../lib/dates";
import { revealOrKeep } from "../lib/reveal";
import { useSides } from "../lib/sides";
import { toHash } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { FilteredEmpty } from "../ui/FilteredEmpty";
import { Pill } from "../ui/Pill";
import { Row } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { Skeleton } from "../ui/Skeleton";
import { BatchDetail } from "./BatchDetail";
import styles from "./Handled.module.css";
import { RowMenu } from "./RowMenu";
import { useIntakeWords, useLineTitle } from "./TodayQueue";
import { SourceReader } from "../ui/SourceReader";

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

export function HandledWork(props: { data: S["HandledWorkView"]; sideId: string | null; query: string; onClear: () => void; showAll: () => void; sideNamed: string | null }) {
  const { t, tn } = useWords();
  const { data, sideId, query } = props;
  const [more, setMore] = useState(0);
  const batches = useQuery({ queryKey: ["handled", "batches", sideId], queryFn: () => api.handledBatches(sideId) });
  const waiting = query ? [] : (batches.data ?? []);
  const unread = data.unread;
  const total = data.days.reduce((n, d) => n + d.count, 0);
  if (batches.isPending) return <Skeleton />;
  if (total === 0 && unread.length === 0 && waiting.length === 0) {
    return query ? (
      <FilteredEmpty role="status" text={t("handled.work.none_match")} onClear={props.onClear} />
    ) : props.sideNamed ? (
      <FilteredEmpty role="status" text={t("sides.empty.handled", { side: props.sideNamed })} label={t("sides.empty.show_all")} onClear={props.showAll} />
    ) : (
      <EmptyState card role="status" text={t("handled.empty.work")} />
    );
  }
  const limit = data.page_rows + more;
  let shown = 0;
  return (
    <div className={styles.work} data-handled-work="">
      {waiting.length > 0 && <Batches lines={waiting} />}
      {unread.length > 0 && <Unread rows={unread} />}
      {data.days.map((d) => {
        const rows = d.items.slice(0, Math.max(0, limit - shown));
        shown += rows.length;
        if (rows.length === 0) return null;
        return (
          <section key={d.day} className={styles.workGroup} data-day={d.day}>
            <h2>{t("handled.group_name", { name: day(d.day), n: d.count })}</h2>
            <RowList>
              {rows.map((row) => (
                <ResultRow key={row.id} item={row} />
              ))}
            </RowList>
          </section>
        );
      })}
      {total > limit && (
        <div>
          <Button variant="quiet" onClick={() => setMore((n) => n + data.page_rows)}>
            {t("handled.show_more", { n: total - limit })}
          </Button>
        </div>
      )}
      <span className="sr">{tn("handled.work.made", total, { n: total })}</span>
    </div>
  );
}

/** The batches that need no decision: look over (the review sheet opens under the row) or Dismiss. A folded line stands for several. */
function Batches(props: { lines: S["QueueLineView"][] }) {
  const { t } = useWords();
  return (
    <section className={styles.workGroup} aria-labelledby="handled-batches-title" data-handled-batches="">
      <h2 id="handled-batches-title">{t("handled.batches.title")}</h2>
      <p className={`hint ${styles.workIntro}`}>{t("handled.batches.intro")}</p>
      <RowList>
        {props.lines.map((line) => (
          <BatchRow key={line.key} line={line} />
        ))}
      </RowList>
    </section>
  );
}

// The review lines whose panel is open now. A line that redoes work the person sent back (it names the lines it replaces) opens its panel
// when one of those was open, so a correction that settled does not close what the person was looking at.
const openBatches = new Set<string>();

function BatchRow(props: { line: S["QueueLineView"] }) {
  const { t } = useWords();
  const act = useAct();
  const title = useLineTitle()(props.line);
  const intakeWords = useIntakeWords();
  const { line } = props;
  const [open, setOpen] = useState(() => openBatches.has(line.key) || (line.replaces ?? []).some((key) => openBatches.has(key)));
  // Kept only while the row is drawn: the new line is drawn (and reads this) before the one it replaces goes.
  useEffect(() => {
    if (open) openBatches.add(line.key);
    return () => void openBatches.delete(line.key);
  }, [open, line.key]);
  const body = useId();
  const changesets = line.changesets ?? [];
  const dismiss = () =>
    void act(
      () => api.dismissRoutineBatch(changesets),
      (done) => ({ message: t("handled.batches.dismissed"), undo: () => api.unconfirmBatch(done) }),
      undefined,
      { key: line.key, kinds: ["changeset", "request"] },
    );
  return (
    <Row
      aria-label={title}
      data-line-key={line.key}
      title={title}
      pill={line.kind === "intake_review" ? <Pill>{t("reading.read_unchecked")}</Pill> : undefined}
      metaLines={[line.kind === "batches" && line.at ? t("queue.batches.oldest", { date: day(line.at) }) : "", line.kind === "intake_review" ? intakeWords(line) : ""]}
      primary={
        <Button variant="primary" data-key="primary" aria-expanded={open} aria-controls={open ? body : undefined} onClick={() => setOpen((on) => !on)}>
          {open ? t("handled.batches.hide") : t("queue.act.look_over")}
        </Button>
      }
      menu={changesets.length > 0 ? <RowMenu label={title} actions={[{ id: "dismiss", label: t("handled.batches.dismiss_named", { title }), run: dismiss }]} /> : undefined}
    >
      {open && (
        <div id={body} className={styles.batchBody} data-handled-batch-sheet="">
          <BatchDetail line={line} />
        </div>
      )}
    </Row>
  );
}

/** Items of a new connection that are not read yet: said as such, by the item. */
function Unread(props: { rows: S["HandledUnreadRow"][] }) {
  const { t } = useWords();
  const sideName = useSideName();
  return (
    <section className={styles.workGroup} aria-labelledby="handled-unread-title" data-handled-unread="">
      <h2 id="handled-unread-title">{t("handled.unread.title")}</h2>
      <p className={`hint ${styles.workIntro}`}>{t("handled.unread.intro")}</p>
      <RowList>
        {props.rows.map((row) => (
          <Row
            key={row.id}
            aria-label={row.title}
            title={row.title}
            pill={<Pill>{t(`reading.${row.reading}`)}</Pill>}
            metaLines={[[row.source, sideName(row.side)].filter(Boolean).join(" · ")]}
          />
        ))}
      </RowList>
    </section>
  );
}

function ResultRow(props: { item: S["HandledWorkRow"] }) {
  const { t, tn } = useWords();
  const sideName = useSideName();
  const [open, setOpen] = useState(false);
  const body = useId();
  const { item } = props;
  const titleId = `handled-result-${item.id}`;
  const facts = [clockTime(item.at), item.source, sideName(item.side), tn("handled.work.made", item.made, { n: item.made })].filter(Boolean);
  return (
    <Row
      aria-labelledby={titleId}
      title={item.title}
      titleId={titleId}
      pill={item.reading === "read_unchecked" ? <Pill>{t("reading.read_unchecked")}</Pill> : item.checked ? <Pill tone="ok">{t("handled.work.checked")}</Pill> : undefined}
      metaLines={[facts.join(" · "), item.sentence]}
      primary={
        <Button
          variant="primary"
          data-key="primary"
          aria-expanded={open}
          aria-controls={open ? body : undefined}
          aria-label={t(open ? "handled.work.hide_named" : "handled.work.view_named", { title: item.title })}
          onClick={() => setOpen((on) => !on)}
        >
          {t(open ? "handled.work.hide" : "handled.work.view")}
        </Button>
      }
      menu={<RowMenu label={item.title} actions={[{ id: "changed", label: t("handled.work.see_changed"), run: () => seeInChanged(item.changeset) }]} />}
    >
      {open && <ResultDetail id={body} request={item.id} changeset={item.changeset} title={item.title} />}
    </Row>
  );
}

/** Opens the change in What changed: on this screen when the list is here, else on that screen. */
function seeInChanged(changeset: string) {
  if (!revealOrKeep("changeset", changeset)) window.location.hash = toHash("work/changed");
}

function ResultDetail(props: { id: string; request: string; changeset: string; title: string }) {
  const { t } = useWords();
  const act = useAct();
  const [source, setSource] = useState(false);
  const [busy, setBusy] = useState(false);
  // The rerun this press asked for, until it is taken back: a second press asks nothing more.
  const [asked, setAsked] = useState<string | null>(null);
  const detail = useQuery({ queryKey: ["handled", "work-detail", props.request], queryFn: () => api.handledWorkDetail(props.request) });
  if (detail.isPending) return <Skeleton rows={1} />;
  if (detail.isError || !detail.data) return <p className="hint">{t("handled.work.detail_failed")}</p>;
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
                await api.handledReconsiderUndo(done.request);
                setAsked(null);
              },
            },
      undefined,
      { once: `reconsider:${props.request}` },
    );
    if (made) setAsked(made.request);
    setBusy(false);
  };
  return (
    <div id={props.id} className={styles.result} role="region" aria-label={t("handled.work.detail")} data-handled-result="">
      <h3>{t("handled.work.taken_care_of")}</h3>
      <p>{found.sentence}</p>
      <h4>{t("handled.work.items")}</h4>
      {found.items.length > 0 ? (
        <ul>
          {found.items.map((item) => (
            <li key={item.index}>{item.title}</li>
          ))}
        </ul>
      ) : (
        <p className="hint">{t("handled.work.items_none")}</p>
      )}
      <div className={styles.resultActions}>
        {found.source && (
          <Button size="sm" aria-expanded={source} onClick={() => setSource((on) => !on)}>
            {t(source ? "handled.work.hide_source" : "handled.work.view_source")}
          </Button>
        )}
        <Button size="sm" onClick={() => seeInChanged(props.changeset)}>
          {t("handled.work.see_changed")}
        </Button>
        <Button size="sm" disabled={busy || !!asked || !!found.reconsidering} aria-label={t("handled.work.reconsider_named", { title: props.title })} onClick={() => void reconsider()}>
          {t("handled.work.reconsider")}
        </Button>
      </div>
      {(found.reconsidering || asked) && (
        <p className="hint" role="status">
          {t("handled.work.reconsidering")}
        </p>
      )}
      {source && found.source && (
        <div className={styles.resultSource} data-handled-source="">
          <SourceReader id={found.source} quote={found.quote ?? ""} />
        </div>
      )}
    </div>
  );
}

