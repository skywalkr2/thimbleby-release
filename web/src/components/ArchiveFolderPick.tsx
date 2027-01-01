// The mailbox's folders to pick from, where an Archive was refused for want of one (design 6.12, 7.4). The pick is the yes:
// it is kept as that mailbox's archive folder and the messages are filed there. The list is read fresh each time it is
// shown, so a folder that is gone isn't offered; nothing is filed before a folder is picked.
import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { useOutgoing, type Act } from "../lib/acts";
import { api, ApiError, type S } from "../lib/api";
import { problemText } from "../lib/problem";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { Select } from "../ui/Select";
import { Skeleton } from "../ui/Skeleton";

export function ArchiveFolderPick(props: { act: Act; pick: S["ActPickFolderView"]; acknowledged: string[]; waits?: string }) {
  const { t } = useWords();
  const out = useOutgoing();
  const id = useId();
  const { act, pick } = props;
  const found = useQuery({ queryKey: ["watch-folders", pick.source, "archive"], queryFn: () => api.watchFolders(pick.source), retry: false, staleTime: 0, gcTime: 0 });
  const [folder, setFolder] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const said = (err: unknown) => (err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
  const choices = (found.data?.folders ?? []).filter((f) => f !== pick.reading);
  const listed = found.isSuccess && !found.data.reason;

  const go = async () => {
    setBusy(true);
    setProblem("");
    await out.archiveTo(act, folder, props.acknowledged, (err) => {
      setProblem(said(err));
      // The list may be what is out of date (a folder gone since it was read), so it is read again.
      setFolder("");
      void found.refetch();
    });
    setBusy(false);
  };

  return (
    <form
      className="answer-form"
      data-archive-pick=""
      onSubmit={(e) => {
        e.preventDefault();
        if (folder && !busy && !props.waits) void go();
      }}
    >
      {found.isPending ? (
        <Skeleton rows={1} />
      ) : !listed ? (
        <p>{found.isError ? t("outgoing.archive_pick.no_list_why", { reason: said(found.error) }) : t("outgoing.archive_pick.no_list")}</p>
      ) : !choices.length ? (
        <p>{t("outgoing.archive_pick.none")}</p>
      ) : (
        <>
          <label htmlFor={id}>{t("outgoing.archive_pick.label")}</label>
          <Select id={id} value={folder} aria-describedby={`${id}-hint`} onChange={(e) => setFolder(e.target.value)}>
            <option value="">{t("acts.move.choose")}</option>
            {choices.map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </Select>
          <p className="hint" id={`${id}-hint`}>
            {t("outgoing.archive_pick.hint")}
          </p>
        </>
      )}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      <Actions align="end">
        {found.isPending ? null : listed && choices.length > 0 ? (
          <Button variant="primary" type="submit" disabled={!folder || busy || !!props.waits} reason={props.waits}>
            {t("outgoing.archive_pick.go")}
          </Button>
        ) : (
          <Button disabled={found.isFetching} onClick={() => void found.refetch()}>
            {t("action.try_again")}
          </Button>
        )}
      </Actions>
    </form>
  );
}
