// Settings > Backups (design 5.0, 7.9): where backups go (the same chooser the setup step uses, a list to pick from, with a
// check and a folder picker, never a path to type blind), whether backups run on their own, the last one made, Back up now
// with its result said on the page, and Restore on each copy: a confirmation says what happens (the workspace goes back to how
// it was then, what changed since is set aside and not deleted, the app restarts when the person chooses), an encrypted copy
// asks for its key there, and a restore waiting for the restart shows with Cancel. Nothing is replaced until the restart, so no
// backup is needed first. Going back to a chosen moment isn't available yet, and the page says so.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useRestart } from "../lib/restart";
import { api, type S } from "../lib/api";
import { runBackup, useBackingUp } from "../lib/backup-now";
import { backupText, backupTone, folderName } from "../lib/backup";
import { dayAndTime } from "../lib/dates";
import { problemText } from "../lib/problem";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Skeleton } from "../ui/Skeleton";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { OtherCopies } from "./OtherCopies";
import { useCopyRestore } from "./CopyRestore";
import { WelcomeBackup } from "./WelcomeBackup";

import { Actions } from "../ui/Actions";
import { Row } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { StateMark, needsYou } from "../ui/StateMark";
import { useWrite } from "../lib/write";
export function BackupsPanel(props: { local: boolean }) {
  const { t, tn } = useWords();
  const client = useQueryClient();
  const write = useWrite();
  const found = useQuery({ queryKey: ["backups"], queryFn: api.backups });
  const failure = useLoadFailure(found);
  const [busy, setBusy] = useState(false);
  const backingUp = useBackingUp();
  // What Back up now did, said on the page: the places it reached, or why it didn't.
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const restart = useRestart();
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  // Restoring a copy: the confirmation, the key, the staging and how it went are one piece, shared with the other workspace's copies.
  const restore = useCopyRestore();
  const whenOf = restore.whenOf;
  const cancelRestore = async () => {
    try {
      await write(() => api.cancelRestore(), { also: ["backups", "status"] });
      restore.setNote(t("backups.restore.cancelled"));
    } catch (err) {
      restore.setNote(problemText(err, t));
    }
  };

  const backUp = async () => {
    setBusy(true);
    setResult(null);
    try {
      await runBackup();
      const fresh = await client.fetchQuery({ queryKey: ["backups"], queryFn: api.backups, staleTime: 0 });
      void client.invalidateQueries({ queryKey: ["status"] });
      const bad = fresh.targets.filter((x) => x.last_error);
      const good = fresh.targets.filter((x) => !x.last_error);
      // With no folder chosen, Back up now makes the copy kept on this computer, and says so.
      setResult(
        fresh.targets.length === 0
          ? fresh.local_last_error
            ? { ok: false, text: t("backups.now.failed", { problem: fresh.local_last_error }) }
            : { ok: true, text: t("backups.now.done_local") }
          : good.length > 0 && bad.length === 0
            ? { ok: true, text: t("backups.now.done", { places: good.map((x) => x.label || folderName(x.path)).join(", ") }) }
            : { ok: false, text: t("backups.now.failed", { problem: bad[0]?.last_error ?? "" }) },
      );
    } catch (err) {
      setResult({ ok: false, text: t("backups.now.failed", { problem: problemText(err, t) }) });
    } finally {
      setBusy(false);
    }
  };

  if (!found.data) return failure.failed ? <LoadFailed message={t("settings.failed")} onRetry={() => void found.refetch()} /> : <Skeleton shape="form" rows={2} />;
  const view: S["BackupsView"] = found.data;
  const sizeOf = (n: number) => (n >= 1_000_000_000 ? t("backups.size.gb", { n: (n / 1e9).toFixed(1) }) : t("backups.size.mb", { n: Math.max(0.1, n / 1e6).toFixed(1) }));
  const places = view.targets.map((x) => x.label || folderName(x.path));
  return (
    <section className="panel-section backups-panel backups-block" aria-label={t("backups.where.title")} data-backups="">
      {/* The answer first: how safe the copies are, then the two things to do about it. */}
      <RowList aria-label={t("backups.last.title")} data-last-backup-list="">
        <Row
          as="li"
          loop={false}
          state={needsYou(backupTone(view.state)) ? (backupTone(view.state) as "warn" | "danger") : undefined}
          title={
            <span data-last-backup="">
              <StateMark tone={backupTone(view.state)}>
                {backupText(view.state, t)}
                {view.state.last_success ? ` · ${dayAndTime(view.state.last_success)}` : ""}
              </StateMark>
            </span>
          }
        />
      </RowList>
      {view.targets.length === 0 && (
        <p className="hint" data-local-only="">
          {t("backups.local_only")}
        </p>
      )}
      {view.targets.length > 0 && view.targets.every((x) => x.reachable) && (
        <p className="hint" data-backup-places="">
          {t("backups.places", { places: places.join(", ") })}
        </p>
      )}
      {view.local_last_error ? (
        <p className="problem-note" data-local-copy-failed="">
          {t("backups.local.failed", { problem: view.local_last_error })}
        </p>
      ) : (
        view.local_last_success && (
          <p className="hint" data-local-copy="">
            {t("backups.local.last", { when: dayAndTime(view.local_last_success) })}
          </p>
        )
      )}
      {view.targets.some((x) => !x.reachable) && (
        <p className="problem-note" role="note">
          {t("backups.unreachable", { places: view.targets.filter((x) => !x.reachable).map((x) => x.label || folderName(x.path)).join(", ") })}
        </p>
      )}
      <WelcomeBackup local={props.local} saveLabel={t("welcome.backup.save")} settings />
      <Actions align="start">
        <Button loading={busy || backingUp} aria-disabled={busy || backingUp || undefined} onClick={() => void backUp()}>
          {t(busy || backingUp ? "backup.running" : "backups.now")}
        </Button>
      </Actions>
      <div role="status">
        {result && <p className={result.ok ? "hint" : "problem-note"}>{result.text}</p>}
      </div>
      {/* The folders are shown by their names above; where they are, in full, is here. */}
      <details className="more-options" data-backup-details="">
        <summary>{t("backups.details")}</summary>
        <ul className="plain-list">
          {view.local_path && <li className="hint">{t("backups.details.local", { path: view.local_path })}</li>}
          {view.targets.map((x) => (
            <li key={x.path} className="hint">
              {t("backups.details.folder", { label: x.label || folderName(x.path), path: x.path })}
            </li>
          ))}
        </ul>
      </details>

      {/* One Restore block: what it does, the copies to restore from, and a restore waiting for the restart. */}
      <div className="backups-block">
      <h3 id="backups-restore-title">{t("backups.restore.title")}</h3>
      <div aria-labelledby="backups-restore-title" role="group" data-restore="">
        <p className="hint">{t("backups.restore.how", { app: t("app.name") })}</p>
        {view.copies.length === 0 ? (
          <RowList aria-label={t("backups.copies.title")} data-no-copies="">
            <Row as="li" loop={false} title={<StateMark tone="neutral">{t((view.other_copies ?? []).length > 0 ? "backups.copies.none_but_other" : "backups.copies.none")}</StateMark>} />
          </RowList>
        ) : (
          <ul className="plain-list" aria-label={t("backups.copies.title")}>
            {view.copies.map((copy) => (
              <li key={copy.path}>
                <span>{copy.made_at ? dayAndTime(copy.made_at) : copy.name}</span>
                <span className="hint">
                  {" · "}
                  {copy.local ? t("backups.local.name") : folderName(copy.target)}
                  {copy.encrypted ? ` · ${t("backup.encrypted")}` : ""}
                </span>{" "}
                <Button
                  size="sm"
                  disabled={!!view.restore_blocked}
                  reason={view.restore_blocked ?? undefined}
                  aria-label={t("backups.restore.copy_named", { when: whenOf(copy.made_at) })}
                  onClick={(e) => restore.ask(copy, e.currentTarget)}
                >
                  {t("backups.restore.copy")}
                </Button>
              </li>
            ))}
          </ul>
        )}
        {view.copies.some((c) => c.encrypted) && <p className="hint">{t("backups.restore.key")}</p>}
        {view.pending && (
          <div data-restore-pending="">
            <p>{t(view.pending.kind === "put_back" ? "backups.restore.pending_put_back" : "backups.restore.pending", { when: whenOf(view.pending.made_at) })}</p>
            {view.pending.note && <p className="hint">{view.pending.note}</p>}
            <Actions align="start">
              {status.data?.can_restart && (
                <Button size="sm" variant="primary" disabled={restart.busy || restart.waiting} onClick={() => void restart.now()}>
                  {t("restart.now")}
                </Button>
              )}
              <Button size="sm" onClick={() => void cancelRestore()}>
                {t("backups.restore.cancel")}
              </Button>
            </Actions>
          </div>
        )}
        <div role="status">{restore.note && <p className="hint">{restore.note}</p>}</div>
      </div>
      </div>
      <OtherCopies />
      {/* How much room the copies take in each place, so a full disk or cloud folder is seen coming. */}
      {(view.local_held_bytes != null || view.targets.some((x) => x.held_bytes != null)) && (
        <ul className="plain-list" aria-label={t("backups.size.title")} data-backup-sizes="">
          {view.local_held_bytes != null && (
            <li className="hint">{tn("backups.size.local", view.local_held_copies ?? 0, { size: sizeOf(view.local_held_bytes) })}</li>
          )}
          {view.targets.map(
            (x) =>
              x.held_bytes != null && (
                <li key={x.path} className="hint">
                  {tn("backups.size", x.held_copies ?? 0, { label: x.label || folderName(x.path), size: sizeOf(x.held_bytes) })}
                </li>
              ),
          )}
        </ul>
      )}
      {restore.dialog}
    </section>
  );
}
