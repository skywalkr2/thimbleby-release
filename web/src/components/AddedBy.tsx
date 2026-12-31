// Someone the assistant put among the person's people by itself (design 7.7): the words that say so and why, the Undo that takes
// them out for good, and the end of "New" once the person has seen them in the list or opened the entry.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import styles from "./AddedBy.module.css";

type Person = S["PersonView"];

/** "Added by Reginald: you wrote to them 3 times", or nothing for anyone the person added themselves. */
export function useAddedWords(): (p: Person) => string | null {
  const { t, tn } = useWords();
  return (p) => (p.added_after == null ? null : p.added_after > 0 ? tn("people.added_by.why", p.added_after) : t("people.added_by"));
}

/** The person has this entry open: when the assistant added it, it stops being new. */
export function useSeen(person: Person | undefined) {
  const client = useQueryClient();
  const id = person?.is_new ? person.id : null;
  useEffect(() => {
    if (!id) return;
    // A mark that isn't kept leaves the entry new: it is tried again the next time it is opened.
    void api.sawPerson(id).then(
      () => Promise.all(["people", "waiting"].map((key) => client.invalidateQueries({ queryKey: [key] }))),
      () => undefined,
    );
  }, [id, client]);
}

/** The list of people is open with these in it: whoever is new there stops being new, for the menu's count at once and for the
 * list from the next visit. While this one lasts the mark stays, so it never goes from under the eyes. Says who is marked. */
export function useSeenList(shown: Person[]): (p: Person) => boolean {
  const client = useQueryClient();
  const [marked, setMarked] = useState<ReadonlySet<string>>(new Set());
  const fresh = shown.filter((p) => p.is_new && !marked.has(p.id)).map((p) => p.id);
  const key = fresh.join(" ");
  useEffect(() => {
    if (!key) return;
    const ids = key.split(" ");
    setMarked((before) => new Set([...before, ...ids]));
    // A mark that isn't kept leaves them new: it is tried again the next time the list is opened.
    void api.sawPeople(ids).then(
      () => client.invalidateQueries({ queryKey: ["waiting"] }),
      () => undefined,
    );
  }, [key, client]);
  return (p) => Boolean(p.is_new) || marked.has(p.id);
}

/** Under the name of somebody the assistant added lately: who added them and why, with Undo. */
export function AddedLine({ person }: { person: Person }) {
  const { t } = useWords();
  const act = useAct();
  const words = useAddedWords()(person);
  if (!person.says_added || !words) return null;
  return (
    <span className={`hint ${styles.added}`} data-added-by="">
      {words}{" "}
      <Button
        variant="quiet"
        size="sm"
        aria-label={t("people.added_by.undo.label", { name: person.name })}
        onClick={() =>
          void act(
            () => api.takeBackPerson(person.id),
            (done) => ({
              message: t("people.added_by.undone", { name: person.name }),
              undo: done.changeset ? () => api.undo(done.changeset!) : undefined,
            }),
          )
        }
      >
        {t("people.added_by.undo")}
      </Button>
    </span>
  );
}
