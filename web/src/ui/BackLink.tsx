// The way back from a page to the one it was opened from (design 7.12): one quiet link with a chevron pointing back, drawn the
// same on every page that has one (a record, a to-do's page, Knowledge's rules, Settings' sub-pages), so the page-to-page way back
// is never a bare "Back" on one page and a crumb on the next. It names the screen the person came from ("Today", "People"), or the
// page's own list when it was opened directly. A page header takes it as `back`. Given `href` it is a real link (it opens in a
// new tab, and a plain press still goes back inside the app through `onClick`).
import type { MouseEvent } from "react";
import { Button, ButtonLink } from "./Button";
import styles from "./BackLink.module.css";

export function BackLink(props: { label: string; onClick: () => void; /** Where the link goes, for a new tab. */ href?: string; /** The name for a screen reader, when it says more than the label ("Back to Today"). */ name?: string }) {
  const plain = (e: MouseEvent) => {
    // A press that asks for another tab or window is the browser's own.
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    props.onClick();
  };
  return (
    <span className={styles.back} data-back-link="">
      {props.href ? (
        <ButtonLink size="sm" variant="quiet" icon="chevron" href={props.href} aria-label={props.name} onClick={plain}>
          {props.label}
        </ButtonLink>
      ) : (
        <Button size="sm" variant="quiet" icon="chevron" aria-label={props.name} onClick={props.onClick}>
          {props.label}
        </Button>
      )}
    </span>
  );
}
