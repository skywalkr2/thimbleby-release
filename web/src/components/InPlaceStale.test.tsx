import "@testing-library/jest-dom/vitest";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import type { S } from "../lib/api";
import { person } from "../lib/records-fixtures";
import { fakeApi, Refuse, renderApp } from "../test-utils";
import { EntryEditor } from "./EntryDetailsEditor";
import { ReassignForm } from "./ReassignAction";
import { RecordFactInPlace } from "./RecordFactInPlace";
import { ChangeTodoDue, ChangeTodoOwner } from "./TodoInPlace";

// A box opened in place saves against the version it opened on (S-1442): a change made somewhere else while it is open is refused and
// said, never written over, and what the person typed is kept.

const LOOK_AGAIN = "That changed since you last looked. It is up to date now, so look again and choose again.";
const PEOPLE = [person("P-1", "Quinn Sample"), person("P-3", "Sam Twin"), person("P-4", "Lee Third")];

/** The server: a save resting on a version before `moved` is refused. */
function server(moved: number) {
  const calls = fakeApi({
    "GET people": () => PEOPLE,
    "GET projects": () => [],
    "GET setup/business": () => ({ sides: [] }),
    "POST action-days/check": () => ({ status: "unclear", day: null }),
    "POST records/edit": (body) => ((body as S["RecordEdit"]).read_version < moved ? new Refuse(409, LOOK_AGAIN, { "X-Cockpit-Needs": "look-again" }) : { changeset: "CS-1" }),
  });
  return () => calls.filter((c) => c.route === "POST records/edit").map((c) => c.body as S["RecordEdit"]);
}

/** Shows `ui` for a value, and hands back the way a later read replaces it. */
function shown<T>(first: T, ui: (now: T) => React.ReactNode) {
  let put: (next: T) => void = () => {};
  function Holder() {
    const [now, setNow] = useState(first);
    put = setNow;
    return <>{ui(now)}</>;
  }
  renderApp(<Holder />);
  return (next: T) => act(() => put(next));
}

const team = (version: number, name: string): S["GenericRecordView"] => ({ kind: "team", id: "TEAM-1", version, fields: { id: "TEAM-1", name } }) as unknown as S["GenericRecordView"];
const nameField = { name: "name", type: "text", required: true, editable: true } as unknown as S["FieldView"];

test("a name changed elsewhere while its box is open is not written over: the box says what it says now, and Save again keeps yours", async () => {
  const user = userEvent.setup();
  const sent = server(5);
  const move = shown(team(4, "Harbor crew"), (record) => <RecordFactInPlace kind="team" record={record} field={nameField} label="Name" shown={String(record.fields.name)} people={[]} projects={[]} />);
  await user.click(screen.getByRole("button", { name: "Change Name" }));
  await user.type(screen.getByRole("textbox", { name: "Name" }), "s");
  move(team(5, "Dock crew"));
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("so nothing was saved. It now says: Dock crew.");
  expect(sent()).toEqual([{ kind: "team", id: "TEAM-1", read_version: 4, fields: { name: "Harbor crews" } }]);
  expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("Harbor crews");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent()).toHaveLength(2));
  expect(sent()[1].read_version).toBe(5);
});

test("a box opened and saved with nothing typed closes, and never puts the old value back over a newer one", async () => {
  const user = userEvent.setup();
  const sent = server(5);
  const move = shown(team(4, "Harbor crew"), (record) => <RecordFactInPlace kind="team" record={record} field={nameField} label="Name" shown={String(record.fields.name)} people={[]} projects={[]} />);
  await user.click(screen.getByRole("button", { name: "Change Name" }));
  move(team(5, "Dock crew"));
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(await screen.findByText("Dock crew")).toBeInTheDocument();
  expect(sent()).toEqual([]);
});

test("a to-do's owner or day changed elsewhere while its box is open is not written over, and the toast says so", async () => {
  const user = userEvent.setup();
  const sent = server(5);
  const todo = (version: number) => ({ id: "A-1", text: "Send the proof", version, due: "2026-11-04" });
  const move = shown(todo(4), (now) => (
    <>
      <ChangeTodoOwner todo={now} owners={[{ person: "P-1" }]} people={PEOPLE} />
      <ChangeTodoDue todo={now} />
    </>
  ));
  await user.click(screen.getByRole("button", { name: /^Change who does/ }));
  move(todo(5));
  await user.selectOptions(screen.getByRole("combobox"), "P-3");
  expect(await screen.findByText(/^This changed somewhere else while you had it open, so nothing was saved\./)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  expect(sent()).toEqual([{ kind: "action", id: "A-1", read_version: 4, fields: { owners: [{ person: "P-3" }] } }]);
  // The day's box, opened now and saved after another change, rests on the version it opened on.
  await user.click(screen.getByRole("button", { name: /^Change the day of/ }));
  move(todo(6));
  // Opened again, a box rests on what is shown now.
  await user.click(screen.getByRole("button", { name: /^Change who does/ }));
  await user.selectOptions(screen.getByRole("combobox"), "P-3");
  await waitFor(() => expect(sent()).toHaveLength(2));
  expect(sent()[1].read_version).toBe(6);
  fireEvent.change(screen.getByRole("textbox", { name: /^Change the day of/ }), { target: { value: "2026-11-12" } });
  await waitFor(() => expect(sent()).toHaveLength(3));
  expect(sent()[2]).toMatchObject({ read_version: 5, fields: { due: "2026-11-12" } });
});

test("an entry's editor sends only what the person changed, never an older place read before someone else moved it", async () => {
  const user = userEvent.setup();
  const sent = server(1);
  const entry = (version: number, where: string) => ({ kind: "event", id: "EVT-1", version, fields: { id: "EVT-1", title: "Review", start: "2026-11-11T10:00:00", end: "2026-11-11T11:00:00", where } }) as unknown as S["GenericRecordView"];
  const move = shown(entry(4, "Room 1"), (record) => <EntryEditor record={record} onClose={() => {}} />);
  const title = await screen.findByDisplayValue("Review");
  await user.type(title, "s");
  move(entry(5, "Room 2"));
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(sent()).toHaveLength(1));
  expect(sent()[0]).toMatchObject({ read_version: 4, fields: { title: "Reviews" } });
  expect(sent()[0].fields).not.toHaveProperty("where");
});

test("a person picked in Reassign before the part is asked whose part they take, and choosing it saves the pick (S-2051)", async () => {
  const user = userEvent.setup();
  const sent = server(0);
  renderApp(<ReassignForm action={{ id: "A-1", version: 4, owners: [{ person: "P-1", name: "Quinn Sample" }, { person: "P-4", name: "Lee Third" }] }} />);
  await user.selectOptions(await screen.findByRole("combobox", { name: "Reassign to" }), "P-3");
  const part = screen.getByRole("combobox", { name: "Whose part" });
  expect(part).toHaveAccessibleDescription("Whose part does Sam Twin take? Everyone else stays.");
  expect(screen.getByRole("combobox", { name: "Reassign to" })).toHaveValue("P-3");
  expect(sent()).toEqual([]);
  await user.selectOptions(part, "P-4");
  await waitFor(() => expect(sent()).toHaveLength(1));
  expect(sent()[0].fields).toEqual({ owners: [{ person: "P-1" }, { person: "P-3" }] });
});

test("a second owner picked right after the first, refused since the first moved the to-do on, says it was not saved (S-2052)", async () => {
  const user = userEvent.setup();
  let saved = 0;
  const calls = fakeApi({
    "POST records/edit": (body) => ((body as S["RecordEdit"]).read_version < 4 + saved ? new Refuse(409, LOOK_AGAIN, { "X-Cockpit-Needs": "look-again" }) : (saved++, { changeset: "CS-1" })),
  });
  // The page has not read the to-do again yet, so the second pick rests on the version the first one did.
  renderApp(<ChangeTodoOwner todo={{ id: "A-1", text: "Send the proof", version: 4 }} owners={[{ person: "P-1" }]} people={PEOPLE} />);
  const pick = async (who: string) => {
    await user.click(screen.getByRole("button", { name: /^Change who does/ }));
    await user.selectOptions(screen.getByRole("combobox"), who);
  };
  await pick("P-3");
  await screen.findByText(/Sam Twin/);
  await pick("P-4");
  expect(await screen.findByText(/^Your earlier change to this was saved, so this one wasn't\./)).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST records/edit")).toHaveLength(2);
});
