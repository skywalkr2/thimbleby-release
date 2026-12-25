// A person's form, in a drawer from the right so the list or screen it was opened from stays in view (design 7.14). It adds a
// person or edits one, after setup as well as in it: their name, other names, the sides of the person's life they belong to
// (ticked from the list of sides), who they are to the person (on Personal) or their part and organization (on a side of work),
// and how to reach them (a box for each kind of contact detail the workspace offers, and "Add another" for a second email or
// phone). A role or an organization goes to the side of work that is ticked; with more than one ticked the form asks which.
// Both act at once with Undo. A name that is
// already on file is said while it is typed, with "That's them" and "Someone else with the same name", and any refusal is shown in the form, where the person is looking.
// `onSaved` hears the new or edited person's id, so a picker can select who was just added without leaving the screen.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useFormSave } from "../lib/form-save";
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
import { Select } from "../ui/Select";
import { OnFile, onFile, useThatsThem } from "./OnFile";
import { OrgSelect } from "./OrgSelect";
import { DatesEditor, dateLines, heldDates, readDates, type DateLine } from "./DatesEditor";
import { FirstNameField, NamesField, RelationField, RoleField, firstWordOf, rolesUsed } from "./PersonPickers";
import { FormField } from "../ui/FormField";
import { DateField } from "../ui/DateField";
import styles from "./PersonForm.module.css";
import { useWrite } from "../lib/write";
import { undone } from "../lib/undo-outcome";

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

export function PersonDrawer(props: {
  person?: S["PersonView"];
  /** The organization a new person starts with, when the form opens from that organization's page. */
  org?: string;
  /** The name typed so far when the form opens from a picker, if any. */
  onClose: () => void;
  onSaved?: (id: string, name: string) => void;
}) {
  const { t } = useWords();
  const write = useWrite();
  const { push } = useToasts();
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  // The person as the list holds them now, since who opened the form may still hand it the copy it was opened with.
  const p = props.person && ((people.data ?? []).find((x) => x.id === props.person!.id) ?? props.person);
  const key = p?.id ?? "new";
  const kinds = useContactKinds();
  const { justMe, personal, sides } = useSides();
  const filter = useSideFilter();
  const [name, setName] = useState(p?.name ?? "");
  // The first name is the first word of the full name until the person types another: null is "not changed".
  const [firstTyped, setFirstTyped] = useState<string | null>(null);
  // Sent as null when it is the first word (the page works that out), or what is held while the box was not touched.
  const firstSent = firstTyped === null ? p?.first_name || null : firstTyped.trim() && firstTyped.trim() !== firstWordOf(name) ? firstTyped.trim() : null;
  const firstShown = firstTyped ?? (p?.first_name || firstWordOf(name));
  const [role, setRole] = useState(p?.role ?? "");
  const [org, setOrg] = useState(p?.org ?? props.org ?? "");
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
  const heldSides = (p?.sides ?? []).filter((id) => places.some((pl) => pl.id === id));
  // Until the person ticks something the sides are the ones a new person starts with, which can still be on their way when the
  // form opens; an old one's are the ones their record names.
  const [picked, setPicked] = useState<string[] | null>(null);
  const starting = p ? heldSides : filter.choice !== "all" ? [filter.choice] : personal ? [personal] : [];
  const ticked = picked ?? starting;
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const first = useFirstField<HTMLFormElement>();

  const sided = !justMe && sides.length > 0;
  const onPersonal = !sided || (personal !== null && ticked.includes(personal)) || ticked.length === 0;
  // A person whose record names no side yet (not known) is shown both kinds of detail, so what the record holds is in the form.
  const unplaced = !!p && ticked.length === 0;
  // On two or more sides, a role and an organization belong to each side (edited in that side's section), never to the person.
  const perSide = !!p && heldSides.length >= 2;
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
  const read = dates && datesOn ? readDates(dates, t) : null;
  const datesChanged = read !== null && JSON.stringify(read.next) !== JSON.stringify(heldOnPersonal);
  // A role and an organization are for one side of work. When what is ticked leaves more than one, a typed one needs a side; when
  // the side that held them is unticked, what the boxes still show goes to the side that is ticked.
  const workTicked = sided ? sides.filter((s) => ticked.includes(s.project)) : [];
  const leftTheirSide = picked !== null && heldSides.length === 1 && !ticked.includes(heldSides[0]);
  const partTyped = !justMe && !perSide && workTicked.length > 0 && (role.trim() !== (p?.role ?? "") || org !== (p?.org ?? "") || (leftTheirSide && !!(role.trim() || org)));
  const [partPicked, setPartPicked] = useState("");
  const asksPartSide = partTyped && workTicked.length > 1;
  const partSide = workTicked.some((s) => s.project === partPicked) ? partPicked : "";
  const roleOptions = rolesUsed((people.data ?? []).filter((x) => x.id !== p?.id), sided ? ticked.filter((id) => id !== personal) : []);
  // Whether this is someone saved already is asked about someone new, a name that was changed, and an address or number they didn't have.
  const [elseThan, setElseThan] = useState("");
  const hadReach = Object.values(heldReach(p?.how_to_reach)).flat();
  const newReach = Object.values(heldReach(reach)).flat().filter((v) => !hadReach.includes(v));
  const twin = onFile(people.data ?? [], !p || name.trim() !== p.name.trim() ? name : "", newReach, p?.id);
  const twinKey = twin && [twin.person.id, twin.by, name.trim(), ...(twin.by === "address" ? newReach : [])].join(" ");
  const apart = !!twinKey && elseThan === twinKey;
  const thatsThem = useThatsThem();
  const sameSides = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x));
  const reachNow = heldReach(reach); // as it is sent: no blanks, and a kind left with none is left out
  const aliasesNow = aliases.map((a) => a.trim()).filter(Boolean);
  const firstDirty = firstTyped !== null && firstTyped.trim() !== (p?.first_name || firstWordOf(p ? p.name : name));
  const personDirty =
    name !== (p?.name ?? "") ||
    firstDirty ||
    role !== (p?.role ?? "") ||
    org !== (p?.org ?? props.org ?? "") ||
    relation !== (p?.relation ?? "") ||
    JSON.stringify(aliasesNow) !== JSON.stringify(p?.aliases ?? []) ||
    JSON.stringify(reachNow) !== JSON.stringify(heldReach(p?.how_to_reach)) ||
    (sided && picked !== null && !sameSides(ticked, p ? heldSides : []));
  const dirty = personDirty || datesChanged;
  const saved = () => {
    props.onSaved?.(p!.id, name.trim());
    props.onClose();
  };
  // An edit rests on what the form was opened on: only what differs from that is sent, a detail someone else changed meanwhile is
  // refused by the server and said, and one the person left alone shows what is saved now. The first name, the sides and the dates
  // follow the record until the person changes them, so they are compared as "not changed" (null) until then. Each kind of contact
  // detail is a detail of its own.
  const reachOf = (of: Record<string, string[]>) => Object.fromEntries(Object.entries(of).map(([kind, values]) => [`reach:${kind}`, values]));
  const held: { live: Record<string, unknown>; typed: Record<string, unknown> } = {
    live: {
      full_name: p?.name ?? "",
      first_name: null,
      aliases: p?.aliases ?? [],
      relation: p?.relation || null,
      role: p?.role || null,
      org: p?.org || null,
      sides: null,
      dates: null,
      ...reachOf(heldReach(p?.how_to_reach)),
    },
    typed: {
      full_name: name.trim(),
      first_name: firstDirty ? [firstSent] : null,
      aliases: aliasesNow,
      relation: relation.trim() || null,
      role: role.trim() || null,
      org: org || null,
      sides: sided && picked !== null && !sameSides(ticked, heldSides) ? ticked : null,
      // A date left half done is the person's own and is not any date saved, so it is told apart by its words.
      dates: !read ? null : read.bad >= 0 ? JSON.stringify(dates) : datesChanged ? read.next : null,
      ...reachOf(reachNow),
    },
  };
  const reachKinds = [...new Set([...Object.keys(held.live), ...Object.keys(held.typed), ...Object.keys(reachOf(reach))])].filter((field) => field.startsWith("reach:"));
  const form = useFormSave({
    kind: "person",
    id: key,
    version: p?.version ?? 1,
    live: held.live,
    typed: held.typed,
    take: (now) => {
      if (now.full_name !== undefined) setName(now.full_name as string);
      if ("aliases" in now) setAliases(now.aliases as string[]);
      if ("relation" in now) setRelation((now.relation as string | null) ?? "");
      if ("role" in now) setRole((now.role as string | null) ?? "");
      if ("org" in now) setOrg((now.org as string | null) ?? "");
      const kinds = Object.keys(now).filter((field) => field.startsWith("reach:"));
      if (kinds.length) setReach((was) => ({ ...was, ...Object.fromEntries(kinds.map((field) => [field.slice("reach:".length), (now[field] as string[] | undefined) ?? []])) }));
    },
    close: saved,
  });
  const working = busy || form.saving;
  const refused = p ? form.problem : problem;
  // A new person is asked the name (and, beside sides, where they belong); the rest is added on their page afterwards.
  const nameOnly = !p;
  const formId = `person-form-${key}`;
  const moreHeld = !!(p && (p.first_name || p.aliases.length > 0 || p.relation || (!perSide && (p.role || p.org))));
  // A new person is placed on a side; one whose record names none is never stopped from saving on that account.
  const needSide = sided && ticked.length === 0 && !(p && heldSides.length === 0);
  const needPartSide = asksPartSide && !partSide;
  const blocked = !name.trim() || (!!twin && !apart) || needSide || needPartSide;
  const reason = !name.trim() ? t("setup.name_missing") : twin && !apart ? t("person.dup_choose") : needSide ? t("person.side_missing") : t("person.part_side_missing");

  const toggle = (id: string) => setPicked(ticked.includes(id) ? ticked.filter((x) => x !== id) : [...ticked, id]);

  const typed = (): S["PersonIn"] => ({
    full_name: name.trim(),
    first_name: firstSent,
    aliases: aliasesNow,
    how_to_reach: reachNow,
    ...(onPersonal ? { relation: relation.trim() || null } : {}),
    ...(!justMe && !perSide && (!sided || onWork) ? { role: role.trim() || null, org: org || null } : {}),
    ...(sided && (!p || picked !== null) ? { sides: ticked } : {}),
    ...(asksPartSide ? { part_side: partSide } : {}),
    ...(apart ? { distinct: true } : {}),
  });
  // They are saved already: what was typed goes on their entry, and that entry is the one the form was asked for.
  const them = async (person: S["PersonView"]) => {
    if (busy) return;
    setBusy(true);
    // The side a new person starts on is not something the person said about them, so only a ticked one is added.
    const { sides: ticks, ...rest } = typed();
    const added = await thatsThem(person, { ...rest, full_name: person.name, ...(picked !== null ? { sides: ticks } : {}) });
    setBusy(false);
    if (!added) return;
    props.onSaved?.(person.id, person.name);
    props.onClose();
  };

  const save = async () => {
    if (blocked || busy || form.saving) return;
    if (p) {
      // A date left half done is said before anything is saved.
      setDateProblem(read && read.bad >= 0 ? read.bad : null);
      if (read && read.bad >= 0) return;
      const body = typed();
      const differs = (field: string) => JSON.stringify(held.typed[field] ?? null) !== JSON.stringify(form.base[field] ?? null);
      const patch: S["PersonPatch"] = Object.fromEntries(
        Object.entries(body).filter(([field, value]) =>
          field === "distinct" || field === "part_side"
            ? true
            : field === "how_to_reach"
              ? reachKinds.some(differs)
              : differs(field) || (leftTheirSide && (field === "role" || field === "org") && !!value),
        ),
      );
      if (read && datesOn && differs("dates")) patch.dates = read.next;
      if (!Object.keys(patch).length) return saved();
      await form.save(
        (version) => api.editPerson(p.id, { ...patch, read_version: version }),
        (done) => ({ message: t("toast.saved", { name: body.full_name }), undo: done.changeset ? () => api.undo(done.changeset!) : undefined }),
      );
      return;
    }
    setBusy(true);
    setProblem("");
    try {
      const body = typed();
      const created = await write(() => api.addPerson(body));
      push({ message: t("toast.added", { name: body.full_name }), undo: () => undone(write(() => api.removePerson(created.id))) });
      props.onSaved?.(created.id, body.full_name);
      props.onClose();
    } catch (err) {
      // The reason stays in the form, beside what was typed, rather than in a message behind it.
      setProblem(problemText(err, t));
      setBusy(false);
    }
  };

  const partSideField = asksPartSide && (
    <FormField id={`ps-${key}`} label={t("person.part_side")}>
      <Select id={`ps-${key}`} value={partSide} onChange={(e) => setPartPicked(e.target.value)}>
        <option value="">{t("person.part_side_pick")}</option>
        {workTicked.map((s) => (
          <option key={s.project} value={s.project}>
            {s.name}
          </option>
        ))}
      </Select>
    </FormField>
  );

  return (
    <Drawer
      open
      title={t(p ? "person.edit_title" : "person.add_title")}
      dirty={dirty}
      onClose={props.onClose}
      footer={
        <>
          <Button onClick={props.onClose}>{t("action.cancel")}</Button>
          <Button variant="primary" type="submit" form={formId} disabled={blocked || working} reason={working ? t("text.saving") : reason}>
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
        />
        {twin && !apart && (
          <OnFile found={twin} busy={busy} onThem={p ? undefined : () => void them(twin.person)} onElse={() => setElseThan(twinKey!)}>
            {p && twin.by === "name" && <p className="hint">{t("person.dup_edit")}</p>}
          </OnFile>
        )}
        {apart && <p className="hint">{twin?.by === "address" ? t("person.on_file.apart_shares", { name: twin.person.name }) : t("person.on_file.apart", { name: name.trim() })}</p>}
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
        {nameOnly && partSideField}
        {!nameOnly && kinds.map((kind) => {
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
        {!nameOnly && datesOn && memberships.isSuccess && (
          <DatesEditor idPrefix={`pd-${key}`} dates={shownDates} onChange={(next) => setDates(next)} problem={dateProblem} />
        )}
        {/* The rest is asked after the name, where they belong and how to reach them; what the record already holds opens it. */}
        {!nameOnly && (
        <details className="more-options" open={moreHeld || undefined} data-person-more="">
          <summary>{t("record.more_details")}</summary>
          <FirstNameField id={`pf-${key}`} label={t("setup.first_name")} value={firstShown} onChange={setFirstTyped} hint={t("setup.first_name_hint")} />
          <NamesField id={`pa-${key}`} label={t("setup.aliases")} values={aliases} onChange={setAliases} hint={t("setup.aliases_hint")} />
          {onPersonal && <RelationField id={`pl-${key}`} label={t("setup.relation")} value={relation} onChange={setRelation} hint={t("setup.relation_hint")} />}
          {(!sided || onWork) && !justMe && !perSide && (
            <>
              <RoleField id={`pr-${key}`} label={t("setup.role")} value={role} onChange={setRole} hint={t("setup.role_hint")} used={roleOptions} />
              <OrgSelect id={`po-${key}`} label={t("setup.org")} value={org} onChange={setOrg} hint={t("setup.org_hint")} />
              {partSideField}
            </>
          )}
        </details>
        )}
        {refused && <NotSaved what={name.trim() || undefined} reason={refused} busy={working} onRetry={() => void save()} />}
      </form>
    </Drawer>
  );
}
