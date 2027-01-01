import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { RestartProvider } from "../lib/restart";
import { fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { Today } from "./Today";

// What arrives (design 6.32): a dated item's reminder on Today, and an area of life offered for items that share a word.

type Line = S["QueueLineView"];

const line = (kind: Line["kind"], over: Partial<Line> = {}): Line => ({
  key: kind,
  group: kind === "area" ? "review" : "risk",
  kind,
  count: 1,
  untrusted: false,
  unpriced: 0,
  actions: [],
  questions: [],
  outcome: {},
  ...over,
});

function show(lines: Line[], extra: Routes = {}) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const calls = fakeApi({
    "GET today/queue": () => lines,
    "GET changes": () => [],
    "GET followups": () => [],
    "GET plugin-today": () => [],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/todo": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET watch": () => [],
    "GET projects": () => [],
    "GET people": () => [],
    "GET status": () => statusFixture({}, { assistant: { last_run_at: "2026-10-20T08:00:00Z" } }),
    "GET runtime-config": () => ({ instance: null }),
    ...extra,
  });
  const onOpenRecord = vi.fn();
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={onOpenRecord} />
    </RestartProvider>,
  );
  return { calls, onOpenRecord };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const row = (kind: string) => document.querySelector<HTMLElement>(`[data-queue-line="${kind}"]`)!;

test("a reminder for a dated fact says what kind of day it is and opens the fact", async () => {
  const reminder = line("date_reminder", { text: "The studio plan renews", due: "2026-12-15", state: "renewal", asks: "act", fact: "FACT-4", at: "2026-12-01T09:00:00+00:00" });
  const { onOpenRecord } = show([reminder]);
  expect(await screen.findByText(/^Decide on the renewal: The studio plan renews \(.*15, 2026\)$/)).toBeInTheDocument();
  const found = row("date_reminder");
  expect(found).not.toHaveTextContent("Date coming");
  await userEvent.click(within(found).getByRole("button", { name: "Open it" }));
  expect(onOpenRecord).toHaveBeenCalledWith("fact", "FACT-4");
});

const NOTE = "From an email; check the address before you pay.";

test("the reminder of a payment asks to check it, never to pay it: it may go out by itself (S-3222)", async () => {
  show([line("date_reminder", { text: "The bank withdraws the payment automatically", due: "2026-12-15", state: "bill", fact: "FACT-9", at: "2026-12-01T09:00:00+00:00" })]);
  await waitFor(() => expect(row("date_reminder")).toHaveTextContent("Check the payment: The bank withdraws the payment automatically"));
  expect(row("date_reminder")).not.toHaveTextContent("Pay the bill");
});

test("a reminder to pay a bill that came from an email says where it came from, in its details", async () => {
  const user = userEvent.setup();
  show([line("date_reminder", { text: "The printer's invoice", due: "2026-12-15", state: "bill", fact: "FACT-5", untrusted: true, at: "2026-12-01T09:00:00+00:00" })]);
  const found = await waitFor(() => {
    const el = row("date_reminder");
    expect(el).not.toBeNull();
    return el;
  });
  expect(screen.queryByText(NOTE)).toBeNull();
  await user.click(within(found).getByRole("button", { name: /More actions for/ }));
  await user.click(screen.getByRole("menuitem", { name: "Look closer" }));
  expect(await screen.findByText(NOTE)).toBeInTheDocument();
});

test("a bill the person wrote down, and a renewal from an email, carry no such note", async () => {
  show([
    line("date_reminder", { key: "own", text: "My rent", due: "2026-12-15", state: "bill", fact: "FACT-6", untrusted: false, at: "2026-12-01T09:00:00+00:00" }),
    line("date_reminder", { key: "renewal", text: "The plan", due: "2026-12-15", state: "renewal", fact: "FACT-7", untrusted: true, at: "2026-12-01T09:00:00+00:00" }),
  ]);
  await screen.findByText(/My rent/);
  for (const found of document.querySelectorAll<HTMLElement>('[data-queue-line="date_reminder"]')) {
    expect(within(found).queryByRole("button", { name: /More actions for/ })).toBeNull();
  }
  expect(screen.queryByText(NOTE)).toBeNull();
});

const AREA_ITEMS = ["Book the dentist", "Ask about the crown", "Closed on Fridays", "Which dentist takes the new plan?"];
const area = line("area", { text: "Dentist", subject: "AREA-1", count: 4, reason: "All four are about looking after your teeth.", names: AREA_ITEMS });

const openLists = async () => userEvent.click(await within(row("area")).findByRole("button", { name: "Show what it would take" }));

test("a suggested area is one short row with its name, why and how much it would take; what that is, is behind one press", async () => {
  show([{ ...area, names: ["Pay the dentist by 2026-12-19", ...AREA_ITEMS.slice(1, 3)], names_told: [2, 1, 1], mail: ["Your case 88120447", "New at the clinic"], mail_told: [3, 1] }]);
  await screen.findByText("Start the area Dentist");
  expect(row("area")).toHaveTextContent("4 items");
  expect(row("area")).toHaveTextContent("4 messages");
  expect(row("area")).toHaveTextContent("All four are about looking after your teeth.");
  expect(within(row("area")).queryByRole("list")).toBeNull();
  await openLists();
  const list = within(row("area")).getByRole("list", { name: "What it would take" });
  const rows = within(list).getAllByRole("listitem");
  expect(rows).toHaveLength(3);
  expect(rows[0]).toHaveTextContent(/^Pay the dentist by .*19.* \(2 items\)$/);
  expect(list).not.toHaveTextContent(/\d{4}-\d{2}-\d{2}/);
  expect(rows[1]).toHaveTextContent(/^Ask about the crown$/);
  // The items sit inside the line's own card, in the shared item list, never bare lines beside it.
  expect(list).toHaveAttribute("data-item-list");
  expect(rows.every((r) => r.hasAttribute("data-item"))).toBe(true);
  const mail = within(row("area")).getByRole("list", { name: "The messages that wait with it" });
  expect(within(mail).getAllByRole("listitem").map((r) => r.textContent)).toEqual(["Your case 88120447 (3 messages)", "New at the clinic"]);
  await userEvent.click(within(row("area")).getByRole("button", { name: "Hide" }));
  expect(within(row("area")).queryByRole("list")).toBeNull();
  expect(within(row("area")).getByRole("button", { name: "Start it" })).toBeInTheDocument();
  expect(row("area").querySelector("[data-row-type]")).toBeNull(); // its title starts with its own verb
});

test("several suggested areas are one row after what needs the person, opened in place, and none is counted", async () => {
  const bill = line("date_reminder", { key: "own", text: "My rent", due: "2026-12-15", state: "bill", fact: "FACT-6" });
  show([bill, area, { ...area, key: "area:2", subject: "AREA-2", text: "Garden" }]);
  const fold = await screen.findByRole("group", { name: "2 areas you could start" });
  expect(fold).toHaveTextContent("Dentist · Garden");
  expect(row("date_reminder").compareDocumentPosition(fold) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getAllByText("1 thing needs you").length).toBeGreaterThan(0);
  expect(screen.queryByText(/[2-9] things need you/)).toBeNull();
  expect(row("area")).toBeNull();
  await userEvent.click(within(fold).getByRole("button", { name: /Show them/ }));
  expect(document.querySelectorAll('[data-queue-line="area"]')).toHaveLength(2);
});

test("an area offered for items that share a word is started and filled with one press, and Undo takes both changes back", async () => {
  const keep = vi.fn(() => ({ project: "PRJ-9", filed: "CS-2", started: "CS-1" }));
  const undone: string[] = [];
  const { calls } = show([area], {
    "POST areas/keep": keep,
    "POST changesets/CS-2/undo": () => {
      undone.push("CS-2");
      return { restored: [0], skipped: [] };
    },
    "POST changesets/CS-1/undo": () => {
      undone.push("CS-1");
      return { restored: [0], skipped: [] };
    },
  });
  // The line starts with its one verb and the suggested name already in it; the box for another name is behind Rename.
  expect(await screen.findByText("Start the area Dentist")).toBeInTheDocument();
  expect(within(row("area")).queryByLabelText("Name of the area")).toBeNull();
  await userEvent.click(within(row("area")).getByRole("button", { name: "Start it" }));
  await waitFor(() => expect(keep).toHaveBeenCalled());
  expect(calls.find((c) => c.route === "POST areas/keep")?.body).toEqual({ offer: "AREA-1", name: "Dentist" });
  expect(await screen.findByText("Started Dentist and filed 4 items under it")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(undone).toEqual(["CS-2", "CS-1"]));
});

test("an area whose items say two sides asks which, and starts on the one pressed (S-3206)", async () => {
  const { calls } = show([{ ...area, choices: ["PRJ-1", "PRJ-2"] }], {
    "GET setup/business": () => ({ personal: "PRJ-1", business: true, sides: [{ project: "PRJ-2", name: "Quarry Books", kind: "business" }], unassigned: false }),
    "POST areas/keep": () => ({ project: "PRJ-9", filed: "CS-2", started: "CS-1" }),
  });
  await screen.findByText("Start the area Dentist");
  expect(await within(row("area")).findByRole("button", { name: "Start it on Personal" })).toBeInTheDocument();
  expect(row("area")).toHaveTextContent("Which side is it on?");
  expect(within(row("area")).queryByRole("button", { name: "Start it" })).toBeNull();
  await userEvent.dblClick(within(row("area")).getByRole("button", { name: "Start it on Quarry Books" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST areas/keep").map((c) => c.body)).toEqual([{ offer: "AREA-1", name: "Dentist", side: "PRJ-2" }]));
});

test("Rename in the line's menu opens the name field with the cursor in it, and the area starts under the name typed", async () => {
  const user = userEvent.setup();
  const { calls } = show([area], { "POST areas/keep": () => ({ project: "PRJ-9", filed: "CS-2", started: "CS-1" }) });
  await screen.findByText("Start the area Dentist");
  await user.click(within(row("area")).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Rename" }));
  const field = await within(row("area")).findByLabelText("Name of the area");
  expect(field).toHaveValue("Dentist");
  await waitFor(() => expect(field).toHaveFocus());
  await user.clear(field);
  await user.type(field, "Teeth and health");
  await user.click(within(row("area")).getByRole("button", { name: "Start it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST areas/keep")?.body).toEqual({ offer: "AREA-1", name: "Teeth and health" }));
  expect(await screen.findByText("Started Teeth and health and filed 4 items under it")).toBeInTheDocument();
});

test("No, don't track this in the area's menu turns the offer down for good, and Undo takes it back", async () => {
  const user = userEvent.setup();
  const undone: string[] = [];
  const { calls } = show([area], {
    "POST areas/dismiss": () => ({ changeset: "CS-7" }),
    "POST changesets/CS-7/undo": () => {
      undone.push("CS-7");
      return { restored: [0], skipped: [] };
    },
  });
  await screen.findByText("Start the area Dentist");
  await user.click(within(row("area")).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "No, don't track this" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST areas/dismiss")?.body).toEqual({ offer: "AREA-1" }));
  expect(await screen.findByText("Won't suggest Dentist again")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(undone).toEqual(["CS-7"]));
});

test("the mail that waits with an offered area is listed on its line, and a no says how much was set aside (S-1267)", async () => {
  const user = userEvent.setup();
  const mail = ["New listing 1", "New listing 2", "New listing 3", "New listing 4"];
  show([{ ...area, mail }], { "POST areas/dismiss": () => ({ changeset: "CS-7", mail: 4 }) });
  await screen.findByText("Start the area Dentist");
  const shown = within(row("area"));
  await openLists();
  expect(shown.getByText(/^4 messages wait with this\. Start it and .+ reads them; say no and they are set aside\.$/)).toBeInTheDocument();
  const list = shown.getByRole("list", { name: "The messages that wait with it" });
  expect(within(list).getAllByRole("listitem")).toHaveLength(4);
  await user.click(shown.getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "No, don't track this" }));
  expect(await screen.findByText("Won't suggest Dentist again. Its 4 messages are set aside in Handled for you")).toBeInTheDocument();
});

test("an offered area can be put off with Not now, like any suggestion", async () => {
  const user = userEvent.setup();
  const { calls } = show([area], { "POST suggestions/not-now": () => ({ signal: "SIG-3" }) });
  await screen.findByText("Start the area Dentist");
  await user.click(within(row("area")).getByRole("button", { name: /More|menu/i }));
  await user.click(await screen.findByRole("menuitem", { name: "Not now" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST suggestions/not-now")?.body).toEqual({ key: "area" }));
});
