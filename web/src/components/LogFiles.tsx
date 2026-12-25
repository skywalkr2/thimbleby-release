// Settings, Advanced: "Show the log files" opens the folder the app writes its logs in, so a person asked for them can find
// them without knowing the hidden folder. Only on the computer the app runs on; anywhere else the server says it is not
// offered and nothing is drawn.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../lib/api";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";

export function LogFiles() {
  const { t } = useWords();
  const card = useQuery({ queryKey: ["log-files"], queryFn: api.logFiles, staleTime: Infinity });
  const [failed, setFailed] = useState(false);
  if (!card.data?.available) return null;
  const open = async () => {
    setFailed(false);
    try {
      await api.logFilesOpen();
    } catch {
      setFailed(true);
    }
  };
  return (
    <section className="panel-section" aria-labelledby="log-files-title" data-log-files="">
      <details className="more-options">
        <summary id="log-files-title">{t("logs.title")}</summary>
        <p className="hint">{t("logs.text")}</p>
        <Button type="button" onClick={open}>
          {t("logs.open")}
        </Button>
        <div role="status">{failed && <p className="problem-note">{t("logs.failed", { folder: card.data.folder })}</p>}</div>
      </details>
    </section>
  );
}
