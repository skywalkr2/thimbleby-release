// The add row at the top of the to-dos (design 7.5): type a title and press Enter and the to-do is added, as the person's own, with
// Undo on the toast, which also says when no day was read from words that mean one; the cursor stays in the row for the next one. A day or a repeat said at the end of the title ("by Friday", "in 3
// days", "every 1st") is read by the server's rules, never by the assistant: what it means is shown beside the row before Enter, with
// a way to drop it and the title as it will be saved when that differs from the words typed, and the to-do is added with that day or
// repeat and that title. Words that clearly mean a day nobody can read ("by mid-June") are named there too. Typing never waits for the
// reading, and one that is slow or doesn't come saves the words as typed. A title with no date still goes to "Needs a date". "More
// options" opens, under the box, the day in one date box (typed words or a calendar) and the side or project (the side the list is
// narrowed to, or "Not sure"), and an Add button that ends the form; nothing else opens. A save that fails keeps the words in the row
// and says "Not saved", with Try again.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { api } from "../lib/api";
import { useAct } from "../lib/act";
import { useConnection } from "../lib/connection";
import { day, timeOfDay } from "../lib/dates";
import { saidRepeat } from "../lib/repeat";
import { TODO_TEXT_MAX } from "../lib/todo-limits";
import { useTitleReading, type TitleReading } from "../lib/todo-title";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { useTodoFields } from "./TodoFields";
import { Icon } from "../ui/Icon";
import { NotSaved, reasonOf } from "../ui/NotSaved";
import styles from "./OpenItems.module.css";
import { clearIfUnchanged } from "../lib/clear-if-unchanged";
import { undoInOrder } from "../lib/undo-outcome";

/** What was read from the title, as the row says it before anything is saved. */
function foundWords(found: TitleReading, t: ReturnType<typeof useWords>["t"]): string {
  if (found.repeat && found.shape && found.day) return saidRepeat(t, found.shape, found.day);
  const date = day(found.day);
  return found.time ? t("open.inline_add.date_found_time", { date, time: timeOfDay(found.time) }) : t("open.inline_add.date_found", { date });
}

/** What was read, and beside it the title as it will be saved when words are taken off the ones typed. */
function rowWords(found: TitleReading, typed: string, t: ReturnType<typeof useWords>["t"]): string {
  const read = foundWords(found, t);
  return found.title === typed.split(/\s+/).join(" ") ? read : t("open.inline_add.found_and_title", { read, title: found.title });
}

/** The row that adds a to-do. `onForm` says when its fields open and close: open, its Add is the screen's one filled button. */
export function InlineAddTodo(props: { onForm?: (open: boolean) => void } = {}) {
  const { t } = useWords();
  const act = useAct();
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const connection = useConnection();
  const [text, setText] = useState("");
  const [dropped, setDropped] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // "More options": the same fields as the Add form (the day, where it belongs, how long, who, the repeat), opened under the box.
  const [more, setMore] = useState(false);
  const fields = useTodoFields();
  const words = text.trim();
  const formOpen = !!words && more;
  const { onForm } = props;
  useEffect(() => {
    onForm?.(formOpen);
    return () => onForm?.(false);
  }, [formOpen, onForm]);
  // The day or the repeat the title says, unless the person dropped that very phrase or gave their own under More options.
  const { reading, ask } = useTitleReading(words);
  const used = (view: TitleReading | null): TitleReading | null => {
    if (!view || view.status !== "ok" || view.phrase === dropped) return null;
    return (view.repeat ? fields.repeat : fields.when) ? null : view;
  };
  const found = used(reading);
  const title = found ? found.title : words;
  // Words that clearly mean a day and name none that can be read: the to-do has no day unless the person gives it one.
  const unread = reading?.status === "unread" && !fields.when && !fields.repeat ? reading.phrase : "";
  const over = title.length - TODO_TEXT_MAX;
  const queries = useQueryClient();
  const who = fields.owner;
  const add = async () => {
    if (!words || over > 0) return;
    // Words in the day box that are not a day are said by the box itself; the to-do waits rather than leaving the day out.
    if (more && fields.dayUnclear()) return;
    if (more && !fields.repeatOk) return;
    const typed = text;
    // The person is the owner. When the list of people hasn't come back yet (a busy server), it is waited for rather than
    // the Enter being dropped; with no person of their own at all, the row says it wasn't saved.
    const owner = who || ((await queries.fetchQuery({ queryKey: ["people"], queryFn: api.people }).catch(() => [])) ?? []).find((p) => p.is_pm)?.id || "";
    if (!owner) {
      setFailed(t("state.not_saved.unreachable"));
      return;
    }
    setFailed(null);
    setSaving(true);
    // What the row showed is what is saved. Entered before the reading came, it is given a moment; the words are saved as typed
    // when it doesn't come, so the day stays in them.
    const view = reading ?? (await ask());
    const read = used(view);
    const sent = read ? read.title : words;
    const extra = fields.extra();
    const body = {
      text: sent,
      owners: [owner],
      ...extra,
      ...(read?.repeat ? { repeat: read.repeat } : read?.day ? { when: read.day } : {}),
    };
    const noDay = view?.status === "unread" && !extra.when && !extra.repeat ? view.phrase : "";
    const saved = () => {
      if (noDay) return t("addtodo.saved.no_day", { text: sent, phrase: noDay });
      const first = extra.when || read?.day;
      if (read?.repeat && read.shape && first) return t("addtodo.saved.repeat", { text: sent, repeat: saidRepeat(t, read.shape, first) });
      return read?.day ? t("addtodo.saved.due", { text: sent, date: day(read.day) }) : t("addtodo.saved", { text: sent });
    };
    const made = await act(
      () => api.addTodo(body),
      (result) => {
        // The row is emptied the moment the save answers, not after every screen has read again. What was typed since Enter is
        // the next to-do and stays.
        if (input.current?.value === typed) setDropped(null);
        clearIfUnchanged(setText, typed);
        fields.reset();
        input.current?.focus();
        return {
          message: saved(),
          undo: () => undoInOrder([...result.changesets].reverse().map((changeset) => () => api.undo(changeset))),
        };
      },
      (err) => setFailed(reasonOf(err) || (connection.offline || !(err as { status?: number }).status ? t("state.not_saved.unreachable") : "")),
      // The same words entered twice while the first is saving make one to-do; what was typed since is the next.
      { once: `add-todo:${JSON.stringify(body)}` },
    );
    setSaving(false);
    if (made) input.current?.focus();
  };
  return (
    <li className={styles.inlineAdd} data-inline-add="">
      <span className={styles.inlinePlus} aria-hidden="true">
        <Icon name="plus" />
      </span>
      <label className="sr" htmlFor={`${id}-text`}>
        {t("open.inline_add.label")}
      </label>
      <input
        id={`${id}-text`}
        ref={input}
        type="text"
        value={text}
        autoComplete="off"
        placeholder={t("open.inline_add.placeholder")}
        aria-invalid={over > 0 || undefined}
        aria-describedby={over > 0 ? `${id}-over` : undefined}
        onChange={(e) => {
          setText(e.target.value);
          setFailed(null);
        }}
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
          e.preventDefault();
          void add();
        }}
      />
      {found && found.day && (
        <span className={styles.found} role="status" data-date-found="">
          <Icon name="calendar" size={16} />
          <span>{rowWords(found, words, t)}</span>
          <Button variant="quiet" size="sm" aria-label={t(found.repeat ? "open.inline_add.repeat_drop_named" : "open.inline_add.date_drop_named", { phrase: found.phrase })} onClick={() => {
              setDropped(found.phrase);
              input.current?.focus();
            }}>
            {t(found.repeat ? "open.inline_add.repeat_drop" : "open.inline_add.date_drop")}
          </Button>
        </span>
      )}
      {unread && (
        <span className={styles.found} role="status" data-day-unread="">
          <Icon name="calendar" size={16} />
          <span>{t("open.inline_add.day_unread", { phrase: unread })}</span>
        </span>
      )}
      {words && (
        <Button variant="quiet" size="sm" aria-expanded={more} onClick={() => setMore(!more)}>
          {t("open.inline_add.details")}
        </Button>
      )}
      {over > 0 && (
        <span id={`${id}-over`} className={styles.over} role="status">
          {t("addtodo.too_long", { n: over, max: TODO_TEXT_MAX })}
        </span>
      )}
      {formOpen && (
        <div className={styles.inlineMore} data-inline-more="">
          {fields.main}
          {fields.more}
          {/* With the fields open, the form ends in its own Add: Enter in the first box is not the only way to save. */}
          <div className={styles.inlineMoreAdd}>
            <Button variant="primary" size="sm" loading={saving} disabled={over > 0} onClick={() => void add()} data-inline-add-save="">
              {t("open.inline_add.add")}
            </Button>
          </div>
        </div>
      )}
      {failed !== null && <NotSaved className={styles.inlineFailed} what={title} reason={failed} busy={saving} onRetry={() => void add()} />}
    </li>
  );
}
