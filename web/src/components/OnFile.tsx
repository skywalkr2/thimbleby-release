// Someone being added is saved already (design 7.14): every form that adds a person says who is on file before it adds
// anyone, with two answers. "That's them" puts what was typed on their entry; "Someone else with the same name" adds the new
// person, and the two are never asked about. An address or a number may be shared, so with the same one there are both too.
import type { ReactNode } from "react";
import { ApiError, api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { relationToYou } from "../lib/people-who";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";

const plain = (text: string) => text.trim().split(/\s+/).join(" ").toLocaleLowerCase();
const reached = (p: S["PersonView"]) => Object.values(p.how_to_reach ?? {}).flat().map((v) => plain(String(v)));

export interface OnFilePerson {
  person: S["PersonView"];
  by: "name" | "address";
}

const apart = (a: S["PersonView"], b: S["PersonView"]) => !!a.not_same_as?.includes(b.id) || !!b.not_same_as?.includes(a.id);

/** Who on file has one of these addresses or numbers, or this name (their full name or another they go by); none for someone new.
 * One that several are known to share says nothing of who has it, as the server reads it (engine/likely_same.py). */
export function onFile(people: S["PersonView"][], name: string, addresses: string[] = [], except?: string): OnFilePerson | undefined {
  const living = people.filter((p) => !p.forgotten_on);
  const self = people.find((p) => p.id === except);
  const others = living.filter((p) => p.id !== except && !(self && apart(self, p)));
  const shared = (value: string) => {
    const holders = living.filter((p) => reached(p).includes(value));
    return holders.length > 2 || holders.some((a) => holders.some((b) => apart(a, b)));
  };
  const wanted = new Set(addresses.map(plain).filter((v) => v && !shared(v)));
  const byAddress = others.find((p) => reached(p).some((v) => wanted.has(v)));
  if (byAddress) return { person: byAddress, by: "address" };
  const called = plain(name);
  const byName = called ? others.find((p) => [p.name, ...(p.aliases ?? [])].some((n) => plain(n) === called)) : undefined;
  return byName && { person: byName, by: "name" };
}

/** Whether a refused add means the person is on file already, so the form asks instead of only failing. */
export const saysOnFile = (err: unknown): boolean => err instanceof ApiError && err.needs === "on-file";

/** Puts what was typed on the entry of someone on file, with Undo, or says they had all of it. False when it couldn't be saved. */
export function useThatsThem(): (person: { id: string; name: string }, typed: S["PersonIn"]) => Promise<boolean> {
  const { t } = useWords();
  const act = useAct();
  return async (person, typed) => {
    const done = await act(
      () => api.addPersonDetails(person.id, typed),
      (added) => (added.changeset ? { message: t("person.on_file.added", { name: person.name }), undo: () => api.undo(added.changeset!) } : { message: t("person.on_file.had", { name: person.name }) }),
    );
    return done !== undefined;
  };
}

export function OnFile(props: { found: OnFilePerson; busy?: boolean; onThem?: () => void; onElse?: () => void; children?: ReactNode }) {
  const { t } = useWords();
  const { person, by } = props.found;
  const about = person.role || (person.relation && relationToYou(person.relation, t)) || reached(person)[0] || "";
  return (
    <div role="status" data-on-file={person.id}>
      <p>{about ? t(`person.on_file.${by}_about`, { name: person.name, about }) : t(`person.on_file.${by}`, { name: person.name })}</p>
      {props.children}
      <Actions>
        {props.onThem && (
          <Button size="sm" disabled={props.busy} onClick={props.onThem}>
            {t("person.on_file.them")}
          </Button>
        )}
        {props.onElse && (
          <Button size="sm" disabled={props.busy} onClick={props.onElse}>
            {t(by === "address" ? "person.on_file.else_shares" : "person.on_file.else")}
          </Button>
        )}
      </Actions>
    </div>
  );
}
