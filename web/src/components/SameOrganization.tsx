// "Join with another company …" (design 6.11, 7.13): a company that stands in the list twice becomes one entry. The person picks
// its other entry, reads what moves and what is lost, and one press joins them with one Undo. The entry picked is the one that
// stays, unless they say to keep this one; one that is their own business or job always stays.
import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Heading } from "react-aria-components";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { listOf } from "../lib/briefing-words";
import { problemText } from "../lib/problem";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { FormField } from "../ui/FormField";
import { ItemList } from "../ui/ItemList";
import { Select } from "../ui/Select";
import { Skeleton } from "../ui/Skeleton";
import { DialogFooter, ModalPanel } from "./ModalPanel";

type Preview = S["SameOrganizationPreview"];
type Entry = Pick<S["OrganizationView"], "id" | "name" | "addresses">;

/** What joining does, before anything changes. `called` names an entry so that two of one name are told apart. */
function PreviewLines(props: { seen: Preview; called: (id: string, name: string) => string }) {
  const { t, tn } = useWords();
  const { seen } = props;
  const name = props.called(seen.stays, seen.stays_name);
  const [people, todos, questions] = [seen.people ?? 0, seen.todos ?? 0, seen.questions ?? 0];
  const what = listOf([
    ...(people ? [tn("orgs.people", people)] : []),
    ...(todos ? [tn("person.same.moves.action", todos)] : []),
    ...(questions ? [tn("person.same.moves.question", questions)] : []),
  ]);
  return (
    <>
      <p data-same-moves="">{what ? tn("orgs.same.moves", people + todos + questions, { what, name }) : t("orgs.same.moves.none", { name, other: props.called(seen.goes, seen.goes_name) })}</p>
      <ItemList>
        {(seen.names ?? []).length > 0 && <li>{t("person.same.names", { name, names: listOf(seen.names ?? []) })}</li>}
        {seen.lost_notes && <li data-same-lost="">{t("orgs.same.lost_notes", { name, lost: seen.lost_notes })}</li>}
        {(seen.approved ?? 0) > 0 && <li>{tn("person.same.approved", seen.approved ?? 0)}</li>}
      </ItemList>
    </>
  );
}

export function SameOrganizationDialog(props: { org: S["OrganizationView"]; onClose: () => void }) {
  const { t } = useWords();
  const act = useAct();
  const titleId = useId();
  const fieldId = useId();
  const { org } = props;
  const choices = useQuery({ queryKey: ["same-organization", org.id], queryFn: () => api.sameOrganizationChoices(org.id), retry: false });
  const orgs = useQuery({ queryKey: ["organizations"], queryFn: api.organizations });
  const [picked, setPicked] = useState("");
  const [swapped, setSwapped] = useState(false);
  const [busy, setBusy] = useState(false);
  const own = (id: string) => !!(orgs.data ?? [org]).find((o) => o.id === id)?.side;
  // The person's own business or job is the one that stays, so there is nothing to choose between.
  const fixed = own(org.id) || own(picked);
  const keepThis = own(org.id) || (swapped && !own(picked));
  const [stays, goes] = keepThis ? [org.id, picked] : [picked, org.id];
  const preview = useQuery({ queryKey: ["same-organization-preview", stays, goes], queryFn: () => api.sameOrganizationPreview(stays, goes), enabled: !!picked, staleTime: 0, retry: false });
  const seen = preview.data;

  const entries: Entry[] = [org, ...(choices.data ?? [])];
  const called = (id: string, name: string) => {
    const twice = entries.filter((o) => o.name.toLocaleLowerCase() === name.toLocaleLowerCase()).length > 1;
    const address = entries.find((o) => o.id === id)?.addresses?.[0];
    return twice && address ? t("orgs.same.called", { name, address }) : name;
  };
  const them = choices.data?.find((o) => o.id === picked);
  const other = keepThis ? them : org;

  const join = async () => {
    if (!seen || busy) return;
    setBusy(true);
    const done = await act(
      () => api.joinSameOrganization({ stays: seen.stays, goes: seen.goes, stays_version: seen.stays_version, goes_version: seen.goes_version }),
      (made) => ({ message: t("person.same.done", { name: made.name }), undo: () => api.undo(made.changeset) }),
    );
    setBusy(false);
    if (!done) return void preview.refetch();
    props.onClose();
  };

  return (
    <ModalPanel titleId={titleId} onClose={props.onClose}>
      <Heading slot="title" id={titleId} level={2}>
        {t("orgs.same.title", { name: called(org.id, org.name) })}
      </Heading>
      {choices.isPending ? (
        <Skeleton rows={1} />
      ) : choices.isError ? (
        <p className="problem-note" role="alert">
          {problemText(choices.error, t)}
        </p>
      ) : (
        <FormField id={fieldId} label={t("orgs.same.pick")}>
          <Select id={fieldId} value={picked} autoFocus onChange={(e) => setPicked(e.target.value)}>
            <option value="">{t("orgs.same.choose")}</option>
            {choices.data.map((o) => (
              <option key={o.id} value={o.id}>
                {called(o.id, o.name)}
              </option>
            ))}
          </Select>
        </FormField>
      )}
      {picked && preview.isPending && <Skeleton rows={2} />}
      {picked && preview.isError && (
        <p className="problem-note" role="alert">
          {problemText(preview.error, t)}
        </p>
      )}
      {seen?.problem && (
        <p className="problem-note" role="alert">
          {seen.problem}
        </p>
      )}
      {seen && !seen.problem && <PreviewLines seen={seen} called={called} />}
      {them && other && !fixed && (
        <p>
          <Button variant="quiet" size="sm" disabled={busy} onClick={() => setSwapped((was) => !was)}>
            {t("orgs.same.keep", { name: called(other.id, other.name) })}
          </Button>
        </p>
      )}
      <DialogFooter>
        <Button onClick={props.onClose}>{t("action.cancel")}</Button>
        <Button variant="primary" disabled={!seen || !!seen.problem || busy || preview.isFetching} reason={picked ? undefined : t("orgs.same.pick_first")} onClick={() => void join()}>
          {seen ? t("orgs.same.go_as", { name: seen.stays_name }) : t("orgs.same.go")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  );
}
