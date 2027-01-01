// Today's lines for an account that is not being read (design 7.7): "<name>'s mail isn't being read · since 4:20 PM", with the one
// button that fixes it. They come first in At risk and count among the things that need the person. The name is the side the
// account serves, as the calendar's banner and the header's chip name it; the address is on Connections only.
import { RowType } from "./RowType";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { api } from "../lib/api";
import { sidesOfAccount, unreadParts, useAccountHealth } from "../lib/account-today";
import { accountStates, signInOf, type AccountSource, type AccountState } from "../lib/connections";
import { whenWords } from "../lib/coverage";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { Row } from "../ui/Row";
import { FilledPrimary } from "../ui/rowContext";
import { accountName, coreServiceWord, serviceKey } from "../lib/account-name";
import { useSignInAgain } from "./AccountRow";
import { addonOfConnector } from "./MissingAddon";
import { SignInWaiting } from "./SignInWaiting";
import styles from "./Today.module.css";

const NONE: AccountState<AccountSource>[] = [];

function AccountTodayRow(props: { account: AccountState<AccountSource>; /** Every account of the same service, itself among them: two of one service are numbered. */ same: AccountState<AccountSource>[]; first: boolean; filled: boolean; everySide: boolean; onOpenConnections: () => void }) {
  const { t, has } = useWords();
  const { account, same } = props;
  const again = useSignInAgain(account);
  const sides = sidesOfAccount(account);
  const signIns = useQuery({ queryKey: ["sign-ins"], queryFn: api.signIns });
  const addon = addonOfConnector(account.connector);
  // An add-on's service is named as its sign-in is; one the app itself provides, by the wording sheet's word for it, never the picker's label.
  const service = addon
    ? ((again.item ?? signInOf({ connector: account.connector, account: account.sources[0]?.account, sign_in: account.sources[0]?.sign_in }, signIns.data))?.label ?? account.sources[0]?.connector_label ?? "")
    : coreServiceWord(account.connector, { has, t });
  const name = accountName(account, service, same, {
    single: (svc) => t("account_today.service", { service: svc }),
    numbered: (svc, n) => t("account_today.numbered", { service: svc, n }),
    fallback: t("account_today.fallback"),
  });
  const what = t(`account_today.${unreadParts(account)}`, { name });
  const since = account.since ?? account.latest;
  const title = since ? t("account_today.since", { what, when: whenWords(since, new Date(), t) }) : what;
  const signIn = again.item !== undefined && account.need !== null;
  return (
    <li className={styles.item}>
    <FilledPrimary.Provider value={props.filled}>
    <Row
      as="div"
      lead={<Icon name="alert" />}
      state={props.first ? "danger" : undefined}
      aria-label={title}
      role="group"
      data-account-line={account.key}
      title={
        <>
          <RowType verb="check" />
          <span>{title}</span>
          {/* Under one side's filter, an account that serves no side says so, so it is never read as that side's. */}
          {props.everySide && sides.length === 0 && (
            <span className={styles.tag} data-every-side="">
              {t("queue.every_side")}
            </span>
          )}
        </>
      }
      oneLine
      primary={
        signIn ? (
          <Button size="sm" variant={props.filled ? "primary" : "secondary"} data-key="primary" disabled={again.busy || !again.item?.ready} aria-label={t("sign_in.sign_in_again_named", { label: name })} onClick={() => void again.start()}>
            {t("account.sign_in_again")}
          </Button>
        ) : (
          <Button size="sm" variant={props.filled ? "primary" : "secondary"} data-key="primary" onClick={props.onOpenConnections}>
            {t("account_today.open")}
          </Button>
        )
      }
    >
      {again.phase !== "idle" && again.phase !== "done" && <SignInWaiting flow={again} label={name} problem />}
    </Row>
    </FilledPrimary.Provider>
    </li>
  );
}

export function AccountTodayRows(props: { accounts: AccountState<AccountSource>[]; /** The first account carries the screen's one filled button. */ filled?: boolean; everySide: boolean; onOpenConnections: () => void }) {
  const health = useAccountHealth();
  // Worked out once for all the lines, not once for each: with many connections not being read the page would stand still.
  const byService = useMemo(() => {
    const found = new Map<string, AccountState<AccountSource>[]>();
    for (const a of accountStates(health.data ?? [])) {
      const key = serviceKey(a.connector);
      const mine = found.get(key);
      if (mine) mine.push(a);
      else found.set(key, [a]);
    }
    return found;
  }, [health.data]);
  return (
    <>
      {props.accounts.map((account, i) => (
        <AccountTodayRow key={account.key} account={account} same={byService.get(serviceKey(account.connector)) ?? NONE} first={i === 0} filled={!!props.filled && i === 0} everySide={props.everySide} onOpenConnections={props.onOpenConnections} />
      ))}
    </>
  );
}
