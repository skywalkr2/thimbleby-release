// Someone the assistant put among the person's people by itself (design 7.7): the words that say so and why, the Undo that takes
// them out for good, and the end of "New" once the person has opened the entry.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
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

/** Under a new person's name in the list: who added them and why, with Undo. */
export function AddedLine({ person }: { person: Person }) {
  const { t } = useWords();
  const act = useAct();
  const words = useAddedWords()(person);
  if (!person.is_new || !words) return null;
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
