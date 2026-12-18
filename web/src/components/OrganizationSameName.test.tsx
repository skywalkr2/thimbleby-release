import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { org } from "../lib/records-fixtures";
import { Refuse, fakeApi, renderApp } from "../test-utils";
import { Organizations } from "./Organizations";

// A name another organization has is asked about, never refused: the person says whether this is a different one, and the answer
// is sent with the same save (design 5.1).

test("a name another organization has is asked about, and the answer 'a different one' saves it", async () => {
  const user = userEvent.setup();
  const asked = "Another organization is called Org one. Is this a different one?";
  let first = true;
  const calls = fakeApi({
    "GET organizations": () => [org("ORG-1", "Org one", 1)],
    "POST organizations": () => (first ? ((first = false), new Refuse(409, asked, { "X-Cockpit-Needs": "same-name" })) : { id: "ORG-2" }),
  });
  renderApp(<Organizations />);
  await user.click((await screen.findAllByRole("button", { name: "Add an organization" }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "Add an organization" });
  await user.type(within(dialog).getByLabelText("Organization name"), "Org one");
  await user.click(within(dialog).getByRole("button", { name: "Add an organization" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent(asked);
  expect(calls.filter((c) => c.route === "POST organizations").map((c) => c.body)).toEqual([{ name: "Org one", distinct: false }]);
  await user.click(within(dialog).getByRole("button", { name: "Yes, a different one" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST organizations")).toHaveLength(2));
  expect(calls.filter((c) => c.route === "POST organizations")[1].body).toEqual({ name: "Org one", distinct: true });
});
