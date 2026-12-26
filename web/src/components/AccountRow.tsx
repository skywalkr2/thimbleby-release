// One account's state as a row (design 7.1, 7.9): its name, a dot and a word that say how it stands, and, when it needs the
// person to sign in, the edge and the tint of a row that needs them and the one button that fixes it; while sending lacks access
// the service didn't grant, one more line that says so, with the same button. The header's popover and the
// Connections screen both draw an account with this row from the same `accountStates`, so they say the same thing in the same words.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { api } from "../lib/api";
import { signInNeed, signInOf, type AccountSource, type AccountState } from "../lib/connections";
import { whenWords } from "../lib/coverage";
import { useSignInWindow } from "../lib/sign-in-window";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Row } from "../ui/Row";
import { StateMark, needsYou } from "../ui/StateMark";
import { SignInWaiting } from "./SignInWaiting";
import { refreshEverything } from "../lib/write";

/** The words an account's state is said in. */
export function useAccountWords(): (account: AccountState<AccountSource>) => string {
  const { t } = useWords();
  return (account) => {
    const when = (iso: string) => whenWords(iso, new Date(), t);
    if (account.need === "again") return account.since ? t("account.state.again", { when: when(account.since) }) : t("account.state.again_now");
    if (account.need === "signed_out") return account.since ? t("account.state.signed_out", { when: when(account.since) }) : t("account.state.signed_out_now");
    if (account.fare === "failed") return account.since ? t("account.state.failed", { when: when(account.since) }) : t("account.state.failed_now");
    if (account.fare === "offline") return t("account.state.offline");
    if (account.fare === "never" || !account.latest) return t("account.state.never");
    return t("account.state.read", { when: when(account.latest) });
  };
}

/** Signing in again to one account: the sign-in that renews it (its add-on's), the window that opens, and how it went. The
 * window is opened for that account's address, so another account signing in is refused rather than added. When the window has
 * finished, every list is read again and the person is told. */
export function useSignInAgain(account: AccountState<AccountSource>) {
  const { t } = useWords();
  const client = useQueryClient();
  const { push } = useToasts();
  // The connection that needs the sign-in says which one: an address can be held at two services of one add-on.
  const from = account.sources.find((s) => signInNeed(s) !== null) ?? account.sources.find((s) => s.account) ?? account.sources[0];
  const address = from?.account ?? undefined;
  // An account a sign-in names is read too while it needs nothing, to see whether sending lacks access the service didn't grant.
  const signIns = useQuery({ queryKey: ["sign-ins"], queryFn: api.signIns, enabled: account.need !== null || address !== undefined });
  const item = signInOf(from ?? { connector: account.connector, account: null }, signIns.data);
  const flow = useSignInWindow(item?.name ?? "");
  const held = address ? (item?.accounts ?? []).find((a) => (a.address ?? "").toLowerCase() === address.toLowerCase()) : undefined;
  useEffect(() => {
    if (flow.phase !== "done" || !item) return;
    void refreshEverything(client);
    push({ message: flow.refreshed || t("sign_in.return.done", { label: item.label }) });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flow.phase]);
  /** Acting is on for the account and the service hasn't granted what sending needs: signing in again asks for it. */
  const actingMissing = held?.acting ? (held.acting_missing ?? []) : [];
  return { item, ...flow, start: () => flow.start(address), actingMissing };
}

export function AccountRow(props: { account: AccountState; onNavigate?: () => void }) {
  const { t, tn } = useWords();
  const words = useAccountWords();
  const { account } = props;
  const again = useSignInAgain(account);
  const { item, start, busy, actingMissing } = again;
  const sending = account.need === null && actingMissing.length > 0;
  const attention = needsYou(account.tone === "neutral" ? "ok" : account.tone);
  const titleId = `account-${account.key.replace(/[^A-Za-z0-9_-]/g, "-")}`;
  return (
    <Row
      as="li"
      loop={false}
      state={attention ? (account.tone as "warn" | "danger") : undefined}
      title={<span id={titleId}>{account.name}</span>}
      aria-labelledby={titleId}
      data-account={account.key}
      data-need={account.need ?? undefined}
      data-sign-in-need={account.need ? account.key : undefined}
      meta={
        <>
          <StateMark tone={account.tone}>{words(account)}</StateMark>
          <span> · {tn("account.connections", account.sources.length)}</span>
        </>
      }
      metaLines={sending ? [<span data-acting-missing="">{t("account.sending_needs_sign_in")}</span>] : undefined}
      primary={
        (account.need || sending) && item ? (
          <Button size="sm" variant="primary" disabled={busy || !item.ready} aria-label={t("sign_in.sign_in_again_account", { account: account.name })} onClick={() => void start()}>
            {t("account.sign_in_again")}
          </Button>
        ) : undefined
      }
    >
      {again.phase !== "idle" && again.phase !== "done" && <SignInWaiting flow={again} account={account.name} problem />}
    </Row>
  );
}
