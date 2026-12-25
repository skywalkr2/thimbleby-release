// Editing a to-do from its row (design 7.5): "Edit…" is the one place to change it. It opens its words (as the list shows
// them), its due date, how long it takes, who does it, the project it is filed under and how it repeats (the cursor in the
// words) and saves only what changed, as the person's own edit with Undo. A new date drops the words the old one was read
// from, as correcting a promise's date does. The repeat is typed in words and said back under the field before it is kept
// (design 6.32); words that aren't clear keep nothing. One editor is open at a time (`useOneEditor`); the row's and the page's editors have names of their own, so opening one closes the other
// instead of both showing.
import { useOneEditor } from "../lib/one-editor";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState, type ReactNode } from "react";
import { ApiError, api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { useToasts } from "../lib/toasts";
import { day } from "../lib/dates";
import { durationWords } from "../lib/duration";
import { ownersAfter } from "../lib/open-items";
import { saidRepeat, useRepeatCheck } from "../lib/repeat";
import { plainTitle } from "../lib/title-dates";
import { useWords } from "../lib/wording";
import { EffortField } from "./EffortField";
import { PersonPicker } from "./PersonPicker";
import { ProjectPicker } from "./ProjectPicker";
import { useSides } from "../lib/sides";
import type { MenuAction } from "./RowMenu";
import { Button } from "../ui/Button";
import { DateField } from "../ui/DateField";
import { Actions } from "../ui/Actions";
import { Drawer } from "../ui/Drawer";
import { FormField } from "../ui/FormField";
import { RepeatField } from "./RepeatField";
import { WhosePart } from "./WhosePart";
import { ChangedElsewhere, type ElsewhereChange } from "../ui/ChangedElsewhere";
import { refreshKinds } from "../lib/write";
type Target = Pick<S["OpenActionView"], "id" | "version" | "text" | "due" | "repeat" | "effort_minutes" | "owners" | "project" | "project_name">;

/** `drawer` opens the editor as a drawer from the right, with Cancel and Save pinned at its foot (a to-do's own page); without it
 * the editor opens in place under the row. */
export function useEditAction(action: Target, onClosed?: () => void, options?: { drawer?: boolean }): { entry: MenuAction; form: ReactNode } {
  const { t, tn } = useWords();
  const act = useAct();
  const { push } = useToasts();
  const client = useQueryClient();
  const id = useId();
  const [open, setOpen] = useOneEditor(options?.drawer ? `${action.id}:edit-page` : `${action.id}:edit`);
  const people = useQuery({ queryKey: ["people"], queryFn: api.people, enabled: open });
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects, enabled: open });
  const { justMe } = useSides();
  // What the to-do says as the screen shows it now; the words are as the list shows them, and are sent only when the person changed them.
  const live = {
    version: action.version,
    text: plainTitle(action.text, action.due),
    due: action.due ?? "",
    project: action.project ?? "",
    projectName: action.project_name ?? "",
    effort: action.effort_minutes ?? null,
    owners: action.owners,
    repeat: action.repeat?.phrase ?? "",
  };
  const only = (owners: Target["owners"]) => (owners.length === 1 ? owners[0].person : "");
  // What the to-do said when the editor opened, with its version: what the person changed is told from this, and a save rests on it, so
  // a change made elsewhere in between is refused and said rather than written over.
  const [opened, setOpened] = useState(live);
  const [text, setText] = useState(live.text);
  const [owner, setOwner] = useState(only(live.owners));
  const [from, setFrom] = useState(only(live.owners));
  const [project, setProject] = useState(live.project);
  const [due, setDue] = useState(live.due);
  const [repeat, setRepeat] = useState(live.repeat);
  const [effort, setEffort] = useState<number | null>(live.effort);
  // Why the last save was refused, in the server's words, until the editor closes or the person chooses.
  const [refused, setRefused] = useState<string | null>(null);
  // The change that came first was the person's own earlier save, not one from somewhere else.
  const [own, setOwn] = useState(false);
  // A save is out: the next one waits for its answer, and what is typed meanwhile stays in the editor.
  const [saving, setSaving] = useState(false);
  // A save worked while the person typed on: the editor rests on it as soon as it is read.
  const [kept, setKept] = useState(false);
  const typedNow = useRef("");
  typedNow.current = JSON.stringify([text, owner, from, project, due, repeat, effort]);
  // The other fields took what is saved now after a refusal, since nothing the person changed had moved.
  const [followed, setFollowed] = useState(false);
  const close = () => {
    setOpen(false);
    setRefused(null);
    setFollowed(false);
    setKept(false);
    onClosed?.();
  };
  const start = () => {
    setOpened(live);
    setRefused(null);
    setFollowed(false);
    setText(live.text);
    setOwner(only(live.owners));
    setFrom(only(live.owners));
    setProject(live.project);
    setDue(live.due);
    setRepeat(live.repeat);
    setEffort(live.effort);
    setOpen(true);
  };
  const words = text.trim();
  const fields: Record<string, unknown> = {};
  if (words && words !== opened.text) fields.text = words;
  // Who does it: with one owner the new person takes over; with several, the part that changes is picked first.
  let handOver: Array<{ person: string; team?: string }> | null = null;
  if (owner) {
    if (opened.owners.length === 0) handOver = [{ person: owner }];
    else if (from && owner !== from) handOver = ownersAfter(opened.owners, from, owner);
  }
  if (handOver) fields.owners = handOver;
  // A new person picked with nobody's part chosen can't be saved yet: it is asked beside the field, and Save waits for the answer.
  const ask = opened.owners.length > 1 && owner && !from ? t("open.reassign.whose", { name: people.data?.find((p) => p.id === owner)?.name ?? "" }) : null;
  if (project !== opened.project) fields.project = project || null;
  if (due !== opened.due) Object.assign(fields, { due: due || null, due_words: null, due_check: false });
  if (effort !== opened.effort) fields.effort_minutes = effort;
  const typed = repeat.trim();
  const repeatChanged = typed !== opened.repeat;
  const read = useRepeatCheck(repeatChanged ? typed : "", due || null);
  // A new repeat is kept only when its words are read; clearing the field stops it.
  const repeatOk = !repeatChanged || typed === "" || read?.status === "ok";
  const changed = Object.keys(fields).length > 0 || repeatChanged || ask !== null;
  const ready = !!words && changed && repeatOk && ask === null;
  const save = async () => {
    if (!ready || saving) return;
    const sent = typedNow.current;
    setSaving(true);
    const done = await act(
      // The fields and the repeat are one save: one change, and one Undo that puts all of it back.
      () =>
        api.editRecord({
          kind: "action",
          id: action.id,
          fields,
          read_version: opened.version,
          ...(repeatChanged ? { repeat: { phrase: typed, ...(typed && due ? { start: due } : {}) } } : {}),
        }),
      (result) => ({
        message: Object.keys(fields).length === 0 ? t(typed ? "repeat.saved" : "repeat.stopped") : t("open.edit.saved"),
        undo: () => api.undo(result.changeset),
      }),
      (err) => {
        // A save refused because of what the to-do says now keeps what was typed, reads it again and shows what moved.
        if (err instanceof ApiError && err.status === 409) {
          void refreshKinds(client, ["action"]).finally(() => {
            setFollowed(false);
            setOwn(err.own);
            setRefused(err.detail);
          });
          return;
        }
        push({ message: t("error.failed", { detail: err instanceof ApiError ? err.detail : "" }), tone: "warn" });
      },
      { once: `edit:${action.id}`, key: `todo:${action.id}` },
    );
    setSaving(false);
    if (!done) return;
    if (typedNow.current === sent) close();
    else setKept(true);
  };
  const empty = t("settings.empty");
  const names = (owners: ReadonlyArray<{ person: string; name?: string }>) =>
    owners.map((o) => o.name ?? people.data?.find((p) => p.id === o.person)?.name ?? "").filter(Boolean).join(", ") || empty;
  const who = (owners: ReadonlyArray<{ person: string }>) => owners.map((o) => o.person).join(" ");
  // Each field: whether the person changed it here, whether it changed somewhere else, and how to put what is saved now in it.
  const parts: Array<ElsewhereChange & { mineChanged: boolean; nowChanged: boolean; take: () => void }> = [
    { label: t("open.edit.text"), was: opened.text, now: live.text, mine: words, mineChanged: words !== opened.text, nowChanged: live.text !== opened.text, take: () => setText(live.text) },
    {
      label: t("open.edit.due"),
      was: opened.due ? day(opened.due) : empty,
      now: live.due ? day(live.due) : empty,
      mine: due ? day(due) : empty,
      mineChanged: due !== opened.due,
      nowChanged: live.due !== opened.due,
      take: () => setDue(live.due),
    },
    {
      label: t("open.edit.project"),
      was: opened.projectName || empty,
      now: live.projectName || empty,
      mine: projects.data?.find((p) => p.id === project)?.name || empty,
      mineChanged: project !== opened.project,
      nowChanged: live.project !== opened.project,
      take: () => setProject(live.project),
    },
    {
      label: t("effort.label"),
      was: opened.effort === null ? empty : durationWords(opened.effort, tn),
      now: live.effort === null ? empty : durationWords(live.effort, tn),
      mine: effort === null ? empty : durationWords(effort, tn),
      mineChanged: effort !== opened.effort,
      nowChanged: live.effort !== opened.effort,
      take: () => setEffort(live.effort),
    },
    {
      label: t(justMe ? "open.edit.owner_just_me" : "open.edit.owner"),
      was: names(opened.owners),
      now: names(live.owners),
      mine: names(handOver ?? (ask ? [{ person: owner }] : opened.owners)),
      mineChanged: handOver !== null || ask !== null,
      nowChanged: who(live.owners) !== who(opened.owners),
      take: () => {
        setOwner(only(live.owners));
        setFrom(only(live.owners));
      },
    },
    { label: t("repeat.label"), was: opened.repeat || empty, now: live.repeat || empty, mine: typed || empty, mineChanged: repeatChanged, nowChanged: live.repeat !== opened.repeat, take: () => setRepeat(live.repeat) },
  ];
  const elsewhere = refused !== null && live.version !== opened.version;
  // The fields the person edited that now say something else than when the editor opened: old, new and theirs, for them to choose between.
  const moved = elsewhere ? parts.filter((p) => p.mineChanged && p.nowChanged) : [];
  /** From here on the editor rests on what is saved now: the fields the person left alone show it, and theirs are kept, or taken
   * over by what is saved when they said so. The next Save is read against the new version. */
  const settle = (takeNew: boolean) => {
    for (const part of parts) if (!part.mineChanged || (takeNew && part.nowChanged)) part.take();
    // A part handed over from someone who no longer has it is handed over from whoever does.
    if (!takeNew && handOver && !live.owners.some((o) => o.person === from)) setFrom(only(live.owners));
    setOpened(live);
  };
  // Nothing the person changed moved: there is nothing to choose, so the other fields show what is saved and Save works again.
  if (elsewhere && moved.length === 0) {
    setFollowed(true);
    settle(false);
  }
  if (kept && live.version !== opened.version) {
    setKept(false);
    settle(false);
  }
  const agree = (takeNew: boolean) => {
    settle(takeNew);
    setRefused(null);
    setFollowed(false);
  };
  const changedNote = (
    <>
      <ChangedElsewhere
        changes={moved}
        own={own}
        onKeep={() => agree(false)}
        onTake={() => agree(true)}
      />
      {refused !== null && moved.length === 0 && (
        <p className="problem-note" role="alert">
          {followed ? t("record.edit_stale") : refused}
        </p>
      )}
    </>
  );
  const sayBack = !repeatChanged
    ? action.repeat && saidRepeat(t, action.repeat.shape, action.repeat.start)
    : read?.status === "ok" && read.shape && read.start
      ? saidRepeat(t, read.shape, read.start)
      : null;
  const entry: MenuAction = { id: "edit-action", label: t("open.edit"), run: start };
  const reason = saving ? t("text.saving") : !words ? t("addtodo.reason.text") : !changed ? t("open.edit.reason.unchanged") : ask !== null ? ask : !repeatOk ? t("repeat.unclear") : undefined;
  const inside = (
    <>
      <FormField id={`${id}-text`} label={t("open.edit.text")}>
        <input id={`${id}-text`} type="text" autoFocus value={text} onChange={(e) => setText(e.target.value)} />
      </FormField>
      <FormField id={`${id}-due`} label={t("open.edit.due")}>
        <DateField id={`${id}-due`} value={due} onChange={(e) => setDue(e.target.value)} />
      </FormField>
      <EffortField id={id} value={effort} onChange={setEffort} />
      {opened.owners.length > 1 && <WhosePart id={`${id}-from`} owners={opened.owners} value={from} onChange={setFrom} ask={ask} />}
      <PersonPicker
        label={t(opened.owners.length > 1 ? "open.reassign.to" : justMe ? "open.edit.owner_just_me" : "open.edit.owner")}
        value={owner}
        suggested={[]}
        people={(people.data ?? []).filter((p) => p.status !== "left" || p.id === owner)}
        onChange={setOwner}
      />
      {handOver && !people.data?.find((p) => p.id === owner)?.is_pm && <p className="hint">{t("open.edit.tell_hint", { name: people.data?.find((p) => p.id === owner)?.name ?? "" })}</p>}
      {!justMe && <ProjectPicker label={t("open.edit.project")} value={project} empty={t("addtodo.no_project")} onChange={setProject} />}
      <RepeatField id={id} value={repeat} onChange={setRepeat}>
        {sayBack}
        {repeatChanged && read?.status === "unclear" && t("repeat.unclear")}
        {repeatChanged && read?.status === "off_start" && read.start && (
          <>
            {t("repeat.off_start", { date: day(due), first: day(read.start) })}{" "}
            <Button variant="quiet" onClick={() => setDue(read.start ?? "")}>
              {t("repeat.use_first", { first: day(read.start) })}
            </Button>
          </>
        )}
      </RepeatField>
      {changedNote}
    </>
  );
  const submit = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    void save();
  };
  const form = !open ? null : options?.drawer ? (
    <Drawer
      open
      title={t("open.edit.title")}
      onClose={close}
      dirty={changed}
      footer={
        <>
          <Button variant="quiet" onClick={close}>
            {t("action.cancel")}
          </Button>
          <Button variant="primary" type="submit" form={`${id}-form`} disabled={!ready || saving} reason={reason}>
            {t("open.edit.save")}
          </Button>
        </>
      }
    >
      <form id={`${id}-form`} className="answer-form" onSubmit={submit}>
        {inside}
      </form>
    </Drawer>
  ) : (
    <form className="answer-form" onSubmit={submit} onKeyDown={(e) => e.key === "Escape" && close()}>
      {inside}
      <Actions align="end">
        <Button variant="quiet" onClick={close}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={!ready || saving} reason={reason}>
          {t("open.edit.save")}
        </Button>
      </Actions>
    </form>
  );
  return { entry, form };
}
