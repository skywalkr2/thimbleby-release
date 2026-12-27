// The one read-only reader of a saved input (design 7.5, 7.14): its title and day, who may see it, the side it is on, its original
// address, and its words, with the quoted passage marked and scrolled to when it was opened from a quote. It reads from the saved
// record alone, so opening it starts no AI work, and nothing in it can be edited. An input that can't be opened shows only why
// (forgotten, removed, not in this workspace, or not checkable), never a title, quote, name or word of it. `SourceDialog` is the
// same reader in a dialog whose Close puts the cursor back on the control that opened it; a screen that shows an input inline
// (a result's evidence, a message's page) uses `SourceReader` directly.
import { useQuery } from "@tanstack/react-query";
import { useId, useRef, useState, type ReactNode } from "react";
import { ModalPanel, DialogFooter, restoreFocus } from "../components/ModalPanel";
import { Highlighted, SafeLink, SourceText } from "../components/SafeText";
import { SourceLimit } from "../components/SourceLimit";
import { api, ApiError } from "../lib/api";
import { dayAndTime } from "../lib/dates";
import { whoseWords } from "../lib/outside-mark";
import { titleWords } from "../lib/queue-words";
import { useSideFilter } from "../lib/sides";
import { useWords } from "../lib/wording";
import { Button } from "./Button";
import { Skeleton } from "./Skeleton";

/** Why an input can't be opened, from the server's answer: forgotten and removed are its own words; a missing one is a 404; any
 * other answer means whether it may be read couldn't be checked. */
export function gapOf(error: unknown): "forgotten" | "removed" | "missing" | "unknown" {
  if (error instanceof ApiError) {
    if (error.status === 410) return error.detail === "forgotten" ? "forgotten" : "removed";
    if (error.status === 404) return "missing";
  }
  return "unknown";
}

export function SourceReader(props: { id: string; quote?: string; /** Leave out the title line, for a page that already shows it. */ bare?: boolean }) {
  const { t } = useWords();
  const filter = useSideFilter();
  const source = useQuery({ queryKey: ["source", props.id], queryFn: () => api.source(props.id), retry: false });
  if (source.isPending) return <Skeleton rows={2} />;
  if (source.isError || !source.data) {
    return (
      <p className="hint" role="status" data-source-gap={gapOf(source.error)}>
        {t(`source.gone.${gapOf(source.error)}`)}
      </p>
    );
  }
  const s = source.data;
  const mark = s.trust === "untrusted" ? whoseWords(s.words, t) : "";
  return (
    <div className="source" data-source-reader="">
      {!props.bare && (
        <div className="src">
          {s.sent ? titleWords(s.sent, t) : s.title} · {dayAndTime(s.received_at)}
          {mark && <span className="tag">{mark}</span>}
        </div>
      )}
      {s.side_name && filter.offered && (
        <p className="src" data-source-side={s.side ?? undefined}>
          {t("source.on_side", { side: s.side_name })}
        </p>
      )}
      {s.limit && <SourceLimit source={props.id} limit={s.limit} />}
      {s.url && (
        <p className="src">
          <SafeLink label={t("source.open_original")} url={s.url} />
        </p>
      )}
      {s.text ? props.quote ? <Highlighted text={s.text} quote={props.quote} /> : <SourceText text={s.text} /> : <p className="hint">{t("source.not_kept")}</p>}
    </div>
  );
}

/** The reader in a dialog; Close and Escape put the cursor back on the control that opened it (`opener`). */
export function SourceDialog(props: { source: string; quote?: string; onClose: () => void; opener: () => HTMLElement | null | undefined }) {
  const { t } = useWords();
  const titleId = useId();
  const close = () => {
    props.onClose();
    restoreFocus(props.opener);
  };
  return (
    <ModalPanel titleId={titleId} onClose={close} dismissable>
      <h2 id={titleId}>{t("origin.title")}</h2>
      <SourceReader id={props.source} quote={props.quote} />
      <DialogFooter>
        <Button variant="primary" autoFocus onClick={close}>
          {t("origin.close")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  );
}

/** A control that opens the reader in a dialog, at `quote` when there is one, and takes the cursor back on Close. */
export function SourceOpener(props: { source: string; quote?: string; children: ReactNode; className?: string }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  return (
    <>
      <button ref={button} type="button" className={props.className ?? "link-button"} aria-haspopup="dialog" onClick={() => setOpen(true)}>
        {props.children}
      </button>
      {open && <SourceDialog source={props.source} quote={props.quote} onClose={() => setOpen(false)} opener={() => button.current} />}
    </>
  );
}
