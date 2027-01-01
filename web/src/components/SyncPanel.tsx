// The synced folder (design 5.0, 7.9): where it is, whether it can be written, what changed outside the app, and the
// choices about it. It lives in Settings under Backups and sync, and every choice is saved like any other setting.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, type S } from "../lib/api";
import { problemText } from "../lib/problem";
import { inOrder, useAfterSave, useFreshFingerprint } from "../lib/settings-save";
import { viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { useRestart } from "../lib/restart";
import { FolderPicker, useFolderListing } from "./FolderPicker";
import { restoreFocus } from "./ModalPanel";
import { useTextReview } from "./TextReview";
import { Skeleton } from "../ui/Skeleton";
import { Button, ButtonLink } from "../ui/Button";
import { Row } from "../ui/Row";
import { FormField } from "../ui/FormField";
import { FormBlock } from "../ui/FormBlock";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { Actions } from "../ui/Actions";
import { RowList } from "../ui/RowList";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
// ---- synced folder -------------------------------------------------------------------------------------------------

const SYNC_FOLDER = "storage.sync.folder";
const SYNC_SHARED = "storage.sync.shared";

/** The synced folder isn't set up yet: what it is for, and a way to choose one that is saved like any other setting.
 * Once a folder is chosen it asks whether anyone else can change the files in it, and saves both answers together. */
export function SyncUnset(props: { hint?: string }) {
  const { t } = useWords();
  const client = useQueryClient();
  const afterSave = useAfterSave();
  const fresh = useFreshFingerprint();
  const canList = useFolderListing();
  const [picking, setPicking] = useState(false);
  const [typed, setTyped] = useState("");
  // The folder chosen, waiting for the answer about sharing, and that answer (none until the person gives it).
  const [chosen, setChosen] = useState<string | null>(null);
  const [shared, setShared] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const chooser = useRef<HTMLButtonElement>(null);
  const firstAnswer = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (chosen !== null) firstAnswer.current?.focus();
  }, [chosen]);

  const save = async (path: string, others: boolean) => {
    setBusy(true);
    setProblem("");
    try {
      const saved = await inOrder(async () =>
        api.saveSettings({
          changes: { [SYNC_FOLDER]: path.trim(), [SYNC_SHARED]: others },
          reset: [],
          fingerprint: await fresh(),
        }),
      );
      await afterSave(saved);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) void client.invalidateQueries({ queryKey: ["settings"] });
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    } finally {
      setBusy(false);
    }
  };

  if (chosen !== null) {
    return (
      <form
        className="sync-body"
        onSubmit={(e) => {
          e.preventDefault();
          if (shared !== null) void save(chosen, shared);
        }}
      >
        <p className="path">{t("setup.sync_shared_for", { folder: chosen })}</p>
        <CheckboxGroup legend={t("setup.sync_shared_title")}>
          <div className="choice-row">
            <label className="check-line">
              <input type="radio" name="sync-shared" ref={firstAnswer} checked={shared === false} onChange={() => setShared(false)} />
              <span>{t("setup.sync_shared_no")}</span>
            </label>
            <label className="check-line">
              <input type="radio" name="sync-shared" checked={shared === true} onChange={() => setShared(true)} />
              <span>{t("setup.sync_shared_yes")}</span>
            </label>
          </div>
          <p className="hint">{t("setup.sync_shared_hint")}</p>
        </CheckboxGroup>
        {problem && (
          <p className="problem-note" role="alert">
            {problem}
          </p>
        )}
        <Actions align="start">
          <Button
            disabled={busy}
            onClick={() => {
              setChosen(null);
              setShared(null);
            }}
          >
            {t("setup.sync_shared_back")}
          </Button>
          <Button variant="primary" type="submit" disabled={busy || shared === null} reason={shared === null ? t("setup.sync_save_why") : undefined}>
            {t("setup.sync_shared_save")}
          </Button>
        </Actions>
      </form>
    );
  }

  return (
    <div className="sync-body">
      <p className="hint">{props.hint ?? t("setup.sync_unset")}</p>
      <p className="hint" data-sync-what="">{t("setup.sync_what")}</p>
      {canList ? (
        <Actions align="start">
          <Button ref={chooser} disabled={busy} onClick={() => setPicking(true)}>
            {t("setup.sync_choose")}
          </Button>
        </Actions>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (typed.trim()) setChosen(typed.trim());
          }}
        >
          <FormField id="sync-path" label={t("setup.sync_path")}>
            <div className="inline-field">
              <input id="sync-path" type="text" value={typed} autoComplete="off" onChange={(e) => setTyped(e.target.value)} />
              <Button variant="primary" type="submit" disabled={!typed.trim()}>
                {t("setup.sync_save")}
              </Button>
            </div>
          </FormField>
        </form>
      )}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      {picking && (
        <FolderPicker
          onClose={() => {
            setPicking(false);
            restoreFocus(() => chooser.current);
          }}
          onPick={(picked) => {
            setPicking(false);
            setChosen(picked.trim());
          }}
        />
      )}
    </div>
  );
}

/** Whether anyone else can change the folder: a setting the running app takes in at once, saved like any other. */
function SharedSwitch(props: { shared: boolean }) {
  const { t } = useWords();
  const afterSave = useAfterSave();
  const fresh = useFreshFingerprint();
  const [problem, setProblem] = useState("");
  // What the person just chose, shown at once and until the folder's own status says a new value (the save, or its Undo), or the save was refused.
  const [chosen, setChosen] = useState<boolean | null>(null);
  const [seen, setSeen] = useState(props.shared);
  if (seen !== props.shared) {
    setSeen(props.shared);
    setChosen(null);
  }
  const shared = chosen ?? props.shared;
  const change = async (next: boolean) => {
    setProblem("");
    setChosen(next);
    try {
      const saved = await inOrder(async () => api.saveSettings({ changes: { [SYNC_SHARED]: next }, reset: [], fingerprint: await fresh() }));
      await afterSave(saved);
    } catch (err) {
      setChosen(null);
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    }
  };
  return (
    <FormBlock>
      <label className="check-line">
        <input type="checkbox" checked={shared} onChange={(e) => void change(e.target.checked)} />
        <span>{t("setup.sync_shared_switch")}</span>
      </label>
      {shared && <p className="hint">{t("setup.sync_shared_on")}</p>}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
    </FormBlock>
  );
}

export function SyncPanel(props: { bare?: boolean }) {
  const { t, tn } = useWords();
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const saved = settings.data?.items.find((i) => i.key === SYNC_FOLDER)?.value;
  const folderSet = typeof saved === "string" && saved.trim() !== "";
  // Nothing is asked of the sync route until a folder is set; a failed answer is retried quietly before it is shown.
  const sync = useQuery({
    queryKey: ["sync"],
    queryFn: api.sync,
    enabled: folderSet,
    retry: 3,
    retryDelay: (attempt) => Math.min(500 * 2 ** attempt, 4000),
  });
  const settingsFailure = useLoadFailure(settings);
  const syncFailure = useLoadFailure(sync);
  const { open, dialog } = useTextReview();
  const restart = useRestart();
  const data = sync.data;
  return (
    <section className="panel-section backups-block" aria-labelledby={props.bare ? undefined : "sync-title"} aria-label={props.bare ? t("setup.sync") : undefined}>
      {!props.bare && (
        <div className="heading">
          <h3 id="sync-title">{t("setup.sync")}</h3>
        </div>
      )}
      {!settingsFailure.failed && !syncFailure.failed && (settings.isPending || (folderSet && sync.isPending)) ? (
        <Skeleton />
      ) : settingsFailure.failed ? (
        <LoadFailed message={t("setup.sync_failed")} onRetry={() => void settings.refetch()} />
      ) : !folderSet ? (
        <SyncUnset />
      ) : syncFailure.failed || !data ? (
        <LoadFailed message={t("setup.sync_failed")} onRetry={() => void sync.refetch()} />
      ) : !data.folder ? (
        // A folder saved after the app started: the running app keeps what it started with until it restarts.
        <div className="sync-body">
          <p role="status">{t("setup.sync_pending", { folder: typeof saved === "string" ? saved : "" })}</p>
          <Actions align="start">
            <Button variant="primary" disabled={restart.busy || restart.waiting} onClick={() => void restart.now()}>
              {t("restart.now")}
            </Button>
          </Actions>
        </div>
      ) : (
        <div className="sync-body">
          <p>{t("setup.sync_in", { folder: data.folder })}</p>
          <p className="hint" data-sync-what="">{t("setup.sync_what")}</p>
          <SharedSwitch shared={data.shared} />
          {data.handover && (
            <p>
              <ButtonLink variant="primary" href={viewHref("handover")}>
                {t(data.handover === "unreadable" ? "setup.sync_handover_unreadable" : data.handover === "newer" ? "setup.sync_handover_newer" : "setup.sync_handover")}
              </ButtonLink>
            </p>
          )}
          {data.stopped && (
            <p className="problem-note" role="alert">
              {t("setup.sync_stopped")}
            </p>
          )}
          {data.problem && (
            <p className="problem-note" role="alert">
              {t("setup.sync_problem", { problem: data.problem })}
            </p>
          )}
          {data.changed_outside.length > 0 && <p className="hint">{tn("setup.sync_changed", data.changed_outside.length)}</p>}
          {data.removed_outside.length > 0 && <p className="hint">{tn("setup.sync_removed", data.removed_outside.length)}</p>}
          {data.outside_edits.length > 0 && (
            <section aria-labelledby="sync-edits">
              <h3 id="sync-edits" className="what">
                {t("setup.sync_edits")}
              </h3>
              {data.shared && <p className="hint">{t("setup.sync_edits_shared")}</p>}
              <RowList>
                {data.outside_edits.map((edit) => (
                  <OutsideEdit key={edit.path} edit={edit} onReview={open} />
                ))}
              </RowList>
            </section>
          )}
          {data.conflict_copies.length > 0 && (
            <section aria-labelledby="sync-copies">
              <h3 id="sync-copies" className="what">
                {t("setup.sync_copies")}
              </h3>
              <ul className="plain-list">
                {data.conflict_copies.map((path) => (
                  <li key={path} className="path">
                    {path}
                  </li>
                ))}
              </ul>
              <p className="hint">{t("setup.sync_copies_note")}</p>
            </section>
          )}
          <SyncStop />
        </div>
      )}
      {dialog}
    </section>
  );
}

/** Stop using the synced folder: the folder setting is emptied like any other setting (with its Undo), it applies after a
 * restart, and the folder's files are left as they are. */
function SyncStop() {
  const { t } = useWords();
  const client = useQueryClient();
  const afterSave = useAfterSave();
  const fresh = useFreshFingerprint();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const stop = async () => {
    setBusy(true);
    setProblem("");
    try {
      const saved = await inOrder(async () => api.saveSettings({ changes: { [SYNC_FOLDER]: "" }, reset: [], fingerprint: await fresh() }));
      await afterSave(saved);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) void client.invalidateQueries({ queryKey: ["settings"] });
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div data-sync-stop="">
      <Actions align="start">
        <Button disabled={busy} onClick={() => void stop()}>
          {t("setup.sync_stop")}
        </Button>
      </Actions>
      <p className="hint">{t("setup.sync_stop_what")}</p>
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
    </div>
  );
}

function OutsideEdit(props: { edit: S["OutsideEditView"]; onReview: (version: string, returnTo?: () => HTMLElement | null | undefined) => void }) {
  const { t } = useWords();
  const { edit } = props;
  const button = useRef<HTMLButtonElement>(null);
  return (
    <Row
      title={<span className="path">{edit.path}</span>}
      meta={edit.problem || (!edit.version ? t("setup.sync_waiting") : undefined)}
      primary={
        edit.version ? (
          <Button
            variant="primary"
            ref={button}
            aria-label={t("panel.action_for", { action: t("setup.sync_review"), what: edit.path })}
            onClick={() => props.onReview(edit.version!, () => button.current)}
          >
            {t("setup.sync_review")}
          </Button>
        ) : undefined
      }
    />
  );
}

