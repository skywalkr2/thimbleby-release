// What a person is on one side (design 6.34, 7.9): their roles there, how the user works with them, their organization and team
// there and why they matter, edited in one form with Save and Back. Only what changed is sent, and only for this side. Used by
// a side's People section and by each side's section on a person's own page.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";
import { useFormSave } from "../lib/form-save";
import { api, type S } from "../lib/api";
import { useFirstField } from "../lib/focus";
import { day as dayText } from "../lib/dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { FieldGroup, FormField } from "../ui/FormField";
import { Select } from "../ui/Select";
import { DatesEditor, blankDate, dateLines, heldDates, readDates, type DateLine, type HeldDate } from "./DatesEditor";
import { RelationPicker } from "./RelationPicker";
import { STANCES } from "./StancePicker";
import styles from "./SidePeople.module.css";

type Role = { name: string; note?: string | null };

/** What a person is on one side. `personal` is the person's own personal side, the only one that keeps named dates; `addDate`
 * opens it with a new date line ready and the cursor in it. */
export function MembershipEditor(props: { side: string; person: S["SidePerson"]; onDone: () => void; personal?: boolean; addDate?: boolean }) {
  const { t } = useWords();
  const ids = useId();
  const first = useFirstField<HTMLFormElement>();
  const p = props.person;
  const orgs = useQuery({ queryKey: ["organizations"], queryFn: api.organizations });
  const teams = useQuery({ queryKey: ["teams"], queryFn: api.teams });
  const [roles, setRoles] = useState<Role[]>(p.roles.length ? p.roles.map((r) => ({ ...r })) : [{ name: "" }]);
  const [stance, setStance] = useState<string>(p.stance ?? "");
  const [org, setOrg] = useState(p.org ?? "");
  const [team, setTeam] = useState(p.team ?? "");
  const [why, setWhy] = useState(p.why_they_matter ?? "");
  const [relation, setRelation] = useState(p.relation ?? "");
  const personal = !!props.personal;
  const [dates, setDates] = useState<DateLine[]>(() => {
    if (!personal) return [];
    const held = dateLines(p.dates ?? [], t);
    return props.addDate ? [...held, blankDate()] : held;
  });
  const [problem, setProblem] = useState<number | null>(null);
  const focusAt = props.addDate ? Math.max(0, (p.dates ?? []).length) : -1;
  useEffect(() => {
    if (focusAt < 0) return;
    const frame = window.requestAnimationFrame(() => document.getElementById(`${ids}-date-${focusAt}`)?.focus());
    return () => window.cancelAnimationFrame(frame);
  }, [focusAt, ids]);

  const kept = roles.map((r) => ({ ...r, name: r.name.trim() })).filter((r) => r.name);
  const plain = (list: readonly Role[]) => list.map((r) => ({ name: r.name, note: r.note ?? null }));
  const read = readDates(dates, t);
  const form = useFormSave<{ roles: Role[]; stance: string; org: string; team: string; why: string; relation: string; dates: HeldDate[] | string }>({
    kind: "person",
    id: p.id,
    version: p.version,
    live: {
      roles: plain(p.roles),
      stance: p.stance ?? "",
      org: p.org ?? "",
      team: p.team ?? "",
      why: p.why_they_matter ?? "",
      relation: p.relation ?? "",
      dates: personal ? heldDates(p.dates ?? []) : [],
    },
    // A date left half done is the person's own and is not any date saved, so it is told apart by its words.
    typed: { roles: plain(kept), stance, org, team, why: why.trim(), relation: relation.trim(), dates: read.bad >= 0 ? JSON.stringify(dates) : read.next },
    take: (now) => {
      if (now.roles) setRoles(now.roles.length ? now.roles : [{ name: "" }]);
      if (now.stance !== undefined) setStance(now.stance);
      if (now.org !== undefined) setOrg(now.org);
      if (now.team !== undefined) setTeam(now.team);
      if (now.why !== undefined) setWhy(now.why);
      if (now.relation !== undefined) setRelation(now.relation);
      if (now.dates) setDates(dateLines(p.dates ?? [], t));
    },
    close: props.onDone,
  });

  const save = () => {
    const body: S["MembershipEdit"] = {};
    const was = form.base;
    if (JSON.stringify(plain(kept)) !== JSON.stringify(was.roles)) body.roles = plain(kept);
    if (stance !== was.stance) body.stance = (stance || null) as S["MembershipEdit"]["stance"];
    if (org !== was.org) body.org = org || null;
    if (team !== was.team) body.team = team || null;
    if (why.trim() !== was.why) body.why_they_matter = why.trim() || null;
    if (personal) {
      if (relation.trim() !== was.relation) body.relation = relation.trim() || null;
      if (read.bad >= 0) {
        setProblem(read.bad);
        return;
      }
      setProblem(null);
      if (JSON.stringify(read.next) !== JSON.stringify(was.dates)) body.dates = read.next;
    }
    if (!Object.keys(body).length) {
      props.onDone();
      return;
    }
    void form.save(
      (version) => api.editMembership(props.side, p.id, { ...body, read_version: version }),
      (result) => ({ message: t("side.people.saved", { name: p.name }), undo: () => api.undo(result.changeset) }),
    );
  };

  const setRole = (i: number, name: string) => setRoles((now) => now.map((r, at) => (at === i ? { ...r, name } : r)));

  // What a person does here and how they are worked with sit behind "More details" on Personal, open when one of them holds a value.
  const workHeld = !!(p.roles.length || p.stance || p.org || p.team);
  const roleFields = (
    <>
      <FieldGroup label={t("side.people.roles")}>
        {roles.map((r, i) => (
          <div key={i} className={styles.roleLine}>
            <input
              id={`${ids}-role-${i}`}
              type="text"
              value={r.name}
              aria-label={t("side.people.role", { number: i + 1 })}
              autoComplete="off"
              onChange={(e) => setRole(i, e.target.value)}
            />
            <Button size="sm" aria-label={t("side.people.role_remove")} onClick={() => setRoles((now) => (now.length > 1 ? now.filter((_, at) => at !== i) : [{ name: "" }]))}>
              {t("side.people.remove_short")}
            </Button>
          </div>
        ))}
        <div>
          <Button size="sm" onClick={() => setRoles((now) => [...now, { name: "" }])}>
            {t("side.people.role_add")}
          </Button>
        </div>
      </FieldGroup>
      <div className={styles.fields}>
        <FormField id={`${ids}-stance`} label={t("side.people.stance")}>
          <Select id={`${ids}-stance`} value={stance} onChange={(e) => setStance(e.target.value)}>
            <option value="">{t("side.people.stance_none")}</option>
            {STANCES.map((s) => (
              <option key={s} value={s}>
                {t(`stance.${s}`)}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField id={`${ids}-org`} label={t("side.people.org")}>
          <Select id={`${ids}-org`} value={org} onChange={(e) => setOrg(e.target.value)}>
            <option value="">{t("side.people.none")}</option>
            {(orgs.data ?? []).map((o) => (
              <option key={o.id} value={o.id}>
                {o.name}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField id={`${ids}-team`} label={t("side.people.team")}>
          <Select id={`${ids}-team`} value={team} onChange={(e) => setTeam(e.target.value)}>
            <option value="">{t("side.people.none")}</option>
            {(teams.data ?? []).map((tm) => (
              <option key={tm.id} value={tm.id}>
                {tm.name}
              </option>
            ))}
          </Select>
        </FormField>
      </div>
    </>
  );

  return (
    <form
      ref={first}
      className={styles.editor}
      aria-label={t("side.people.edit_title", { name: p.name })}
      onSubmit={(e) => {
        e.preventDefault();
        save();
      }}
    >
      <h3 className={styles.editTitle}>{t("side.people.edit_title", { name: p.name })}</h3>
      {personal ? (
        <>
          <div className={styles.fields} data-relation-fields="">
            <RelationPicker idPrefix={ids} value={relation} onChange={setRelation} />
          </div>
          <DatesEditor idPrefix={ids} dates={dates} onChange={setDates} problem={problem} />
          <FormField id={`${ids}-why`} label={t("side.people.note")} className={styles.shortBox}>
            <input id={`${ids}-why`} type="text" value={why} autoComplete="off" onChange={(e) => setWhy(e.target.value)} />
          </FormField>
          <details className="more-options" open={workHeld || undefined} data-person-more="">
            <summary>{t("record.more_details")}</summary>
            {roleFields}
          </details>
        </>
      ) : (
        <>
          {roleFields}
          <FormField id={`${ids}-why`} label={t("side.people.why")} className={styles.shortBox}>
            <textarea id={`${ids}-why`} rows={2} value={why} onChange={(e) => setWhy(e.target.value)} />
          </FormField>
        </>
      )}
      {form.problem && (
        <p className="problem-note" role="alert">
          {form.problem}
        </p>
      )}
      <div className={styles.buttons}>
        <Button variant="primary" type="submit" disabled={form.saving} reason={form.saving ? t("text.saving") : undefined}>
          {t("side.people.save")}
        </Button>
        <Button onClick={props.onDone}>{t("action.cancel")}</Button>
      </div>
    </form>
  );
}

/** The words a person is on a side, on one line: roles, then how the user works with them, then organization and team. */
export function useMembershipLines() {
  const { t } = useWords();
  return (p: S["SidePerson"]): string[] =>
    [
      p.roles.map((r) => r.name).join(", ") || "",
      [p.stance ? t(`stance.${p.stance}`) : "", p.org_name ?? "", p.team_name ?? ""].filter(Boolean).join(" · "),
      p.why_they_matter ?? "",
    ].filter(Boolean);
}

/** A person's named dates on the personal side, each as its name and when it next comes round (the person page's wording), for
 * the row's meta: the nearest one, then how many more there are. Nothing for a side that keeps no dates. */
export function useDateLines() {
  const { t, tn } = useWords();
  return (p: S["SidePerson"]): string[] => {
    const held = p.dates ?? [];
    if (!held.length) return [];
    const soonest = [...held].sort((a, b) => (a.next_on ?? "9999").localeCompare(b.next_on ?? "9999"))[0];
    const when = soonest.next_on ? t("memory.dates.next_yearly", { date: dayText(soonest.next_on) }) : "";
    const first = when ? t("side.dates.next", { name: soonest.name, when }) : soonest.name;
    return [held.length > 1 ? `${first} · ${tn("side.dates.more", held.length - 1)}` : first];
  };
}
