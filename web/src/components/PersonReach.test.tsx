import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { person } from "../lib/records-fixtures";
import { Refuse, fakeApi, renderApp } from "../test-utils";
import { onFile } from "./OnFile";
import { PersonReach } from "./PersonReach";

// A number or a mailbox two people share (S-2416): asked about once, and saying it is somebody else's too saves it for both.

const HOME = "555 0100";
const ana = person("P-1", "Ana Person", { how_to_reach: { phone: [HOME] } });
const bo = person("P-2", "Bo Person");

test("a number somebody else has is asked about, and shared by two once the person says so", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET people": () => [ana, bo],
    "POST people/P-2": (body: unknown) => ((body as { distinct?: boolean }).distinct ? { ok: "P-2", changeset: "CS-1" } : new Refuse(409, "Ana Person has that already.", { "X-Cockpit-Needs": "on-file" })),
  });
  renderApp(<PersonReach person="P-2" name="Bo Person" kind="phone" held={{}} autoOpen />);
  await user.type(screen.getByRole("textbox"), HOME);
  await user.keyboard("{Enter}");
  const shares = await screen.findByRole("button", { name: "Someone else who shares it" });
  expect(calls.filter((c) => c.route === "POST people/P-2")).toHaveLength(1);
  await user.click(shares);
  await waitFor(() => expect(calls.filter((c) => c.route === "POST people/P-2").at(-1)?.body).toEqual({ reach_add: { phone: [HOME] }, distinct: true }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Someone else who shares it" })).toBeNull());
});

test("one that two people are known to share is nobody's, so a third is not asked whether they are one of them", () => {
  const two = [{ ...ana, not_same_as: ["P-2"] }, { ...bo, how_to_reach: { phone: [HOME] } }];
  expect(onFile(two, "Cy Person", [HOME])).toBeUndefined();
  expect(onFile([ana, bo], "Cy Person", [HOME])).toMatchObject({ by: "address", person: { id: "P-1" } });
  expect(onFile(two, "Ana Person", [HOME])).toMatchObject({ by: "name", person: { id: "P-1" } });
});
