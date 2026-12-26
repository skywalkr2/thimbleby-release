// The frame a review opens in where there is no room beside the queue (design 7.7, the review panel): a full-height panel at the
// window's right edge, as wide as the app's wide drawer, with Today still seen behind it, and the whole window on a phone. It has a
// fixed heading, one scroll area and a fixed footer, and the page behind does not scroll. The review itself is drawn into the slot
// this frame provides (the line's inspector, with its heading and Close); this frame only holds it, keeps the keyboard inside it, and
// sends the cursor back to the row that opened it, whether it closes by Escape, Close, a press outside or the browser's Back.
import { useBackCloses } from "../lib/back-closes";
import { useEffect, useRef } from "react";
import type { QueueLine } from "../lib/today";
import { useWords } from "../lib/wording";
import styles from "./ReviewSheet.module.css";

/** The kinds of line whose items are a review: a batch of the assistant's work to look over. */
export const REVIEW_KINDS: ReadonlySet<QueueLine["kind"]> = new Set(["review", "intake_review", "batches"]);

const FOCUSABLE = "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])";

export function ReviewSheet(props: { rowKey: string; setSlot: (el: HTMLDivElement | null) => void; onClose: () => void }) {
  const { t } = useWords();
  const frame = useRef<HTMLDivElement | null>(null);
  const { rowKey, onClose } = props;
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  // The row that opened it takes the cursor back when it goes (the control that had it, else the row's own).
  const opener = useRef<HTMLElement | null>(null);
  if (!opener.current && typeof document !== "undefined" && document.activeElement instanceof HTMLElement && document.activeElement !== document.body) {
    opener.current = document.activeElement;
  }
  useEffect(() => {
    const el = frame.current;
    if (!el) return;
    // The scroll area is the pane's body; the cursor starts on the pane (its heading) once the review is drawn.
    let focused = false;
    const settle = () => {
      el.querySelector(":scope > aside > section > :last-child")?.setAttribute("data-review-scroll", "");
      const pane = el.querySelector<HTMLElement>(":scope > aside");
      if (pane && !focused) {
        focused = true;
        if (!el.contains(document.activeElement)) pane.focus();
      }
    };
    settle();
    const watch = new MutationObserver(settle);
    watch.observe(el, { childList: true, subtree: true });
    return () => watch.disconnect();
  }, []);
  // The page behind neither scrolls nor shows a scroll bar of its own; the bar's room is kept as padding, so nothing in it moves and the
  // panel still reaches the window's edge.
  useEffect(() => {
    const { style, clientWidth } = document.documentElement;
    const was = [style.overflow, style.paddingRight];
    style.paddingRight = `${Math.max(0, window.innerWidth - clientWidth)}px`;
    style.overflow = "hidden";
    return () => void ([style.overflow, style.paddingRight] = was);
  }, []);
  // The browser's Back closes the sheet and stays on Today: opening adds one history entry that Back takes off.
  useReviewBack(true, () => closeRef.current());
  // When it goes, the row that opened it takes the cursor back. A correction that settles moves the sheet to the line that replaces
  // its own (`rowKey` changes), which is not leaving: the cursor is the review's to place then.
  const rowRef = useRef(rowKey);
  rowRef.current = rowKey;
  useEffect(() => {
    const was = opener.current;
    return () => {
      window.setTimeout(() => {
        const row = document.querySelector<HTMLElement>(`[data-line-key="${CSS.escape(rowRef.current)}"] [data-key="primary"]`);
        const target = was?.isConnected ? was : row;
        target?.focus();
      }, 0);
    };
  }, []);
  // Tab goes round inside the sheet. What is drawn in it is placed by a portal, so its keys are read on the frame itself.
  useEffect(() => {
    const el = frame.current;
    if (!el) return;
    el.addEventListener("keydown", keep);
    return () => el.removeEventListener("keydown", keep);
  }, []);
  function keep(event: KeyboardEvent) {
    // Escape closes the sheet, unless a menu, a list or a field with words in it has the key.
    if (event.key === "Escape" && !event.defaultPrevented) {
      const target = event.target as HTMLElement;
      if (target.closest("[role=menu], [role=listbox], [data-modal-open]:not([data-review-sheet])")) return;
      if ((target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) && target.value.trim() !== "") return;
      // In an item's note, Escape puts the note away first (its Cancel, which returns the cursor to the item); the next one closes the sheet.
      const note = target.closest("form.sendback");
      if (note) {
        event.preventDefault();
        note.querySelector<HTMLElement>("button:not([type=submit])")?.click();
        return;
      }
      event.preventDefault();
      closeRef.current();
      return;
    }
    if (event.key !== "Tab" || !frame.current) return;
    const found = [...frame.current.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((e) => e.offsetParent !== null);
    if (!found.length) return;
    const first = found[0];
    const last = found[found.length - 1];
    const active = document.activeElement;
    if (event.shiftKey && (active === first || active === frame.current || active?.matches("aside[tabindex]"))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  }
  // A press outside closes it, as it does the app's drawers: the whole press is outside, so words selected out of a note don't.
  const outside = useRef(false);
  return (
    <div
      className={styles.overlay}
      onPointerDown={(e) => void (outside.current = e.target === e.currentTarget)}
      onClick={(e) => {
        if (outside.current && e.target === e.currentTarget) onClose();
      }}
      data-review-overlay=""
    >
      <div
        ref={(el) => {
          frame.current = el;
          props.setSlot(el);
        }}
        className={styles.sheet}
        role="dialog"
        aria-modal="true"
        aria-label={t("queue.review.sheet")}
        data-review-sheet=""
        data-modal-open=""
      />
    </div>
  );
}

/** The browser's Back closes an open review and stays on Today, in the sheet and in the rail's column alike. */
export function useReviewBack(active: boolean, onClose: () => void): void {
  useBackCloses(active, onClose);
}

/** Where a review is drawn in the rail's column, the cursor goes to the panel once it is drawn (its heading's pane), unless the person
 * has already put it inside. Runs again for each line opened. */
export function useFocusRailPanel(slot: HTMLElement | null, key: string | null) {
  useEffect(() => {
    if (!slot || !key) return;
    let done = false;
    const settle = () => {
      const pane = slot.querySelector<HTMLElement>(":scope > aside");
      if (!pane || done) return;
      done = true;
      if (!slot.contains(document.activeElement)) pane.focus();
    };
    settle();
    const watch = new MutationObserver(settle);
    watch.observe(slot, { childList: true });
    return () => watch.disconnect();
  }, [slot, key]);
}
