// Letting the assistant act (design 6.12, 7.9): one switch for each account, "Let {assistant} act after your yes", off until the
// person turns it on. On a signed-in account it starts that account's own sign-in with the wider access, so the person sees the
// service's page in its own window; on a plain mailbox it just saves. Turning it off saves at once, with Undo. What isn't switched on still gets
// drafts, which the person carries out with Copy. Only the person's own click changes it; nothing the assistant reads proposes it.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { api, ApiError, type S } from "../lib/api";
import { problemText } from "../lib/problem";
import { freshSettings, rememberFingerprint, useAfterSave, useFreshFingerprint } from "../lib/settings-save";
import { useWords } from "../lib/wording";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { Skeleton } from "../ui/Skeleton";
import styles from "./ActingAccounts.module.css";
import { inAppWindow, openInBrowser } from "../lib/external-links";

const KEY = "watch.acting";
type Account = S["ActAccountView"];

const sameAccount = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();

/** Turns acting on or off for one account, as the switch on each account does: a signed-in account asks the service for the
 * wider access in a window of its own, a plain mailbox just saves; either way the person gets a toast with Undo. Shared by the
 * list of accounts and by the places that offer "Switch it on" in place. */
export function useActAccount() {
  const { t } = useWords();
  const client = useQueryClient();
  const afterSave = useAfterSave();
  const fingerprint = useFreshFingerprint();
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState("");

  const change = async (account: Account, on: boolean) => {
    setProblem("");
    // The service's page opens in its own window, never the app's: the window is opened at the click, empty, so the
    // browser lets it through, and sent to the service once its address is known.
    // In the app's own window no pop-up opens: the service's page opens in the person's own browser instead.
    const away = inAppWindow();
    // Turning it off opens the page too: the account signs in again for reading only.
    const win = account.sign_in && !away ? window.open("", "_blank") : null;
    if (on && account.sign_in && !away && !win) {
      setProblem(t("sign_in.window.blocked"));
      return;
    }
    const closeWindow = () => {
      try {
        win?.close();
      } catch {
        // Already gone.
      }
    };
    setBusy(account.id);
    try {
      // What the setting holds now, not what the list shows: an account signed out since is still named in it.
      const settings = await freshSettings(client);
      const held = settings.items.find((i) => i.key === KEY)?.value;
      const current = Array.isArray(held) ? held.map(String) : [];
      const next = on ? [...current.filter((x) => !sameAccount(x, account.id)), account.id] : current.filter((x) => !sameAccount(x, account.id));
      // A signed-in account asks the service for the wider access first, so a refusal leaves nothing changed.
      const started = on && account.sign_in ? await api.startSignIn(account.sign_in, true, undefined, away) : null;
      const saved = await api.saveSettings({ changes: { [KEY]: next }, reset: [], fingerprint: settings.fingerprint ?? (await fingerprint()) });
      if (started && win) {
        rememberFingerprint(client, saved.fingerprint);
        win.location.href = started.url;
      } else if (started && away) {
        rememberFingerprint(client, saved.fingerprint);
        openInBrowser(started.url);
      }
      // Turning it off on a signed-in account asks the service to drop the wider access and signs in again for reading only.
      const stopped = !on && account.sign_in ? await api.stopActing(account.sign_in, account.id, away) : null;
      if (stopped?.url && win) {
        win.location.href = stopped.url;
      } else if (stopped?.url && away) {
        openInBrowser(stopped.url);
      } else if (!started) {
        // A window already sent to the service's page stays open; one with nothing to show is closed.
        closeWindow();
      }
      await afterSave(saved, { message: t(on ? "acting.on_toast" : "acting.off_toast", { account: account.label }) });
      if (stopped && stopped.revoke !== "reading_only") {
        setProblem(
          [
            t("acting.off.sign_in_again", { account: account.label }),
            stopped.revoke === "unsupported" ? t("acting.off.service_keeps", { account: account.label }) : "",
            stopped.revoke === "failed" ? t("acting.off.revoke_failed", { account: account.label }) : "",
          ]
            .filter(Boolean)
            .join(" "),
        );
      }
      await client.invalidateQueries({ queryKey: ["act-accounts"] });
      await client.invalidateQueries({ queryKey: ["reminder-where"] });
    } catch (err) {
      closeWindow();
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    } finally {
      setBusy(null);
    }
  };

  return { busy, problem, change };
}

export function ActingAccounts() {
  const { t } = useWords();
  const base = useId();
  const accounts = useQuery({ queryKey: ["act-accounts"], queryFn: api.actAccounts });
  const failure = useLoadFailure(accounts);
  const { busy, problem, change } = useActAccount();

  return (
    <section className={styles.section} aria-labelledby={`${base}-title`} data-acting-accounts="">
      <h3 id={`${base}-title`}>{t("acting.heading")}</h3>
      <p className="hint">{t("acting.intro")}</p>
      {failure.failed ? (
        <LoadFailed message={t("acting.load_failed")} onRetry={() => void accounts.refetch()} />
      ) : accounts.isPending ? (
        <Skeleton />
      ) : (accounts.data?.accounts ?? []).length === 0 ? (
        <p className="hint">{t("acting.none")}</p>
      ) : (
        <ul className={styles.list} aria-label={t("acting.list")}>
          {(accounts.data?.accounts ?? []).map((a) => {
            const id = `${base}-${a.id}`.replace(/[^A-Za-z0-9_-]/g, "-");
            return (
              <li key={a.id} className={styles.row} data-account={a.id}>
                <div className={styles.words}>
                  <strong id={`${id}-name`}>{a.label}</strong>
                  {!a.can_act && <p className="hint">{t("acting.cant", { label: a.label })}</p>}
                  {a.can_act && !a.acting && a.sign_in && <p className="hint">{t("acting.on_hint")}</p>}
                </div>
                <label className={`check-line ${styles.switch}`} htmlFor={id}>
                  <input
                    id={id}
                    type="checkbox"
                    checked={a.acting}
                    disabled={busy !== null || (!a.can_act && !a.acting)}
                    aria-describedby={`${id}-name`}
                    onChange={(e) => void change(a, e.target.checked)}
                  />
                  <span>{t("acting.switch")}</span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
    </section>
  );
}

/** The same switch inside an account's own card on Connections, in its open view: one line for the account it belongs to, nothing
 * when the account is not one the assistant can act on. */
export function AccountActing(props: { address: string }) {
  const { t } = useWords();
  const id = useId();
  const accounts = useQuery({ queryKey: ["act-accounts"], queryFn: api.actAccounts });
  const { busy, problem, change } = useActAccount();
  const mine = (accounts.data?.accounts ?? []).find((a) => sameAccount(a.id, props.address));
  if (!mine) return null;
  return (
    <div data-account-acting="">
      <label className="check-line" htmlFor={id}>
        <input id={id} type="checkbox" checked={mine.acting} disabled={busy !== null || (!mine.can_act && !mine.acting)} onChange={(e) => void change(mine, e.target.checked)} />
        <span>{t("acting.switch")}</span>
      </label>
      {!mine.can_act && <p className="hint">{t("acting.cant", { label: mine.label })}</p>}
      {mine.can_act && !mine.acting && mine.sign_in && <p className="hint">{t("acting.on_hint")}</p>}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
    </div>
  );
}
