// A pasted list of people (design 7.8): the names are read and shown first, and added when the person says so. Setup's people step
// offers it under its add row, and the People page from its own button, so it is there whenever the person has a list.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, type S } from "../lib/api";
import { clearIfUnchanged } from "../lib/clear-if-unchanged";
import { useDraftState } from "../lib/draft";
import { relationToYou } from "../lib/people-who";
import { problemText } from "../lib/problem";
import { useSides } from "../lib/sides";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { Drawer } from "../ui/Drawer";
import { FormBlock } from "../ui/FormBlock";
import { FormField } from "../ui/FormField";
import { Select } from "../ui/Select";
import styles from "./WalkthroughPeople.module.css";

/** Whose people a section lists: the person's own life, or one side of their work. */
export type Whose = { kind: "personal"; id: string | null } | { kind: "job" | "business"; id: string };

/** Where a person can be added: Personal and each side of work, each by name. `key` is the side's id (or "personal"). */
export type Place = { key: string; name: string; whose: Whose };

export const PERSONAL_KEY = "personal";

/** Where a person goes who is ticked on these places: on those sides by id when the person has sides of work, else on
 * the personal or business side by word. */
export function placementFor(places: Place[], sided: boolean) {
  const ids = places.map((p) => p.whose.id).filter((id): id is string => !!id);
  return sided && ids.length > 0 ? { sides: ids } : { side: places.some((p) => p.whose.kind !== "personal") ? ("business" as const) : ("personal" as const) };
}

/** A pasted list, one name per line (or Name <address>, each optionally followed by how they relate), added to the side
 * chosen beside it. What it will add is shown first, with the lines that don't read as a person left out and said;
 * nothing is added until the person says so. In setup it opens from a link under the add row; on the People page it is a drawer of its own. */
export function PasteList(props: { place: Place; sided: boolean; onHolds: (holds: boolean) => void; /** In its own drawer: the box is open from the start, with no link to press. */ alone?: boolean }) {
  const { t, tn } = useWords();
  const client = useQueryClient();
  const [text, setText] = useDraftState("people", "pasted-list", "");
  const [open, setOpen] = useState(props.alone || text !== "");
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
          done.added.length > 0 ? tn(props.alone ? "people.paste.added" : "walkthrough.people.paste.added", done.added.length) : none,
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

/** The pasted list on the People page: the same box in a drawer, with the side the people go on when there is more than one. */
export function PastePeopleDrawer(props: { onClose: () => void }) {
  const { t } = useWords();
  const { personal, sides } = useSides();
  const [where, setWhere] = useState(PERSONAL_KEY);
  const [holds, setHolds] = useState(false);
  const places: Place[] = [
    { key: PERSONAL_KEY, name: t("nav.personal"), whose: { kind: "personal", id: personal } },
    ...sides.map((side): Place => ({ key: side.project, name: side.name, whose: { kind: side.kind, id: side.project } })),
  ];
  const place = places.find((p) => p.key === where) ?? places[0];
  return (
    <Drawer open title={t("people.paste.title")} dirty={holds} onClose={props.onClose}>
      {sides.length > 0 && (
        <FormField id="paste-people-place" label={t("walkthrough.people.suggest.add_to")}>
          <Select id="paste-people-place" value={place.key} onChange={(e) => setWhere(e.target.value)}>
            {places.map((p) => (
              <option key={p.key} value={p.key}>
                {p.name}
              </option>
            ))}
          </Select>
        </FormField>
      )}
      {/* A list already read was read for one side: another side starts it again from the box, with its text kept. */}
      <PasteList key={place.key} alone place={place} sided={sides.length > 0} onHolds={setHolds} />
    </Drawer>
  );
}
