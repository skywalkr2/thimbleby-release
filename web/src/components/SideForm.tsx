// A side's details, in a small drawer (design 6.32): a side is a group, so it has a name, other names that help filing and a
// description, and nothing a project has (no stage, status, target day, owner or role). Saving acts at once with Undo.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type S } from "../lib/api";
import { useFormSave } from "../lib/form-save";
import { useFirstField } from "../lib/focus";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Drawer } from "../ui/Drawer";
import { NotSaved } from "../ui/NotSaved";
import { Field, list } from "./PersonForm";
import { FormField } from "../ui/FormField";

export function SideDrawer(props: { side: S["ProjectView"]; onClose: () => void; onSaved?: (id: string, name: string) => void }) {
  const { t } = useWords();
  const first = useFirstField<HTMLFormElement>();
  const all = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  // The side as the list holds it now, since who opened the form may still hand it the copy it was opened with.
  const s = (all.data ?? []).find((x) => x.id === props.side.id) ?? props.side;
  const [name, setName] = useState(s.name);
  const [aliases, setAliases] = useState((s.aliases ?? []).join(", "));
  const [summary, setSummary] = useState(s.summary ?? "");
  const formId = `side-form-${s.id}`;
  // Only what the person changed is sent, with the version the form was opened on.
  const typed = { name: name.trim(), aliases: list(aliases), summary: summary.trim() || null };
  const form = useFormSave<Record<string, unknown>>({
    kind: "project",
    id: s.id,
    version: s.version,
    live: { name: s.name, aliases: s.aliases ?? [], summary: s.summary || null },
    typed,
    take: (now) => {
      if ("name" in now) setName(now.name as string);
      if ("aliases" in now) setAliases(((now.aliases as string[] | undefined) ?? []).join(", "));
      if ("summary" in now) setSummary((now.summary as string | null) ?? "");
    },
    close: () => {
      props.onSaved?.(s.id, typed.name);
      props.onClose();
    },
  });
  const changed = (Object.keys(typed) as (keyof typeof typed)[]).filter((field) => JSON.stringify(typed[field]) !== JSON.stringify(form.base[field] ?? null));
  const dirty = changed.length > 0;
  const save = async () => {
    if (!dirty) return props.onClose();
    const patch = Object.fromEntries(changed.map((field) => [field, typed[field]])) as S["ProjectPatch"];
    await form.save(
      (version) => api.editProject(s.id, { ...patch, read_version: version }),
      (done) => ({ message: t("toast.saved", { name: typed.name }), undo: done.changeset ? () => api.undo(done.changeset!) : undefined }),
    );
  };
  return (
    <Drawer
      open
      title={t("side.edit_title", { name: s.name })}
      dirty={dirty}
      onClose={props.onClose}
      footer={
        <>
          <Button onClick={props.onClose}>{t("action.cancel")}</Button>
          <Button variant="primary" type="submit" form={formId} disabled={!name.trim() || form.saving} reason={t(form.saving ? "text.saving" : "setup.name_missing")}>
            {t("setup.save")}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        ref={first}
        className="setup-form"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <Field id={`sn-${s.id}`} label={t("setup.project_name")} value={name} onChange={setName} required />
        <Field id={`sa-${s.id}`} label={t("setup.aliases")} value={aliases} onChange={setAliases} hint={t("side.aliases_hint")} />
        <FormField id={`sm-${s.id}`} label={t("side.description")}>
          <textarea id={`sm-${s.id}`} className="short" value={summary} onChange={(e) => setSummary(e.target.value)} />
        </FormField>
        {form.problem && <NotSaved what={typed.name || undefined} reason={form.problem} busy={form.saving} onRetry={() => void save()} />}
      </form>
    </Drawer>
  );
}
