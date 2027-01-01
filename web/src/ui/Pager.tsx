// The foot of a list that comes in pages (design 7.5): Previous, the page shown, Next. `Paged` goes round the list: it draws the foot, and
// after a page is turned it brings the top of the list into view and puts the cursor on its first row, so the keyboard goes on through the
// rows. Nothing is drawn while the list fits on one page. On the first and the last page the button that leads nowhere is disabled and
// keeps its place.
import { useEffect, useRef, type ReactNode } from "react";
import type { Pages } from "../lib/pages";
import { useWords } from "../lib/wording";
import { Button } from "./Button";
import { Icon } from "./Icon";
import styles from "./Pager.module.css";

export function Pager(props: { by: Pages; /** What the pages are of ("To-dos"), for the name of the foot. */ label: string }) {
  const { t } = useWords();
  const { by } = props;
  if (by.pages < 2) return null;
  return (
    <nav className={styles.pager} aria-label={t("pager.label", { list: props.label })} data-pager="">
      <Button size="sm" icon="chevron" className={styles.previous} disabled={by.page <= 1} aria-label={t("pager.previous_page")} onClick={() => by.go(by.page - 1)}>
        {t("pager.previous")}
      </Button>
      <p className={styles.where} role="status" data-page={by.page}>
        {t("pager.where", { page: by.page, pages: by.pages })}
      </p>
      <Button size="sm" disabled={by.page >= by.pages} aria-label={t("pager.next_page")} onClick={() => by.go(by.page + 1)}>
        {t("pager.next")}
        <Icon name="chevron" size={16} />
      </Button>
    </nav>
  );
}

/** Where the cursor starts on a page: its first row, in a list whose rows take the cursor or one marked for it (`data-page-row`). */
const firstRow = (list: HTMLElement): HTMLElement | null =>
  Array.from(list.querySelectorAll<HTMLElement>("[data-row], [data-page-row]")).find((row) => !row.closest("[hidden]")) ?? null;

export function Paged(props: { by: Pages; label: string; className?: string; children: ReactNode }) {
  const { by } = props;
  const list = useRef<HTMLDivElement>(null);
  const seen = useRef(by.turned);
  // The rows of a page the server sends arrive a moment after it is asked for: the cursor waits for them.
  useEffect(() => {
    const box = list.current;
    if (seen.current === by.turned || by.waiting || !box) return;
    seen.current = by.turned;
    box.scrollIntoView?.({ block: "start" });
    const row = firstRow(box);
    const target = row ?? box;
    if (!target.hasAttribute("tabindex")) target.tabIndex = -1;
    target.focus({ preventScroll: true });
  }, [by.turned, by.waiting]);
  return (
    <>
      <div ref={list} className={[styles.list, props.className ?? ""].filter(Boolean).join(" ")} data-paged="">
        {props.children}
      </div>
      <Pager by={by} label={props.label} />
    </>
  );
}
