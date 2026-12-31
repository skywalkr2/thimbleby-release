// Correcting what the assistant made, from the row's menu or a to-do's own button (design 6.8, 7.18). "Correct <the assistant>" takes a note and hands it to
// the assistant; a question's own menu changes the question itself (reword it, ask someone else, drop it, mark it as
// already sent), each at once with Undo. Both record the correction the assistant learns from.
import { useOneEditor } from "../lib/one-editor";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useState, type ReactNode } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { useFormSave } from "../lib/form-save";
import { broughtText, type Said } from "../lib/own-words";
import { sentBySomebody } from "../lib/paste";
import { useWords } from "../lib/wording";
import { clearDraft, draftKey, getDraft, setDraft } from "../lib/correction-draft";
import { useAddOwnRequest } from "./HandIn";
import { NoteBox, useAnswered } from "./NoteBox";
import { PersonPicker } from "./PersonPicker";
import type { MenuAction } from "./RowMenu";
import { Button } from "../ui/Button";
import { Actions } from "../ui/Actions";
import { undone } from "../lib/undo-outcome";
/** The kinds of item a change can be asked for: an action, a question, a decision, a calendar entry or a fact. */
export type ChangeKind = "action" | "question" | "decision" | "event" | "fact";

/** Correcting one item of a change from What changed (design 7.3): the same route as "Correct <the assistant>", in the words "Correct" and
 * "Send correction". The note box has the record and its evidence beside it (`context`), says that sending asks the assistant
 * to revisit the item, and keeps what is written in `correction-draft`, so drawing the screen again (work arrived, the item
 * moved) never loses it; if the item's words changed under the note, the person is asked whether to keep it. */
export interface Correct {
  cs: string;
  op: number;
  /** The item's words as they are now. */
  item: string;
  context?: ReactNode;
  /** The row's Undo, offered beside the note: correcting asks for new work, taking back is a different act. */
  undoOptions?: ReactNode;
}

/** The "Correct <the assistant>" entry for a row's menu, and the note box it opens. `onClosed` runs when the box goes, so the row
 * can take focus back. With `correct`, the entry and the box are What changed's Correct. */
export function useChangeThis(
  target: { kind: ChangeKind; id: string },
  onClosed?: () => void,
  correct?: Correct,
): { entry: MenuAction; form: ReactNode; open: boolean } {
  const { t } = useWords();
  const act = useAct();
  const addOwn = useAddOwnRequest();
  const answered = useAnswered();
  const [open, setOpen] = useOneEditor(`${target.id}:change`);
  const [, redraw] = useState(0);
  const key = correct ? draftKey(correct.cs, correct.op) : "";
  // A note kept from before (the screen was left or drawn again) opens again with its words in it.
  const kept = correct ? getDraft(key) : undefined;
  useEffect(() => {
    if (kept && !open) setOpen(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const me = useQuery({ queryKey: ["me"], queryFn: api.me, enabled: open });
  // A correction is the person's own however it got into the box, so pasted words are theirs, as in Hand something in: unless they are
  // plainly a message somebody sent, which goes beside their note as outside content.
  const theirs = (note: Said) => note.pasted !== "" && !sentBySomebody(note.pasted, me.data ? me.data.full_name : null);
  const send = (note: Said & { text: string }) =>
    act(
      () => (theirs(note) ? api.changeThis(target.kind, target.id, { typed: note.text, pasted: "" }, true) : api.changeThis(target.kind, target.id, note)),
      (done) => {
        // A note that only puts the question off until a later day asks for no change.
        if (done.held_until) return answered(target.id, done, t("toast.change_asked"));
        // The work the note starts shows in What changed at once.
        if (done.request) addOwn(done.request);
        return { message: t("toast.change_asked") };
      },
      undefined,
      { once: `change:${target.kind}:${target.id}`, settle: true },
    ).then((done) => {
      if (done && correct) clearDraft(key);
      return done;
    });
  const entry: MenuAction = { id: "change-this", label: t(correct ? "correct.this" : "change.this"), run: () => setOpen(true) };
  const close = () => {
    if (correct) clearDraft(key);
    setOpen(false);
    onClosed?.();
  };
  const changed = !!correct && !!kept && !kept.kept && !!kept.item && kept.item !== correct.item;
  const form = open ? (
    correct ? (
      <>
        {changed && (
          <div className="conflict" data-note-conflict="">
            <p className="hint" role="status">
              {t("queue.batch.note_changed")}
            </p>
            <Actions align="end">
              <Button variant="quiet" onClick={close}>
                {t("queue.batch.note_take")}
              </Button>
              <Button
                onClick={() => {
                  setDraft(key, { ...kept!, item: correct.item, kept: true });
                  redraw((n) => n + 1);
                }}
              >
                {t("queue.batch.note_keep")}
              </Button>
            </Actions>
          </div>
        )}
        <NoteBox
          sends={[{ label: t("correct.send"), run: send }]}
          onClose={close}
          initial={kept && { text: kept.note, marks: kept.marks ?? broughtText(kept.note).marks }}
          onNote={(box) => setDraft(key, { ...(getDraft(key) ?? { cs: correct.cs, op: correct.op, item: correct.item }), note: box.text, marks: box.marks })}
          label={t("correct.label", { item: correct.item.replace(/[.!?]+$/, "") })}
          explain={t("correct.explain")}
          context={correct.context}
          extra={correct.undoOptions}
          outside={(said) => !theirs(said)}
        />
      </>
    ) : (
      <NoteBox sends={[{ label: t("change.send"), run: send }]} onClose={close} outside={(said) => !theirs(said)} />
    )
  ) : null;
  return { entry, form, open };
}

/** "Not mine to track" for a row's menu, on a to-do or question that came from a watched source (design 6.22): it and the
 * source's other open items are dropped and the source is only read to understand from then on, at once, with a toast that
 * says how many went with it and one Undo that puts everything back, the source's earlier stance included. */
export function useNotMineToTrack(
  target: { kind: "action" | "question"; id: string },
  origin?: { watch?: string | null } | null,
): { entry: MenuAction; entries: MenuAction[] } {
  const { t } = useWords();
  const act = useAct();
  const entry: MenuAction = {
    id: "not-mine-to-track",
    label: t("not_mine.entry"),
    run: () =>
      void act(
        () => api.notMineToTrack(target.kind, target.id),
        (done) => ({
          message: done.read_back,
          undo: () => undone(api.undoNotMine({ changeset: done.changeset, source: done.source, stance: done.stance })),
        }),
      ),
  };
  // A row offers it only when its origin names the watched source that handed the item in; an item with no origin came from none.
  return { entry, entries: origin?.watch ? [entry] : [] };
}

type Mode = "reword" | "reroute" | "drop";

/** A question's menu entries and the small form each opens. "Already sent" is offered only for a question the person
 * hasn't sent yet (`canMarkSent`). */
export function useQuestionMenu(
  q: { id: string; version?: number | null; title: string; text: string; may_change?: S["FollowupQuestion"]["may_change"] },
  options: { canMarkSent: boolean; onClosed?: () => void },
): { entries: MenuAction[]; form: ReactNode; open: boolean } {
  const { t } = useWords();
  const act = useAct();
  // One form at a time on a question: each form takes the shared editor slot, so opening one closes any other, and the
  // callers hide their own answer form while `open` is true.
  const [rewording, setRewording] = useOneEditor(`${q.id}:reword`);
  const [rerouting, setRerouting] = useOneEditor(`${q.id}:reroute`);
  const [dropping, setDropping] = useOneEditor(`${q.id}:drop`);
  const mode: Mode | null = rewording ? "reword" : rerouting ? "reroute" : dropping ? "drop" : null;
  const setMode = (next: Mode | null) => {
    if (next === "reword") setRewording(true);
    else if (next === "reroute") setRerouting(true);
    else if (next === "drop") setDropping(true);
    else {
      setRewording(false);
      setRerouting(false);
      setDropping(false);
    }
  };
  const close = () => {
    setMode(null);
    options.onClosed?.();
  };
  const undoing = (done: { changeset: string }) => () => api.undo(done.changeset);
  const every: (MenuAction & { id: "reword" | "reroute" | "drop" })[] = [
    { id: "reword", label: t("question.reword"), run: () => setMode("reword") },
    { id: "reroute", label: t("question.reroute"), run: () => setMode("reroute") },
    { id: "drop", danger: true, label: t("question.drop"), note: t("question.drop_note"), run: () => setMode("drop") },
  ];
  // Only what the server takes: a question something waits on is answered, never dropped or given to somebody else.
  const entries: MenuAction[] = every.filter((entry) => q.may_change?.includes(entry.id) ?? true);
  if (options.canMarkSent) {
    entries.push({
      id: "sent",
      label: t("question.sent"),
      run: () =>
        void act(
          () => api.questionSent(q.id),
          (done) => ({ message: t("toast.question_sent"), undo: undoing(done) }),
        ),
    });
  }
  const form =
    mode === "reword" ? (
      <RewordForm q={q} onClose={close} />
    ) : mode === "reroute" ? (
      <RerouteForm q={q} onClose={close} />
    ) : mode === "drop" ? (
      <DropForm q={q} onClose={close} />
    ) : null;
  return { entries, form, open: mode !== null };
}

function FormActions(props: { onClose: () => void; label: string; disabled: boolean; reason?: string }) {
  const { t } = useWords();
  return (
    <Actions align="end">
      <Button variant="quiet" onClick={props.onClose}>
        {t("action.cancel")}
      </Button>
      <Button variant="primary" type="submit" disabled={props.disabled} reason={props.reason}>
        {props.label}
      </Button>
    </Actions>
  );
}

function RewordForm(props: { q: { id: string; version?: number | null; title: string; text: string }; onClose: () => void }) {
  const { t } = useWords();
  const id = useId();
  const [title, setTitle] = useState(props.q.title);
  const [text, setText] = useState(props.q.text);
  const form = useFormSave({
    kind: "question",
    id: props.q.id,
    // A question read with no version rests on its first, so a change made since is refused, never written over.
    version: props.q.version ?? 1,
    live: { title: props.q.title, text: props.q.text },
    typed: { title, text },
    take: (now) => {
      if (now.title !== undefined) setTitle(now.title);
      if (now.text !== undefined) setText(now.text);
    },
    close: props.onClose,
  });
  const changed = {
    ...(title.trim() && title.trim() !== form.base.title ? { title: title.trim() } : {}),
    ...(text.trim() !== form.base.text ? { text: text.trim() } : {}),
  };
  const dirty = Object.keys(changed).length > 0;
  return (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!dirty) return;
        void form.save(
          (version) => api.rewordQuestion(props.q.id, { ...changed, read_version: version }),
          (done) => ({ message: t("toast.question_reworded"), undo: () => api.undo(done.changeset) }),
        );
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") props.onClose();
      }}
    >
      <label className="hint" htmlFor={`${id}-title`}>
        {t("question.reword_title")}
      </label>
      <input id={`${id}-title`} type="text" autoFocus value={title} onChange={(e) => setTitle(e.target.value)} />
      <label className="hint" htmlFor={`${id}-text`}>
        {t("question.reword_text")}
      </label>
      <textarea id={`${id}-text`} className="short" value={text} onChange={(e) => setText(e.target.value)} />
      {form.problem && (
        <p className="problem-note" role="alert">
          {form.problem}
        </p>
      )}
      <FormActions onClose={props.onClose} label={t("question.reword_go")} disabled={!dirty || form.saving} reason={form.saving ? t("text.saving") : undefined} />
    </form>
  );
}

export function RerouteForm(props: { q: { id: string }; onClose: () => void; /** False where the form is only shown, not opened by the person: the list then doesn't take the cursor. */ autoFocus?: boolean }) {
  const { t } = useWords();
  const act = useAct();
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const [person, setPerson] = useState("");
  const everyone = (people.data ?? []).filter((p) => p.status === "active" && !p.unlisted);
  return (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!person) return;
        const name = everyone.find((p) => p.id === person)?.name ?? "";
        void act(
          () => api.rerouteQuestion(props.q.id, person),
          (done) => ({ message: t("toast.question_rerouted", { name }), undo: () => api.undo(done.changeset) }),
          undefined,
          { once: `reroute:${props.q.id}`, settle: true },
        ).then((done) => done && props.onClose());
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") props.onClose();
      }}
    >
      <PersonPicker label={t("question.reroute_label")} value={person} onChange={setPerson} suggested={[]} people={everyone} autoFocus={props.autoFocus ?? true} />
      <FormActions onClose={props.onClose} label={t("question.reroute_go")} disabled={!person} />
    </form>
  );
}

function DropForm(props: { q: { id: string }; onClose: () => void }) {
  const { t } = useWords();
  const act = useAct();
  const id = useId();
  const [reason, setReason] = useState("");
  return (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!reason.trim()) return;
        void act(
          () => api.dropQuestion(props.q.id, reason.trim()),
          (done) => ({ message: t("toast.question_dropped"), undo: () => api.undo(done.changeset) }),
          undefined,
          { once: `drop:${props.q.id}`, settle: true },
        ).then((done) => done && props.onClose());
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") props.onClose();
      }}
    >
      <label className="hint" htmlFor={id}>
        {t("question.drop_label")}
      </label>
      <input id={id} type="text" autoFocus value={reason} onChange={(e) => setReason(e.target.value)} />
      <FormActions onClose={props.onClose} label={t("question.drop_go")} disabled={!reason.trim()} />
    </form>
  );
}
