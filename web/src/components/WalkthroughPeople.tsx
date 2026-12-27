// The people step of the walkthrough (design 7.8): the real people the person writes to are suggested from their mail,
// one row each with a tick box, then once, under the list, where the ticked people belong (Personal unless another side
// is picked) and one "Add these". One add row serves the whole step: a name, an optional email, who they are (how they relate to the person, or their part at a
// business or job), the side when there is one, and Add; "Paste a list" is a link under it. The people already added
// are listed under their side with the relation still to set. It adds people through the same records the People screen
// shows; no organizations, teams or ids are asked.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { api, ApiError, type S } from "../lib/api";
import { waitWhen } from "../lib/olderRead";
import { useAct } from "../lib/act";
import { useDraftState } from "../lib/draft";
import { useEstimate } from "../lib/money";
import { problemText } from "../lib/problem";
import { relationToYou } from "../lib/people-who";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Skeleton } from "../ui/Skeleton";
import styles from "./WalkthroughPeople.module.css";

import { LoadFailed } from "../ui/LoadFailed";
import { Select } from "../ui/Select";
import { FormField } from "../ui/FormField";
import { OnFile, onFile, saysOnFile, useThatsThem, type OnFilePerson } from "./OnFile";
import { FormBlock } from "../ui/FormBlock";
import { Actions } from "../ui/Actions";
import { Row } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { useContinue } from "../lib/walkthrough-continue";
import { clearIfUnchanged } from "../lib/clear-if-unchanged";
import { lookAgainIn } from "../lib/lookAgain";
import { undone } from "../lib/undo-outcome";
const RELATIONS = [
  "partner",
  "parent",
  "child",
  "sister",
  "brother",
  "friend",
  "neighbor",
  "landlord",
  "school",
  "tradesperson",
  "doctor",
  "other",
] as const;
/** The parts people have at each kind of side, a list to pick from. */
const ROLES = {
  job: ["manager", "colleague", "customer", "other"],
  business: ["customer", "supplier", "staff", "other"],
} as const;
const OTHER = "other";
/** The empty choice of a list that starts with nothing chosen. */
const NONE = "";

/** Whose people a section lists: the person's own life, or one side of their work. */
type Whose = { kind: "personal"; id: string | null } | { kind: "job" | "business"; id: string };

/** How a listed person relates to the person (on the personal side) or what their part is (at a job or business), set from a
 * list when it was left empty. "Someone else" and "Something else" ask for the person's own words before they are saved. */
function HowSet(props: { person: S["PersonView"]; options: readonly string[]; group: "relation" | "role" }) {
  const { t } = useWords();
  const client = useQueryClient();
  const [problem, setProblem] = useState("");
  const [picked, setPicked] = useState(NONE);
  const [words, setWords] = useState("");
  const save = async (text: string) => {
    setProblem("");
    try {
      await api.editPerson(props.person.id, { [props.group]: text, read_version: props.person.version });
      await client.invalidateQueries({ queryKey: ["people"] });
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    }
  };
  const choose = (word: string) => {
    setPicked(word);
    if (word && word !== OTHER) void save(t(`walkthrough.people.${props.group}.${word}`));
  };
  const id = `walkthrough-people-set-${props.person.id}`;
  return (
    <>
      <label className="sr" htmlFor={id}>
        {t(props.group === "relation" ? "walkthrough.people.relation.set" : "walkthrough.people.role.set", { name: props.person.name })}
      </label>
      <Select id={id} value={picked} onChange={(e) => choose(e.target.value)}>
        <option value={NONE}>{t(props.group === "relation" ? "walkthrough.people.relation.choose_set" : "walkthrough.people.role.choose_set")}</option>
        {props.options.map((o) => (
          <option key={o} value={o}>
            {relationToYou(t(`walkthrough.people.${props.group}.${o}`), t)}
          </option>
        ))}
      </Select>
      {picked === OTHER && (
        <span className="inline-field">
          <label className="sr" htmlFor={`${id}-words`}>
            {t(`walkthrough.people.${props.group}.other_label`)}
          </label>
          <input id={`${id}-words`} type="text" value={words} autoComplete="off" onChange={(e) => setWords(e.target.value)} />
          <Button size="sm" disabled={!words.trim()} onClick={() => void save(words.trim())}>
            {t("walkthrough.people.other_save")}
          </Button>
        </span>
      )}
      {problem && (
        <span className="problem-note" role="alert">
          {problem}
        </span>
      )}
    </>
  );
}

/** Where a person can be added: Personal and each side of work, each by name. `key` is the side's id (or "personal"). */
type Place = { key: string; name: string; whose: Whose };

const PERSONAL_KEY = "personal";

/** Where a person goes who is ticked on these places: on those sides by id when the person has sides of work, else on
 * the personal or business side by word. */
function placementFor(places: Place[], sided: boolean) {
  const ids = places.map((p) => p.whose.id).filter((id): id is string => !!id);
  return sided && ids.length > 0 ? { sides: ids } : { side: places.some((p) => p.whose.kind !== "personal") ? ("business" as const) : ("personal" as const) };
}

/** The people the assistant offers from the person's mail, one row each: a tick box with their name, address, message
 * count and the reason. Under the list, once, where those ticked belong (Personal unless the person picks a side of work;
 * the choice is left out when there is nowhere else to pick), "Add these" and "Leave these out" (never offered again).
 * The row looks the same whatever the length of a name, and the ticked people are added with no relation, which the
 * lists below then offer to set. With no offer the section says where the assistant's look stands and what happens next;
 * it never falls back to a rule of a name's or an address's shape. */
function Suggestions(props: {
  places: Place[];
  sided: boolean;
  /** Told how many are ticked, and the name of one whose question isn't answered, whenever that changes. */
  onTicked: (count: number, unanswered: string | null) => void;
  /** Filled with what adds the ticked people, for the step's Continue: false when someone was not added. */
  adder: RefObject<(() => Promise<boolean>) | null>;
}) {
  const { t, tn } = useWords();
  const client = useQueryClient();
  const act = useAct();
  const estimate = useEstimate();
  // While nothing is offered the step asks again (every few seconds while the look waits for mail or works, less often after), so
  // what a look offers shows as it arrives, whenever that look runs.
  const found = useQuery({
    queryKey: ["people-suggestions"],
    queryFn: api.peopleSuggestions,
    refetchInterval: (q) => (q.state.data && q.state.data.people.length === 0 ? lookAgainIn(q.state.data.state) : false),
  });
  const [ticked, setTicked] = useDraftState<string[]>("people", "ticked", []);
  const [target, setTarget] = useState(PERSONAL_KEY);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  // Everyone found was added in this visit, so an empty list says they were all added instead of there being no one.
  const [allAdded, setAllAdded] = useState(false);
  // The ticked people whose name somebody on file has: each is asked about, and the rest are added.
  const [clashes, setClashes] = useState<{ p: S["PersonSuggestion"]; found: OnFilePerson }[]>([]);
  const thatsThem = useThatsThem();
  const chosen = (found.data?.people ?? []).filter((p) => ticked.includes(p.address));
  // A person whose name is on file stays ticked until the question is answered; without the tick there is nothing to ask.
  const open = clashes.filter((c) => ticked.includes(c.p.address));
  const { onTicked, adder } = props;
  const count = chosen.length;
  const unanswered = open[0]?.p.name ?? null;
  useEffect(() => onTicked(count, unanswered), [onTicked, count, unanswered]);
  useEffect(() => () => onTicked(0, null), [onTicked]);
  if (!found.data) return null;
  const list = found.data.people;
  const state = found.data.state;
  const place = props.places.find((p) => p.key === target) ?? props.places[0];
  const toggle = (address: string) => setTicked((was) => (was.includes(address) ? was.filter((a) => a !== address) : [...was, address]));
  const leaveOut = async () => {
    setBusy(true);
    setProblem("");
    try {
      await api.leaveOutSuggested({ addresses: chosen.map((p) => p.address) });
      setTicked([]);
      await client.invalidateQueries({ queryKey: ["people-suggestions"] });
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    }
    setBusy(false);
  };
  const settle = async (p: S["PersonSuggestion"], person: S["PersonView"] | null) => {
    setBusy(true);
    setProblem("");
    try {
      if (!person) await api.addSetupPerson({ full_name: p.name, aliases: [], address: p.address, distinct: true, ...placementFor([place], props.sided) });
      if (!person || (await thatsThem(person, { full_name: p.name, aliases: [], how_to_reach: { email: [p.address] } }))) {
        setClashes((was) => was.filter((c) => c.p.address !== p.address));
        setTicked((was) => was.filter((a) => a !== p.address));
      }
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    }
    await client.invalidateQueries({ queryKey: ["people"] });
    await client.invalidateQueries({ queryKey: ["people-suggestions"] });
    setBusy(false);
  };
  const addThese = async (): Promise<boolean> => {
    setBusy(true);
    setProblem("");
    const failed: string[] = [];
    const left: string[] = [];
    const known: typeof clashes = [];
    for (const p of chosen) {
      try {
        await api.addSetupPerson({ full_name: p.name, aliases: [], address: p.address, ...placementFor([place], props.sided) });
      } catch (err) {
        left.push(p.address);
        const found = saysOnFile(err) ? onFile(await api.people(), p.name, [p.address]) : undefined;
        if (found) known.push({ p, found });
        else failed.push(`${p.name}: ${err instanceof ApiError && err.detail ? err.detail : problemText(err, t)}`);
      }
    }
    // Whoever was not added stays ticked, so the button at the foot still counts them.
    setTicked(left);
    setProblem(failed.join(" "));
    setClashes(known);
    if (failed.length === 0 && known.length === 0 && chosen.length > 0) setAllAdded(true);
    await client.invalidateQueries({ queryKey: ["people"] });
    await client.invalidateQueries({ queryKey: ["people-suggestions"] });
    await client.invalidateQueries({ queryKey: ["setup"] });
    setBusy(false);
    return left.length === 0;
  };
  adder.current = addThese;
  // The assistant's look waits for the person's go: the step shows its estimate and starts it, as the line on Today does.
  const startLook = async (request: string, version: number) => {
    setBusy(true);
    await act(() => api.stageGo(request, version), undefined, (err) => setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t)));
    await client.invalidateQueries({ queryKey: ["people-suggestions"] });
    setBusy(false);
  };
  const questions = open.map(({ p, found }) => (
    <OnFile key={p.address} found={found} busy={busy} onThem={() => void settle(p, found.person)} onElse={() => void settle(p, null)}>
      <p className="hint">
        {p.name} · {p.address}
      </p>
    </OnFile>
  ));
  // With no offer the section says where the assistant's look stands and what happens next, never offering by a rule.
  if (list.length === 0 && !allAdded && !state && open.length === 0) return null;
  return (
    <section aria-labelledby="walkthrough-people-suggest-title" data-people-suggestions="">
      <h3 id="walkthrough-people-suggest-title">{t("walkthrough.people.suggest.title")}</h3>
      {list.length === 0 && open.length > 0 ? (
        questions
      ) : list.length === 0 ? (
        state === "waiting" && !allAdded && found.data.request && found.data.read_version != null ? (
          <div data-people-look-state="waiting" data-people-look-go="">
            <p className="hint">
              {t("walkthrough.people.suggest.estimate", {
                cost: found.data.estimate_usd != null ? t("coverage.look_back.cost.priced", { cost: estimate(found.data.estimate_usd) ?? "" }) : t("coverage.look_back.cost.unpriced"),
              })}
            </p>
            <Button size="sm" variant="primary" loading={busy} onClick={() => void startLook(found.data.request as string, found.data.read_version as number)}>
              {t("walkthrough.people.suggest.start")}
            </Button>
          </div>
        ) : (
          <p className="hint" data-people-look-state={allAdded || found.data.added > 0 ? "added" : state}>
            {allAdded
              ? t("walkthrough.people.suggest.all_added")
              : found.data.added > 0
                ? tn("walkthrough.people.suggest.added", found.data.added)
                : state === "not_yet" && found.data.until
                  ? t("walkthrough.people.suggest.state.not_yet_until", { when: waitWhen(found.data.until, t) })
                  : t(`walkthrough.people.suggest.state.${state}`)}
          </p>
        )
      ) : (
        <>
          <p className="hint">{t("walkthrough.people.suggest.hint")}</p>
          <ul className={styles.suggested}>
            {list.map((p, n) => (
              <li key={p.address}>
                <label className={styles.pick}>
                  <input
                    type="checkbox"
                    checked={ticked.includes(p.address)}
                    disabled={busy}
                    aria-labelledby={`walkthrough-people-pick-${n}-name`}
                    aria-describedby={`walkthrough-people-pick-${n}-meta`}
                    onChange={() => toggle(p.address)}
                  />
                  <span className={styles.who}>
                    <span className="title" id={`walkthrough-people-pick-${n}-name`}>
                      {p.name}
                    </span>
                    <span className="meta" id={`walkthrough-people-pick-${n}-meta`}>
                      {p.address} · {tn("walkthrough.people.suggest.mails", p.count)}
                    </span>
                    <span className="meta">{p.why}</span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
          {questions}
          <div className={styles.suggestFoot} data-suggest-foot="">
            {props.sided && (
              <FormField id="walkthrough-people-suggest-place" label={t("walkthrough.people.suggest.add_to")}>
                <Select id="walkthrough-people-suggest-place" value={place.key} disabled={busy} onChange={(e) => setTarget(e.target.value)}>
                  {props.places.map((p) => (
                    <option key={p.key} value={p.key}>
                      {p.name}
                    </option>
                  ))}
                </Select>
              </FormField>
            )}
            <Button variant="primary" loading={busy} disabled={chosen.length === 0 || open.length > 0} reason={chosen.length === 0 ? t("walkthrough.people.suggest.tick_first") : undefined} onClick={() => void addThese()}>
              {t("walkthrough.people.suggest.add_these")}
            </Button>
            <Button loading={busy} disabled={chosen.length === 0} reason={t("walkthrough.people.suggest.tick_first")} onClick={() => void leaveOut()}>
              {t("walkthrough.people.suggest.leave_out")}
            </Button>
          </div>
        </>
      )}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
    </section>
  );
}

/** A pasted list, one name per line (or Name <address>, each optionally followed by how they relate), added to the side
 * chosen in the add row. What it will add is shown first, with the lines that don't read as a person left out and said;
 * nothing is added until the person says so. It opens from a link under the add row. */
function PasteList(props: { place: Place; sided: boolean; onHolds: (holds: boolean) => void }) {
  const { t, tn } = useWords();
  const client = useQueryClient();
  const [text, setText] = useDraftState("people", "pasted-list", "");
  const [open, setOpen] = useState(text !== "");
  const { onHolds } = props;
  const [preview, setPreview] = useState<S["PeoplePastePreview"] | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [result, setResult] = useState("");
  // The person's answer for each line the preview asked about, keyed by the line's position: the same person, which one
  // when several might be them, or someone else.
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const field = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (open && !preview) field.current?.focus();
  }, [open, preview]);
  const where = placementFor([props.place], props.sided);
  const show = async () => {
    setBusy(true);
    setProblem("");
    setResult("");
    setAnswers({});
    try {
      setPreview(await api.previewPaste({ text, ...where }));
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    } finally {
      setBusy(false);
    }
  };
  const add = async () => {
    setBusy(true);
    setProblem("");
    const pasted = text;
    try {
      const done = await api.pastePeople({ text, ...where, answers });
      const none = done.updated?.length ? "" : t("walkthrough.people.paste.none");
      setResult(
        [
          done.added.length > 0 ? tn("walkthrough.people.paste.added", done.added.length) : none,
          done.updated?.length ? t("walkthrough.people.paste.updated", { names: done.updated.join(", ") }) : "",
          done.skipped.length > 0 ? t("walkthrough.people.paste.skipped", { names: done.skipped.join(", ") }) : "",
          stay(done.kept ?? []),
          done.asked.length > 0 ? t("walkthrough.people.paste.asked", { names: done.asked.join(", ") }) : "",
          done.left_out?.length ? leftOut(done.left_out) : "",
        ]
          .filter(Boolean)
          .join(" "),
      );
      // The preview is of what was just added, and the text can't be changed while it shows: it closes, so the same names are never
      // offered twice. The lines still waiting for an answer stay in the box, and so does text typed since.
      const waiting = done.waiting;
      if (waiting) setText((now) => (now === pasted ? waiting : now));
      else clearIfUnchanged(setText, pasted);
      setPreview(null);
      // Saved: the box can be used again at once, not only when the lists around it have been read again.
      for (const key of ["people", "people-suggestions", "setup"]) void client.invalidateQueries({ queryKey: [key] });
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    } finally {
      setBusy(false);
    }
  };
  const leftOut = (lines: string[]) => tn("walkthrough.people.paste.left_out", lines.length, { lines: lines.map((l) => l.trim()).join(", ") });
  // What the entry of someone on the list already says, where the pasted line says something else: the entry's stays.
  const stay = (lines: { name: string; stays?: string | null }[]) => {
    const names = lines.flatMap((l) => (l.stays ? [`${l.name} (${relationToYou(l.stays, t)})`] : []));
    return names.length > 0 ? t("walkthrough.people.paste.stays", { names: names.join(", ") }) : "";
  };
  const fresh = preview?.people.filter((p) => p.kind === "new") ?? [];
  const known = preview?.people.filter((p) => p.kind === "on_file") ?? [];
  const asks = (preview?.people ?? []).flatMap((p, at) => (p.kind === "ask" ? [{ at, p }] : []));
  const toAdd = fresh.length + asks.filter(({ at }) => answers[String(at)] === "someone_else").length;
  const answered = asks.filter(({ at }) => answers[String(at)] !== undefined).length;
  // The people on the list already whose entry the pasted lines add to, and the ones they say nothing new about.
  const joining = known.filter((p) => p.gains === "side");
  const gaining = known.filter((p) => p.gains === "details");
  const settled = known.filter((p) => !p.gains);
  const named = (people: { name: string }[]) => ({ names: people.map((p) => p.name).join(", ") });
  const gains = joining.length + gaining.length;
  // Text in the box waits for a step of the person's; a list read as holding nothing to do asks for none.
  const spent = preview !== null && fresh.length + asks.length + gains === 0;
  const holds = text.trim() !== "" && !spent;
  useEffect(() => onHolds(holds), [onHolds, holds]);
  const addsNone = fresh.length === 0 && asks.length === 0;
  const goes =
    toAdd > 0 || (answered === 0 && gains === 0)
      ? tn("walkthrough.people.paste.add_n", toAdd)
      : answered > 0
        ? t("walkthrough.people.paste.save")
        : tn("walkthrough.people.paste.update_n", gains);
  return (
    <FormBlock data-paste-list="">
      {!open && (
        <div>
          <button type="button" className={styles.pasteLink} aria-expanded={false} onClick={() => setOpen(true)}>
            {t("walkthrough.people.paste.open")}
          </button>
        </div>
      )}
      {open && !preview && (
        <>
          <label htmlFor="walkthrough-people-paste">
            {props.sided ? t("walkthrough.people.paste.label_side", { side: props.place.name }) : t("walkthrough.people.paste.label")}
          </label>
          <textarea id="walkthrough-people-paste" ref={field} className="msg" value={text} onChange={(e) => setText(e.target.value)} />
          <Actions align="end">
            <Button loading={busy} disabled={!text.trim()} onClick={() => void show()}>
              {t("walkthrough.people.paste.show")}
            </Button>
          </Actions>
        </>
      )}
      {open && preview && (
        <section aria-labelledby="walkthrough-people-preview-title" data-paste-preview="">
          <h3 id="walkthrough-people-preview-title">{t(addsNone && gains > 0 ? "walkthrough.people.paste.preview_title_known" : "walkthrough.people.paste.preview_title")}</h3>
          {addsNone ? (
            gains === 0 && <p className="hint">{t("walkthrough.people.paste.none")}</p>
          ) : (
            <ul>
              {fresh.map((p) => (
                <li key={p.name}>
                  {p.name}
                  {(p.relation || p.address) && <span className="hint"> · {[p.relation && relationToYou(p.relation, t), p.address].filter(Boolean).join(" · ")}</span>}
                </li>
              ))}
            </ul>
          )}
          {asks.length > 0 && (
            <>
              <h4>{t("walkthrough.people.paste.ask_title")}</h4>
              <ul>
                {asks.map(({ at, p }) => {
                  const id = `walkthrough-people-ask-${at}`;
                  const several = p.matches.length > 1;
                  const match = p.matches.map((m) => `${m.name} (${m.address ?? m.sides.join(", ")})`).join(", ");
                  return (
                    <li key={at}>
                      <label htmlFor={id}>
                        {several ? t("walkthrough.people.paste.ask_which", { name: [p.name, p.address].filter(Boolean).join(" · ") }) : t("walkthrough.people.paste.ask", { name: p.name, match })}
                      </label>
                      <Select
                        id={id}
                        value={answers[String(at)] ?? ""}
                        disabled={busy}
                        onChange={(e) => {
                          const v = e.target.value;
                          setAnswers((a) => {
                            const next = { ...a };
                            if (v) next[String(at)] = v;
                            else delete next[String(at)];
                            return next;
                          });
                        }}
                      >
                        <option value="">{t("walkthrough.people.paste.ask_pick")}</option>
                        {several ? (
                          p.matches.map((m) => (
                            <option key={m.key} value={m.key}>
                              {t("walkthrough.people.paste.ask_same_as", { match: [m.name, m.address, m.sides.join(", ")].filter(Boolean).join(" · ") })}
                            </option>
                          ))
                        ) : (
                          <option value="same">{t("walkthrough.people.paste.ask_same")}</option>
                        )}
                        <option value="someone_else">{t("walkthrough.people.paste.ask_else")}</option>
                      </Select>
                    </li>
                  );
                })}
              </ul>
            </>
          )}
          {joining.length > 0 && <p>{t("walkthrough.people.paste.joins", { side: props.place.name, ...named(joining) })}</p>}
          {gaining.length > 0 && <p>{t("walkthrough.people.paste.gains", named(gaining))}</p>}
          {settled.length > 0 && <p className="hint">{t("walkthrough.people.paste.skipped", named(settled))}</p>}
          {stay(known) && <p className="hint">{stay(known)}</p>}
          {preview.left_out.length > 0 && (
            <p className="hint">{leftOut(preview.left_out)}</p>
          )}
          <Actions align="end">
            <Button disabled={busy} onClick={() => setPreview(null)}>
              {t("walkthrough.people.paste.change")}
            </Button>
            <Button variant="primary" loading={busy} disabled={toAdd === 0 && answered === 0 && gains === 0} onClick={() => void add()}>
              {goes}
            </Button>
          </Actions>
        </section>
      )}
      {result && <p role="status">{result}</p>}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
    </FormBlock>
  );
}

/** The people already added to one side, each with how they relate (or their part); on Personal, one with no relation yet
 * can be given one from a list. */
function Listed(props: { whose: Whose; title: string; people: S["PersonView"][] }) {
  const { t } = useWords();
  const act = useAct();
  const personal = props.whose.kind === "personal";
  const id = `walkthrough-people-${props.whose.id ?? PERSONAL_KEY}`;
  if (props.people.length === 0) return null;
  // Taking someone back out acts at once, with an Undo that puts them back.
  const remove = (p: S["PersonView"]) =>
    void act(
      () => api.removePerson(p.id),
      () => ({ message: t("toast.removed", { name: p.name }), undo: () => undone(api.restorePerson(p.id)) }),
    );
  return (
    <section aria-labelledby={`${id}-title`}>
      <h3 id={`${id}-title`}>{props.title}</h3>
      <RowList>
        {props.people.map((p) => {
          const how = personal ? p.relation && relationToYou(p.relation, t) : p.role;
          return (
            <Row
              key={p.id}
              loop={false}
              title={p.name}
              meta={[how, p.how_to_reach?.email?.[0]].filter(Boolean).join(" · ") || undefined}
              actions={
                <span className={styles.rowActs}>
                  {!how && <HowSet person={p} group={personal ? "relation" : "role"} options={personal ? RELATIONS : ROLES[props.whose.kind as "job" | "business"]} />}
                  <Button variant="quiet" size="sm" aria-label={t("walkthrough.people.remove_named", { name: p.name })} onClick={() => remove(p)}>
                    {t("setup.remove")}
                  </Button>
                </span>
              }
            />
          );
        })}
      </RowList>
    </section>
  );
}

/** The one row that adds a person for the whole step: a name, who they are, the side (only when there is a business or
 * job) and Add. It sits on one line where it fits and stacks on a narrow window. */
function AddRow(props: { place: Place; places: Place[]; sided: boolean; onPlace: (key: string) => void; companyWords: string[]; onHolds: (holds: boolean) => void }) {
  const { t } = useWords();
  const client = useQueryClient();
  const personal = props.place.whose.kind === "personal";
  const options: readonly string[] = personal ? RELATIONS : ROLES[props.place.whose.kind as "job" | "business"];
  const group = personal ? "relation" : "role";
  const [name, setName] = useDraftState("people", "name", "");
  const [email, setEmail] = useDraftState("people", "email", "");
  const [emailProblem, setEmailProblem] = useState("");
  // How people relate to the person, or their part at work, starts empty, so nobody is filed under one nobody chose.
  const [pick, setPick] = useState<string>(NONE);
  const [other, setOther] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const nameField = useRef<HTMLInputElement>(null);
  const how = pick === NONE ? "" : pick === OTHER ? other.trim() : t(`walkthrough.people.${group}.${pick}`);
  const { onHolds } = props;
  const holds = [name, email, pick === OTHER ? other : ""].some((text) => text.trim() !== "");
  useEffect(() => onHolds(holds), [onHolds, holds]);
  // A word that names a company or a service is taken as a name all the same: people are called Bank and Store too.
  const readsAsCompany = name.toLowerCase().split(/[^\p{L}\p{N}]+/u).some((word) => props.companyWords.includes(word));
  const ready = !!name.trim() && (pick !== OTHER || !!how);
  const choosePlace = (key: string) => {
    const next = props.places.find((p) => p.key === key);
    if (!next) return;
    props.onPlace(key);
    setPick(NONE);
    setOther("");
  };

  // Someone saved already is asked about before anyone is added.
  const [found, setFound] = useState<OnFilePerson | undefined>();
  const thatsThem = useThatsThem();
  const typedNow = (): S["PersonIn"] => ({
    full_name: name.trim(),
    aliases: [],
    ...placementFor([props.place], props.sided),
    ...(personal ? { relation: how || null } : { role: how || null }),
    ...(email.trim() ? { how_to_reach: { email: [email.trim()] } } : {}),
  });
  const cleared = () => {
    setFound(undefined);
    setName("");
    setEmail("");
    setOther("");
    setPick(NONE);
    nameField.current?.focus();
  };
  const them = async (person: S["PersonView"]) => {
    setBusy(true);
    const added = await thatsThem(person, typedNow());
    setBusy(false);
    if (added) cleared();
  };

  const add = async (distinct = false) => {
    setProblem("");
    setEmailProblem("");
    setFound(undefined);
    const typedName = name;
    const typedOther = other;
    const typedEmail = email;
    const mail = typedEmail.trim();
    // An address is kept only when it reads as one; the box may stay empty. It is checked before the form is busy, so a
    // mistake said here leaves Add ready for the corrected address.
    if (mail && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(mail)) {
      setEmailProblem(t("walkthrough.people.email_invalid"));
      document.getElementById(`${id}-email`)?.focus();
      return;
    }
    // One name typed on purpose is taken as it is, whatever it looks like (one word, any script, a surname such as Bank): only text
    // with no letter in it is no name. The strict reading is for a pasted list, whose lines nobody typed one by one.
    if (!/\p{L}/u.test(name)) {
      setProblem(t("walkthrough.people.not_a_name"));
      nameField.current?.focus();
      return;
    }
    setBusy(true);
    try {
      // A name on file already is said, not added a second time, until the person says it is someone else.
      const match = distinct ? undefined : onFile(await api.people(), name, [mail]);
      if (match) {
        setFound(match);
        return;
      }
      await api.addPerson({ ...typedNow(), ...(distinct ? { distinct } : {}) });
      clearIfUnchanged(setName, typedName);
      clearIfUnchanged(setEmail, typedEmail);
      clearIfUnchanged(setOther, typedOther);
      if (nameField.current?.value === typedName) setPick(NONE);
      await client.invalidateQueries({ queryKey: ["people"] });
      await client.invalidateQueries({ queryKey: ["people-suggestions"] });
      await client.invalidateQueries({ queryKey: ["setup"] });
      // The next name is typed where the last one was: the cursor stays in the field.
      nameField.current?.focus();
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    } finally {
      setBusy(false);
    }
  };

  const id = "walkthrough-people-add";
  return (
    <form
      aria-label={t("walkthrough.people.add_title")}
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        if (ready && !busy) void add();
      }}
    >
      <div className={styles.addRow}>
        <FormField id={`${id}-name`} label={t("walkthrough.people.name")}>
          <input id={`${id}-name`} ref={nameField} type="text" value={name} autoComplete="off" aria-describedby={problem ? `${id}-problem` : readsAsCompany ? `${id}-company` : undefined} onChange={(e) => (setName(e.target.value), setFound(undefined), setProblem(""))} />
          {!problem && readsAsCompany && (
            <p className="hint" id={`${id}-company`} data-reads-as-company="">
              {t("walkthrough.people.reads_as_company")}
            </p>
          )}
          {problem && (
            <p className="problem-note" id={`${id}-problem`} role="alert">
              {problem}
            </p>
          )}
        </FormField>
        <FormField id={`${id}-email`} label={t("walkthrough.people.email")} optional>
          <input
            id={`${id}-email`}
            type="email"
            value={email}
            autoComplete="off"
            aria-invalid={emailProblem ? true : undefined}
            aria-describedby={emailProblem ? `${id}-email-problem` : undefined}
            onChange={(e) => {
              setEmail(e.target.value);
              setFound(undefined);
              setEmailProblem("");
            }}
          />
          {emailProblem && (
            <p className="problem-note" id={`${id}-email-problem`} role="alert">
              {emailProblem}
            </p>
          )}
        </FormField>
        <FormField id={`${id}-how`} label={t("walkthrough.people.who")}>
          <Select id={`${id}-how`} value={pick} onChange={(e) => setPick(e.target.value)}>
            <option value={NONE}>{t("walkthrough.people.relation.choose")}</option>
            {options.map((o) => (
              <option key={o} value={o}>
                {relationToYou(t(`walkthrough.people.${group}.${o}`), t)}
              </option>
            ))}
          </Select>
        </FormField>
        {pick === OTHER && (
          <FormField id={`${id}-other`} label={t(`walkthrough.people.${group}.other_label`)}>
            <input id={`${id}-other`} type="text" value={other} autoComplete="off" onChange={(e) => setOther(e.target.value)} />
          </FormField>
        )}
        {props.sided && (
          <FormField id={`${id}-side`} label={t("walkthrough.people.side_label")}>
            <Select id={`${id}-side`} value={props.place.key} onChange={(e) => choosePlace(e.target.value)}>
              {props.places.map((place) => (
                <option key={place.key} value={place.key}>
                  {place.name}
                </option>
              ))}
            </Select>
          </FormField>
        )}
        <div className={styles.addButton}>
          <Button type="submit" disabled={busy || !ready || !!found}>
            {t("walkthrough.people.add")}
          </Button>
        </div>
      </div>
      {found && <OnFile found={found} busy={busy} onThem={() => void them(found.person)} onElse={() => void add(true)} />}
    </form>
  );
}

/** `byHand`: mail was left out or there is no AI account, so there is nothing to suggest people from and they are added by hand.
 * `companyWords`: the words that can name a company, for the hint beside a name that holds one. */
export function WalkthroughPeople(props: { done?: boolean; byHand?: boolean; companyWords?: string[] } = {}) {
  const { t, tn } = useWords();
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const business = useQuery({ queryKey: ["business"], queryFn: api.business });
  const [where, setWhere] = useState(PERSONAL_KEY);
  // With no one added, going on says what it does: it passes the step by.
  const nobody = (people.data ?? []).filter((p) => !p.is_pm && !p.unlisted && p.status === "active").length === 0;
  // What is filled in here is never dropped by going on: the people ticked are added by Continue, which says how many, and a person
  // typed in the row, a pasted list not yet added or a question not yet answered holds it, with the reason.
  const [ticked, setTicked] = useState<{ count: number; unanswered: string | null }>({ count: 0, unanswered: null });
  const onTicked = useCallback((count: number, unanswered: string | null) => setTicked({ count, unanswered }), []);
  const [rowHolds, setRowHolds] = useState(false);
  const [listHolds, setListHolds] = useState(false);
  const adder = useRef<(() => Promise<boolean>) | null>(null);
  const why = ticked.unanswered
    ? t("walkthrough.people.held.clash", { name: ticked.unanswered })
    : rowHolds
      ? t("walkthrough.people.held.row")
      : listHolds
        ? t("walkthrough.people.held.list")
        : undefined;
  useContinue({
    run: async () => (ticked.count > 0 ? ((await adder.current?.()) ?? true) : true),
    saves: ticked.count > 0,
    label: ticked.count > 0 ? tn("walkthrough.people.add_and_go", ticked.count) : nobody && !props.done ? t("walkthrough.people.skip_for_now") : undefined,
    disabled: why !== undefined,
    why,
  });
  if (!people.data) return people.isError ? <LoadFailed menu={false} message={t("welcome.failed")} onRetry={() => void people.refetch()} /> : <Skeleton rows={2} />;
  const others = people.data.filter((p) => !p.is_pm && !p.unlisted && p.status === "active");
  const listed = business.data?.sides ?? [];
  const personal = business.data?.personal ?? null;
  const sided = listed.length > 0;
  const onSide = (p: S["PersonView"], side: string) => (p.sides ?? []).includes(side);
  const onAnySide = (p: S["PersonView"]) => listed.some((s) => onSide(p, s.project));
  // A person on a side of work is listed there (and on Personal too when they are on both); the rest are Personal's.
  const mine = sided
    ? others.filter((p) => (personal ? onSide(p, personal) : false) || !onAnySide(p))
    : others.filter((p) => p.side !== "business");
  const places: Place[] = [
    { key: PERSONAL_KEY, name: t("nav.personal"), whose: { kind: "personal", id: personal } },
    ...listed.map((side): Place => ({ key: side.project, name: side.name, whose: { kind: side.kind, id: side.project } })),
  ];
  const place = places.find((p) => p.key === where) ?? places[0];
  return (
    <>
      {props.byHand ? (
        <p className="hint" data-people-by-hand="">
          {t("walkthrough.people.by_hand")}
        </p>
      ) : (
        <Suggestions places={places} sided={sided} onTicked={onTicked} adder={adder} />
      )}
      <Listed whose={{ kind: "personal", id: personal }} title={t("walkthrough.people.personal")} people={mine} />
      {listed.map((side) => (
        <Listed
          key={side.project}
          whose={{ kind: side.kind, id: side.project }}
          title={t("walkthrough.people.side", { side: side.name })}
          people={others.filter((p) => onSide(p, side.project))}
        />
      ))}
      <PasteList place={place} sided={sided} onHolds={setListHolds} />
      <AddRow place={place} places={places} sided={sided} onPlace={setWhere} companyWords={props.companyWords ?? []} onHolds={setRowHolds} />
      <p className="hint">{t("walkthrough.people.skip_rule")}</p>
    </>
  );
}
