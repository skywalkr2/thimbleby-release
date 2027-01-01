// Which copy to keep (design 5.0): this computer and the synced folder each changed while they couldn't sync, or another
// computer has the workspace open, or the folder's history can't be read (the app opened on this computer's copy, and the
// page says why and how to put the folder right or stop using it). The page shows both sides in plain words and, for a divergence, the two choices with
// what each does. A choice is only noted: it is carried out when the app restarts, before anything is opened, through the
// same checks the command line has, and until then it can be taken back. Only the person's click restarts the app.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, type Ref } from "react";
import { api, ApiError, type S } from "../lib/api";
import { day, wallTime } from "../lib/dates";
import { problemText } from "../lib/problem";
import { useRestart } from "../lib/restart";
import { viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import markDay from "../assets/brand/mark-day.svg?inline";
import markNight from "../assets/brand/mark-night.svg?inline";
import { Button, ButtonLink } from "../ui/Button";
import { Pill } from "../ui/Pill";
import { SyncUnset } from "./SyncPanel";
import { Skeleton } from "../ui/Skeleton";
import styles from "./Handover.module.css";

import { PageHeader } from "../ui/PageHeader";
import { Actions } from "../ui/Actions";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
type Side = S["HandoverSideView"];
type Which = S["HandoverChoice"]["which"];

/** A time the server wrote on the person's own clock, as day and time. */
const when = (iso: string) => `${day(iso)}, ${wallTime(iso)}`;

export function Handover(props: { onBack?: () => void }) {
  const { t, tn } = useWords();
  const client = useQueryClient();
  const page = useQuery({ queryKey: ["sync", "handover"], queryFn: api.handover });
  const pageFailure = useLoadFailure(page);
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  const sync = useQuery({ queryKey: ["sync"], queryFn: api.sync });
  const restart = useRestart();
  const refresh = (view: S["HandoverView"]) => {
    client.setQueryData(["sync", "handover"], view);
    void client.invalidateQueries({ queryKey: ["today"] });
    void client.invalidateQueries({ queryKey: ["sync"] });
  };
  const choose = useMutation({ mutationFn: (which: Which) => api.chooseCopy(which), onSuccess: refresh });
  const changeMind = useMutation({ mutationFn: () => api.changeMindAboutCopy(), onSuccess: refresh });
  const view = page.data;
  const first = useRef<HTMLButtonElement>(null);
  // The cursor starts on the first choice when there is one to make; a page with nothing to choose keeps it on the heading.
  useEffect(() => {
    if (view?.state === "diverged") first.current?.focus();
  }, [view?.state]);
  const check = useMutation({ mutationFn: () => api.checkSyncNow(), onSuccess: refresh });
  const failure = choose.error ?? changeMind.error ?? check.error;
  const busy = choose.isPending || changeMind.isPending;
  const restartNow = (variant?: "primary") =>
    status.data?.can_restart && (
      <Button variant={variant} disabled={restart.busy || restart.waiting} onClick={() => void restart.now()}>
        {t("restart.now")}
      </Button>
    );
  const unchoose = (
    <Button disabled={busy} onClick={() => changeMind.mutate()}>
      {t("handover.change_mind")}
    </Button>
  );
  return (
    <section className="panel-section" aria-labelledby="handover-title">
      <PageHeader
        id="handover-title"
        title={t(view && (view.state === "diverged" || view.state === "chosen") ? "handover.title" : "handover.title_state")}
        // With nothing to settle the card says it once; the line under the title is for a page that has something to choose.
        subtitle={view && view.state === "clear" ? undefined : t("handover.intro")}
        back={props.onBack ? { label: t("quality.crumb"), name: t("quality.back"), href: viewHref("today"), onClick: props.onBack } : undefined}
      />
      {!pageFailure.failed && page.isPending ? (
        <Skeleton />
      ) : pageFailure.failed || !view ? (
        <LoadFailed message={t("handover.failed")} onRetry={() => void page.refetch()} />
      ) : view.state === "clear" ? (
        <div className={styles.clear} data-handover-clear="">
          <img className={`${styles.mark} ${styles.markDay}`} src={markDay} alt="" data-brand-mark="day" />
          <img className={`${styles.mark} ${styles.markNight}`} src={markNight} alt="" data-brand-mark="night" />
          <div className={styles.clearBody}>
            <div className={styles.clearHead}>
              <h2 className={styles.clearTitle}>{view.folder_set ? (sync.data?.problem ? t("handover.not_in_step") : t("handover.clear")) : t("handover.local_only")}</h2>
              {view.folder_set && <Pill tone={sync.data?.problem ? "warn" : "ok"}>{sync.data?.problem ? t("handover.pill_waiting") : t("handover.in_sync")}</Pill>}
            </div>
            {view.folder_set && (
              <p className="hint">
                {sync.data?.problem ? sync.data.problem : view.last_checked ? t("handover.checked", { when: when(view.last_checked) }) : t("handover.not_checked")}
              </p>
            )}
          </div>
          {!view.folder_set && (
            <div data-handover-next="">
              <SyncUnset hint={t("handover.local_next")} />
            </div>
          )}
          {view.folder_set && (
            <Button disabled={check.isPending} onClick={() => check.mutate()}>
              {t(check.isPending ? "handover.checking" : "handover.check_now")}
            </Button>
          )}
        </div>
      ) : view.state === "unreadable" ? (
        <div className={styles.elsewhere} data-handover-unreadable="">
          <p>{t("handover.unreadable")}</p>
          <p className="problem-note" role="alert">
            {t("handover.unreadable_why", { problem: view.problem })}
          </p>
          {view.chosen === "here" ? (
            <div className={styles.chosen} role="status" data-handover-keep="chosen">
              <p>{t("handover.chosen_here")}</p>
              <p className="hint">{t(status.data && !status.data.can_restart ? "handover.chosen_manual" : "handover.chosen_note")}</p>
              <Actions align="end">{restartNow("primary")}{unchoose}</Actions>
            </div>
          ) : (
            <>
              <p className="hint">{t("handover.unreadable_next")}</p>
              <Actions align="start">
                <ButtonLink variant="primary" href={viewHref("settings/backups")}>
                  {t("handover.unreadable_settings")}
                </ButtonLink>
                {restartNow()}
              </Actions>
              <ul className={styles.choices} data-handover-keep="">
                <Choice label={t("handover.keep_here_copy")} what={t("handover.unreadable_keep")} disabled={busy} onChoose={() => choose.mutate("here")} />
              </ul>
            </>
          )}
        </div>
      ) : view.state === "newer" ? (
        <div className={styles.elsewhere} data-handover-newer="">
          <p>{view.computer ? t("handover.came", { computer: view.computer }) : t("handover.came_unknown")}</p>
          <p className="hint">{t(status.data && !status.data.can_restart ? "handover.came_manual" : "handover.came_next")}</p>
          <Actions align="start">{restartNow("primary")}</Actions>
        </div>
      ) : view.state === "elsewhere" ? (
        <Elsewhere view={view} />
      ) : view.state === "taken" ? (
        <div className={styles.elsewhere}>
          <p>{t("handover.taken")}</p>
          <p className="hint">{t("handover.taken_next")}</p>
        </div>
      ) : (
        <>
          <p>{t("handover.diverged")}</p>
          <ul className={styles.sides}>
            <SideRow title={t("handover.here")} side={view.here} />
            <SideRow title={t("handover.folder")} side={view.folder} />
          </ul>
          {view.state === "chosen" ? (
            <div className={styles.chosen} role="status">
              <p>{t(view.chosen === "folder" ? "handover.chosen_folder" : "handover.chosen_here")}</p>
              <p className="hint">{t(status.data && !status.data.can_restart ? "handover.chosen_manual" : "handover.chosen_note")}</p>
              <Actions align="end">{restartNow("primary")}{unchoose}</Actions>
            </div>
          ) : (
            <ul className={styles.choices}>
              <Choice
                label={keepLabel(t, tn, "here", view.here?.changes ?? 0, view.folder?.changes ?? 0)}
                what={t("handover.keep_here_what")}
                disabled={busy}
                buttonRef={first}
                onChoose={() => choose.mutate("here")}
              />
              <Choice
                label={keepLabel(t, tn, "folder", view.folder?.changes ?? 0, view.here?.changes ?? 0)}
                what={t("handover.keep_folder_what")}
                disabled={busy}
                onChoose={() => choose.mutate("folder")}
              />
            </ul>
          )}
          {view.state === "diverged" && <p className="hint">{t(status.data?.can_restart ? "handover.when_restart" : "handover.when_reopened")}</p>}
        </>
      )}
      {failure && (
        <p className="problem-note" role="alert">
          {failure instanceof ApiError && failure.detail ? failure.detail : problemText(failure, t)}
        </p>
      )}
    </section>
  );
}

/** What a choice keeps and what it sets aside, in counts ("Keep this computer's 14 changes; set the other 6 aside"); with nothing to set aside, only what it keeps. */
function keepLabel(t: ReturnType<typeof useWords>["t"], tn: ReturnType<typeof useWords>["tn"], side: "here" | "folder", kept: number, aside: number) {
  const key = `handover.keep_${side}`;
  if (kept === 0) return t(`${key}_copy`);
  const keptWords = tn("handover.n_changes", kept);
  return aside > 0 ? t(key, { kept: keptWords, aside: tn("handover.n_changes", aside) }) : t(`${key}_only`, { kept: keptWords });
}

function SideRow(props: { title: string; side?: Side | null }) {
  const { t, tn } = useWords();
  const { side } = props;
  const recent = side?.recent ?? [];
  return (
    <li className={styles.side}>
      <strong>{props.title}</strong>
      {side?.computer && <span className="hint">{t("handover.made_on", { computer: side.computer })}</span>}
      {side && side.changes > 0 && <span>{tn("handover.changes", side.changes)}</span>}
      {side?.latest && <span className="hint">{t("handover.latest", { when: when(side.latest) })}</span>}
      {side?.newer && <Pill tone="ok">{t("handover.newer")}</Pill>}
      {recent.length > 0 && (
        <ul className={styles.recent} aria-label={t("handover.recent_label", { side: props.title })}>
          {recent.map((line, i) => (
            <li key={i}>{line}</li>
          ))}
          {side && side.changes > recent.length && <li className="hint">{tn("handover.more_changes", side.changes - recent.length)}</li>}
        </ul>
      )}
    </li>
  );
}

function Choice(props: { label: string; what: string; disabled: boolean; onChoose: () => void; buttonRef?: Ref<HTMLButtonElement> }) {
  return (
    <li className={styles.choice}>
      <Button ref={props.buttonRef} disabled={props.disabled} onClick={props.onChoose}>
        {props.label}
      </Button>
      <p className={styles.what}>{props.what}</p>
    </li>
  );
}

function Elsewhere(props: { view: S["HandoverView"] }) {
  const { t, tn } = useWords();
  const { view } = props;
  return (
    <div className={styles.elsewhere}>
      <p>{view.computer ? t("handover.elsewhere", { computer: view.computer }) : t("handover.elsewhere_unknown")}</p>
      {view.last_seen && <p className="hint">{t("handover.elsewhere_seen", { when: when(view.last_seen) })}</p>}
      {view.minutes_left > 0 && <p>{tn("handover.elsewhere_wait", view.minutes_left)}</p>}
      <p className="hint">{t("handover.elsewhere_next")}</p>
    </div>
  );
}
