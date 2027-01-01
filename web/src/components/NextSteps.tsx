// The obvious next step from what came in, as one click (design 6.7, 6.9): "Add a new person" beside the list on a "Who is
// this?" question, and the three choices on a project the assistant found that the workspace doesn't have. Each acts at
// once and says what it did with an Undo.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { problemText } from "../lib/problem";
import { projectChoices } from "../lib/project-choices";
import { OnFile, onFile, saysOnFile, useThatsThem } from "./OnFile";
import { placeOptions } from "./PlaceOptions";
import { RoleField, rolesUsed } from "./PersonPickers";
import { useRowKeys } from "../lib/keys";
import { useSides } from "../lib/sides";
import { useToasts } from "../lib/toasts";
import { useWords } from "../lib/wording";
import { RowMenu } from "./RowMenu";
import { Skeleton } from "../ui/Skeleton";
import { Pill } from "../ui/Pill";
import { Button } from "../ui/Button";
import { CheckboxGroup } from "../ui/CheckboxGroup";
import { PickOrType } from "../ui/PickOrType";
import { Select } from "../ui/Select";
import { FormField } from "../ui/FormField";
import { Actions } from "../ui/Actions";
import { Item } from "../ui/ItemList";
import { settled, undoInOrder, undone } from "../lib/undo-outcome";
/** The sides someone can be known from: Personal and each side of work. Nobody is asked while there is only one. */
export function useSidePlaces(): Array<{ id: string; name: string }> {
  const { t } = useWords();
  const { personal, sides } = useSides();
  const places = [...(personal ? [{ id: personal, name: t("sides.filter.personal") }] : []), ...sides.map((s) => ({ id: s.project, name: s.name }))];
  return places.length > 1 ? places : [];
}

/** What the "New person" form of a question starts with: the name as written and what the input says about them. */
const prefill = (question: string) => ({ queryKey: ["new-person", question], queryFn: () => api.newPersonForm(question) });

/** Adds who a "Who is this?" question names and answers it with them, as one step with one Undo. `onRefused` hears why it couldn't,
 * with whether they are on file already; without it the refusal is said as a toast. */
function useAddAsked(question: string) {
  const { t } = useWords();
  const act = useAct();
  const places = useSidePlaces();
  return (body: S["NewPersonIn"], onRefused?: (err: unknown) => void) => {
    const on = (body.sides ?? []).map((id) => places.find((p) => p.id === id)?.name).filter((n) => n !== undefined);
    return act(
      () => api.addNewPerson(question, body),
      (made) => ({
        message: on.length > 0 ? t("toast.person_added_on", { name: made.name, side: on.join(", ") }) : t("toast.person_added", { name: made.name }),
        // What was last goes back first: their side with what it filed, then the answer in every message it settled, then the changes
        // that added the person, newest first. The person stays when the answer can't go back: the work it was given to names them.
        undo: async () => {
          const placed = made.placed;
          if (placed) {
            const off = await settled(() => api.undo(placed));
            if (off.undo !== "done") return off;
          }
          const answer = await settled(() => undone(api.answerUndo(question)));
          return answer.undo === "done" ? undoInOrder(made.undo.map((change) => () => api.undo(change))) : answer;
        },
      }),
      onRefused,
      { once: `answer:${question}`, settle: true },
    );
  };
}

/** One press that adds who a question names with what the input gave about them, on the side picked. When someone on file already
 * has the name or the address, nobody is added: `onKnown` opens the form, which asks. */
export function useAddNamed(question: string, onKnown: () => void) {
  const client = useQueryClient();
  const add = useAddAsked(question);
  const { push } = useToasts();
  const { t } = useWords();
  return async (sides: string[]) => {
    let start: S["NewPersonPrefillView"];
    let people: S["PersonView"][];
    try {
      [start, people] = await Promise.all([client.fetchQuery(prefill(question)), client.ensureQueryData({ queryKey: ["people"], queryFn: api.people })]);
    } catch (err) {
      push({ message: problemText(err, t), tone: "warn" });
      return;
    }
    if (onFile(people, start.full_name, [start.contact_value])) return onKnown();
    const body: S["NewPersonIn"] = {
      full_name: start.full_name,
      first_name: start.first_name || null,
      org: start.org || null,
      role: start.role || null,
      contact_kind: start.contact_value ? start.contact_kind : null,
      contact_value: start.contact_value || null,
      ...(sides.length > 0 ? { sides } : {}),
    };
    await add(body, (err) => (saysOnFile(err) ? onKnown() : push({ message: problemText(err, t), tone: "warn" })));
  };
}

/** The form that answers a "Who is this?" question with a new person. It starts from the name as written and whatever the
 * input says about them, and the cursor is in its first field. `onThem` hears who it is when they turn out to be saved already;
 * `known` opens it asking just that. `sides` are the ones picked before it opened. */
export function NewPersonForm(props: { question: string; sides?: string[]; known?: boolean; onClose: () => void; onThem: (person: { id: string; name: string }) => void }) {
  const { t } = useWords();
  const form = useQuery(prefill(props.question));
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  if (form.isPending || people.isPending) return <Skeleton rows={1} />;
  if (form.isError || !form.data) return <p className="hint">{t("newperson.load_failed")}</p>;
  return <NewPersonFields {...props} start={form.data} />;
}

function NewPersonFields(props: { question: string; start: S["NewPersonPrefillView"]; sides?: string[]; known?: boolean; onClose: () => void; onThem: (person: { id: string; name: string }) => void }) {
  const { t } = useWords();
  const add = useAddAsked(props.question);
  const ids = useId();
  const orgs = useQuery({ queryKey: ["organizations"], queryFn: api.organizations });
  const start = props.start;
  const places = useSidePlaces();
  const first = useRef<HTMLInputElement>(null);
  const [fullName, setFullName] = useState(start.full_name);
  const [firstName, setFirstName] = useState(start.first_name);
  const [org, setOrg] = useState(start.org);
  const [role, setRole] = useState(start.role);
  const [kind, setKind] = useState(start.contact_kind || start.contact_kinds[0] || "");
  const [value, setValue] = useState(start.contact_value);
  const [on, setOn] = useState<string[]>(props.sides ?? []);
  const [busy, setBusy] = useState(false);
  useEffect(() => first.current?.focus(), []);

  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  // Pressing Add for someone who is saved already asks first; a change to the form asks again.
  const typed = `${fullName}\n${value}`;
  const [asking, setAsking] = useState(props.known ? typed : "");
  const [problem, setProblem] = useState("");
  const thatsThem = useThatsThem();
  const match = onFile(people.data ?? [], fullName, [value]);
  const found = asking === typed ? match : undefined;
  const them = async (person: S["PersonView"]) => {
    setBusy(true);
    const added = !value.trim() || (await thatsThem(person, { full_name: fullName.trim(), aliases: [], how_to_reach: { [kind]: [value.trim()] } }));
    setBusy(false);
    if (added) props.onThem(person);
  };

  const submit = async (distinct = false) => {
    if (!fullName.trim() || busy) return;
    if (match && !distinct) return setAsking(typed);
    setBusy(true);
    setProblem("");
    const body: S["NewPersonIn"] = {
      full_name: fullName,
      first_name: firstName.trim() || null,
      org: org.trim() || null,
      role: role.trim() || null,
      contact_kind: value.trim() ? kind : null,
      contact_value: value.trim() || null,
      ...(on.length > 0 ? { sides: on } : {}),
      ...(distinct ? { distinct } : {}),
    };
    const done = await add(body, (err) => {
      if (saysOnFile(err)) void people.refetch().then(() => setAsking(typed));
      else setProblem(problemText(err, t));
    });
    setBusy(false);
    if (done) props.onClose();
  };

  return (
    <form
      className="answer-form new-person"
      aria-label={t("newperson.title")}
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") props.onClose();
      }}
    >
      <FormField id={`${ids}-name`} label={t("newperson.full_name")}>
        <input id={`${ids}-name`} ref={first} type="text" autoComplete="off" value={fullName} onChange={(e) => setFullName(e.target.value)} />
      </FormField>
      <FormField id={`${ids}-first`} label={t("newperson.first_name")} hint={t("newperson.first_name_hint")}>
        <input id={`${ids}-first`} type="text" autoComplete="off" aria-describedby={`${ids}-first-hint`} value={firstName} onChange={(e) => setFirstName(e.target.value)} />
      </FormField>
      {places.length > 0 && (
        <CheckboxGroup panel legend={t("person.sides")} hint={t("newperson.sides_hint")}>
          {places.map((p) => (
            <label key={p.id} className="check-line">
              <input type="checkbox" checked={on.includes(p.id)} onChange={() => setOn((now) => (now.includes(p.id) ? now.filter((x) => x !== p.id) : [...now, p.id]))} />
              <span>{p.name}</span>
            </label>
          ))}
        </CheckboxGroup>
      )}
      <FormField id={`${ids}-org`} label={t("newperson.org")} hint={t("newperson.org_hint")}>
        <PickOrType id={`${ids}-org`} value={org} onChange={setOrg} choices={(orgs.data ?? []).map((o) => o.name)} aria-describedby={`${ids}-org-hint`} />
      </FormField>
      <RoleField id={`${ids}-role`} label={t("newperson.role")} hint={t("newperson.role_hint")} value={role} onChange={setRole} used={rolesUsed(people.data ?? [], on)} />
      <FormField id={`${ids}-kind`} label={t("newperson.kind")}>
        <Select id={`${ids}-kind`} value={kind} onChange={(e) => setKind(e.target.value)}>
          {start.contact_kinds.map((k) => (
            <option key={k} value={k}>
              {k}
            </option>
          ))}
        </Select>
      </FormField>
      <FormField id={`${ids}-value`} label={t("newperson.value")}>
        <input id={`${ids}-value`} type="text" autoComplete="off" value={value} onChange={(e) => setValue(e.target.value)} />
      </FormField>
      {found && <OnFile found={found} busy={busy} onThem={() => void them(found.person)} onElse={() => void submit(true)} />}
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
      <Actions align="end">
        <Button variant="quiet" onClick={props.onClose}>
          {t("action.cancel")}
        </Button>
        <Button variant="primary" type="submit" disabled={!fullName.trim() || busy || !!found}>
          {t("newperson.add")}
        </Button>
      </Actions>
    </form>
  );
}

/** How many projects whose names look like the held one are offered by name in its menu. */
const LIKELY_OFFERED = 3;
const MIN_WORD = 4;

/** Whether two names share a word of at least a few letters, ignoring case. */
function sharesWord(a: string, b: string): boolean {
  const words = (text: string) => new Set(text.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter((w) => w.length >= MIN_WORD));
  const mine = words(a);
  return [...words(b)].some((w) => mine.has(w));
}

/** A project the assistant found, held for the person: Add, "It's part of" a project picked from the list, or "Not a
 * project". Add is the row's one primary action; the other two are in its menu. */
export function ProjectProposalRow(props: { op: S["OpView"]; changeset: string }) {
  const { t } = useWords();
  const act = useAct();
  const ids = useId();
  const { op } = props;
  const name = op.meta.name ?? op.title;
  const ref = useRef<HTMLLIElement>(null);
  const [choosing, setChoosing] = useState(false);
  const [into, setInto] = useState("");
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const choices = projectChoices(projects.data ?? [], (parent, child) => t("handin.project.path", { parent, name: child }));
  // Projects whose names share a word with the held one are offered by name, so filing it there is one click.
  const likely = choices.filter((c) => sharesWord(String(name), projects.data?.find((p) => p.id === c.id)?.name ?? "")).slice(0, LIKELY_OFFERED);
  const close = () => {
    setChoosing(false);
    setInto("");
    ref.current?.focus();
  };

  // The sides it could go on, when what is known of it says more than one: picking one is the yes.
  const which = op.held?.ask === "project_side" ? (op.held.choices ?? []) : [];
  const add = (side?: S["HeldChoice"]) =>
    act(
      () => api.release(props.changeset, op.index, undefined, undefined, undefined, side?.id),
      () => ({
        message: side ? t("queue.held.done.project_side", { what: String(name), side: side.name }) : t("toast.project_added", { name }),
        undo: () => api.undo(props.changeset, [op.index]),
      }),
      undefined,
      { once: `held:${props.changeset}:${op.index}`, settle: true },
    );
  const fileUnder = async (project: string) => {
    const target = choices.find((c) => c.id === project)?.label ?? "";
    return act(
      () => api.projectPartOf(props.changeset, op.index, project),
      (made) => ({ message: t("toast.project_filed", { name, project: target }), undo: () => api.undo(made.changeset) }),
    );
  };
  const partOf = async () => {
    if (!into) return;
    if (await fileUnder(into)) close();
  };
  const notOne = () =>
    act(
      () => api.notAProject(props.changeset, op.index),
      (made) => ({ message: t("toast.not_a_project", { name }), undo: () => api.undo(made.changeset) }),
    );

  useRowKeys(ref, { primary: which.length > 0 ? () => undefined : () => void add() });
  return (
    <Item row ref={ref}>
      <div>
        <div className="what">
          {t("project_item.what")}
          <Pill tone="warn" className="pill-gap">{t("op.status.held")}</Pill>
        </div>
        <div className="title">{which.length > 0 ? t("queue.held.q.project_side", { item: String(name) }) : t("project_item.ask", { name })}</div>
        <div className="meta" data-effect="">
          {t("queue.held.yes", { effect: which.length > 0 ? t("queue.held.will.project_side", { item: String(name) }) : t(op.meta.side_name == null ? "project_item.will" : op.meta.side_name ? "project_item.will.on" : "project_item.will.no_side", { name, side: op.meta.side_name ?? "" }) })}
        </div>
        {op.meta.note && <div className="hint">{op.meta.note}</div>}
        {op.evidence && (
          <div className="because">
            {t("op.because")} <q>{op.evidence.quote}</q>
          </div>
        )}
      </div>
      <Actions>
        {which.length > 0 ? (
          which.map((side) => (
            <Button key={side.id} onClick={() => void add(side)}>
              {t("queue.held.a.project_side", { side: side.name })}
            </Button>
          ))
        ) : (
          <Button variant="primary" onClick={() => void add()}>
            {t("project_item.add")}
          </Button>
        )}
        <RowMenu
          label={name}
          actions={[
            ...likely.map((c) => ({ id: `part-of-${c.id}`, label: t("project_item.part_of_named", { project: c.label }), run: () => void fileUnder(c.id) })),
            { id: "part-of", label: t("project_item.part_of"), run: () => setChoosing(true) },
            { id: "not-a-project", label: t("project_item.not_a_project"), run: () => void notOne() },
          ]}
        />
      </Actions>
      {choosing && (
        <form
          className="answer-form"
          onSubmit={(e) => {
            e.preventDefault();
            void partOf();
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") close();
          }}
        >
          <label className="hint" htmlFor={`${ids}-into`}>
            {t("project_item.part_of_label", { name })}
          </label>
          <Select id={`${ids}-into`} autoFocus value={into} onChange={(e) => setInto(e.target.value)}>
            <option value="">{t("project_item.choose")}</option>
            {placeOptions(projects.data ?? [], t, true)}
          </Select>
          <Actions align="end">
            <Button variant="quiet" onClick={close}>
              {t("action.cancel")}
            </Button>
            <Button variant="primary" type="submit" disabled={!into}>
              {t("project_item.part_of_go")}
            </Button>
          </Actions>
        </form>
      )}
    </Item>
  );
}
