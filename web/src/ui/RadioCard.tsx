// A choice drawn as a card (design 7.12, VC11): a title, the words under it in full (never cut short), and an optional tag
// ("Recommended"). One level only: a card holds no card. The chosen card has a 2px accent ring and a soft tint; an unchosen one
// has a hairline, not a heavy border. It is a real radio button inside, hidden but focusable, so the keyboard, the group's
// arrow keys and a screen reader work as they do for any radio; the card is its label.
import type { ComponentPropsWithRef, KeyboardEvent, ReactNode } from "react";
import styles from "./RadioCard.module.css";

export interface RadioCardProps extends Omit<ComponentPropsWithRef<"input">, "type" | "title"> {
  title: ReactNode;
  /** The words under the title. */
  description?: ReactNode;
  /** A small mark before the title: "Recommended". */
  tag?: ReactNode;
  /** Draw a round mark at the card's start, filled when chosen, so the card reads as a choice before any is picked. */
  mark?: boolean;
  /** More about the choice, folded behind a link under the card ("Details"); it needs `detailsLabel`. It is not part of the
   * radio's name, and opening it never chooses the card. */
  details?: ReactNode;
  detailsLabel?: string;
}

export function RadioCard(props: RadioCardProps) {
  const { title, description, tag, mark, className, details, detailsLabel, ...rest } = props;
  const card = (
    <label className={[styles.card, className ?? ""].filter(Boolean).join(" ")} data-radio-card="" data-chosen={rest.checked ? "" : undefined} data-marked={mark ? "" : undefined} data-disabled={rest.disabled ? "" : undefined}>
      <input {...rest} type="radio" className={styles.input} />
      {mark && <span className={styles.mark} aria-hidden="true" />}
      <span className={styles.body}>
        {tag && (
          <>
            <span className={styles.tag}>{tag}</span>{" "}
          </>
        )}
        <strong className={styles.title}>{title}</strong>
        {description && (
          <>
            {" "}
            <span className={styles.description} data-radio-description="">
              {description}
            </span>
          </>
        )}
      </span>
    </label>
  );
  if (!details) return card;
  return (
    <div className={styles.wrap} data-radio-wrap="">
      {card}
      <details className={styles.details} data-radio-details="">
        <summary>{detailsLabel}</summary>
        <div className={styles.detailsBody}>{details}</div>
      </details>
    </div>
  );
}

/** Arrow keys move the cursor among the group's cards without choosing one, and Enter chooses the card the cursor is on (Space
 * does, as for any radio). For a choice that replaces the screen, so a keyboard or screen-reader user hears each card first. */
function arrowsOnlyMove(e: KeyboardEvent<HTMLDivElement>) {
  const radio = e.target as HTMLElement;
  if (!(radio instanceof HTMLInputElement) || radio.type !== "radio" || e.nativeEvent.isComposing) return;
  if (e.key === "Enter") {
    e.preventDefault();
    if (!radio.checked) radio.click();
    return;
  }
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
  if (!step) return;
  e.preventDefault();
  const group = Array.from(e.currentTarget.querySelectorAll<HTMLInputElement>("input[type=radio]")).filter((r) => r.name === radio.name && !r.disabled);
  const at = group.indexOf(radio);
  if (at < 0 || group.length < 2) return;
  group[(at + step + group.length) % group.length].focus();
}

/** The cards of one choice, side by side where they fit and one under another where they do not. `arrowsMove`: the arrow keys
 * only move between the cards and Enter or Space chooses (see `arrowsOnlyMove`). */
export function RadioCards(props: { children: ReactNode; className?: string; ref?: ComponentPropsWithRef<"div">["ref"]; arrowsMove?: boolean }) {
  return (
    <div
      ref={props.ref}
      className={[styles.cards, props.className ?? ""].filter(Boolean).join(" ")}
      data-radio-cards=""
      onKeyDown={props.arrowsMove ? arrowsOnlyMove : undefined}
    >
      {props.children}
    </div>
  );
}
