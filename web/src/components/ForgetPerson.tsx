// Forgetting a person (design 5.2, 7.14, 12.4): the person's page menu offers it, and it can't be taken back, so it asks first:
// one dialog that names the person and says what goes and what stays, the cursor on Cancel. The
// answer is a toast with no Undo. A refusal says why in words and changes nothing.
import { useQuery } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { Heading } from "react-aria-components";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { backupsAgeOut } from "../lib/backup-age";
import { day, longDay } from "../lib/dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { DialogFooter, ModalPanel } from "./ModalPanel";

export function useForgetPerson(person: { id: string; name: string; version: number | undefined }): { open: () => void; dialog: ReactNode } {
  const { t, tn } = useWords();
  const act = useAct();
  const titleId = useId();
  const [asking, setAsking] = useState(false);
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings, enabled: asking });
  // What the forget would reach, counted before anything changes, so the person sees who else it touches.
  const preview = useQuery({ queryKey: ["forget-preview", person.id], queryFn: () => api.forgetPreview(person.id), enabled: asking });
  const [namedMail, setNamedMail] = useState(false);
  const tickId = useId();
  const [renew, setRenew] = useState(false);
  const renewId = useId();
  const { name } = person;
  const copies = preview.data?.copies ?? [];

  const forget = async () => {
    setAsking(false);
    if (person.version === undefined) return;
    await act(
      () => api.forgetPerson(person.id, { read_version: person.version ?? 1, with_named_mail: namedMail, renew_copies: renew }),
      (done: S["PersonForgotten"]) =>
        done.refused || !done.changeset
          ? { message: t(`person.forget.refused.${done.refused ?? "changed"}`, { name }), tone: "warn" as const }
          : done.copies?.length
            ? { message: t("person.forget.done_some_left", { name, places: [...new Set(done.copies.map(placeOf))].join(", ") }), tone: "warn" as const }
            : { message: t(done.copies ? "person.forget.done_renewed" : "person.forget.done", { name }) },
    );
  };

  const placeOf = (kept: S["KeptCopies"]): string => kept.place || t("person.forget.copies.here");

  // One line for each kind of copy in each place: when they were made, and until when they stay.
  const copyLine = (kept: S["KeptCopies"]): string => {
    const key = kept.kind === "daily" && !kept.until ? "daily_until_newer" : kept.kind;
    const days = [...new Set((kept.made ?? []).map((at) => day(at)))];
    const made = days.length > 2 ? t("person.forget.copies.days", { from: days[0]!, to: days[days.length - 1]! }) : days.join(", ");
    return t(`person.forget.copies.${key}`, { place: placeOf(kept), days: made, day: kept.until ? longDay(new Date(kept.until)) : "" });
  };

  // One tick covers what shows only one of their names: mail with their name but none of their addresses, and the other
  // records that hold their first name or another of their names but are not about them. The label counts each.
  const namedLabel = (found: S["PersonForgetPreview"]): string => {
    const records = tn("person.forget.preview.named_records", found.named_records);
    if (found.named_records === 0) return t("person.forget.preview.named_only", { count: found.named_only });
    if (found.named_only === 0) return t("person.forget.preview.named_records_only", { records });
    return t("person.forget.preview.named_both", { count: found.named_only, records });
  };

  // Backups made before today keep the person until they age out, so the dialog says until when (from the backup settings).
  const aging = settings.data ? backupsAgeOut(settings.data.items, new Date()) : null;

  const dialog = asking ? (
    <ModalPanel titleId={titleId} onClose={() => setAsking(false)}>
      <Heading slot="title" id={titleId} level={2}>
        {t("person.forget.title", { name })}
      </Heading>
      <p>{t("person.forget.body")}</p>
      <p>{t("person.forget.reach")}</p>
      {preview.data && (
        <ul data-forget-preview="">
          <li>{t("person.forget.preview.mail", { count: preview.data.mail })}</li>
          <li>{t("person.forget.preview.files", { count: preview.data.files })}</li>
          <li>{t("person.forget.preview.records", { count: preview.data.records })}</li>
          {preview.data.people.length > 0 && <li data-forget-people="">{t("person.forget.preview.people", { names: preview.data.people.map((p) => p.name).join(", ") })}</li>}
        </ul>
      )}
      {preview.data && (preview.data.named_only > 0 || preview.data.named_records > 0) && (
        <p>
          <input id={tickId} type="checkbox" checked={namedMail} onChange={(e) => setNamedMail(e.target.checked)} />{" "}
          <label htmlFor={tickId}>{namedLabel(preview.data)}</label>
        </p>
      )}
      {aging && copies.length === 0 && (
        <p data-forget-backups="">
          {aging.day ? t("person.forget.backups", { day: longDay(aging.day) }) : t("person.forget.backups_unknown", { count: aging.count })}
          {aging.before > 0 ? ` ${tn("person.forget.backups_before_change", aging.before)}` : ""}
        </p>
      )}
      {copies.length > 0 && (
        <>
          <p id={`${renewId}-copies`}>{t("person.forget.copies")}</p>
          <ul aria-labelledby={`${renewId}-copies`} data-forget-copies="">
            {copies.map((kept) => (
              <li key={`${kept.kind}:${kept.place}`}>{copyLine(kept)}</li>
            ))}
          </ul>
          <p>
            <input id={renewId} type="checkbox" checked={renew} onChange={(e) => setRenew(e.target.checked)} />{" "}
            <label htmlFor={renewId}>{t("person.forget.renew")}</label>
          </p>
        </>
      )}
      <p className="hint">{t("person.forget.final")}</p>
      <DialogFooter>
        <Button autoFocus onClick={() => setAsking(false)}>
          {t("action.cancel")}
        </Button>
        <Button variant="danger" onClick={() => void forget()}>
          {t("person.forget.go")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  ) : null;
  return { open: () => setAsking(true), dialog };
}
