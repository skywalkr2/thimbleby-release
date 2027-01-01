// A question the assistant asks the PM before an item can go ahead: who a name is, or who owns an action.
import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { answerBody, type Said } from "../lib/own-words";
import { undone } from "../lib/undo-outcome";
import { useWords } from "../lib/wording";
import { NoteBox, useNoted } from "./NoteBox";
import { NewPersonForm, useAddNamed, useSidePlaces } from "./NextSteps";
import { PersonPicker } from "./PersonPicker";
import { RowMenu } from "./RowMenu";
import { useLeaveName } from "./WaysOut";
import { Drawer } from "../ui/Drawer";
import { Button } from "../ui/Button";
import { Actions } from "../ui/Actions";
import { FormField } from "../ui/FormField";
import { Select } from "../ui/Select";
import styles from "./AskChooser.module.css";
/** Where an unowned action came from, so it can be added to another action instead of being given an owner. */
export interface FoldAt {
  changeset: string;
  index: number;
}

/** How many of the messages an answer settles are named; the rest are counted. */
const NAMED = 5;

/** The other messages an answer settles, by name, so the person knows how far it reaches before they give it. */
function AlsoSettles(props: { heading: string; messages: string[] }) {
  const { tn } = useWords();
  if (!props.messages.length) return null;
  const rest = props.messages.length - NAMED;
  return (
    <div className="hint">
      {props.heading}
      <ul className="also-settles">
        {props.messages.slice(0, NAMED).map((title, i) => (
          <li key={i}>{title}</li>
        ))}
        {rest > 0 && <li>{tn("ask.also.more", rest)}</li>}
      </ul>
    </div>
  );
}

export function AskChooser(props: {
  ask: S["Ask"] | { id: string; about: string; name?: string | null; options: S["Option"][]; suggestion?: S["OwnerSuggestionView"] | null };
  fold?: FoldAt;
}) {
  const { t, tn } = useWords();
  const act = useAct();
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const [person, setPerson] = useState("");
  const ask = props.ask;
  const label = ask.about === "owner" ? t("ask.owner") : ask.about === "away" ? t("ask.away") : t("ask.who_is", { name: ask.name ?? "" });
  const chosen = people.data?.find((p) => p.id === person)?.name ?? "";
  const noted = useNoted();
  const [noting, setNoting] = useState(false);
  const id = useId();
  // The form for adding who it is: closed, open for the rest of their details, or open because someone on file has the name.
  const [adding, setAdding] = useState<false | "details" | "known">(false);
  const places = useSidePlaces();
  const [side, setSide] = useState("");
  const leaveName = useLeaveName();
  const word = ask.about === "owner" ? t("ask.add_owner") : t("ask.use_person");
  // A name nobody could place is most often someone new, so adding them is the one filled button until a person is picked: one press
  // adds them with what the input gave, on the side picked beside it. One that could be people already known asks which of
  // them. The person's own name (their mailbox, their signature) is one click beside it.
  const me = ask.about === "held-op" ? people.data?.find((p) => p.is_pm) : undefined;
  const near = ask.about === "owner" && props.fold ? ask.suggestion : null;
  const foldInto = near?.fold_into && near.fold_version != null ? { id: near.fold_into, version: near.fold_version, text: near.fold_into_text ?? "" } : null;
  // Who the workspace's own words say does this kind of work is offered first, with the words; the person still picks.
  const routed = ask.about === "owner" && ask.suggestion?.person ? { id: ask.suggestion.person, name: ask.suggestion.person_name ?? "" } : null;
  const offered = routed ? [routed, ...ask.options.filter((o) => o.id !== routed.id)] : ask.options;
  const fold = () => {
    if (!foldInto || !props.fold) return;
    void act(
      () => api.foldAction(props.fold!.changeset, props.fold!.index, foldInto.id, foldInto.version),
      (done) => ({ message: t("toast.folded", { action: foldInto.text }), undo: () => api.undo(done.changeset) }),
    );
  };
  // Who a name is, or that it is a business, is one change in every message it settles, with one Undo.
  const whoIs = ask.about === "held-op";
  const addsThem = whoIs && !!ask.name && !person && ask.options.length === 0;
  const addNamed = useAddNamed(ask.id, () => setAdding("known"));
  const [sending, setSending] = useState(false);
  const addThem = async () => {
    if (sending) return;
    setSending(true);
    await addNamed(side ? [side] : []);
    setSending(false);
  };
  const back = whoIs ? { undo: () => undone(api.answerUndo(ask.id)) } : {};
  const also = "also_person" in ask ? { person: ask.also_person ?? [], business: ask.also_business ?? [] } : { person: [], business: [] };
  const same = also.person.length === also.business.length;
  // The note goes with the choice, on the same route; with no note the body is only the person.
  const choose = (note?: Said, who = person, name = chosen) =>
    act(
      () => api.answer(ask.id, { person: who, ...(note ? answerBody(note) : {}) }),
      (done) => ({ message: noted(t(ask.about === "owner" ? "toast.owner_set" : ask.about === "away" ? "toast.away_set" : "toast.person_set", { name }), done.request), ...back }),
      undefined,
      { once: `answer:${ask.id}`, settle: true },
    );
  // A name that is a shop or a company, not a person: it is kept as a business and the item goes ahead without it.
  const business = () =>
    act(
      () => api.answer(ask.id, { business: true }),
      (done) => ({ message: noted(t("toast.business_set", { name: ask.name ?? "" }), done.request), ...back }),
      undefined,
      { once: `answer:${ask.id}`, settle: true },
    );
  return (
    <div className="ask-chooser">
      <PersonPicker
        label={label}
        value={person}
        onChange={setPerson}
        suggested={offered}
        people={people.data ?? []}
        // A name nobody could place is answered by adding who it is, from the input's own details; any other question just
        // picks the person who was added.
        onAdd={ask.about === "held-op" ? () => setAdding("details") : undefined}
      />
      {routed && ask.suggestion?.why && <span className="hint">{t("ask.owner_why", { name: routed.name, why: ask.suggestion.why })}</span>}
      {foldInto && <span className="hint">{t("ask.fold_hint")}</span>}
      <AlsoSettles heading={tn("ask.also", also.person.length)} messages={also.person} />
      {!same && <AlsoSettles heading={tn("ask.also_business", also.business.length)} messages={also.business} />}
      {addsThem && (
        <div className={styles.add}>
          {places.length > 0 && (
            <FormField id={`${id}-side`} label={t("ask.their_side")} optional className={styles.side}>
              <Select id={`${id}-side`} value={side} onChange={(e) => setSide(e.target.value)}>
                <option value="">{t("whose.side.pick")}</option>
                {places.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </Select>
            </FormField>
          )}
          <Button variant="primary" data-key="primary" disabled={sending} onClick={() => void addThem()}>
            {t("ask.add_them", { name: ask.name ?? "" })}
          </Button>
        </div>
      )}
      <div className={styles.answers}>
        <Actions align="end" className={styles.row}>
          {addsThem ? (
            <Button onClick={() => setAdding("details")}>{t("ask.add_details")}</Button>
          ) : (
            <Button variant="primary" data-key="primary" disabled={!person} onClick={() => void choose()}>
              {word}
            </Button>
          )}
          {me && (
            <Button onClick={() => void choose(undefined, me.id, me.name)}>
              {t("ask.this_is_me")}
            </Button>
          )}
          {whoIs && ask.name && (
            <Button onClick={() => void business()}>
              {t("ask.is_business")}
            </Button>
          )}
          {foldInto && (
            <Button onClick={fold}>
              {t("ask.fold", { action: foldInto.text })}
            </Button>
          )}
        </Actions>
        <RowMenu
          label={label}
          actions={[
            ...(whoIs && ask.name ? [{ id: "leave-name", label: t("ask.leave_name"), run: () => leaveName(ask.id, ask.name ?? "") }] : []),
            { id: "note", label: t("note.add"), run: () => setNoting(true), disabled: !person, reason: t("ask.note_needs_person") },
          ]}
        />
      </div>
      {adding && (
        <Drawer open title={t("newperson.title")} onClose={() => setAdding(false)}>
          <NewPersonForm
            question={ask.id}
            sides={side ? [side] : []}
            known={adding === "known"}
            onClose={() => setAdding(false)}
            onThem={(them) => {
              setAdding(false);
              void choose(undefined, them.id, them.name);
            }}
          />
        </Drawer>
      )}
      {noting && person && <NoteBox sends={[{ label: word, run: choose }]} onClose={() => setNoting(false)} />}
    </div>
  );
}
