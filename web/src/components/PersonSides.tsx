// A person's own page shows every side they are on, Personal included (whose Edit holds the person's important dates, which no work side keeps), one section per side, each with that side's roles and facts and its own
// stance choice and Edit (design 6.34, 7.9). A person on no side yet keeps the one stance choice that is theirs alone.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type S } from "../lib/api";
import { useSides } from "../lib/sides";
import { recordView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { MembershipEditor, useMembershipLines } from "./MembershipEditor";
import { StancePicker } from "./StancePicker";
import styles from "./SidePeople.module.css";

function SideSection(props: { person: string; version: number; view: S["PersonMembershipView"] }) {
  const { t } = useWords();
  const lines = useMembershipLines();
  const [editing, setEditing] = useState(false);
  const { personal } = useSides();
  const { view } = props;
  const isPersonal = view.side === personal;
  const roles = view.person.roles.map((r) => r.name).join(", ");
  return (
    <section className={styles.sideLine} aria-label={t("side.people.person_side", { side: view.side_name })} data-person-side={view.side}>
      <h3>
        <a href={viewHref(recordView("project", view.side))}>{t("side.people.person_side", { side: view.side_name })}</a>
      </h3>
      {editing ? (
        <MembershipEditor side={view.side} person={view.person} personal={isPersonal} onDone={() => setEditing(false)} />
      ) : (
        <>
          {lines(view.person).map((line) => (
            <p key={line} className="hint">
              {line}
            </p>
          ))}
          {!roles && !isPersonal && <p className="hint">{t("side.people.no_roles")}</p>}
          {/* How the person works with someone is a question about work: Personal never asks it. */}
          {!isPersonal && <StancePicker person={props.person} version={props.version} stance={view.person.stance} trackOnly={view.person.track_only} side={view.side} />}
          <div className={styles.buttons}>
            <Button size="sm" onClick={() => setEditing(true)}>
              {t("side.people.edit")}
            </Button>
          </div>
        </>
      )}
    </section>
  );
}

/** `work` is whether the person is from a side of work: only then is the one stance question kept for a person on no side. */
export function PersonSides(props: { person: string; version: number; stance: unknown; trackOnly: boolean; work?: boolean }) {
  const { t } = useWords();
  const memberships = useQuery({ queryKey: ["person-memberships", props.person], queryFn: () => api.personMemberships(props.person) });
  if (memberships.isPending) return null;
  // A read that failed keeps the person's own choice rather than hiding the question.
  const sides = memberships.data?.sides ?? [];
  if (sides.length === 0) return props.work === false ? null : <StancePicker person={props.person} version={props.version} stance={props.stance} trackOnly={props.trackOnly} />;
  return (
    <div className={styles.sideLine} data-person-sides="">
      <h2 className="sr">{t("side.people.person_sides")}</h2>
      {sides.map((view) => (
        <SideSection key={view.side} person={props.person} version={props.version} view={view} />
      ))}
    </div>
  );
}
