// What the line that asks whom something is from opens (design 6.7, 7.7): the items that wait with their place left open, and
// one question about their sender. For someone new whom the message names: which side they are on, one press, or that they are
// a business or someone on file after all. Else who it is, from the people on file who could fit (each with why), anyone else
// on file, someone new, or a business; then which side that person is on. A machine's or a business's mail is asked about by its
// side alone, and an item is asked about itself only when its sender can't tell. One press answers: it is kept, what waited
// is filed from it, and the toast has Undo for all of it.
import { useQuery } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { problemText } from "../lib/problem";
import { shortTitle } from "../lib/title-dates";
import type { QueueLine } from "../lib/today";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { FormField } from "../ui/FormField";
import { ItemList } from "../ui/ItemList";
import { Skeleton } from "../ui/Skeleton";
import { OnFile, onFile, saysOnFile } from "./OnFile";
import { PersonPicker } from "./PersonPicker";
import styles from "./WhoseChoose.module.css";

type Question = S["WhoseQuestion"];
type Side = S["FilingSide"];
type Answer = Omit<S["WhoseAnswer"], "key" | "business" | "sides"> & { business?: boolean; sides?: string[] };

/** Answers a question, says what that did and offers Undo. */
function useAnswer(question: Question, line: QueueLine) {
  const act = useAct();
  const { t, tn } = useWords();
  return (answer: Answer, onError?: (err: unknown) => void) =>
    void act(
      () => api.whoseAnswer({ business: false, sides: [], ...answer, key: question.key }),
      (done) => ({
        message: done.count > 0 ? tn("whose.done.filed", done.count, { side: done.side ?? "" }) : t("whose.done.known", { name: done.person_name ?? "" }),
        undo: () => api.undo(done.changeset),
      }),
      onError,
      { key: line.key },
    );
}

/** The sides as one press each, and for a person several at once. */
function PickSide(props: { sides: Side[]; label: string; several?: boolean; onPick: (sides: string[]) => void }) {
  const { t } = useWords();
  const [more, setMore] = useState(false);
  const [ticked, setTicked] = useState<ReadonlySet<string>>(new Set());
  if (more) {
    return (
      <CheckboxGroup legend={props.label}>
        {props.sides.map((s) => (
          <label key={s.side} className="check-line">
            <input
              type="checkbox"
              checked={ticked.has(s.side)}
              onChange={(e) =>
                setTicked((now) => {
                  const next = new Set(now);
                  if (e.target.checked) next.add(s.side);
                  else next.delete(s.side);
                  return next;
                })
              }
            />
            <span>{s.name}</span>
          </label>
        ))}
        <Actions align="end">
          <Button variant="primary" disabled={ticked.size === 0} onClick={() => props.onPick([...ticked])}>
            {t("whose.side.save")}
          </Button>
        </Actions>
      </CheckboxGroup>
    );
  }
  return (
    <ItemList aria-label={props.label} className={styles.choices}>
      {props.sides.map((s) => (
        <li key={s.side}>
          <Button onClick={() => props.onPick([s.side])}>{s.name}</Button>
        </li>
      ))}
      {props.several && props.sides.length > 1 && (
        <li>
          <Button variant="quiet" onClick={() => setMore(true)}>
            {t("whose.side.several")}
          </Button>
        </li>
      )}
    </ItemList>
  );
}

/** Everyone on file but the person themselves and whoever is offered above, to say it is one of them; nothing with nobody to pick. */
function Known(props: { label: string; apart?: ReadonlySet<string>; autoFocus?: boolean; answer: (answer: Answer) => void }) {
  const people = useQuery({ queryKey: ["people"], queryFn: () => api.people() });
  const others = (people.data ?? []).filter((p) => p.status === "active" && !p.is_pm && !props.apart?.has(p.id));
  if (others.length === 0) return null;
  return <PersonPicker label={props.label} value="" onChange={(person) => person && props.answer({ person })} suggested={[]} people={others} noAdd autoFocus={props.autoFocus} />;
}

/** Someone new whom the message names: one press on a side adds them there. One way to answer shows at a time, so a side pressed
 * can only mean what is asked above it. */
function New(props: { sides: Side[]; answer: (answer: Answer) => void }) {
  const { t } = useWords();
  const { sides, answer } = props;
  const [as, setAs] = useState<"new" | "business" | "known">("new");
  return (
    <>
      {as === "new" && <PickSide sides={sides} several label={t("whose.side.pick")} onPick={(picked) => answer({ sides: picked })} />}
      {as === "business" && (
        <>
          <p>{t("whose.business.side")}</p>
          <PickSide sides={sides} label={t("whose.business.side")} onPick={(picked) => answer({ business: true, sides: picked })} />
        </>
      )}
      {as === "known" && <Known label={t("whose.who.known")} autoFocus answer={answer} />}
      <Actions>
        {as !== "new" && (
          <Button variant="quiet" onClick={() => setAs("new")}>
            {t("whose.who.new")}
          </Button>
        )}
        {as !== "business" && (
          <Button variant="quiet" onClick={() => setAs("business")}>
            {t("whose.business")}
          </Button>
        )}
        {as !== "known" && (
          <Button variant="quiet" onClick={() => setAs("known")}>
            {t("whose.new.known")}
          </Button>
        )}
      </Actions>
    </>
  );
}

function Who(props: { question: Question; sides: Side[]; answer: (answer: Answer, onError?: (err: unknown) => void) => void }) {
  const { t } = useWords();
  const { question: q, answer } = props;
  const id = useId();
  const [name, setName] = useState(q.name.includes("@") ? "" : q.name);
  const [business, setBusiness] = useState(false);
  const fits = new Set(q.candidates.map((c) => c.person));
  const people = useQuery({ queryKey: ["people"], queryFn: () => api.people() });
  // A name typed as someone new that somebody on file has is asked about before anyone is added.
  const [asking, setAsking] = useState(false);
  const [problem, setProblem] = useState("");
  const found = asking ? onFile(people.data ?? [], name, q.address ? [q.address] : []) : undefined;
  const addNew = (distinct: boolean) =>
    answer({ name: name.trim(), ...(distinct ? { distinct } : {}) }, (err) => {
      if (saysOnFile(err)) setAsking(true);
      setProblem(saysOnFile(err) ? "" : problemText(err, t));
    });
  const add = (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    if (onFile(people.data ?? [], name, q.address ? [q.address] : [])) setAsking(true);
    else addNew(false);
  };
  return (
    <>
      {q.candidates.length > 0 && (
        <ItemList aria-label={t("whose.who.fits")} className={styles.people}>
          {q.candidates.map((c) => (
            <li key={c.person}>
              <Button onClick={() => answer({ person: c.person })}>{t("whose.who.is", { name: c.name })}</Button> <span className="hint">{t(`whose.why.${c.why}`)}</span>
            </li>
          ))}
        </ItemList>
      )}
      <Known label={t(fits.size > 0 ? "whose.who.other" : "whose.who.known")} apart={fits} answer={answer} />
      <form onSubmit={add}>
        <FormField id={`${id}-name`} label={t("whose.who.new")}>
          <input id={`${id}-name`} type="text" autoComplete="off" value={name} onChange={(e) => (setName(e.target.value), setAsking(false))} />
        </FormField>
        {found && <OnFile found={found} onThem={() => answer({ person: found.person.id })} onElse={() => addNew(true)} />}
        {problem && (
          <p className="problem-note" role="alert">
            {problem}
          </p>
        )}
        <Actions align="end">
          <Button type="submit" disabled={!name.trim() || !!found}>
            {t("whose.who.add")}
          </Button>
        </Actions>
      </form>
      {q.address &&
        (business ? (
          <>
            <p>{t("whose.business.side")}</p>
            <PickSide sides={props.sides} label={t("whose.business.side")} onPick={(sides) => answer({ business: true, sides })} />
          </>
        ) : (
          <Button variant="quiet" onClick={() => setBusiness(true)}>
            {t("whose.business")}
          </Button>
        ))}
    </>
  );
}

function Question(props: { question: Question; sides: Side[]; line: QueueLine }) {
  const { t, tn } = useWords();
  const { question: q, sides } = props;
  const answer = useAnswer(q, props.line);
  // A question about one item has that item's words as its title: they are not said again under it.
  const named = q.about === "item" && !q.forged && q.items.length === 1;
  const name = q.person_name || q.name;
  const from = q.name && q.address && q.name !== q.address ? t("whose.from.both", { name: q.name, address: q.address }) : q.name || q.address;
  return (
    <div data-whose={q.about} className={styles.ask}>
      {q.forged ? (
        <p>{t("whose.forged", { from })}</p>
      ) : q.about === "who" ? (
        <p>{from ? t("whose.who.from", { from }) : t("whose.who.from_nobody")}</p>
      ) : q.about === "new" ? (
        <>
          <p>{t("whose.who.from", { from })}</p>
          <p>{t("whose.side.hint", { name })}</p>
        </>
      ) : q.about === "side" ? (
        <p>{t("whose.side.hint", { name })}</p>
      ) : q.about === "sender" ? (
        <p>{t("whose.sender.hint", { from })}</p>
      ) : (
        <p>{tn("whose.item.hint", q.items.length)}</p>
      )}
      {!named && (
        <ItemList aria-label={tn("whose.items", q.items.length)}>
          {q.items.map((i) => (
            <li key={`${i.kind}:${i.id}`}>{shortTitle(i.text)}</li>
          ))}
        </ItemList>
      )}
      {q.about === "who" ? <Who question={q} sides={sides} answer={answer} /> : q.about === "new" ? <New sides={sides} answer={answer} /> : <PickSide sides={sides} several={q.about === "side"} label={t("whose.side.pick")} onPick={(picked) => answer({ sides: picked })} />}
    </div>
  );
}

export function WhoseChoose(props: { line: QueueLine }) {
  const { t } = useWords();
  const asked = useQuery({ queryKey: ["whose"], queryFn: api.whose });
  if (asked.isPending) return <Skeleton />;
  const question = asked.data?.questions.find((q) => `whose:${q.key}` === props.line.key);
  if (!question) return <p className="hint">{t("queue.detail.gone")}</p>;
  return <Question key={question.key} question={question} sides={asked.data?.sides ?? []} line={props.line} />;
}
