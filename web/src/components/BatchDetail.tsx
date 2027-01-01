// What a batch to look over opens (design 7.7, 6.32): which mail it is about and what was recorded from it; what is asked, each thing
// answered where it is; what couldn't be added, each with a way to do it from its row; then what was made, each on one line with
// "Correct" (the correction that asks the assistant to revisit it, with a note it learns from). What is the same for every row is said
// once, above them. A batch is a line only while something in it couldn't be recorded; Dismiss at the end lets that go, with an Undo,
// and what was done stays done whatever the person presses. Batches left unopened that were folded into one line are drawn one
// after another, oldest first, each with its own Dismiss.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { useAct } from "../lib/act";
import { api, type S } from "../lib/api";
import { allDrafts, clearDraft, draftKey, getDraft, setDraft } from "../lib/correction-draft";
import { placeCursorNextFrame } from "../lib/cursor";
import { recallPlace, rememberPlace } from "../lib/review-place";
import { useReviewTime } from "../lib/review-time";
import { fullTitle } from "../lib/title-dates";
import type { QueueLine } from "../lib/today";
import { titleWords } from "../lib/queue-words";
import { useToasts } from "../lib/toasts";
import { recordView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { HeldDetail } from "./HeldDetail";
import { RecordedFrom } from "./RecordedFrom";
import { ProjectTag } from "./ProjectTag";
import { useLineTitle } from "./TodayQueue";
import { useEstimate } from "../lib/money";
import { SendBackForm } from "./WhatChanged";
import { SourceReader } from "../ui/SourceReader";
import styles from "./BatchDetail.module.css";
import { useOneChange } from "../lib/change-details";
import { didSomething, notAddedWords } from "../lib/not-added";
import { undoInOrder, undone } from "../lib/undo-outcome";

/** The keys of the batches drawn in this page: one that arrives naming one of them in `replaces` is a correction settling, which the
 * person is told of and which keeps their place. */
const drawn = new Set<string>();

/** The pane's body where a review is drawn in a pane of its own (the sheet, the rail's panel or the inspector's column): the one
 * scroll area, between the pane's heading and the batch's footer. */
const SCROLL_AREA = "[data-queue-inspector] > section > :last-child";

/** Remembers the item last seen in the scroll area the list is in (none where the batch is not in a scroll area of its own: a
 * line opened in place under its row shows the whole list in the page's own scroll), and reopening scrolls back to it. The
 * list is the list: there is no pager and no picker to choose an item from. */
function useRememberedPlace(list: React.RefObject<HTMLUListElement | null>, key: string, total: number, shown: boolean, replaces: readonly string[]) {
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
}

export function BatchDetail(props: { line: QueueLine; sendBack?: boolean }) {
  const { line } = props;
  // The time the pane is open and in view is the time spent looking over the assistant's work (design 6.32, "Measures").
  useReviewTime("today");
  const folded = line.kind === "batches";
  const parts = folded ? (line.parts ?? []) : [line];
  // Send back with a note, from the line's menu, is for the whole of one change: its note opens above the batch.
  const [sending, setSending] = useState(!!props.sendBack);
  const change = useOneChange(line.request, sending);
  const did = change.isError || didSomething(change.data?.changeset?.ops ?? []);
  return (
    <div className={styles.batches} data-batch-detail="">
      {sending && line.changeset && <SendBackForm cs={line.changeset} did={did} onDone={() => setSending(false)} />}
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
  // What is asked comes first, then what couldn't be added, then what was made.
  const all = (part.items ?? []).filter((item) => !sentBack.has(item.key));
  const held = all.filter((item) => item.kind === "held");
  const refused = all.filter((item) => item.what === "refused");
  const seen = all.filter((item) => item.kind !== "held" && item.what !== "refused");
  const items = [...held, ...refused, ...seen];
  // A reason every waiting row shares is said once, above them.
  const why = held.length > 1 && held.every((item) => item.held && item.waiting === held[0].waiting) ? held[0].waiting : null;
  // The mails something still waits from, or failed in: what else was recorded from each is said here.
  const requests = [...new Set([part.request, ...[...held, ...refused].map((item) => item.request)].filter((id): id is string => !!id))];
  const oneMail = requests.length <= 1;
  const listed = new Set(seen.flatMap((item) => [`${item.changeset}:${item.op}`, ...(item.record ? [`${item.record.kind}:${item.record.id}`] : [])]));
  // Each kind of row has its count above it where there is more than one kind, or where the title above says something else.
  const sections = [held, refused, seen].filter((rows) => rows.length > 0).length;
  const Section = props.named ? "h5" : "h4";
  const askedHead = held.length > 0 && (sections > 1 || (props.named && held.length > 1));
  const changesets = part.changesets ?? [];
  const dismiss = () =>
    void act(
      () => api.dismissBatch(changesets),
      (done) => ({ message: t("toast.review_dismissed"), undo: () => undone(api.bringBackBatch(done)) }),
      undefined,
      { key: part.key },
    );
  const list = useRef<HTMLUListElement>(null);
  // The hold on the list's height after a note was put away; only the newest one may let go of it.
  const hold = useRef<AbortController | null>(null);
  useRememberedPlace(list, part.key, seen.length, !props.named && seen.length > 1, part.replaces ?? []);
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
  // Notes whose item left the list while they were being written stay here, with a choice.
  const shownOps = new Set((part.items ?? []).map((item) => draftKey(item.changeset ?? "", item.op ?? undefined)));
  const orphans = allDrafts().filter(
    ([key, draft]) => draft.op !== undefined && draft.note.trim() !== "" && !shownOps.has(key) && ((part.changesets ?? []).includes(draft.cs) || (part.items ?? []).some((item) => item.changeset === draft.cs)),
  );
  return (
    <section className={styles.batch} aria-label={heading ?? undefined} data-batch={part.key} onFocus={onFocusIn}>
      {heading && <h4 className={styles.heading}>{heading}</h4>}
      <span className="sr" role="status" aria-live="polite">
        {ready}
      </span>
      {oneMail && <RecordedFrom requests={requests} title={part.title ?? items[0]?.title} named skip={listed} />}
      {askedHead && <Section className={styles.heading}>{tn("queue.batch.section.asks", held.length)}</Section>}
      {held.length > 0 && (
        <p className="hint" data-unanswered="" data-batch-same="">
          {t("queue.held.stays_many")}
          {why && ` ${why}`}
        </p>
      )}
      {held.length > 0 && (
        <ul className={`${styles.items} ${styles.waiting}`}>
          {held.map((item) => (
            <li key={item.key} className={styles.held}>
              <HeldDetail line={item} inBatch={{ heading: askedHead ? (props.named ? "h6" : "h5") : props.named ? "h5" : "h4", fromSaid: oneMail, whySaid: !!why }} />
            </li>
          ))}
        </ul>
      )}
      {refused.length > 0 && <NotAdded items={refused} heading={sections > 1 ? Section : undefined} fromSaid={oneMail} changesets={changesets} />}
      {seen.length > 0 && sections > 1 && <Section className={styles.heading}>{tn("queue.batch.section.made", seen.length)}</Section>}
      {seen.length > 0 && (
        <ul className={styles.items} ref={list}>
          {seen.map((item) => (
            <li key={item.key} className={styles.item} data-batch-item={item.what ?? ""} data-item-key={item.key} tabIndex={-1} aria-label={fullTitle(item.text ?? "")}>
              <span className={styles.what}>{whatWord(item.what, t)}</span>
              <span className={styles.text}>{item.record && item.settled !== "gone" ? <a href={viewHref(recordView(item.record.kind, item.record.id))}>{fullTitle(item.text ?? "")}</a> : fullTitle(item.text ?? "")}</span>
              {item.settled && (
                <span className={styles.settled} data-settled={item.settled}>
                  {t(item.settled === "dropped" && !item.settled_by_you ? "queue.batch.settled.dropped_other" : `queue.batch.settled.${item.settled}`)}
                  {item.settled === "dropped" && item.settled_by_you && item.settled_change && item.settled_op != null && (
                    <Button
                      variant="quiet"
                      size="sm"
                      aria-label={t("queue.batch.settled.undo_named", { item: fullTitle(item.text ?? "") })}
                      onClick={() => void act(() => api.undo(item.settled_change!, [item.settled_op!]), () => ({ message: t("queue.batch.settled.undone") }))}
                    >
                      {t("queue.batch.settled.undo")}
                    </Button>
                  )}
                </span>
              )}
              {!item.settled && <Button variant="quiet" size="sm" className={styles.correct} data-correct="" aria-expanded={open === item.key} aria-label={t("queue.batch.correct_named", { item: fullTitle(item.text ?? "") })} onClick={() => setOpen(open === item.key ? null : item.key)}>
                {t("queue.batch.correct")}
              </Button>}
              <span className={styles.meta}>
                {titleWords(item.title, t, has)}
                {(item.project_name || item.side_name) && <ProjectTag name={item.project_name} parent={item.parent_name} side={item.side_name} className={styles.tag} />}
                {item.person_name && <span>{item.person_you ? t("queue.batch.owner_you") : t("queue.batch.owner", { name: item.person_name })}</span>}
              </span>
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
                        hold.current?.abort();
                        const own = new AbortController();
                        hold.current = own;
                        ul.style.minHeight = `${ul.offsetHeight}px`;
                        // A click is let through first, so what it presses does not move away from under it. By then another note may
                        // have been put away and the height is held for that one.
                        const later = () =>
                          void window.setTimeout(() => {
                            if (own.signal.aborted) return;
                            own.abort();
                            ul.style.minHeight = "";
                          }, 0);
                        window.setTimeout(() => {
                          for (const name of ["click", "wheel", "touchmove"]) document.addEventListener(name, later, { capture: true, signal: own.signal });
                        }, 0);
                      }
                      // The list is drawn without the item before the cursor is placed: on a slow computer the next frame can come
                      // first, and the control placed then would move out of view as the item goes.
                      flushSync(() => {
                        setOpen(null);
                        if (sent) setSentBack((was) => new Set(was).add(item.key));
                      });
                      placeCursorNextFrame(() => {
                        const control = next?.querySelector<HTMLElement>("button[data-correct]");
                        if (control) {
                          // A control that is still in view keeps the list where it is; one that has gone out of view is brought back by the focus.
                          const area = control.closest<HTMLElement>(SCROLL_AREA)?.getBoundingClientRect();
                          const at = control.getBoundingClientRect();
                          const inView = !!area && !sent && at.bottom > area.top && at.top < area.bottom;
                          control.focus({ preventScroll: inView });
                          if (!inView) clearOfFooter(control, part.key);
                        }
                        else {
                          // Nothing is left to go to: the cursor is on what ends the batch, or on the line that says it is empty.
                          const batch = document.querySelector<HTMLElement>(`[data-batch="${CSS.escape(part.key)}"]`);
                          batch?.querySelector<HTMLElement>("[data-batch-end] button, [data-batch-left]")?.focus();
                        }
                      });
                    }}
                  />
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {!oneMail && <RecordedFrom requests={requests} title={part.title ?? items[0]?.title} named skip={listed} />}
      {items.length === 0 && (
        <p className="hint" data-batch-left="" tabIndex={-1}>
          {t("queue.batch.none_left")}
        </p>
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
                    undo: async () => {
                      setDraft(key, draft);
                      redraw((n) => n + 1);
                      return { undo: "done" };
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
      {held.length === 0 && changesets.length > 0 && (
        <div className={styles.end} data-batch-end="">
          <Button onClick={dismiss}>{t("queue.review.dismiss")}</Button>
        </div>
      )}
    </section>
  );
}

/** The longest words a to-do is added with. */
const TODO_TEXT_MAX = 300;

/** What couldn't be added, each row with the way on: the to-do it was about to open, else the words added as a to-do of the person's
 * own (with the day or the repeat they say, as when typed), and the message it was found in opened in place. */
function NotAdded(props: { items: QueueLine[]; heading?: "h4" | "h5"; fromSaid: boolean; changesets: string[] }) {
  const { t, tn, has } = useWords();
  const act = useAct();
  const queries = useQueryClient();
  const [shown, setShown] = useState<string | null>(null);
  const [added, setAdded] = useState<ReadonlySet<string>>(new Set());
  const Heading = props.heading;
  const add = (item: QueueLine) => {
    const text = fullTitle(item.text ?? "").slice(0, TODO_TEXT_MAX);
    // The last thing left in its change: once it is a to-do there is nothing more to look over there.
    const cs = item.changeset ?? "";
    const last = props.changesets.includes(cs) && props.items.every((other) => other.changeset !== cs || other.key === item.key || added.has(other.key));
    void act(
      async () => {
        const people = await queries.fetchQuery({ queryKey: ["people"], queryFn: api.people });
        const read = await api.readTodoTitle({ text }).catch(() => null);
        const said = read?.status === "ok" ? read : null;
        const made = await api.addTodo({
          text: said?.title ?? text,
          owners: people.filter((p) => p.is_pm).map((p) => p.id),
          ...(said?.repeat ? { repeat: said.repeat } : said?.day ? { when: said.day } : {}),
        });
        setAdded((was) => new Set(was).add(item.key));
        const gone: S["BatchDismissed"] | null = last ? await api.dismissBatch([cs]).catch(() => null) : null;
        return { made, gone, title: said?.title ?? text };
      },
      ({ made, gone, title }) => ({
        message: t("addtodo.saved", { text: title }),
        undo: async () => {
          const came = await undoInOrder([...[...made.changesets].reverse().map((id) => () => api.undo(id)), ...(gone ? [() => undone(api.bringBackBatch(gone))] : [])]);
          setAdded((was) => new Set([...was].filter((key) => key !== item.key)));
          return came;
        },
      }),
      undefined,
      { once: `add:${item.key}`, kinds: ["action", "changeset", "request"] },
    );
  };
  return (
    <>
      {Heading && <Heading className={styles.heading}>{tn("queue.batch.section.refused", props.items.length)}</Heading>}
      <p className="hint" data-nothing-done="">
        {t(props.items.every((item) => item.record) ? "queue.batch.refused_note_known" : "queue.batch.refused_note")}
      </p>
      <ul className={styles.items}>
        {props.items.map((item) => {
          const words = fullTitle(item.text ?? "");
          const from = props.fromSaid ? "" : titleWords(item.title, t, has);
          const view = t(shown === item.key ? "op.hide_source" : "op.show_source");
          return (
            <li key={item.key} className={styles.missed} data-batch-item="refused" data-item-key={item.key} tabIndex={-1} aria-label={words}>
              <span className={styles.text}>{words}</span>
              {item.not_added && <span className={styles.from}>{notAddedWords(item.not_added, t)}</span>}
              {(from || item.evidence_source) && (
                <span className={styles.from}>
                  {from}
                  {item.evidence_source && (
                    <button type="button" className="link-button" aria-expanded={shown === item.key} aria-label={`${view}: ${words}`} onClick={() => setShown(shown === item.key ? null : item.key)}>
                      {view}
                    </button>
                  )}
                </span>
              )}
              <span className={styles.wayOn}>
                {added.has(item.key) ? (
                  <span role="status">{t("queue.batch.added_todo")}</span>
                ) : item.record ? (
                  <Button size="sm" aria-label={t("queue.batch.open_todo_named", { item: words })} onClick={() => window.location.assign(viewHref(recordView(item.record!.kind, item.record!.id)))}>
                    {t("queue.batch.open_todo")}
                  </Button>
                ) : (
                  <Button size="sm" aria-label={t("queue.batch.add_todo_named", { item: words })} onClick={() => add(item)}>
                    {t("queue.batch.add_todo")}
                  </Button>
                )}
              </span>
              {shown === item.key && item.evidence_source && (
                <div className={styles.evidenceBody} data-evidence="">
                  <SourceReader id={item.evidence_source} quote={item.quote ?? undefined} />
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </>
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

function whatWord(what: QueueLine["what"], t: (key: string) => string): string {
  switch (what) {
    case "question":
      return t("queue.batch.item.question");
    case "draft":
      return t("queue.batch.item.draft");
    default:
      return t("queue.batch.item.action");
  }
}
