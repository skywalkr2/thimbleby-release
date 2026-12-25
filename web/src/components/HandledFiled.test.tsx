import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, renderApp } from "../test-utils";
import { AssistantCloses } from "./HandledClosed";
import { HandledFiled } from "./HandledFiled";

const HOME = { project: "PRJ-1", name: "Home" };
const SHOP = { project: "PRJ-2", name: "The shop" };

function row(id: string, over: Partial<S["HandledFiledRow"]> = {}): S["HandledFiledRow"] {
  return { kind: "action", id, version: 3, title: `Item ${id}`, how: "filed", at: "2026-11-21T08:00:00Z", where: "The shop", side: "PRJ-2", others: [HOME], again: false, ...over };
}

test("each item that left the side question says where it went and who put it there, and That's wrong moves it (S-1290)", async () => {
  const user = userEvent.setup();
  const items = [row("ACT-1"), row("ACT-2", { how: "moved" }), row("FACT-3", { kind: "fact", how: "kept", where: "Home", side: "PRJ-1", others: [SHOP] })];
  const calls = fakeApi({
    "GET handled/filed": () => ({ page_rows: 25, items }),
    "POST filing/wrong-side": () => ({ count: 1, changeset: "CS-9", lesson: null }),
  });
  renderApp(<HandledFiled sideId={null} />);
  await user.click(await screen.findByText("Where things were filed: 3 items"));
  const list = screen.getByRole("list", { name: "Where things were filed" });
  expect(within(list).getByText(/filed it under The shop/)).toBeInTheDocument();
  expect(within(list).getByText(/You moved it to The shop/)).toBeInTheDocument();
  expect(within(list).getByText(/You kept it under Home/)).toBeInTheDocument();
  await user.click(within(list).getByRole("button", { name: "That's wrong: Item FACT-3" }));
  const where = within(list).getByRole("group", { name: "Where Item FACT-3 belongs" });
  await user.click(within(where).getByRole("button", { name: /The shop/ }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST filing/wrong-side")?.body).toMatchObject({ kind: "fact", id: "FACT-3", side: "PRJ-2", read_version: 3 }));
});

test("what an answer filed says whose it is, and That's wrong takes the answer back with Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET handled/filed": () => ({ page_rows: 25, items: [row("ACT-1", { how: "known", by: "people", word: "Wren Aldous", again: true }), row("ACT-2", { how: "known", by: "thread" })] }),
    "POST whose/wrong": () => ({ changeset: "CS-3" }),
    "POST changesets/CS-3/undo": () => ({ restored: [0], skipped: [], kept: [] }),
  });
  renderApp(<HandledFiled sideId={null} />);
  await user.click(await screen.findByText("Where things were filed: 2 items"));
  expect(screen.getByText(/Filed under The shop, where Wren Aldous is/)).toBeInTheDocument();
  expect(screen.getByText(/Filed under The shop with the rest of its conversation/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "That's wrong: Item ACT-1" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST whose/wrong")?.body).toEqual({ kind: "action", id: "ACT-1" }));
  expect(await screen.findByText(/It's asked again on Today/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-3/undo")).toBe(true));
});

test("nothing is drawn when nothing left the side question", async () => {
  const calls = fakeApi({ "GET handled/filed": () => ({ page_rows: 25, items: [] }) });
  renderApp(<HandledFiled sideId={null} />);
  await waitFor(() => expect(calls.some((c) => c.route === "GET handled/filed")).toBe(true));
  expect(screen.queryByText(/Where things were filed/)).toBeNull();
});

test("an item the assistant closed has That's wrong, which opens it again (S-1290)", async () => {
  const user = userEvent.setup();
  const close = { ref: "changeset:CS-4:1", kind: "assistant", how: "closed", title: "Send the invoice", when: "2026-11-21T08:00:00Z", why: "The invoice went out.", record: { kind: "action", id: "ACT-1" }, item: "action" };
  const calls = fakeApi({
    "GET silent-closes": () => ({ count: 1, closes: [close], measure: { days: 28, since: "2026-10-24T09:00:00Z", until: "2026-11-21T09:00:00Z", total: 1, silent: 1, by_person: 0, approved: 0, rate: 1, kinds: [] } }),
    "POST changesets/CS-4/undo": () => ({ restored: [1], skipped: [], kept: [] }),
  });
  renderApp(<AssistantCloses />);
  await user.click(await screen.findByRole("button", { name: "That's wrong: Send the invoice" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST changesets/CS-4/undo")?.body).toEqual({ ops: [1] }));
  expect(await screen.findByText(/Send the invoice is open again\./)).toBeInTheDocument();
});
