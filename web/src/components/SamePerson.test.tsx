import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { person } from "../lib/records-fixtures";
import { Refuse, besidePane, fakeApi, renderApp, type Routes } from "../test-utils";
import { People } from "./People";
import { LineDetail } from "./TodayDetail";

// Two entries for one person become one (design 6.11): from a person's menu, with what moves read first and one press; and
// from the question on Today, whose no is kept.

beforeEach(() => besidePane());
afterEach(() => vi.unstubAllGlobals());

const preview = (over: Partial<S["SamePersonPreview"]> = {}): S["SamePersonPreview"] => ({
  person: "P-1",
  person_name: "Ana Person",
  other: "P-2",
  other_name: "Ana P.",
  read_version: 3,
  other_read_version: 4,
  problem: null,
  moves: [
    { kind: "action", count: 6 },
    { kind: "fact", count: 2 },
    { kind: "lesson", count: 1 },
  ],
  reach: ["ana@home.example.com"],
  names: ["Ana P."],
  sides: [],
  lost: [{ field: "relation", side: null, kept: "a friend", lost: "my cousin" }],
  rules: [],
  approved: 0,
  into_you: false,
  ...over,
});

async function openDialog(extra: Routes = {}) {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET people": () => [person("P-1", "Ana Person"), person("P-2", "Ana P."), person("P-3", "Bo Person")],
    "GET organizations": () => [],
    "GET same-person": () => ({ questions: [] }),
    "GET same-person/preview?person=P-1&other=P-2": () => preview(),
    "GET same-person/preview?person=P-2&other=P-1": () => preview({ person: "P-2", person_name: "Ana P.", other: "P-1", other_name: "Ana Person" }),
    "POST same-person/join": () => ({ changeset: "CS-1", person: "P-1", person_name: "Ana Person" }),
    ...extra,
  });
  renderApp(<People />);
  const tr = (await screen.findByRole("link", { name: "Ana P." })).closest("tr")!;
  await user.click(within(tr).getByRole("button", { name: /More actions for/ }));
  await user.click(await screen.findByRole("menuitem", { name: "Same person as …" }));
  const dialog = await screen.findByRole("dialog", { name: "Who is the same person as Ana P.?" });
  return { user, calls, dialog };
}

test("the likely ones come first in the list, what moves is said before the press, and one press joins them", async () => {
  const { user, calls, dialog } = await openDialog();
  const pick = await within(dialog).findByLabelText("Their other entry");
  await user.click(pick);
  const shown = (await screen.findAllByRole("option")).map((o) => o.textContent);
  expect(shown.filter((o) => o !== "Choose a person…")).toEqual(["Ana Person", "Bo Person"]);
  expect(screen.getByText("Likely")).toBeInTheDocument();
  await user.keyboard("{Escape}");
  expect(within(dialog).getByRole("button", { name: "Make one entry" })).toBeDisabled();
  await user.selectOptions(pick, "P-1");
  expect(await within(dialog).findByText("What moves to Ana Person: 6 to-dos, 2 facts, 1 way to reach them, and 1 other thing.")).toBeInTheDocument();
  expect(within(dialog).getByText("Who they are to you: “a friend” stays, and “my cousin” goes.")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Make one entry" }));
  expect(await screen.findByText("Ana Person has one entry now")).toBeInTheDocument();
  expect(calls.find((c) => c.route === "POST same-person/join")!.body).toEqual({ person: "P-1", other: "P-2", read_version: 3, other_read_version: 4 });
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("the entry it was opened from can stay instead, and a refusal keeps the dialog open", async () => {
  const { user, calls, dialog } = await openDialog({ "POST same-person/join": () => new Refuse(409, "Ana Person's entry changed while you were looking. Look again, then join them") });
  await user.selectOptions(await within(dialog).findByLabelText("Their other entry"), "P-1");
  await user.click(await within(dialog).findByRole("button", { name: "Keep Ana P.'s entry instead" }));
  await within(dialog).findByText(/^What moves to Ana P:/);
  await user.click(within(dialog).getByRole("button", { name: "Make one entry" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST same-person/join")?.body).toMatchObject({ person: "P-2", other: "P-1" }));
  expect(await screen.findByText(/changed while you were looking/)).toBeInTheDocument();
  expect(dialog).toBeInTheDocument();
});

test("two entries that can't be joined say why and offer no press", async () => {
  const { user, dialog } = await openDialog({ "GET same-person/preview?person=P-1&other=P-2": () => preview({ problem: "One of them was forgotten, so their entries can't be joined" }) });
  await user.selectOptions(await within(dialog).findByLabelText("Their other entry"), "P-1");
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("One of them was forgotten");
  expect(within(dialog).getByRole("button", { name: "Make one entry" })).toBeDisabled();
});

function ask(over: Partial<S["SamePersonAsk"]> = {}) {
  const q: S["SamePersonAsk"] = { key: "P-1:P-2", person: "P-1", person_name: "Ana Person", other: "P-2", name: "Ana P.", address: "", why: "address", shared: "ana@example.com", ...over };
  const line = { key: `same:${q.key}`, group: "decide", kind: "same_person", state: q.why, count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} } as unknown as S["QueueLineView"];
  const calls = fakeApi({
    "GET same-person": () => ({ questions: [q] }),
    "GET same-person/preview?person=P-1&other=P-2": () => preview(),
    "POST same-person/answer": () => ({ changeset: "CS-1", person: "P-1", person_name: "Ana Person" }),
  });
  renderApp(<LineDetail line={line} />);
  return () => calls.filter((c) => c.route === "POST same-person/answer").map((c) => c.body);
}

test("the question on Today says why it is asked and what moves, and yes is one press", async () => {
  const user = userEvent.setup();
  const sent = ask();
  expect(await screen.findByText("They share ana@example.com.")).toBeInTheDocument();
  expect(await screen.findByText(/^What moves to Ana Person: 6 to-dos/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Yes, the same person" }));
  await waitFor(() => expect(sent()).toEqual([{ key: "P-1:P-2", same: true, keep: "P-1" }]));
});

test("no is one press too, and a sender is asked about by their address", async () => {
  const user = userEvent.setup();
  const sent = ask({ key: "OFR-1", other: null, name: "Ana Person", address: "ana@home.example.com", why: "name", shared: "Ana Person" });
  expect(await screen.findByText("Your mail shows Ana Person writing from ana@home.example.com, and you have written there.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "No, two people" }));
  await waitFor(() => expect(sent()).toEqual([{ key: "OFR-1", same: false }]));
  expect(await screen.findByText("Added Ana Person as someone else")).toBeInTheDocument();
});
