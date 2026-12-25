// One account on setup's mail step as a card (design 7.8): its address and what is read there, how it stands (connected, or the
// service no longer lets it in, with Sign in again), how private it is, and what it is for, asked as a list to pick from.
import type { ReactNode } from "react";
import type { S } from "../lib/api";
import type { AccountState } from "../lib/connections";
import { wallWhen } from "../lib/dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { StateMark } from "../ui/StateMark";
import { useAccountWords, useSignInAgain } from "./AccountRow";
import { privacyFact } from "./Sources";
import { SignInWaiting } from "./SignInWaiting";
import styles from "./SetupAccountRow.module.css";

type Source = S["WatchSourceView"];

function SignInAgain(props: { account: AccountState }) {
  const { t } = useWords();
  const again = useSignInAgain(props.account);
  const { item, start, busy } = again;
  if (!item) return null;
  return (
    <>
      <Button size="sm" variant="secondary" disabled={busy || !item.ready} aria-label={t("sign_in.sign_in_again_account", { account: props.account.name })} onClick={() => void start()}>
        {t("account.sign_in_again")}
      </Button>
      <SignInWaiting flow={again} account={props.account.name} problem />
    </>
  );
}

/** The latest time any of these sources was read successfully; none when none has been. */
export function lastReadOf(sources: Source[]): string | null {
  const times = sources.map((s) => s.reading?.last_read_at).filter((at): at is string => !!at);
  return times.reduce<string | null>((latest, at) => (latest === null || Date.parse(at) > Date.parse(latest) ? at : latest), null);
}

export function SetupAccountRow(props: {
  /** The address, or "" when the service has one account. */
  address: string;
  /** The service as the person knows it. */
  service: string;
  /** What is read there, said in a few words. */
  reads: string;
  sources: Source[];
  /** Set when the service no longer lets the account in. */
  need?: AccountState;
  /** The question of what the account is for (a list of the person's sides); none when the person has no sides to pick from. */
  question?: ReactNode;
  /** The service and how private it is are said once above the rows (several accounts of one service, all at one level), so a row says only its own. */
  grouped?: boolean;
  /** A button of the row's own (Remove, for a mailbox connected another way). */
  action?: ReactNode;
  /** A line of the row's own under what it says (the full-read choice). */
  below?: ReactNode;
}) {
  const { t } = useWords();
  const words = useAccountWords();
  const first = props.sources[0];
  const level = first && props.sources.every((s) => (s.data_level ?? "internal") === (first.data_level ?? "internal")) ? (first.data_level ?? "internal") : null;
  const name = props.address || props.service;
  // The latest time any of the account's sources was read well, said as the header and Connections say it.
  const lastRead = lastReadOf(props.sources);
  return (
    <li
      className={`account-row ${styles.row}`}
      data-account-row={props.address}
      data-need={props.need?.need ?? undefined}
      data-action={props.action ? "" : undefined}
      data-account={props.need?.key}
      data-sign-in-need={props.need ? props.need.key : undefined}
    >
      <span className="account-icon" aria-hidden="true">
        <Icon name="inbox" size={18} />
      </span>
      <div className="account-main">
        <span className="account-name">
          <strong title={props.address || undefined}>{name}</strong>
          <span className="hint">{props.reads}</span>
        </span>
        <span className="account-state">
          <span className="meta-line">
            {!props.grouped && <span>{props.service}</span>}
            {props.need ? (
              <StateMark tone={props.need.tone}>{words(props.need)}</StateMark>
            ) : (
              <span className="account-ok">
                <Icon name="check" size={14} />
                <span>{t("walkthrough.mail.account.connected")}</span>
              </span>
            )}
            {level && !props.grouped && (
              <span className={styles.privacy} title={first ? privacyFact(first, t) : undefined}>
                {level === "restricted" ? t("walkthrough.mail.account.private") : t(`sources.level.${level}`)}
              </span>
            )}
          </span>
        </span>
        {props.question}
        {props.below}
        {lastRead && (
          <p className="hint" data-last-read="">
            {t("read.standing.last", { time: wallWhen(lastRead) })}
          </p>
        )}
      </div>
      {(props.need || props.action) && (
        <div className={styles.acts}>
          {props.need && <SignInAgain account={props.need} />}
          {props.action}
        </div>
      )}
    </li>
  );
}
