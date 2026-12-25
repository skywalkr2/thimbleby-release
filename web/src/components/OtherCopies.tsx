// The dated copies in the chosen backup folder that another workspace made (this workspace on an earlier computer, say):
// listed with a Restore button each, so a new or reinstalled computer gets its work back without a terminal. Nothing is
// replaced until the restart, an encrypted copy asks for its key, and the page says plainly that sign-ins are entered
// again. Shown on the Backups page and in the setup guide's backup step, whichever the person is on.
import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { dayAndTime } from "../lib/dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { useCopyRestore } from "./CopyRestore";

export function OtherCopies() {
  const { t } = useWords();
  const found = useQuery({ queryKey: ["backups"], queryFn: api.backups });
  const restore = useCopyRestore();
  const copies = found.data?.other_copies ?? [];
  if (copies.length === 0) return null;
  const blocked = found.data?.restore_blocked ?? null;
  return (
    <div className="backups-block" data-other-copies="">
      <h3 id="other-copies-title">{t("backups.other.title")}</h3>
      <p className="hint">{t("backups.other.how", { app: t("app.name") })}</p>
      <ul className="plain-list" aria-labelledby="other-copies-title">
        {copies.map((copy) => (
          <li key={copy.path}>
            <span>{copy.made_at ? dayAndTime(copy.made_at) : copy.name}</span>
            <span className="hint">
              {" · "}
              {copy.target}
              {copy.encrypted ? ` · ${t("backup.encrypted")}` : ""}
            </span>{" "}
            <Button
              size="sm"
              disabled={!!blocked}
              reason={blocked ?? undefined}
              aria-label={t("backups.restore.copy_named", { when: restore.whenOf(copy.made_at) })}
              onClick={(e) => restore.ask(copy, e.currentTarget)}
            >
              {t("backups.restore.copy")}
            </Button>
          </li>
        ))}
      </ul>
      {copies.some((c) => c.encrypted) && <p className="hint">{t("backups.restore.key")}</p>}
      <div role="status">{restore.note && <p className="hint">{restore.note}</p>}</div>
      {restore.dialog}
    </div>
  );
}
