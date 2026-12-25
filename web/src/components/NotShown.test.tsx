import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { fakeApi, renderApp, type Routes } from "../test-utils";
import { NotShown } from "./NotShown";
import { OpenItems } from "./OpenItems";

// A list with one item the app can't read (S-2413): the rest is drawn, and the list says which one is missing, with a way to
// open it and, for a to-do or a question, to remove it with Undo.

const bad = { kind: "action", id: "A-9", title: "Send the form", can_remove: true };
const left = (items: unknown[], more: Routes = {}) => fakeApi({ "GET left-out?list=followups": () => items, ...more });

test("one item that couldn't be shown is said once, opens on its own page and is removed with Undo", async () => {
  const user = userEvent.setup();
  const calls = left([bad], { "POST actions/A-9/drop": () => ({ changeset: "CS-1", acts: [] }), "POST changesets/CS-1/undo": () => ({}) });
  renderApp(<NotShown list="followups" read={1} />);
  const said = (await screen.findByText("One item couldn't be shown. The rest of the list is here.")).closest("[data-not-shown]") as HTMLElement;
  expect(within(said).getByText("Send the form")).toBeInTheDocument();
  expect(within(said).getByRole("link", { name: "Open Send the form" })).toHaveAttribute("href", expect.stringContaining("records/action/A-9"));
  await user.click(within(said).getByRole("button", { name: "Remove Send the form" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST actions/A-9/drop")).toBe(true));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("a record that isn't a to-do or a question is only opened, and one with no readable words still has a name", async () => {
  left([{ kind: "person", id: "P-9", title: "", can_remove: false }, bad]);
  renderApp(<NotShown list="followups" read={1} />);
  expect(await screen.findByText("2 items couldn't be shown. The rest of the list is here.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open An item with no readable name" })).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: /^Remove/ })).toHaveLength(1);
});

test.each([["nothing left out", () => []], ["the answer not coming", () => Promise.reject(new Error("no"))]])("with %s nothing is drawn", async (_, answer) => {
  const calls = fakeApi({ "GET left-out?list=followups": answer as () => unknown });
  const { container } = renderApp(<NotShown list="followups" read={1} />);
  await waitFor(() => expect(calls.length).toBeGreaterThan(0));
  expect(container.querySelector("[data-not-shown]")).toBeNull();
});

test("To-dos and questions says it above its own rows", async () => {
  fakeApi({ "GET open-items": () => ({ actions: [], questions: [] }), "GET left-out?list=open-items": () => [bad] });
  renderApp(<OpenItems />);
  expect(await screen.findByText("One item couldn't be shown. The rest of the list is here.")).toBeInTheDocument();
});
