// A second, different change made while the first is still on its way (S-2057): it goes out after the first and is saved or refused with a
// word, and a refusal caused by the person's own first change never says it was made somewhere else.
import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, test } from "vitest";
import type { S } from "../lib/api";
import { useKnowledgeActs } from "../lib/knowledge-acts";
import { person } from "../lib/records-fixtures";
import { fakeApi, Refuse, renderApp } from "../test-utils";
import { ChangeTodoOwner } from "./TodoInPlace";

const OWN = "Your earlier change to this was saved, so this one wasn't.";
const refused = () => new Refuse(409, "That changed since you last looked. It is up to date now, so look again and choose again.", { "X-Cockpit-Needs": "look-again" });
const toasts = () => within(screen.getByRole("region", { name: "Notifications" }));

/** The server: the first save waits until it is let go, and every later one of the same field, resting on what was read before it, is refused. */
function slow(route: string) {
  let release = () => {};
  const first = new Promise<void>((resolve) => (release = resolve));
  let n = 0;
  const calls = fakeApi({
    "GET people": () => [person("P-1", "Quinn Sample"), person("P-3", "Sam Twin"), person("P-4", "Lee Third")],
    "POST action-days/check": () => ({ status: "unclear", day: null }),
    [route]: async () => {
      if (++n > 1) return refused();
      await first;
      return { changeset: "CS-1" };
    },
  });
  return { release: () => release(), bodies: () => calls.filter((c) => c.route === route).map((c) => c.body as S["RecordEdit"]) };
}

const PEOPLE = [{ id: "P-1", name: "Quinn Sample" }, { id: "P-3", name: "Sam Twin" }, { id: "P-4", name: "Lee Third" }];

test("a different owner picked while the first pick is still being saved is sent after it, and its refusal says the person's own change came first", async () => {
  const user = userEvent.setup();
  const server = slow("POST records/edit");
  renderApp(<ChangeTodoOwner todo={{ id: "A-1", version: 3, text: "Send it" }} owners={[{ person: "P-1" }]} people={PEOPLE} />);
  for (const name of ["Sam Twin", "Lee Third"]) {
    await user.click(screen.getByRole("button", { name: /Change who does/ }));
    await user.selectOptions(await screen.findByRole("combobox"), name);
  }
  // One at a time: the second waits for the first one's answer.
  expect(server.bodies().map((b) => b.fields.owners)).toEqual([[{ person: "P-3" }]]);
  server.release();
  await waitFor(() => expect(server.bodies()).toHaveLength(2));
  expect(server.bodies()[1].fields.owners).toEqual([{ person: "P-4" }]);
  expect(await toasts().findByText(`${OWN} What it says now is shown: change it again if you still want to.`)).toBeInTheDocument();
  expect(screen.queryByText(/somewhere else/)).toBeNull();
  // The same call would only be refused again.
  expect(toasts().queryByRole("button", { name: "Try again" })).toBeNull();
});

test("the same owner picked twice while the first is out is one save, with nothing said of a second", async () => {
  const user = userEvent.setup();
  const server = slow("POST records/edit");
  renderApp(<ChangeTodoOwner todo={{ id: "A-1", version: 3, text: "Send it" }} owners={[{ person: "P-1" }]} people={PEOPLE} />);
  for (let press = 0; press < 2; press++) {
    await user.click(screen.getByRole("button", { name: /Change who does/ }));
    await user.selectOptions(await screen.findByRole("combobox"), "Sam Twin");
  }
  server.release();
  expect(await toasts().findByText(/Sam Twin/)).toBeInTheDocument();
  expect(server.bodies()).toHaveLength(1);
  expect(screen.queryByText(new RegExp(OWN.slice(0, 20)))).toBeNull();
});

test("a second act on a learned entry pressed while the first is out is refused with a word, not dropped", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "POST knowledge/KN-1/retire": async () => (await new Promise((r) => setTimeout(r, 30)), { changeset: "CS-1" }),
    "POST knowledge/KN-1/wrong": refused,
  });
  function Entry() {
    const acts = useKnowledgeActs();
    const [item] = useState({ id: "KN-1", version: 2 } as Parameters<typeof acts.retire>[0]);
    return (
      <>
        <button onClick={() => void acts.retire(item)}>Stop using</button>
        <button onClick={() => void acts.wrong(item)}>Wrong</button>
      </>
    );
  }
  renderApp(<Entry />);
  await user.click(screen.getByRole("button", { name: "Stop using" }));
  await user.click(screen.getByRole("button", { name: "Wrong" }));
  expect(await toasts().findByText(new RegExp(OWN))).toBeInTheDocument();
  expect(calls.map((c) => c.route)).toEqual(["POST knowledge/KN-1/retire", "POST knowledge/KN-1/wrong"]);
});
