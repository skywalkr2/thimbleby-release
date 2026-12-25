// "Same person as …" (design 6.11, 7.14): someone who is in the list twice becomes one entry. The person picks the other
// entry, those that look like the same person first, then reads what moves, what the entry gets and what is lost, and one
// press joins them with one Undo. The entry picked is the one that stays, unless they say to keep this one.
import { useQuery } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { Heading } from "react-aria-components";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { listOf } from "../lib/briefing-words";
import { problemText } from "../lib/problem";
import { readable } from "../lib/records";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { ItemList } from "../ui/ItemList";
import { Skeleton } from "../ui/Skeleton";
import { DialogFooter, ModalPanel } from "./ModalPanel";
import { PersonPicker } from "./PersonPicker";

type Person = { id: string; name: string };
type Preview = S["SamePersonPreview"];

/** The kinds of record the sheet has a word for; every other kind is counted together as "other things". */
const COUNTED: ReadonlySet<string> = new Set(["action", "fact", "question", "event", "act", "source", "file", "team", "project", "series", "note", "rule"]);

/** "6 to-dos, 2 facts and 1 address": what goes from the second entry to the first, in words. */
export function useMovesWords(): (seen: Pick<Preview, "moves" | "reach">) => string {
  const { tn } = useWords();
  return ({ moves = [], reach = [] }) => {
    const others = moves.filter((m) => !COUNTED.has(m.kind)).reduce((n, m) => n + m.count, 0);
    const parts = moves.filter((m) => COUNTED.has(m.kind)).map((m) => tn(`person.same.moves.${m.kind}`, m.count));
    if (reach.length > 0) parts.push(tn("person.same.moves.reach", reach.length));
    if (others > 0) parts.push(tn("person.same.moves.other", others));
    return listOf(parts);
  };
}

/** What joining does, before anything changes: said in the dialog and in the question on Today. */
export function SamePersonPreviewLines(props: { seen: Preview }) {
  const { t, tn } = useWords();
  const words = useMovesWords();
  const { seen } = props;
  const [name, other] = [seen.person_name, seen.other_name];
  const moving = words(seen);
  return (
    <>
      <p data-same-moves="">{moving ? t("person.same.moves", { what: moving, name }) : t("person.same.moves.none", { name, other })}</p>
      <ItemList>
        {(seen.names ?? []).length > 0 && <li>{t("person.same.names", { name, names: listOf(seen.names ?? []) })}</li>}
        {(seen.sides ?? []).length > 0 && <li>{t("person.same.sides", { name, sides: listOf(seen.sides ?? []) })}</li>}
        {(seen.lost ?? []).map((l, i) => {
          // A detail an add-on keeps is named by its own key.
          const field = l.field.includes("/") ? readable(l.field.split("/").pop() ?? l.field) : t(`person.same.field.${l.field}`);
          const said = (value: string) => (l.field === "stance" ? t(`stance.${value}`) : value);
          return (
            <li key={`${l.field}:${l.side ?? ""}:${i}`} data-same-lost="">
              {l.side ? t("person.same.lost_side", { field, side: l.side, kept: said(l.kept), lost: said(l.lost) }) : t("person.same.lost", { field, kept: said(l.kept), lost: said(l.lost) })}
            </li>
          );
        })}
        {(seen.rules ?? []).length > 0 && <li>{tn("person.same.rules", (seen.rules ?? []).length, { rules: listOf(seen.rules ?? []) })}</li>}
        {(seen.approved ?? 0) > 0 && <li>{tn("person.same.approved", seen.approved ?? 0)}</li>}
        {seen.into_you && <li>{t("person.same.into_you", { other })}</li>}
      </ItemList>
    </>
  );
}

/** What joining the two would do, read again whenever the entry that stays changes. */
export function useSamePreview(person: string, other: string) {
  return useQuery({ queryKey: ["same-person-preview", person, other], queryFn: () => api.samePersonPreview(person, other), enabled: !!person && !!other, staleTime: 0, retry: false });
}

/** Undo of a join: the change goes back whole, and what it had to leave is said by the shared Undo toast. */
export const undoJoin = (changeset: string) => () => api.undo(changeset);

function Join(props: { person: Person; opens: boolean; onClose: () => void; onJoined?: (kept: Person) => void }) {
  const { t } = useWords();
  const act = useAct();
  const titleId = useId();
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const asked = useQuery({ queryKey: ["same-person"], queryFn: api.samePerson });
  const [picked, setPicked] = useState("");
  const [keepThis, setKeepThis] = useState(false);
  const [busy, setBusy] = useState(false);
  const them = people.data?.find((p) => p.id === picked);
  const [kept, goes] = keepThis ? [props.person.id, picked] : [picked, props.person.id];
  const preview = useSamePreview(picked ? kept : "", picked ? goes : "");
  const seen = preview.data;

  const others = (people.data ?? []).filter((p) => p.id !== props.person.id && !p.forgotten_on);
  const first = props.person.name.split(/\s+/)[0]?.toLocaleLowerCase() ?? "";
  const likely = new Set((asked.data?.questions ?? []).flatMap((q) => (q.other && [q.person, q.other].includes(props.person.id) ? [q.person === props.person.id ? q.other : q.person] : [])));
  for (const p of others) if (first && [p.name, ...(p.aliases ?? [])].some((n) => n.toLocaleLowerCase().split(/\s+/).includes(first))) likely.add(p.id);
  const suggested = others.filter((p) => likely.has(p.id)).map((p) => ({ id: p.id, name: p.name }));

  const join = async () => {
    if (!seen || busy) return;
    setBusy(true);
    const done = await act(
      () => api.joinSamePerson({ person: seen.person, other: seen.other, read_version: seen.read_version, other_read_version: seen.other_read_version }),
      (made) => ({ message: t("person.same.done", { name: made.person_name }), undo: undoJoin(made.changeset), opens: props.opens }),
    );
    setBusy(false);
    if (!done) return void preview.refetch();
    props.onClose();
    props.onJoined?.({ id: done.person, name: done.person_name });
  };

  return (
    <ModalPanel titleId={titleId} onClose={props.onClose}>
      <Heading slot="title" id={titleId} level={2}>
        {t("person.same.title", { name: props.person.name })}
      </Heading>
      {people.isPending ? (
        <Skeleton rows={1} />
      ) : (
        <PersonPicker label={t("person.same.pick")} value={picked} onChange={setPicked} suggested={suggested} people={others} noAdd autoFocus />
      )}
      {picked && preview.isPending && <Skeleton rows={2} />}
      {picked && preview.isError && (
        <p className="problem-note" role="alert">
          {problemText(preview.error, t)}
        </p>
      )}
      {seen?.problem && (
        <p className="problem-note" role="alert">
          {seen.problem}
        </p>
      )}
      {seen && !seen.problem && <SamePersonPreviewLines seen={seen} />}
      {them && !them.is_pm && (
        <p>
          <Button variant="quiet" size="sm" disabled={busy} onClick={() => setKeepThis((was) => !was)}>
            {t("person.same.keep", { name: keepThis ? them.name : props.person.name })}
          </Button>
        </p>
      )}
      <DialogFooter>
        <Button onClick={props.onClose}>{t("action.cancel")}</Button>
        <Button variant="primary" disabled={!seen || !!seen.problem || busy || preview.isFetching} reason={picked ? undefined : t("person.same.pick_first")} onClick={() => void join()}>
          {t("person.same.go")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  );
}

/** The dialog, opened for one entry from its page or its row's menu; `onJoined` hears the entry that stands, and `opens` says it then
 * opens that entry's page. */
export function useSamePerson(onJoined?: (kept: Person, gone: Person) => void, opens = false): { open: (person: Person) => void; dialog: ReactNode } {
  const [person, setPerson] = useState<Person | null>(null);
  const dialog = person ? <Join key={person.id} person={person} opens={opens} onClose={() => setPerson(null)} onJoined={(kept) => onJoined?.(kept, person)} /> : null;
  return { open: ({ id, name }) => setPerson({ id, name }), dialog };
}
