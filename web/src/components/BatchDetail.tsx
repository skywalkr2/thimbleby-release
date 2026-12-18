// What a batch to look over opens (design 7.7, 6.32): the things in it that need a look, each on one line with "Correct"
// (the correction that asks the assistant to revisit it, with a note it learns from), what waits for the person's yes answered
// where it is, and "Keep all N" at the end, which marks the batch reviewed with an Undo. Opening it marks nothing as seen,
// goes nowhere and splits nothing: the batch stays one line on Today until it is confirmed. Batches left unopened that were
// folded into one line are drawn one after another, oldest first, each with its own "Keep all N".
import { useEffect, useRef, useState } from "react";
import { useAct } from "../lib/act";
import { api } from "../lib/api";
import { allDrafts, clearDraft, draftKey, getDraft, setDraft } from "../lib/correction-draft";
import { recallPlace, rememberPlace } from "../lib/review-place";
import { useReviewTime } from "../lib/review-time";
import { fullTitle } from "../lib/title-dates";
import type { QueueLine } from "../lib/today";
import { titleWords } from "../lib/queue-words";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { Select } from "../ui/Select";
import { HeldDetail } from "./HeldDetail";
import { ProjectTag } from "./ProjectTag";
import { useLineTitle } from "./TodayQueue";
import { useEstimate } from "../lib/money";
import { SendBackForm } from "./WhatChanged";
import { SourceReader } from "../ui/SourceReader";
import styles from "./BatchDetail.module.css";

/** The keys of the batches drawn in this page: one that arrives naming one of them in `replaces` is a correction settling, which the
 * person is told of and which keeps their place. */
const drawn = new Set<string>();

/** The pane's body where a review is drawn in a pane of its own (the sheet, the rail's panel or the inspector's column): the one
 * scroll area, between the pane's heading and the batch's footer. */
const SCROLL_AREA = "[data-queue-inspector] > section > :last-child";

/** The items a review shows now ("Items 12 to 18 of 41"), a way to go to one, and the scroll area they are in; none where the batch
 * is not in a scroll area of its own (a line opened in place under its row shows the whole list in the page's own scroll).
 * Reopening scrolls to the last item seen. */
function useVisibleRange(list: React.RefObject<HTMLUListElement | null>, key: string, total: number, shown: boolean, replaces: readonly string[]) {
  const [range, setRange] = useState<{ from: number; to: number } | null>(null);
  const area = useRef<HTMLElement | null>(null);
  const barHeight = (scroller: HTMLElement) => scroller.querySelector<HTMLElement>("[data-review-bar]")?.offsetHeight ?? 0;
  useEffect(() => {
    const scroller = list.current?.closest<HTMLElement>(SCROLL_AREA);
    if (!scroller || !list.current || !shown) return;
    area.current = scroller;
    const rows = () => [...list.current!.querySelectorAll<HTMLElement>("[data-item-key]")];
    const order = () => rows().map((row) => row.dataset.itemKey!);
    const read = () => {
      const top = scroller.getBoundingClientRect().top + barHeight(scroller);
      const bottom = scroller.getBoundingClientRect().bottom;
      const found = rows().map((row, n) => ({ n, rect: row.getBoundingClientRect(), key: row.dataset.itemKey! })).filter((r) => r.rect.bottom > top && r.rect.top < bottom);
      if (!found.length) return;
      rememberPlace(key, found[0].key, order());
      setRange({ from: found[0].n + 1, to: found[found.length - 1].n + 1 });
    };
    // The item last seen, or, when it is gone, the nearest one to it that is still in the list.
    const was = recallPlace([key, ...replaces], order());
    const target = was ? rows().find((row) => row.dataset.itemKey === was) : undefined;
    if (target) scroller.scrollTop += target.getBoundingClientRect().top - scroller.getBoundingClientRect().top - barHeight(scroller);
    read();
    let frame = 0;
    const onScroll = () => {
      window.cancelAnimationFrame(frame);
      frame = window.requestAnimationFrame(read);
    };
    scroller.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      window.cancelAnimationFrame(frame);
      scroller.removeEventListener("scroll", onScroll);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list, key, total, shown]);
  /** Brings item number `n` (from 1) to the top of the scroll area, under the range, and puts the cursor on it. */
  const go = (n: number) => {
    const scroller = area.current;
    const row = list.current?.querySelectorAll<HTMLElement>("[data-item-key]")[n - 1];
    if (!scroller || !row) return;
    scroller.scrollTop += row.getBoundingClientRect().top - scroller.getBoundingClientRect().top - barHeight(scroller);
    // The list that was used to pick it gives the cursor back to its own button as it closes; the item takes it after that.
    window.requestAnimationFrame(() => window.setTimeout(() => row.focus({ preventScroll: true }), 0));
  };
  return { range, go };
}

/** What a screen reader is told of the position: the range once the scrolling has stopped, never each frame of it. The first
 * range is in place when the review is drawn, so it is read as part of the review and not announced. */
function useHeard(text: string | null): string {
  const [heard, setHeard] = useState("");
  useEffect(() => {
    if (text === null) return;
    if (heard === "") {
      setHeard(text);
      return;
    }
    const timer = window.setTimeout(() => setHeard(text), HEARD_AFTER_MS);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);
  return heard;
}

/** How long the scrolling must rest before the position is announced. */
const HEARD_AFTER_MS = 400;

export function BatchDetail(props: { line: QueueLine; sendBack?: boolean }) {
  const { line } = props;
  // The time the pane is open and in view is the time spent looking over the assistant's work (design 6.32, "Measures").
  useReviewTime("today");
  const folded = line.kind === "batches";
  const parts = folded ? (line.parts ?? []) : [line];
  // Send back with a note, from the line's menu, is for the whole of one change: its note opens above the batch.
  const [sending, setSending] = useState(!!props.sendBack);
  return (
    <div className={styles.batches} data-batch-detail="">
      {sending && line.changeset && <SendBackForm cs={line.changeset} onDone={() => setSending(false)} />}
      {parts.map((part) => (
        <Batch key={part.key} part={part} named={folded} />
      ))}
    </div>
  );
}

function Batch(props: { part: QueueLine; named: boolean }) {
  const { part } = props;
  const { t, tn, has } = useWords();
  const act = useAct();
  const { push } = useToasts();
  const title = useLineTitle();
  const estimate = useEstimate();
  // The row whose "Correct" is open: one at a time, with the cursor in its note. A note being written is kept outside this
  // screen, so a batch drawn again (work arrived, a correction settled) opens it again with the words in it.
  const [open, setOpen] = useState<string | null>(() => (part.items ?? []).find((item) => item.changeset && getDraft(draftKey(item.changeset, item.op ?? undefined)))?.key ?? null);
  const [, redraw] = useState(0);
  // The rows whose evidence is open: each opens and closes by itself.
  const [shownEvidence, setShownEvidence] = useState<ReadonlySet<string>>(new Set());
  // Items sent back leave the list at once, before the next read of Today says so.
  const [sentBack, setSentBack] = useState<ReadonlySet<string>>(new Set());
  const heading = props.named ? title(part) : null;
  const items = (part.items ?? []).filter((item) => !sentBack.has(item.key));
  const changesets = part.changesets ?? [];
  const confirm = () =>
    void act(
      () => api.confirmBatch(changesets),
      (done) => ({ message: t("toast.looks_good"), many: (n) => tn("toast.looks_good_many", n), undo: () => api.unconfirmBatch(done) }),
      undefined,
      { key: part.key },
    );
  const list = useRef<HTMLUListElement>(null);
  const { range, go } = useVisibleRange(list, part.key, items.length, !props.named && items.length > 1, part.replaces ?? []);
  // A correction that settled replaces the line this one stands in for: the person is told, and the cursor is on the new item,
  // or on the nearest one left when nothing new came (never taken from a note being written).
  const arrivedFrom = useRef<string | null | undefined>(undefined);
  if (arrivedFrom.current === undefined) arrivedFrom.current = (part.replaces ?? []).find((key) => drawn.has(key)) ?? null;
  const [ready, setReady] = useState("");
  useEffect(() => {
    drawn.add(part.key);
  }, [part.key]);
  // Where the cursor last was among the items, so that when its item goes the nearest one that is left can have it.
  const onFocusIn = (event: React.FocusEvent<HTMLElement>) => {
    const row = (event.target as HTMLElement).closest<HTMLElement>("[data-item-key]");
    if (row?.dataset.itemKey) rememberPlace(`${part.key}#cursor`, row.dataset.itemKey, (part.items ?? []).map((item) => item.key));
  };
  useEffect(() => {
    const from = arrivedFrom.current;
    if (!from || props.named) return;
    const all = part.items ?? [];
    const made = all.find((item) => item.request === part.request && item.kind !== "held" && item.what !== "refused");
    const rows = all.map((item) => item.key);
    const target = made?.key ?? recallPlace([`${from}#cursor`, from], rows) ?? rows[0];
    // The live region exists before its words do, so they are announced.
    const timer = window.setTimeout(() => setReady(made ? t("queue.review.ready", { item: fullTitle(made.text ?? "") }) : t("queue.review.ready_none")), 100);
    const frame = window.requestAnimationFrame(() => {
      const active = document.activeElement;
      const writing = active instanceof HTMLTextAreaElement || active instanceof HTMLInputElement;
      const row = target ? [...document.querySelectorAll<HTMLElement>("[data-item-key]")].find((el) => el.dataset.itemKey === target) : undefined;
      if (!writing && row) row.focus();
    });
    return () => {
      window.clearTimeout(timer);
      window.cancelAnimationFrame(frame);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const rangeText = range ? t("queue.review.range", { from: range.from, to: range.to, total: items.length }) : null;
  const heard = useHeard(rangeText);
  const hasHeld = items.some((item) => item.kind === "held");
  // A batch of only drafts says what keeping does to a draft, and names it so; any other batch keeps its own words.
  const onlyDrafts = items.length > 0 && items.every((item) => item.what === "draft");
  // What was refused is not to look over: a batch of only those says nothing was done and has nothing to keep; a mixed one says how
  // many were done and how many were not.
  const refusedCount = items.filter((item) => item.what === "refused").length;
  const doneCount = items.filter((item) => item.what !== "refused" && item.kind !== "held").length;
  const allRefused = items.length > 0 && refusedCount === items.length;
  // Notes whose item left the list while they were being written stay here, with a choice.
  const shownOps = new Set((part.items ?? []).map((item) => draftKey(item.changeset ?? "", item.op ?? undefined)));
  const orphans = allDrafts().filter(
    ([key, draft]) => draft.op !== undefined && draft.note.trim() !== "" && !shownOps.has(key) && ((part.changesets ?? []).includes(draft.cs) || (part.items ?? []).some((item) => item.changeset === draft.cs)),
  );
  return (
    <section className={styles.batch} aria-label={heading ?? undefined} data-batch={part.key} onFocus={onFocusIn}>
      {heading && <h4 className={styles.heading}>{heading}</h4>}
      {range && (
        <div className={styles.bar} data-review-bar="">
          <p className={styles.range} data-review-count="" aria-live="off">
            {rangeText}
          </p>
          <Select className={styles.go} aria-label={t("queue.review.go_to")} value={range.from} onChange={(e) => go(Number(e.target.value))}>
            {items.map((item, n) => (
              <option key={item.key} value={n + 1}>
                {t("queue.review.item_n", { n: n + 1 })}
              </option>
            ))}
          </Select>
          <span className="sr" role="status" aria-live="polite">
            {heard}
          </span>
        </div>
      )}
      <span className="sr" role="status" aria-live="polite">
        {ready}
      </span>
      {allRefused && (
        <p className="hint" data-nothing-done="">
          {t("queue.batch.nothing_done")}
        </p>
      )}
      {refusedCount > 0 && !allRefused && (
        <p className="hint" data-batch-mixed="">
          {t("queue.batch.mixed", { done: tn("changes.group.applied", doneCount), not_done: tn("changes.group.refused", refusedCount) })}
        </p>
      )}
      {items.length > 0 ? (
        <ul className={styles.items} ref={list}>
          {items.map((item) =>
            item.kind === "held" ? (
              <li key={item.key} className={styles.held}>
                <HeldDetail line={item} />
              </li>
            ) : (
              <li key={item.key} className={styles.item} data-batch-item={item.what ?? ""} data-item-key={item.key} tabIndex={-1} aria-label={fullTitle(item.text ?? "")}>
                <span className={styles.what}>{whatWord(item.what, t)}</span>
                <span className={styles.text}>{fullTitle(item.text ?? "")}</span>
                {item.what !== "refused" && <Button variant="quiet" size="sm" className={styles.correct} data-correct="" aria-expanded={open === item.key} aria-label={t("queue.batch.correct_named", { item: fullTitle(item.text ?? "") })} onClick={() => setOpen(open === item.key ? null : item.key)}>
                  {t("queue.batch.correct")}
                </Button>}
                <span className={styles.meta}>
                  {titleWords(item.title, t, has)}
                  {(item.project_name || item.side_name) && <ProjectTag name={item.project_name} parent={item.parent_name} side={item.side_name} className={styles.tag} />}
                  {item.person_name && <span>{t("queue.batch.owner", { name: item.person_name })}</span>}
                </span>
                {item.what === "refused" && <p className="hint">{t("queue.batch.refused_row")}</p>}
                {item.quote && (
                  <div className={styles.evidence}>
                    <Button
                      variant="quiet"
                      size="sm"
                      aria-expanded={shownEvidence.has(item.key)}
                      aria-label={t(shownEvidence.has(item.key) ? "queue.batch.evidence_hide_named" : "queue.batch.evidence_show_named", { item: fullTitle(item.text ?? "") })}
                      onClick={() =>
                        setShownEvidence((was) => {
                          const next = new Set(was);
                          if (!next.delete(item.key)) next.add(item.key);
                          return next;
                        })
                      }
                    >
                      {t(shownEvidence.has(item.key) ? "queue.batch.evidence_hide" : "queue.batch.evidence_show")}
                    </Button>
                  </div>
                )}
                {item.quote && shownEvidence.has(item.key) && (
                  <div className={styles.evidenceBody} data-evidence="">
                    <figure className={styles.quote}>
                      <figcaption>{t("queue.batch.evidence_quote")}</figcaption>
                      <blockquote>{item.quote}</blockquote>
                    </figure>
                    {item.evidence_source && <SourceReader id={item.evidence_source} quote={item.quote} />}
                  </div>
                )}
                {item.draft && (
                  <figure className={styles.draft}>
                    <figcaption>{t("queue.batch.draft")}</figcaption>
                    <p>{item.draft}</p>
                  </figure>
                )}
                {open === item.key && item.changeset && (
                  <div className={styles.form}>
                    {(() => {
                      // The words of the item changed under a note being written: the note stays, and the choice is the person's.
                      const draft = getDraft(draftKey(item.changeset, item.op ?? undefined));
                      const now = fullTitle(item.text ?? "");
                      if (!draft || draft.kept || !draft.item || draft.item === now) return null;
                      return (
                        <div className={styles.conflict} data-note-conflict="">
                          <p className="hint" role="status">
                            {t("queue.batch.note_changed")}
                          </p>
                          <Actions align="end">
                            <Button
                              variant="quiet"
                              onClick={() => {
                                clearDraft(draftKey(item.changeset!, item.op ?? undefined));
                                setOpen(null);
                              }}
                            >
                              {t("queue.batch.note_take")}
                            </Button>
                            <Button
                              onClick={() => {
                                setDraft(draftKey(item.changeset!, item.op ?? undefined), { ...draft, item: now, kept: true });
                                redraw((n) => n + 1);
                              }}
                            >
                              {t("queue.batch.note_keep")}
                            </Button>
                          </Actions>
                        </div>
                      );
                    })()}
                    <SendBackForm
                      cs={item.changeset}
                      op={item.op ?? undefined}
                      item={fullTitle(item.text ?? "")}
                      estimate={estimate(item.estimate_usd ?? part.estimate_usd)}
                      onDone={(sent) => {
                        // The cursor stays in the list: back on this item's control, or on the next one once this item has gone.
                        const rows = [...document.querySelectorAll<HTMLElement>("[data-item-key]")];
                        const at = rows.findIndex((row) => row.dataset.itemKey === item.key);
                        const next = sent ? (rows[at + 1] ?? rows[at - 1]) : rows[at];
                        // Putting a note away does not move the list: in a sheet the list keeps its height until the person next touches it,
                        // so the scroll place is not pulled back by a form that is no longer there.
                        const ul = list.current;
                        if (!sent && ul?.closest(SCROLL_AREA)) {
                          ul.style.minHeight = `${ul.offsetHeight}px`;
                          const names = ["click", "wheel", "touchmove"];
                          const release = () => {
                            ul.style.minHeight = "";
                            for (const name of names) document.removeEventListener(name, later, true);
                          };
                          // A click is let through first, so what it presses does not move away from under it.
                          const later = () => void window.setTimeout(release, 0);
                          window.setTimeout(() => {
                            for (const name of names) document.addEventListener(name, later, true);
                          }, 0);
                        }
                        setOpen(null);
                        if (sent) setSentBack((was) => new Set(was).add(item.key));
                        window.requestAnimationFrame(() => {
                          const control = next?.querySelector<HTMLElement>("button[data-correct]");
                          if (control) {
                            // A control that is still in view keeps the list where it is; one that has gone out of view is brought back by the focus.
                            const area = control.closest<HTMLElement>(SCROLL_AREA)?.getBoundingClientRect();
                            const at = control.getBoundingClientRect();
                            const inView = !!area && !sent && at.bottom > area.top && at.top < area.bottom;
                            control.focus({ preventScroll: inView });
                            if (!inView) clearOfFooter(control, part.key);
                          }
                          else document.querySelector<HTMLElement>(`[data-batch="${CSS.escape(part.key)}"] [data-batch-end] button`)?.focus();
                        });
                      }}
                    />
                  </div>
                )}
              </li>
            ),
          )}
        </ul>
      ) : (
        <p className="hint">{t("queue.batch.none_left")}</p>
      )}
      {orphans.map(([key, draft]) => (
          <div key={key} className={styles.conflict} data-kept-note="">
            <p className="hint">{t("queue.batch.note_kept_label", { item: draft.item })}</p>
            {!draft.kept && (
              <p className="hint" role="status">
                {t("queue.batch.note_gone")}
              </p>
            )}
            <textarea readOnly value={draft.note} aria-label={t("queue.batch.note_kept_label", { item: draft.item })} />
            <Actions align="end">
              <Button
                variant="quiet"
                onClick={() => {
                  clearDraft(key);
                  redraw((n) => n + 1);
                  // What the person typed is put back by Undo, so a press that threw it away is never the end of it.
                  push({
                    message: t("queue.batch.note_discarded"),
                    undo: () => {
                      setDraft(key, draft);
                      redraw((n) => n + 1);
                    },
                  });
                }}
              >
                {t("queue.batch.note_discard")}
              </Button>
              {!draft.kept && (
                <Button
                  onClick={() => {
                    setDraft(key, { ...draft, kept: true });
                    redraw((n) => n + 1);
                  }}
                >
                  {t("queue.batch.note_keep")}
                </Button>
              )}
            </Actions>
          </div>
      ))}
      {changesets.length > 0 && !allRefused ? (
        <div className={styles.end} data-batch-end="">
          <Button variant="primary" onClick={confirm}>
            {tn(keepKey(items, onlyDrafts, hasHeld), Math.max(1, items.filter((item) => item.what !== "refused" && item.kind !== "held").length))}
          </Button>
          {onlyDrafts && <p className="hint">{t("queue.batch.keep_drafts_hint")}</p>}
        </div>
      ) : (
        hasHeld && <p className="hint">{t("queue.batch.waiting_only")}</p>
      )}
    </section>
  );
}

/** After the focus has brought a control back into the review's scroll area, a control left partly under the batch's footer (which
 * covers the bottom of that area) or above the area's top is moved into the room between them. */
function clearOfFooter(control: HTMLElement, batch: string): void {
  const scroller = control.closest<HTMLElement>("[data-review-scroll]");
  if (!scroller) return;
  const room = scroller.getBoundingClientRect();
  const foot = document.querySelector<HTMLElement>(`[data-batch="${CSS.escape(batch)}"] [data-batch-end]`)?.getBoundingClientRect();
  const bottom = foot && foot.top > room.top && foot.top < room.bottom ? foot.top : room.bottom;
  const at = control.getBoundingClientRect();
  if (at.bottom > bottom) scroller.scrollTop += Math.min(at.bottom - bottom, at.top - room.top);
  else if (at.top < room.top) scroller.scrollTop -= room.top - at.top;
}

/** The words for the batch's Keep button. Beside an item that waits for the person's own yes, the button names what it
 * keeps (to-dos, questions), so its scope is plain; the item waiting keeps its own control. */
function keepKey(items: QueueLine[], onlyDrafts: boolean, hasHeld: boolean): string {
  if (onlyDrafts) return "queue.batch.keep_drafts";
  if (!hasHeld) return "queue.batch.keep_all";
  const kept = items.filter((item) => item.kind !== "held" && item.what !== "refused");
  if (kept.length > 0 && kept.every((item) => item.what === "question")) return "queue.batch.keep_questions";
  if (kept.length > 0 && kept.every((item) => item.what !== "question" && item.what !== "draft")) return "queue.batch.keep_todos";
  return "queue.batch.keep_others";
}

function whatWord(what: QueueLine["what"], t: (key: string) => string): string {
  switch (what) {
    case "question":
      return t("queue.batch.item.question");
    case "draft":
      return t("queue.batch.item.draft");
    case "refused":
      return t("queue.batch.item.refused");
    default:
      return t("queue.batch.item.action");
  }
}
