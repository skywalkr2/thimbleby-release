// Why a promise exists (design 6.33): the exact words, who owes it to whom, its day and the words it came from, where it
// came from, and whether it was said or worked out, then what was heard since. Each of owner, promised to, day and how it
// is known is one click to correct, as a list to pick from (people from the people list, the two ways it is known, a date
// picker); a correction is the person's own edit, with Undo, and a signal the assistant learns from. Never a score.
import { useQuery } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { Button as AriaButton, DialogTrigger } from "react-aria-components";
import { Popover } from "../ui/Popover";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { useOpenedVersion } from "../lib/opened-version";
import { day } from "../lib/dates";
import { plainDates } from "../lib/read";
import { shortTitle } from "../lib/title-dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Skeleton } from "../ui/Skeleton";
import { OriginLink } from "./Origin";
import { RowMenu } from "./RowMenu";
import styles from "./PromiseWhy.module.css";
import { Select } from "../ui/Select";
import { FormField } from "../ui/FormField";
import { WhosePart } from "./WhosePart";
import { DateField } from "../ui/DateField";
import { Actions } from "../ui/Actions";
import { ItemList } from "../ui/ItemList";
import { ChangeButton, DefinitionList, Definition, ValueLine } from "../ui/DefinitionList";

type View = S["PromiseView"];
type Field = "owner" | "to" | "due" | "basis";

/** What the name of whoever it is owed to stands under: a promise only where somebody made one, else whom it is for. */
const toLabel = (v: View, t: ReturnType<typeof useWords>["t"]): string => t(v.promised ? "promise.to" : "promise.for");

/** People by name, one after the other; the person themselves is `you`, never their own full name. */
const namesOf = (list: readonly { id: string; name: string }[], people: S["PersonView"][], you: string): string => list.map((p) => (people.some((x) => x.is_pm && x.id === p.id) ? you : p.name)).join(", ");

/** Whether the action says anything a promise carries; a plain to-do with none of it has no "why" to show. */
export const carriesPromise = (v: View): boolean => !!v.quote || !!v.basis || v.promised_to.length > 0 || !!v.due_words || v.news.length > 0;

/** The one correction a promise takes, with the toast that says so and Undo. It rests on the version its box opened on (`opened`), so a
 * change made elsewhere meanwhile is refused and said. The same correction pressed twice is sent once; a different one made while the
 * first is out is sent after it, so the server's answer about it is said and never lost. */
function useCorrectPromise(action: string, opened: ReturnType<typeof useOpenedVersion>) {
  const { t } = useWords();
  const act = useAct();
  return (body: Omit<S["PromiseCorrection"], "read_version">) =>
    act(
      () => api.correctPromise(action, { ...body, read_version: opened.version }),
      (done) => ({ message: t("promise.corrected"), undo: () => api.undo(done.changeset) }),
      undefined,
      { once: `promise:${action}:${JSON.stringify(body)}`, key: `todo:${action}`, changed: opened.changed },
    );
}

/** A promise's new day, in a place that shows only that (a line of Today's). */
export function NewPromiseDate(props: { view: View; label: string; onClose: () => void }) {
  const correct = useCorrectPromise(props.view.action, useOpenedVersion(props.view.version, "action"));
  return <NewDate label={props.label} value={props.view.due ?? ""} onSave={(due) => void correct({ due }).then((ok) => ok !== undefined && props.onClose())} onCancel={props.onClose} />;
}

/** The promise's why block. `quiet` leaves a plain to-do alone; `omitQuote` and `omitOrigin` are for a place that already
 * shows the words, or the link to where they came from. `line` is for a list of many: one meta line ("Ana Person · due Fri,
 * Oct 16 · promised to no one") whose parts are each a button that opens a small popover to change it. */
export function PromiseWhy(props: { action: string; quiet?: boolean; omitQuote?: boolean; omitOrigin?: boolean; line?: boolean; skip?: Field[]; title?: string }) {
  const { t } = useWords();
  const found = useQuery({ queryKey: ["promise", props.action], queryFn: () => api.promise(props.action) });
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const [editing, setField] = useState<Field | null>(null);
  const view = found.data;
  const opened = useOpenedVersion(view?.version ?? 0, "action");
  const correct = useCorrectPromise(props.action, opened);
  const setEditing = (field: Field | null) => {
    if (field) opened.open();
    setField(field);
  };
  if (found.isPending) return <Skeleton />;
  if (!view || (props.quiet && !carriesPromise(view))) return null;
  const done = async (body: Omit<S["PromiseCorrection"], "read_version">) => {
    if ((await correct(body)) !== undefined) setEditing(null);
  };
  const names = people.data ?? [];
  // A to-do the person made for themselves, with no one it is promised to, has no "promised to" to say; the words are not said again
  // when the page's title already is them.
  const me = names.find((p) => p.is_pm)?.id;
  const ownTodo = view.promised_to.length === 0 && view.owners.length > 0 && view.owners.every((o) => o.id === me);
  const wordsAreTitle = !!props.title && plainDates(view.quote ?? "").trim() === props.title.trim();
  // Nothing is left to say about a plain to-do of the person's own whose words are its title.
  if (props.quiet && !props.line && wordsAreTitle && ownTodo && !view.basis && !view.due_words && view.news.length === 0) return null;
  if (props.line) {
    return (
      <section className={styles.line} aria-label={t("promise.why")} data-promise-why={view.action}>
        <PromiseMeta view={view} people={names} editing={editing} setEditing={setEditing} done={done} />
        {!props.omitOrigin && <OriginLink origin={view.origin} />}
        <PromiseNews view={view} />
      </section>
    );
  }
  const row = (field: Field, label: string, value: ReactNode, editor: ReactNode) => (
    <Definition data-promise={field}>
      <dt>{label}</dt>
      <dd>
        {editing === field ? (
          editor
        ) : (
          <ValueLine after={<ChangeButton label={t("promise.change_named", { what: label })} onClick={() => setEditing(field)} />}>{value}</ValueLine>
        )}
      </dd>
    </Definition>
  );
  return (
    <section className="promise-why" aria-label={t("promise.why")} data-promise-why={view.action}>
      <DefinitionList>
        {view.quote && !props.omitQuote && !wordsAreTitle && (
          <Definition>
            <dt>{t("promise.words")}</dt>
            <dd>
              <q>{view.quote}</q>
              {!props.omitOrigin && <OriginLink origin={view.origin} />}
            </dd>
          </Definition>
        )}
        {!props.skip?.includes("owner") && row(
          "owner",
          t("promise.owner"),
          view.owners.length > 0 ? namesOf(view.owners, names, t("setup.you")) : t("promise.line.no_owner"),
          <PickOwner view={view} people={names} done={done} onCancel={() => setEditing(null)} />,
        )}
        {!ownTodo && row(
          "to",
          toLabel(view, t),
          view.promised_to.length > 0 ? namesOf(view.promised_to, names, t("setup.you")) : t("promise.no_one"),
          <PickPromisedTo view={view} people={names} done={done} onCancel={() => setEditing(null)} />,
        )}
        {!props.skip?.includes("due") && row(
          "due",
          t("promise.due"),
          <>
            {view.due ? day(view.due) : t("promise.no_date")}
            {view.due_words && <> {t("promise.due_words", { words: view.due_words })}</>}
            {view.due_check && (
              <>
                {" "}
                <strong>{t("promise.check_date")}</strong>
              </>
            )}
          </>,
          <NewDate label={t("promise.due")} value={view.due ?? ""} onSave={(due) => void done({ due })} onCancel={() => setEditing(null)} />,
        )}
        {view.basis &&
          row(
            "basis",
            t("promise.basis"),
            t(`promise.basis.${view.basis}`),
            <PickBasis value={view.basis} onPick={(basis) => void done({ basis })} onCancel={() => setEditing(null)} />,
          )}
        {view.basis === "said" && view.said_by && (
          <Definition data-promise="said_by">
            <dt>{t("promise.said_by_label")}</dt>
            <dd>{view.said_by}</dd>
          </Definition>
        )}
        {(!view.quote || props.omitQuote) && !props.omitOrigin && (
          <Definition>
            <dt />
            <dd>
              <OriginLink origin={view.origin} />
            </dd>
          </Definition>
        )}
      </DefinitionList>
      <PromiseNews view={view} />
    </section>
  );
}

/** One part of the meta line: a button over a popover with its list or date picker. The popover's field has the cursor,
 * Escape closes it, and the part that opened it gets the cursor back. */
function MetaPart(props: { label: string; text: string; flag?: string | null; open: boolean; onOpenChange: (open: boolean) => void; children: ReactNode }) {
  const { t } = useWords();
  return (
    <span className={styles.part}>
      <DialogTrigger isOpen={props.open} onOpenChange={props.onOpenChange}>
        <AriaButton className={styles.button} aria-label={t("promise.part_named", { value: props.flag ? `${props.text} ${props.flag}` : props.text, what: props.label })}>
          {props.text}
          {props.flag && <strong className={styles.flag}> {props.flag}</strong>}
        </AriaButton>
        <Popover label={props.label} placement="bottom start" size="sm" className={styles.content}>
          {props.children}
        </Popover>
      </DialogTrigger>
    </span>
  );
}

/** The meta line: owner, the day, who it was promised to and how it is known, each a button over a popover. */
function PromiseMeta(props: {
  view: View;
  people: S["PersonView"][];
  editing: Field | null;
  setEditing: (field: Field | null) => void;
  done: (body: Omit<S["PromiseCorrection"], "read_version">) => Promise<void>;
}) {
  const { t } = useWords();
  const { view, editing, setEditing, done } = props;
  const toggle = (field: Field) => (open: boolean) => setEditing(open ? field : editing === field ? null : editing);
  const close = () => setEditing(null);
  const owner = view.owners.length > 0 ? namesOf(view.owners, props.people, t("setup.you")) : t("promise.line.no_owner");
  const parts: ReactNode[] = [
    <MetaPart key="owner" label={t("promise.owner")} text={owner} open={editing === "owner"} onOpenChange={toggle("owner")}>
      <PickOwner view={view} people={props.people} done={done} onCancel={close} />
    </MetaPart>,
    <MetaPart
      key="due"
      label={t("promise.due")}
      text={view.due ? t("promise.line.due", { date: day(view.due) }) : t("promise.line.no_date")}
      flag={view.due_check ? t("promise.check_date") : null}
      open={editing === "due"}
      onOpenChange={toggle("due")}
    >
      <NewDate label={t("promise.due")} value={view.due ?? ""} onSave={(due) => void done({ due })} onCancel={close} />
    </MetaPart>,
    <MetaPart
      key="to"
      label={toLabel(view, t)}
      text={view.promised_to.length > 0 ? t(view.promised ? "promise.line.to" : "promise.line.for", { names: namesOf(view.promised_to, props.people, t("fact.you")) }) : t(view.promised ? "promise.line.to_none" : "promise.line.for_none")}
      open={editing === "to"}
      onOpenChange={toggle("to")}
    >
      <PickPromisedTo view={view} people={props.people} done={done} onCancel={close} />
    </MetaPart>,
  ];
  if (view.basis) {
    parts.push(
      <MetaPart
        key="basis"
        label={t("promise.basis")}
        text={view.basis === "said" && view.said_by ? t("promise.line.said_by", { name: view.said_by }) : t(`promise.line.${view.basis}`)}
        open={editing === "basis"}
        onOpenChange={toggle("basis")}
      >
        <PickBasis value={view.basis} onPick={(basis) => void done({ basis })} onCancel={close} />
      </MetaPart>,
    );
  }
  return (
    <p className={styles.meta} data-promise-line="">
      {parts.flatMap((p, i) => (i === 0 ? [p] : [<span key={`dot-${i}`} aria-hidden="true">{" · "}</span>, p]))}
    </p>
  );
}

/** What was heard that didn't end it, newest first, each with its day and words; a delivered part reads as done and is
 * credited to its owners. */
export function PromiseNews(props: { view: View }) {
  const { t } = useWords();
  const act = useAct();
  const { action, news, version } = props.view;
  const off = (place: number) =>
    void act(
      () => api.newsOff(action, { place, read_version: version }),
      (done) => ({ message: t("promise.news.off"), undo: () => api.undo(done.changeset) }),
      undefined,
      { once: `news-off:${action}:${version}:${place}`, key: `todo:${action}` },
    );
  if (news.length === 0) return null;
  return (
    <div className="promise-news">
      <h4>{t("promise.news")}</h4>
      <ItemList>
        {news.map((n) => (
          <li key={`${n.on}-${n.place}`} className={styles.news} data-delivered={n.delivered ? "" : undefined}>
            <div>
              <div>
                {n.delivered
                  ? t("promise.news.delivered", { date: day(n.on), text: n.text, names: (n.credited ?? []).join(", ") })
                  : t("promise.news.item", { date: day(n.on), text: n.text })}
              </div>
              {n.quote && <div className="hint">{t("promise.news.quote", { quote: n.quote })}</div>}
            </div>
            {/* A part that was delivered changed the to-do's words too: it is taken back where it was done. */}
            {!n.delivered && (
              <RowMenu label={shortTitle(n.text)} actions={[{ id: "not-about", label: t("promise.news.not_about"), run: () => off(n.place) }]} />
            )}
          </li>
        ))}
      </ItemList>
    </div>
  );
}

type Correct = (body: Omit<S["PromiseCorrection"], "read_version">) => Promise<void>;

/** Who owes it: with one owner the person picked takes over; with several, whose part they take is asked too, and the others stay. */
function PickOwner(props: { view: View; people: S["PersonView"][]; done: Correct; onCancel: () => void }) {
  const { t } = useWords();
  const { view, people, done, onCancel } = props;
  if (view.owners.length > 1) {
    return (
      <PickInPlaceOf
        label={t("promise.owner")}
        current={view.owners}
        people={people}
        ask={(name) => t("open.reassign.whose", { name })}
        onPick={(owner, part) => void done({ owner, part })}
        onCancel={onCancel}
      />
    );
  }
  return <PickPerson label={t("promise.owner")} value={view.owners[0]?.id ?? ""} people={people} onPick={(owner) => void done({ owner })} onCancel={onCancel} />;
}

/** Who it was promised to, the same way: one of several is changed, or with "No one" taken off, and the others stay. */
function PickPromisedTo(props: { view: View; people: S["PersonView"][]; done: Correct; onCancel: () => void }) {
  const { t } = useWords();
  const { view, people, done, onCancel } = props;
  if (view.promised_to.length > 1) {
    return (
      <PickInPlaceOf
        label={toLabel(view, t)}
        partLabel={t("promise.in_place_of")}
        current={view.promised_to}
        people={people}
        none={t("promise.no_one")}
        ask={(name) => (name ? t("promise.in_place_of.ask", { name }) : t("promise.in_place_of.ask_none"))}
        onPick={(person, part) => void done({ promised_to: [...new Set(view.promised_to.flatMap((p) => (p.id !== part ? [p.id] : person ? [person] : [])))] })}
        onCancel={onCancel}
      />
    );
  }
  return <PickPerson label={toLabel(view, t)} value={view.promised_to[0]?.id ?? ""} people={people} none={t("promise.no_one")} onPick={(person) => void done({ promised_to: person ? [person] : [] })} onCancel={onCancel} />;
}

/** The choice that puts nobody in the place of the person who goes; no person id can look like it. */
const NOBODY = "\u0001none";

/** One of several people changed for another: who goes, who comes, in either order, and it applies once both are picked. Escape or Cancel leaves it. */
function PickInPlaceOf(props: {
  label: string;
  partLabel?: string;
  current: View["owners"];
  people: S["PersonView"][];
  /** Offers taking the person off with nobody in their place, in these words; `onPick` then gets an empty person. */
  none?: string;
  /** The question while a person is picked and who goes is not; the name is empty when nobody comes. */
  ask: (name: string) => string;
  onPick: (person: string, part: string) => void;
  onCancel: () => void;
}) {
  const { t } = useWords();
  const id = useId();
  const [part, setPart] = useState("");
  const [person, setPerson] = useState("");
  const choose = (who: string, whose: string) => {
    setPerson(who);
    setPart(whose);
    if (who && whose && who !== whose) props.onPick(who === NOBODY ? "" : who, whose);
  };
  return (
    <div className="answer-form" onKeyDown={(e) => e.key === "Escape" && props.onCancel()}>
      <WhosePart
        id={`${id}-part`}
        label={props.partLabel}
        autoFocus
        owners={props.current.map((p) => ({ person: p.id, name: p.name }))}
        value={part}
        onChange={(whose) => choose(person, whose)}
        ask={person && !part ? props.ask(props.people.find((p) => p.id === person)?.name ?? "") : null}
      />
      <FormField id={`${id}-who`} label={props.label}>
        <Select id={`${id}-who`} value={person} onChange={(e) => choose(e.target.value, part)}>
          <option value="">{t("person.choose")}</option>
          {props.none !== undefined && <option value={NOBODY}>{props.none}</option>}
          {props.people.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
      </FormField>
      <Actions align="end">
        <Button variant="quiet" onClick={props.onCancel}>
          {t("action.cancel")}
        </Button>
      </Actions>
    </div>
  );
}

/** A list of the people to pick from; picking applies it, Escape leaves it. The cursor starts in it. */
function PickPerson(props: { label: string; value: string; people: S["PersonView"][]; none?: string; onPick: (person: string) => void; onCancel: () => void }) {
  const id = useId();
  return (
    <Select
      id={id}
      autoFocus
      aria-label={props.label}
      value={props.value}
      onChange={(e) => props.onPick(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === "Escape") props.onCancel();
      }}
      onBlur={props.onCancel}
    >
      {props.none !== undefined && <option value="">{props.none}</option>}
      {props.people.map((p) => (
        <option key={p.id} value={p.id}>
          {p.name}
        </option>
      ))}
    </Select>
  );
}

function PickBasis(props: { value: "said" | "inferred"; onPick: (basis: "said" | "inferred") => void; onCancel: () => void }) {
  const { t } = useWords();
  return (
    <Select
      autoFocus
      aria-label={t("promise.basis")}
      value={props.value}
      onChange={(e) => props.onPick(e.target.value as "said" | "inferred")}
      onKeyDown={(e) => {
        if (e.key === "Escape") props.onCancel();
      }}
      onBlur={props.onCancel}
    >
      <option value="said">{t("promise.basis.said")}</option>
      <option value="inferred">{t("promise.basis.inferred")}</option>
    </Select>
  );
}

/** A date picker and Save; the cursor starts in the picker. */
function NewDate(props: { label: string; value: string; onSave: (due: string) => void; onCancel: () => void }) {
  const { t } = useWords();
  const id = useId();
  const [value, setValue] = useState(props.value);
  return (
    <form
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (value) props.onSave(value);
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") props.onCancel();
      }}
    >
      <label className="hint" htmlFor={id}>
        {props.label}
      </label>
      <DateField id={id} autoFocus value={value} onChange={(e) => setValue(e.target.value)} />
      <Actions align="end">
        <Button variant="quiet" onClick={props.onCancel}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={!value || value === props.value}>
          {t("promise.save")}
        </Button>
      </Actions>
    </form>
  );
}
