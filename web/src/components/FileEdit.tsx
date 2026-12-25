// What the person can do to a file from its row (design 5.3, 7.15): rename it, change its description, remove it, or remove it and
// forget its stored copy. Each acts at once as the person's own change, with Undo in a toast, except forgetting: it deletes the
// stored copy for good, so it asks first (one dialog, the cursor on Cancel) and its toast has no Undo. Elsewhere the stored bytes
// are never touched, so Undo has them. Rename and
// the description open a small form under the row with the cursor in its field; one editor is open at a time. A removal the
// server refuses (the file changed, or something still uses it) says so in the toast, in words.
import { useQuery } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { Heading } from "react-aria-components";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { useFormSave } from "../lib/form-save";
import { useOneEditor } from "../lib/one-editor";
import { useSides } from "../lib/sides";
import { useWords } from "../lib/wording";
import type { MenuAction } from "./RowMenu";
import { Actions } from "../ui/Actions";
import { DialogFooter, ModalPanel } from "./ModalPanel";
import { placeOptions } from "./PlaceOptions";
import { Button } from "../ui/Button";
import { Select } from "../ui/Select";
import { FormField } from "../ui/FormField";

type Target = Pick<S["FileView"], "id" | "version" | "name" | "description" | "project">;

export function useFileEdits(file: Target): { entries: MenuAction[]; form: ReactNode } {
  const { t } = useWords();
  const act = useAct();
  const base = useId();
  const [renaming, setRenaming] = useOneEditor(`${file.id}:rename`);
  const [describing, setDescribing] = useOneEditor(`${file.id}:describe`);
  const [placing, setPlacing] = useOneEditor(`${file.id}:place`);
  const [place, setPlace] = useState(file.project ?? "");
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects, enabled: placing });
  const { justMe } = useSides();
  const [forgetting, setForgetting] = useState(false);
  const titleId = useId();
  const [name, setName] = useState(file.name);
  const [description, setDescription] = useState(file.description ?? "");
  const hasDescription = file.description !== null && file.description !== undefined;

  const said = (done: S["FileChanged"], message: string) =>
    done.refused || !done.changeset
      ? { message: t(`files.refused.${done.refused ?? "changed"}`, { name: file.name }), tone: "warn" as const }
      : { message, undo: () => api.undo(done.changeset ?? "") };

  const forget = async () => {
    setForgetting(false);
    await act(
      () => api.forgetFile(file.id, { read_version: file.version }),
      (done) =>
        done.refused || !done.changeset
          ? { message: t(`files.refused.${done.refused ?? "changed"}`, { name: file.name }), tone: "warn" as const }
          : { message: t("files.forgotten", { name: file.name }) },
    );
  };

  // One of the three forms is open at a time, and it alone is saved, against the version it was opened on.
  const typed = renaming ? { name } : describing ? { description } : placing ? { place } : {};
  const edit = useFormSave<{ name?: string; description?: string; place?: string }>({
    kind: "file",
    id: file.id,
    version: file.version,
    live: renaming ? { name: file.name } : describing ? { description: file.description ?? "" } : placing ? { place: file.project ?? "" } : {},
    typed,
    take: (now) => {
      if (now.name !== undefined) setName(now.name);
      if (now.description !== undefined) setDescription(now.description);
      if (now.place !== undefined) setPlace(now.place);
    },
    close: () => {
      setRenaming(false);
      setDescribing(false);
      setPlacing(false);
    },
  });
  const save = (body: { name?: string; description?: string; project?: string; clear_project?: boolean }, message: string) =>
    edit.save((version) => api.editFile(file.id, { read_version: version, ...body }), (result) => said(result, message));
  const why = edit.problem && (
    <p className="problem-note" role="alert">
      {edit.problem}
    </p>
  );
  const waits = edit.saving ? t("text.saving") : undefined;

  const entries: MenuAction[] = [
    {
      id: "file-rename",
      label: t("files.rename"),
      run: () => {
        setName(file.name);
        edit.open();
        setRenaming(true);
      },
    },
    ...(hasDescription
      ? [
          {
            id: "file-describe",
            label: t("files.describe"),
            run: () => {
              setDescription(file.description ?? "");
              edit.open();
              setDescribing(true);
            },
          },
        ]
      : []),
    ...(justMe
      ? []
      : [
          {
            id: "file-place",
            label: t("files.place"),
            run: () => {
              setPlace(file.project ?? "");
              edit.open();
              setPlacing(true);
            },
          },
        ]),
    {
      id: "file-remove",
      label: t("files.remove"),
      run: () => void act(() => api.removeFile(file.id, { read_version: file.version }), (done) => said(done, t("files.removed", { name: file.name }))),
    },
    {
      id: "file-forget",
      label: t("files.forget"),
      run: () => setForgetting(true),
    },
  ];

  const trimmed = name.trim();
  const form = renaming ? (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (trimmed && trimmed !== file.name) void save({ name: trimmed }, t("files.rename.saved", { name: trimmed }));
      }}
      onKeyDown={(e) => e.key === "Escape" && setRenaming(false)}
    >
      <FormField id={`${base}-name`} label={t("files.rename.label")}>
        <input id={`${base}-name`} type="text" autoFocus value={name} onChange={(e) => setName(e.target.value)} />
      </FormField>
      {why}
      <Actions align="end">
        <Button variant="quiet" onClick={() => setRenaming(false)}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={!trimmed || trimmed === file.name || edit.saving} reason={waits}>
          {t("files.rename.save")}
        </Button>
      </Actions>
    </form>
  ) : placing ? (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (place !== (file.project ?? "")) void save(place ? { project: place } : { clear_project: true }, t("files.place.saved", { name: file.name }));
      }}
      onKeyDown={(e) => e.key === "Escape" && setPlacing(false)}
    >
      <FormField id={`${base}-place`} label={t("files.place.label")}>
        <Select id={`${base}-place`} autoFocus value={place} onChange={(e) => setPlace(e.target.value)}>
          <option value="">{t("files.place.none")}</option>
          {placeOptions(projects.data ?? [], t)}
        </Select>
      </FormField>
      {why}
      <Actions align="end">
        <Button variant="quiet" onClick={() => setPlacing(false)}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={place === (file.project ?? "") || edit.saving} reason={waits}>
          {t("files.place.save")}
        </Button>
      </Actions>
    </form>
  ) : describing ? (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (description.trim() !== (file.description ?? "")) void save({ description }, t("files.describe.saved", { name: file.name }));
      }}
      onKeyDown={(e) => e.key === "Escape" && setDescribing(false)}
    >
      <FormField id={`${base}-description`} label={t("files.describe.label")}>
        <input id={`${base}-description`} type="text" autoFocus value={description} onChange={(e) => setDescription(e.target.value)} />
      </FormField>
      {why}
      <Actions align="end">
        <Button variant="quiet" onClick={() => setDescribing(false)}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={description.trim() === (file.description ?? "") || edit.saving} reason={waits}>
          {t("files.describe.save")}
        </Button>
      </Actions>
    </form>
  ) : null;
  // Forgetting can't be taken back, so it asks first; the cursor starts on the safe answer.
  const confirm = forgetting ? (
    <ModalPanel titleId={titleId} onClose={() => setForgetting(false)}>
      <Heading slot="title" id={titleId} level={2}>
        {t("files.forget.title", { name: file.name })}
      </Heading>
      <p>{t("files.forget.body", { name: file.name })}</p>
      <p className="hint">{t("files.forget.final")}</p>
      <DialogFooter>
        <Button autoFocus onClick={() => setForgetting(false)}>
          {t("action.cancel")}
        </Button>
        <Button variant="danger" onClick={() => void forget()}>
          {t("files.forget.go")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  ) : null;
  return {
    entries,
    form: (
      <>
        {form}
        {confirm}
      </>
    ),
  };
}
