// The People section of a work side's page (design 6.34, 7.9): the people on this side, each as this side sees them (their
// roles, how the user works with them, organization and team here), and nobody's roles from another side. Someone already
// saved is added from a list; each row's menu edits what they are here or takes them off the side, at once, with Undo.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useAct } from "../lib/act";
import { api, type S } from "../lib/api";
import { useSides } from "../lib/sides";
import { recordView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Row, RowItem } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { Select } from "../ui/Select";
import { MembershipEditor, useDateLines, useMembershipLines } from "./MembershipEditor";
import { RowMenu } from "./RowMenu";
import styles from "./SidePeople.module.css";

export function SidePeople(props: { side: string }) {
  const { t, tn } = useWords();
  const act = useAct();
  const client = useQueryClient();
  const { sides, personal: personalId } = useSides();
  const lines = useMembershipLines();
  const dateLines = useDateLines();
  // Only a side has people of its own: any other project is never asked for them.
  const isSide = sides.some((s) => s.project === props.side) || props.side === personalId;
  const list = useQuery({ queryKey: ["side-people", props.side], queryFn: () => api.sidePeople(props.side), enabled: isSide });
  const [editing, setEditing] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  if (!isSide) return null;
  const personal = list.data?.personal === true;
  const people = list.data?.people ?? [];
  const addable = list.data?.addable ?? [];

  const add = async (person: string) => {
    if (!person) return;
    const who = addable.find((a) => a.id === person);
    const done = await act(
      () => api.addToSide(props.side, { person, fields: {} }),
      (result) => ({ message: t("side.people.added", { name: who?.name ?? "" }), undo: () => api.undo(result.changeset) }),
      undefined,
      { key: `membership:${props.side}:${person}`, kinds: ["person"] },
    );
    if (done) {
      setAdding(false);
      setEditing(person);
    }
  };

  // The row leaves the moment the server says the person is off the side, with the toast that says so; the list's own read
  // follows and confirms it, however long that read takes.
  const remove = (p: S["SidePerson"]) => {
    const was = people.findIndex((one) => one.id === p.id);
    // Undo answers the same way: the row is back, where it was, when the server says the person is on the side again.
    const bringBack = () =>
      client.setQueryData<S["SidePeople"]>(["side-people", props.side], (view) => {
        if (!view || view.people.some((one) => one.id === p.id)) return view;
        const kept = [...view.people];
        kept.splice(Math.min(Math.max(was, 0), kept.length), 0, p);
        return { ...view, people: kept };
      });
    void act(
      () =>
        api.removeFromSide(props.side, p.id).then((result) => {
          client.setQueryData<S["SidePeople"]>(["side-people", props.side], (view) =>
            view ? { ...view, people: view.people.filter((one) => one.id !== p.id) } : view,
          );
          return result;
        }),
      (result) => ({
        message: t("side.people.removed", { name: p.name }),
        undo: () =>
          api.undo(result.changeset).then((undone) => {
            if (undone.skipped.length === 0 || undone.restored.length > 0) bringBack();
            return undone;
          }),
      }),
      undefined,
      { key: `membership:${props.side}:${p.id}`, kinds: ["person"] },
    );
  };

  return (
    <section aria-labelledby="side-people" className="record-section" data-side-people="">
      <div className="heading">
        <h2 id="side-people">{t("side.people.title")}</h2>
        {people.length > 0 && <span className="hint">{tn("side.people.count", people.length)}</span>}
      </div>
      {list.isSuccess && people.length === 0 && (
        <div className={styles.quiet}>
          <p className="hint">{t("side.people.empty")}</p>
        </div>
      )}
      {people.length > 0 && (
        <RowList>
          {people.map((p) =>
            editing === p.id ? (
              <RowItem key={p.id}>
                <MembershipEditor side={props.side} person={p} personal={personal} addDate={adding} onDone={() => { setEditing(null); setAdding(false); }} />
              </RowItem>
            ) : (
              <Row
                key={p.id}
                title={<a href={viewHref(recordView("person", p.id))}>{p.name}</a>}
                metaLines={[...lines(p), ...(personal ? dateLines(p) : [])]}
                primary={
                  personal && editing === null ? (
                    <Button
                      size="sm"
                      aria-label={t("side.dates.add_for", { name: p.name })}
                      onClick={() => {
                        setAdding(true);
                        setEditing(p.id);
                      }}
                    >
                      {t("side.dates.add")}
                    </Button>
                  ) : undefined
                }
                menu={
                  <RowMenu
                    label={p.name}
                    actions={[
                      { id: "edit", label: t("side.people.edit"), run: () => { setAdding(false); setEditing(p.id); } },
                      { id: "remove", label: t("side.people.remove"), danger: true, run: () => remove(p) },
                    ]}
                  />
                }
              />
            ),
          )}
        </RowList>
      )}
      {addable.length > 0 && (
        <div className={styles.add}>
          <Select aria-label={t("side.people.add")} value="" onChange={(e) => void add(e.target.value)}>
            <option value="">{t("side.people.add_placeholder")}</option>
            {addable.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </Select>
        </div>
      )}
    </section>
  );
}
