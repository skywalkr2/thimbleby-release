import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { project } from "../lib/records-fixtures";
import { fakeApi, renderApp } from "../test-utils";
import { Notes } from "./Notes";

// A list of the notes that were filed (design 5.3, 7.15): newest first, each a link to its page, with the day and where.

const note = (id: string, text: string, over: Partial<S["NoteView"]> = {}): S["NoteView"] => ({ id, text, project: null, project_name: null, side_name: null, created_at: "2026-10-20T09:00:00Z", trust: "trusted", ...over });

const served = (notes: S["NoteView"][], more: Parameters<typeof fakeApi>[0] = {}) =>
  fakeApi({
    "GET notes": () => notes,
    "GET people": () => [{ id: "PER-1", name: "Robin Sample", status: "active" }],
    "GET projects": () => [project("PRJ-1", "Harbor")],
    "GET setup/business": () => ({ business: false, name: "", personal: "PRJ-1", sides: [], chosen: "personal" }),
    ...more,
  });

test("each note is one row whose first line opens its page, with the day it was filed and where", async () => {
  served([note("N-2", "Call the printer\nAbout the proof", { project: "PRJ-1", project_name: "Harbor" }), note("N-1", "Order paper", { created_at: "2026-10-18T09:00:00Z" })]);
  renderApp(<Notes />);
  const list = await screen.findByRole("list", { name: "Notes" });
  const rows = within(list).getAllByRole("listitem");
  expect(rows).toHaveLength(2);
  const first = within(rows[0]).getByRole("link", { name: "Call the printer" });
  expect(first.getAttribute("href")).toMatch(/#records\/note\/N-2$/);
  expect(rows[0]).toHaveTextContent("Harbor");
  expect(rows[0]).toHaveTextContent("Filed");
  expect(screen.getByText("2 notes")).toBeInTheDocument();
});

test("the person's own notes are told from what the assistant kept, in the line under the title and on each row", async () => {
  served([note("N-2", "The lift is out until Friday", { trust: "untrusted" }), note("N-1", "Order paper")]);
  renderApp(<Notes />);
  const rows = within(await screen.findByRole("list", { name: "Notes" })).getAllByRole("listitem");
  expect(rows[0]).toHaveTextContent("Kept by Helper · Filed");
  expect(rows[1]).toHaveTextContent("From you · Filed");
  expect(screen.getByText("What you wrote down and what Helper kept from what came in, newest first.")).toBeInTheDocument();
  expect(screen.queryByText(/you have asked/)).toBeNull();
});

test("a note from outside content says so", async () => {
  served([note("N-1", "A forwarded line", { trust: "untrusted" })]);
  renderApp(<Notes />);
  expect(await screen.findByText("From outside")).toBeInTheDocument();
});

test("a note kept from words the person pasted says Pasted, and one from mail they sent carries no mark (S-2825)", async () => {
  served([note("N-1", "A pasted line", { trust: "untrusted", words: "pasted" }), note("N-2", "What I wrote to the printer", { trust: "untrusted", words: "own" })]);
  renderApp(<Notes />);
  expect(await screen.findByText("Pasted")).toBeInTheDocument();
  expect(screen.queryByText("From outside")).toBeNull();
});

test("with no notes it says how one is made, in one line", async () => {
  served([]);
  renderApp(<Notes />);
  const card = (await screen.findByText("No notes yet. Notes you write, and what Helper keeps from what comes in, show up here.")).closest("[data-empty]") as HTMLElement;
  // The one empty-state card every page uses: the page's own surface, not bare text on the page (U6-13).
  expect(card.className).toMatch(/card/);
  expect(card.querySelector("[data-brand-mark]")).not.toBeNull();
});

test("a note the assistant wrote from a data dump reads as words: a record by its name, no code, no ISO date", async () => {
  const dump = ["[", "{", '  "ask_whether_the_date_should_change": "Robin Sample (PER-1)",', "}", "]", "The headcount moved to 2026-11-09 for ACT-6.", "(none)"].join("\n");
  served([note("N-3", dump, { trust: "untrusted" }), note("N-4", '{"kind": "action", "id": "ACT-6"}', { trust: "untrusted" })], { "GET record-pages/ACT-6?kind=action": () => ({ name: "Count the heads" }) });
  renderApp(<Notes />);
  const list = await screen.findByRole("list", { name: "Notes" });
  const rows = within(list).getAllByRole("listitem");
  await waitFor(() => expect(rows[0]).toHaveTextContent("The headcount moved to Mon, Nov 9 for Count the heads."));
  expect(rows[1]).toHaveTextContent("A note with no words of its own");
  expect(list.textContent).not.toMatch(/PER-1|ACT-6|2026-11-09|ask_whether|[{}[\]"]/);
});

test("a note the person wrote is listed as they wrote it, its codes, its dash and its date too (S-2455)", async () => {
  const own = ["Invoice INV-2041 against PO-7781 is still unpaid", "- 5 kg flour", "COVID-19 test 2026-11-09", "Print scan-2024-11-02.pdf"];
  served(own.map((text, i) => note(`N-${i + 1}`, text)));
  renderApp(<Notes />);
  for (const text of own) expect(await screen.findByRole("link", { name: text })).toBeInTheDocument();
});

test("an empty page offers Write a note as its primary action, which opens the hand-in box", async () => {
  const user = userEvent.setup();
  const onHandIn = vi.fn();
  served([]);
  renderApp(<Notes onHandIn={onHandIn} />);
  await user.click(await screen.findByRole("button", { name: "Write a note" }));
  expect(onHandIn).toHaveBeenCalledTimes(1);
});

test("the header's Write a note is there whether the page is loading, empty or full, and opens Hand in", async () => {
  const onHandIn = vi.fn();
  served([]);
  const first = renderApp(<Notes onHandIn={onHandIn} />);
  // While it loads.
  expect(screen.getAllByRole("button", { name: "Write a note" }).length).toBeGreaterThan(0);
  // Empty: the header's filled one and the card's quiet one.
  await screen.findByText(/^No notes yet/);
  expect(screen.getAllByRole("button", { name: "Write a note" })).toHaveLength(2);
  await userEvent.click(screen.getAllByRole("button", { name: "Write a note" })[0]);
  expect(onHandIn).toHaveBeenCalledTimes(1);
  first.unmount();
  served([note("N-1", "Order paper")]);
  renderApp(<Notes onHandIn={onHandIn} />);
  await screen.findByRole("list", { name: "Notes" });
  expect(screen.getAllByRole("button", { name: "Write a note" })).toHaveLength(1);
});
