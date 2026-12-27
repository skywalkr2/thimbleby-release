// What the person took out with "That's wrong" keeps its place while the screen is open (design 7.18): the box that asks what
// is right instead stands where the entry stood, and then what they said does. Undo puts the entry itself back there.
import { useEffect, useState } from "react";
import type { S } from "./api";
import { useKnowledgeActs, type Target } from "./knowledge-acts";

type Entry = S["KnowledgeView"];

interface Taken<T> {
  item: T;
  /** Where it stood in the list. */
  at: number;
  /** The server took it out: until then its row is as it was. */
  out: boolean;
  /** What the person said instead, once it was kept. */
  said: Entry | null;
}

/** One place in a list: an item, and what stands there of it. */
export interface Place<T> {
  item: T;
  /** `ask`: the box. `said`: the person's words, which are not in this list as an item. `item`: the item itself. */
  shows: "item" | "ask" | "said";
  said: Entry | null;
}

const anyInUse = () => true;

/** Every place of a list, with those taken out where they stood. `inUse` says which items of the list are still used. */
export function placesOf<T extends Target>(items: T[], taken: Taken<T>[], inUse: (item: T) => boolean = anyInUse): Place<T>[] {
  const out = taken.filter((k) => k.out && !isBack(items, k, inUse));
  const moved = new Set(out.flatMap((k) => [k.item.id, ...(k.said ? [k.said.id] : [])]));
  const places: Place<T>[] = items.filter((i) => !moved.has(i.id)).map((item) => ({ item, shows: "item", said: null }));
  for (const k of [...out].sort((a, b) => a.at - b.at)) {
    const made = k.said && items.find((i) => i.id === k.said!.id);
    const place: Place<T> = made && inUse(made) ? { item: made, shows: "item", said: null } : { item: k.item, shows: k.said && !made ? "said" : "ask", said: k.said };
    places.splice(Math.min(k.at, places.length), 0, place);
  }
  return places;
}

/** Whether it is used again: the list holds a newer version of it than the one that was taken out. */
const isBack = <T extends Target>(items: T[], k: Taken<T>, inUse: (item: T) => boolean) =>
  items.some((i) => i.id === k.item.id && inUse(i) && i.version > k.item.version);

export function useAfterWrong<T extends Target>(items: T[], inUse: (item: T) => boolean = anyInUse) {
  const acts = useKnowledgeActs();
  const [taken, setTaken] = useState<Taken<T>[]>([]);
  // One that is used again has its own row back, and is asked about anew if it is taken out once more.
  useEffect(() => {
    setTaken((now) => (now.some((k) => isBack(items, k, inUse)) ? now.filter((k) => !isBack(items, k, inUse)) : now));
  }, [items, inUse]);
  return {
    places: placesOf(items, taken, inUse),
    wrong: async (item: T) => {
      const at = Math.max(0, items.findIndex((i) => i.id === item.id));
      const done = await acts.wrong(item);
      if (done) setTaken((now) => [...now.filter((k) => k.item.id !== item.id), { item, at, out: true, said: null }]);
      return done;
    },
    /** What the person said instead was kept, or (null) taken back: then the box is there again. */
    said: (item: T, entry: Entry | null) => setTaken((now) => now.map((k) => (k.item.id === item.id ? { ...k, said: entry } : k))),
  };
}
