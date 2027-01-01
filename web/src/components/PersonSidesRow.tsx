// The sides a person is known from, changed where they are said on the person's card (design 7.14): "Change" opens a tick for
// each side, and every tick is saved the moment it is made, with Undo. A person always stays on at least one side. The change
// is the person's own edit of the sides, made from the sides the page has now, never from an older copy.
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../lib/api";
import { problemText } from "../lib/problem";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { refreshKinds, useWrite } from "../lib/write";
import { Button } from "../ui/Button";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { ChangeButton, ValueLine } from "../ui/DefinitionList";

export function PersonSidesRow(props: { person: string; /** The version of the person the sides shown are of. */ version: number; name: string; held: string[]; places: Array<{ id: string; name: string }> }) {
  const { t } = useWords();
  const write = useWrite();
  const client = useQueryClient();
  const { push } = useToasts();
  const [open, setOpen] = useState(false);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const held = props.held.filter((id) => props.places.some((p) => p.id === id));
  const change = async (id: string) => {
    if (busy) return;
    const next = held.includes(id) ? held.filter((x) => x !== id) : [...held, id];
    if (next.length === 0) {
      setProblem(t("person.side_missing"));
      return;
    }
    setProblem("");
    setBusy(true);
    try {
      const done = await write(() => api.editPerson(props.person, { sides: next, read_version: props.version }));
      push({
        message: t("person.sides_saved", { name: props.name }),
        undo: done.changeset ? () => write(() => api.undo(done.changeset!)) : undefined,
      });
    } catch (err) {
      setProblem(problemText(err, t));
    }
    // The next tick is worked out from the sides shown, so it waits until they are the ones kept now.
    await refreshKinds(client, ["person"]).catch(() => undefined);
    setBusy(false);
  };
  if (!open) {
    return (
      <ValueLine after={<ChangeButton label={t("person.sides_change", { name: props.name })} onClick={() => setOpen(true)} />}>
        {held.map((id) => (
          <div key={id}>{props.places.find((p) => p.id === id)?.name}</div>
        ))}
      </ValueLine>
    );
  }
  return (
    <CheckboxGroup legend={t("person.sides")} legendHidden data-person-sides-edit="">
      {props.places.map((p) => (
        <label key={p.id} className="check-line">
          <input type="checkbox" checked={held.includes(p.id)} disabled={busy} onChange={() => void change(p.id)} />
          <span>{p.name}</span>
        </label>
      ))}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      <Button size="sm" onClick={() => setOpen(false)}>
        {t("person.sides_done")}
      </Button>
    </CheckboxGroup>
  );
}
