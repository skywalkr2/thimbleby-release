// The link under the app's version in Settings that shows the third-party notices: every library the app holds, with
// its licence and the licence text, as plain text in a drawer.
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Drawer } from "../ui/Drawer";

export function ThirdPartyNotices() {
  const { t } = useWords();
  const [open, setOpen] = useState(false);
  const notices = useQuery({ queryKey: ["notices"], queryFn: api.notices, enabled: open, staleTime: Infinity });
  return (
    <>
      <Button variant="quiet" size="sm" onClick={() => setOpen(true)} data-notices-open="">
        {t("settings.notices.open")}
      </Button>
      <Drawer open={open} title={t("settings.notices.title")} onClose={() => setOpen(false)}>
        {notices.isPending && <p className="hint">{t("settings.notices.loading")}</p>}
        {notices.isError && <p className="hint">{t("settings.notices.failed")}</p>}
        {notices.data && (
          <pre className="notices-text" data-notices-text="">
            {notices.data.text}
          </pre>
        )}
      </Drawer>
    </>
  );
}
