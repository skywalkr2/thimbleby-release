// The exact-send review (design 6.12, 7.4): what a person reads before they say yes to something that goes to someone, the
// same piece for the things waiting to go out and for Follow-ups' prepared messages. It names each recipient with the address
// as it stands and where they sit, the side it is for, its attachments (or says plainly that there are none), the way it goes,
// and, where Thimbleby does the sending, asks for one tick that every recipient and address was checked (a message the person copies and sends themselves has no tick). The tick holds only for what was on screen when it was
// given: `binding` is everything the yes is bound to (the words, each recipient and address, the side, the channel), and a
// change to any of it takes the tick back, so a changed draft is always looked at again.
import { Fragment, useId, useState, type ReactNode } from "react";
import { useWords } from "../lib/wording";
import styles from "./Outgoing.module.css";

export interface ReviewRecipient {
  key: string;
  name: string;
  address: string;
  /** "To" or "Copy", for a message with several; none for a plain recipient. */
  role?: "to" | "cc";
  /** The side or organization the person sits in, when known. */
  where?: string | null;
  /** Where the person adds the missing address, when the address is missing: the review then offers "Add one" after it. */
  addHref?: string;
}

/** Whether the person has ticked "I checked every recipient and address" for exactly what `binding` names. Any change to the
 * binding takes the tick away for good: changing the words, a recipient or an address back again asks for a fresh check. */
export function useReviewTick(binding: string): [boolean, (value: boolean) => void] {
  const [state, set] = useState<{ binding: string; ticked: boolean }>({ binding, ticked: false });
  // The tick follows the latest binding, so a binding that returns to an earlier one finds it cleared.
  if (state.binding !== binding) set({ binding, ticked: false });
  return [state.binding === binding && state.ticked, (value) => set({ binding, ticked: value })];
}

/** Everything a yes on this review is bound to, as one string, for `useReviewTick`. */
export function reviewBinding(parts: { text: string; recipients: ReviewRecipient[]; side?: string | null; channel: string; attachments: string[] }): string {
  return JSON.stringify([parts.text, parts.recipients.map((r) => [r.key, r.address, r.role ?? ""]), parts.side ?? null, parts.channel, parts.attachments]);
}

export function ExactSendReview(props: {
  title: string;
  recipients: ReviewRecipient[];
  /** The side it is for, by name; none when it is on no side. */
  side?: string | null;
  attachments: string[];
  /** How it goes ("Goes by <the channel name>", "You copy it and send it yourself"). */
  via: string;
  /** Whether the person has ticked the check, and the change to it. Left out once the yes has been given. */
  check?: { ticked: boolean; onTick: (value: boolean) => void };
  /** More lines of the target (a calendar, a time, a folder). */
  children?: ReactNode;
  /** A message the person copies and sends themselves: who it is to, where the address is missing, and the side, on one line. */
  compact?: boolean;
}) {
  const { t } = useWords();
  const id = useId();
  const { recipients, check } = props;
  if (props.compact) {
    const to = recipients.map((r) => {
      const line = t("outgoing.review.line_to", { name: r.name, address: r.address });
      if (!r.addHref) return line;
      return (
        <span key={r.key}>
          {line}
          {" · "}
          <a href={r.addHref} aria-label={t("outgoing.review.add_address_named", { name: r.name })}>
            {t("outgoing.review.add_address")}
          </a>
        </span>
      );
    });
    const parts: ReactNode[] = [
      ...to,
      props.side ? t("outgoing.review.side", { side: props.side }) : "",
      props.attachments.length > 0 ? t("outgoing.review.attachments", { names: props.attachments.join(", ") }) : "",
    ].filter(Boolean);
    return (
      <p className="hint" aria-label={props.title} data-exact-review="">
        {parts.map((part, n) => (
          <Fragment key={n}>
            {n > 0 && " · "}
            {part}
          </Fragment>
        ))}
      </p>
    );
  }
  return (
    <section className={styles.section} aria-label={props.title} data-exact-review="">
      <h3>{props.title}</h3>
      <ul className={styles.target}>
        {recipients.map((r) => {
          const role = r.role ? t(`outgoing.role.${r.role}`) : "";
          const text = role
            ? r.where
              ? t("outgoing.recipient_where", { role, name: r.name, address: r.address, where: r.where })
              : t(r.name === r.address ? "outgoing.recipient_bare" : "outgoing.recipient", { role, name: r.name, address: r.address })
            : r.where
              ? `${r.name}, ${r.address} (${r.where})`
              : `${r.name}, ${r.address}`;
          return (
            <li key={r.key} data-recipient={r.key}>
              {text}
              {r.addHref && (
                <>
                  {" · "}
                  <a href={r.addHref} aria-label={t("outgoing.review.add_address_named", { name: r.name })}>
                    {t("outgoing.review.add_address")}
                  </a>
                </>
              )}
            </li>
          );
        })}
        {props.children}
        <li data-review-side="">{props.side ? t("outgoing.review.side", { side: props.side }) : t("outgoing.review.side_none")}</li>
        <li data-review-attachments="">
          {props.attachments.length > 0 ? t("outgoing.review.attachments", { names: props.attachments.join(", ") }) : t("outgoing.review.attachments_none")}
        </li>
        <li>{props.via}</li>
      </ul>
      {check && (
        <div className={styles.callouts}>
          <p className="hint" id={`${id}-hint`}>{t("outgoing.review.check_hint")}</p>
          <label className="check-line" htmlFor={`${id}-check`}>
            <input id={`${id}-check`} aria-describedby={`${id}-hint`} type="checkbox" checked={check.ticked} onChange={(e) => check.onTick(e.target.checked)} />
            <span>{t("outgoing.review.check")}</span>
          </label>
        </div>
      )}
    </section>
  );
}
