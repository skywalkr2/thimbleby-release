// A person's form, in a drawer from the right so the list or screen it was opened from stays in view (design 7.14). It adds a
// person or edits one, after setup as well as in it: their name, other names, the sides of the person's life they belong to
// (ticked from the list of sides), who they are to the person (on Personal) or their part and organization (on a side of work),
// and how to reach them (a box for each kind of contact detail the workspace offers, and "Add another" for a second email or
// phone). Both act at once with Undo. A name that is
// already on file is said beside the field while it is typed, and any refusal is shown in the form, where the person is looking.
// `onSaved` hears the new or edited person's id, so a picker can select who was just added without leaving the screen.
import { useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { api, type S } from "../lib/api";
import { problemText } from "../lib/problem";
import { NotSaved } from "../ui/NotSaved";
import { readable } from "../lib/records";
import { useFirstField } from "../lib/focus";
import { useSideFilter, useSides } from "../lib/sides";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { Drawer } from "../ui/Drawer";
import { OrgSelect } from "./OrgSelect";
import { DatesEditor, dateLines, heldDates, readDates, type DateLine } from "./DatesEditor";
import { FirstNameField, NamesField, RelationField, RoleField, rolesUsed } from "./PersonPickers";
import { FormField } from "../ui/FormField";
import { DateField } from "../ui/DateField";
import styles from "./PersonForm.module.css";
import { useWrite } from "../lib/write";

export const list = (text: string) =>
  text
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);

/** A labelled text box (or date); the form fields of the records screens share this. */
export function Field(props: {
  id: string;
  label: string;
  value: string;
  onChange: (v: string) => void;
  hint?: React.ReactNode;
  type?: string;
  required?: boolean;
  invalid?: boolean;
}) {
  return (
    <FormField id={props.id} label={props.label} hint={props.hint}>
      {props.type === "date" ? (
        <DateField id={props.id} value={props.value} required={props.required} onChange={(e) => props.onChange(e.target.value)} />
      ) : (
        <input
          id={props.id}
          type={props.type ?? "text"}
          value={props.value}
          required={props.required}
          aria-invalid={props.invalid || undefined}
          aria-describedby={props.hint ? `${props.id}-hint` : undefined}
          autoComplete="off"
          onChange={(e) => props.onChange(e.target.value)}
        />
      )}
    </FormField>
  );
}

/** The kinds of contact detail the workspace offers, in its order; email and phone while the setting can't be read. */
export function useContactKinds(): string[] {
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const kinds = settings.data?.items.find((item) => item.key === "workspace.contact_kinds")?.value;
  return Array.isArray(kinds) && kinds.length > 0 ? kinds.map(String) : ["email", "phone"];
}

/** What a person holds of each kind of contact detail, as a list for each, without blanks; one text (an older record) is a
 *  list of one, and a kind left with none is left out. */
export function heldReach(held: unknown): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const [kind, value] of Object.entries((held ?? {}) as Record<string, unknown>)) {
    const values = (Array.isArray(value) ? value : [value]).map((v) => String(v ?? "").trim()).filter(Boolean);
    if (values.length > 0) out[kind] = values;
  }
  return out;
}

/** A contact kind as a label: the first letter a capital ("email" is "Email"). */
export const kindLabel = (kind: string) => readable(kind);

/** The person already on file under this name, other than the one being edited; none for a name not yet used. */
export function sameName(people: S["PersonView"][], name: string, except?: string): S["PersonView"] | undefined {
  const wanted = name.trim().toLocaleLowerCase();
  return wanted ? people.find((p) => p.id !== except && p.name.trim().toLocaleLowerCase() === wanted) : undefined;
}

export function PersonDrawer(props: {
  person?: S["PersonView"];
  /** The name typed so far when the form opens from a picker, if any. */
  onClose: () => void;
  onSaved?: (id: string, name: string) => void;
}) {
  const { t } = useWords();
  const write = useWrite();
  const { push } = useToasts();
  const p = props.person;
  const key = p?.id ?? "new";
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const kinds = useContactKinds();
  const { justMe, personal, sides } = useSides();
  const filter = useSideFilter();
  const [name, setName] = useState(p?.name ?? "");
  const [firstName, setFirstName] = useState(p?.first_name ?? "");
  const [role, setRole] = useState(p?.role ?? "");
  const [org, setOrg] = useState(p?.org ?? "");
  const [relation, setRelation] = useState(p?.relation ?? "");
  const [aliases, setAliases] = useState<string[]>(p?.aliases ?? []);
  const [reach, setReach] = useState<Record<string, string[]>>(() => heldReach(p?.how_to_reach));
  // The named dates of the person's life, kept on their personal side: nothing is read until the person looks at them, and the
  // lines are only the person's own once they have changed them.
  const [dates, setDates] = useState<DateLine[] | null>(null);
  const [dateProblem, setDateProblem] = useState<number | null>(null);
  // The places a person can belong to: Personal and each side of work. A new person starts on the side the screen is
  // showing, else Personal; an old one on the sides their record names, none being "not known".
  const places = [...(personal ? [{ id: personal, name: t("sides.filter.personal"), work: false }] : []), ...sides.map((s) => ({ id: s.project, name: s.name, work: true }))];
  const held = (p?.sides ?? []).filter((id) => places.some((pl) => pl.id === id));
  // Until the person ticks something the sides are the ones a new person starts with, which can still be on their way when the
  // form opens; an old one's are the ones their record names.
  const [picked, setPicked] = useState<string[] | null>(null);
  const starting = p ? held : filter.choice !== "all" ? [filter.choice] : personal ? [personal] : [];
  const ticked = picked ?? starting;
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const first = useFirstField<HTMLFormElement>();
  // The person this panel has already made: a retry after the dates failed to save only saves the dates, never a second person.
  const made = useRef<{ id: string; name: string } | null>(null);

  const sided = !justMe && sides.length > 0;
  const onPersonal = !sided || (personal !== null && ticked.includes(personal)) || ticked.length === 0;
  // A person whose record names no side yet (not known) is shown both kinds of detail, so what the record holds is in the form.
  const unplaced = !!p && ticked.length === 0;
  // On two or more sides, a role and an organization belong to each side (edited in that side's section), never to the person.
  const perSide = !!p && held.length >= 2;
  const onWork = sided && (sides.some((s) => ticked.includes(s.project)) || unplaced);
  // Dates belong to the personal side only: the section shows for a person on it (a workspace with no side of work is all Personal).
  const datesOn = personal !== null && (ticked.includes(personal) || !sided);
  // The personal side's list is where a person's named dates are read (a person's own memberships list leaves Personal out).
  const memberships = useQuery({
    queryKey: ["side-people", personal],
    queryFn: () => api.sidePeople(personal!),
    enabled: !!p && datesOn,
  });
  const heldOnPersonal = heldDates(memberships.data?.people.find((x) => x.id === p?.id)?.dates ?? []);
  const shownDates = dates ?? dateLines(heldOnPersonal, t);
  const datesChanged = datesOn && dates !== null && JSON.stringify(readDates(dates, t).next) !== JSON.stringify(heldOnPersonal);
  const roleOptions = rolesUsed((people.data ?? []).filter((x) => x.id !== p?.id), sided ? ticked.filter((id) => id !== personal) : []);
  const twin = sameName(people.data ?? [], name, p?.id);
  const sameSides = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x));
  const reachNow = heldReach(reach); // as it is sent: no blanks, and a kind left with none is left out
  const aliasesNow = aliases.map((a) => a.trim()).filter(Boolean);
  const personDirty =
    name !== (p?.name ?? "") ||
    firstName !== (p?.first_name ?? "") ||
    role !== (p?.role ?? "") ||
    org !== (p?.org ?? "") ||
    relation !== (p?.relation ?? "") ||
    JSON.stringify(aliasesNow) !== JSON.stringify(p?.aliases ?? []) ||
    JSON.stringify(reachNow) !== JSON.stringify(heldReach(p?.how_to_reach)) ||
    (sided && picked !== null && !sameSides(ticked, p ? held : []));
  const dirty = personDirty || datesChanged;
  const formId = `person-form-${key}`;
  const moreHeld = !!(p && (p.first_name || p.aliases.length > 0 || p.relation || (!perSide && (p.role || p.org))));
  // A new person is placed on a side; one whose record names none is never stopped from saving on that account.
  const needSide = sided && ticked.length === 0 && !(p && held.length === 0);
  const blocked = !name.trim() || !!twin || needSide;
  const reason = !name.trim() ? t("setup.name_missing") : twin ? t("person.dup_reason") : t("person.side_missing");

  const toggle = (id: string) => setPicked(ticked.includes(id) ? ticked.filter((x) => x !== id) : [...ticked, id]);

  const save = async () => {
    if (blocked || busy) return;
    setBusy(true);
    setProblem("");
    const body: S["PersonIn"] = {
      full_name: name.trim(),
      first_name: firstName.trim() || null,
      aliases: aliasesNow,
      how_to_reach: reachNow,
      ...(onPersonal ? { relation: relation.trim() || null } : {}),
      ...(!justMe && !perSide && (!sided || onWork) ? { role: role.trim() || null, org: org || null } : {}),
      ...(sided && (!p || picked !== null) ? { sides: ticked } : {}),
    };
    // A date left half done is said before anything is saved.
    const read = datesChanged && dates ? readDates(dates, t) : null;
    if (read && read.bad >= 0) {
      setDateProblem(read.bad);
      setBusy(false);
      return;
    }
    setDateProblem(null);
    try {
      let id: string;
      if (p) {
        id = p.id;
        if (personDirty) await write(() => api.editPerson(p.id, body));
        const before = {
          full_name: p.name,
          first_name: p.first_name,
          relation: p.relation,
          ...(perSide ? {} : { role: p.role, org: p.org }),
          aliases: p.aliases,
          how_to_reach: p.how_to_reach,
          ...(sided ? { sides: p.sides } : {}),
        };
        const datesDone = read && personal ? await write(() => api.editMembership(personal, p.id, { dates: read.next }), { kinds: ["person"] }) : null;
        push({
          message: t("toast.saved", { name: body.full_name }),
          undo: async () => {
            if (datesDone) await write(() => api.undo(datesDone.changeset), { kinds: ["person"] });
            if (personDirty) await write(() => api.editPerson(p.id, before));
          },
        });
      } else {
        if (!made.current) {
          const created = await write(() => api.addPerson(body));
          made.current = { id: created.id, name: body.full_name };
          // Undo is there as soon as the person exists, so it covers the dates too whichever way they end.
          push({ message: t("toast.added", { name: body.full_name }), undo: async () => { await write(() => api.removePerson(created.id)); } });
        }
        id = made.current.id;
        // The dates go onto the new person's personal side once they exist.
        if (read && personal && read.next.length > 0) await write(() => api.editMembership(personal, id, { dates: read.next }), { kinds: ["person"] });
      }
      props.onSaved?.(id, made.current?.name ?? body.full_name);
      props.onClose();
    } catch (err) {
      // The reason stays in the form, beside what was typed, rather than in a message behind it.
      setProblem(problemText(err, t));
      setBusy(false);
    }
  };

  return (
    <Drawer
      open
      title={t(p ? "person.edit_title" : "person.add_title")}
      dirty={dirty}
      onClose={props.onClose}
      footer={
        <>
          <Button onClick={props.onClose}>{t("action.cancel")}</Button>
          <Button variant="primary" type="submit" form={formId} disabled={blocked || busy} reason={reason}>
            {t(p ? "setup.save" : "setup.add_person")}
          </Button>
        </>
      }
    >
      <form
        id={formId}
        ref={first}
        className="setup-form"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <Field
          id={`pn-${key}`}
          label={t("setup.full_name")}
          value={name}
          onChange={setName}
          required
          invalid={!!twin}
          hint={twin ? <span className={styles.problem}>{t("person.dup", { name: twin.name })}</span> : undefined}
        />
        {sided && (
          <CheckboxGroup panel className={styles.sides} legend={t("person.sides")} hint={t("person.sides_hint")}>
            {places.map((pl) => (
              <label key={pl.id} className="check-line">
                <input type="checkbox" checked={ticked.includes(pl.id)} onChange={() => toggle(pl.id)} />
                <span>{pl.name}</span>
              </label>
            ))}
          </CheckboxGroup>
        )}
        {kinds.map((kind) => {
          const values = reach[kind]?.length ? reach[kind] : [""];
          const set = (next: string[]) => setReach((now) => ({ ...now, [kind]: next }));
          return (
            <div key={kind} className={styles.reach}>
              {values.map((value, i) => (
                <div key={i} className={styles.reachRow}>
                  <Field
                    id={`pk-${kind}-${key}${i ? `-${i}` : ""}`}
                    label={i === 0 ? kindLabel(kind) : t("person.kind_n", { kind: kindLabel(kind), n: i + 1 })}
                    type={kind.toLocaleLowerCase() === "email" ? "email" : "text"}
                    value={value}
                    onChange={(v) => set(values.map((x, j) => (j === i ? v : x)))}
                  />
                  {i > 0 && (
                    <Button variant="quiet" size="sm" onClick={() => set(values.filter((_, j) => j !== i))}>
                      {t("person.remove_kind_n", { kind: kindLabel(kind).toLocaleLowerCase(), n: i + 1 })}
                    </Button>
                  )}
                </div>
              ))}
              <Button variant="quiet" size="sm" className={styles.addAnother} onClick={() => set([...values, ""])}>
                {t("person.add_another", { kind: kind.toLocaleLowerCase() })}
              </Button>
            </div>
          );
        })}
        {datesOn && (!p || memberships.isSuccess) && (
          <DatesEditor idPrefix={`pd-${key}`} dates={shownDates} onChange={(next) => setDates(next)} problem={dateProblem} />
        )}
        {/* The rest is asked after the name, where they belong and how to reach them; what the record already holds opens it. */}
        <details className="more-options" open={moreHeld || undefined} data-person-more="">
          <summary>{t("record.more_details")}</summary>
          <FirstNameField id={`pf-${key}`} label={t("setup.first_name")} fullName={name} value={firstName} onChange={setFirstName} hint={t("setup.first_name_hint")} />
          <NamesField id={`pa-${key}`} label={t("setup.aliases")} values={aliases} onChange={setAliases} hint={t("setup.aliases_hint")} />
          {onPersonal && <RelationField id={`pl-${key}`} label={t("setup.relation")} value={relation} onChange={setRelation} hint={t("setup.relation_hint")} />}
          {(!sided || onWork) && !justMe && !perSide && (
            <>
              <RoleField id={`pr-${key}`} label={t("setup.role")} value={role} onChange={setRole} hint={t("setup.role_hint")} used={roleOptions} />
              <OrgSelect id={`po-${key}`} label={t("setup.org")} value={org} onChange={setOrg} hint={t("setup.org_hint")} />
            </>
          )}
        </details>
        {problem && <NotSaved what={name.trim() || undefined} reason={problem} busy={busy} onRetry={() => void save()} />}
      </form>
    </Drawer>
  );
}
