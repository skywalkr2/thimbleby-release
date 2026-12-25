import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test } from "vitest";
import type { S } from "../lib/api";
import { dayAndTime } from "../lib/dates";
import { setSideChoice } from "../lib/sides";
import { fakeApi, renderApp } from "../test-utils";
import { WeekAhead } from "./WeekAhead";

afterEach(() => cleanup());

const ROW: S["WeekAheadRowView"] = { from_day: "2026-10-21", to_day: null, words: "A parcel of ink arrives", kind: "delivery", link: { kind: "event", id: "EVT-1" } };
const WINDOW: S["WeekAheadRowView"] = { from_day: "2026-10-20", to_day: "2026-10-24", words: "The print offer is open", kind: "window", link: { kind: "snapshot", id: "SNAP-1" } };
const READ: S["WeekAheadView"] = { first: "2026-10-19", last: "2026-10-25", state: "read", sentence: "A light week with a parcel coming.", rows: [ROW, WINDOW], read_again: true, days_off: [], working_days: 0 };

test("the card has the sentence and one row for each thing, each with its day or window and a link to its source", async () => {
  fakeApi({ "GET week-ahead": () => READ });
  renderApp(<WeekAhead />);
  expect(await screen.findByRole("heading", { level: 2, name: "This week" })).toBeInTheDocument();
  expect(screen.getByText("A light week with a parcel coming.")).toBeInTheDocument();
  const rows = document.querySelectorAll("[data-week-ahead-row]");
  expect(rows).toHaveLength(2);
  expect(screen.getByRole("link", { name: "Open A parcel of ink arrives" }).getAttribute("href")).toContain("records/event/EVT-1");
  expect(screen.getByRole("link", { name: "Open The print offer is open" }).getAttribute("href")).toContain("SNAP-1");
  expect(rows[1].textContent).toMatch(/ to /); // a window shows both of its days
});

test("a row shows the time its record has now, and what didn't fit is counted in a button that shows it", async () => {
  const user = userEvent.setup();
  const meeting: S["WeekAheadRowView"] = { from_day: "2026-10-22", to_day: null, words: "Design review", kind: "meeting", link: { kind: "event", id: "EVT-2" }, at: "14:00" };
  const late: S["WeekAheadRowView"] = { from_day: "2026-10-20", to_day: null, words: "The contract ends", kind: "deadline", link: { kind: "fact", id: "FACT-1" } };
  fakeApi({ "GET week-ahead": () => ({ ...READ, sentence: null, rows: [ROW, meeting], more: [late] }) });
  renderApp(<WeekAhead />);
  expect(await screen.findByText("Thu, Oct 22, 2:00 PM")).toBeInTheDocument();
  expect(screen.queryByText("The contract ends")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Show 1 more dated thing" }));
  const words = [...document.querySelectorAll("[data-week-ahead-row]")].map((row) => row.getAttribute("data-week-ahead-row"));
  expect(words).toEqual(["FACT-1", "EVT-1", "EVT-2"]);
  await user.click(screen.getByRole("button", { name: "Show fewer" }));
  expect(screen.queryByText("The contract ends")).toBeNull();
});

test("the one line on the Schedule counts what didn't fit with the rest", async () => {
  const late: S["WeekAheadRowView"] = { ...ROW, words: "The contract ends", link: { kind: "fact", id: "FACT-1" } };
  fakeApi({ "GET week-ahead": () => ({ ...READ, more: [late] }) });
  renderApp(<WeekAhead compact />);
  expect(await screen.findByRole("button", { name: "3 things worth a look" })).toBeInTheDocument();
});

test("a week with days off and nothing else dated names the days and the working days left, never Nothing dated", async () => {
  const off = [
    { day: "2026-11-26", reason: "Thanksgiving" },
    { day: "2026-11-27", reason: "Day After Thanksgiving" },
  ];
  fakeApi({ "GET week-ahead": () => ({ ...READ, state: "empty", sentence: null, rows: [], days_off: off, working_days: 2 }) });
  renderApp(<WeekAhead />);
  const line = await screen.findByText(/Days off:/);
  expect(line).toHaveTextContent("Thu, Nov 26 (Thanksgiving), Fri, Nov 27 (Day After Thanksgiving). 2 working days left.");
  expect(screen.queryByText("Nothing dated this week.")).toBeNull();
});

test("on the Schedule, a week with a day off still says how many entries the days shown hold", async () => {
  const off = [{ day: "2026-12-25", reason: "Christmas" }];
  fakeApi({ "GET week-ahead": () => ({ ...READ, state: "empty", sentence: null, rows: [], days_off: off, working_days: 4 }) });
  renderApp(<WeekAhead entries={20} />);
  expect(await screen.findByText(/Days off:/)).toBeInTheDocument();
  expect(screen.getByText("20 entries this week, listed by day below.")).toBeInTheDocument();
  expect(screen.queryByText("Nothing dated this week.")).toBeNull();
});

test("a reading says when the week was read, with or without its sentence, and rows by rules say no such thing", async () => {
  const read_at = "2026-10-19T12:05:00Z";
  fakeApi({ "GET week-ahead": () => ({ ...READ, read_at }) });
  renderApp(<WeekAhead />);
  const said = new RegExp(`read the week on ${dayAndTime(read_at)}\\. Each day and time beside a row is the one your records have now\\.`);
  expect(await screen.findByText(said)).toBeInTheDocument();
  cleanup();
  fakeApi({ "GET week-ahead": () => ({ ...READ, sentence: null, read_at }) });
  renderApp(<WeekAhead />);
  expect(await screen.findByText(said)).toBeInTheDocument();
  cleanup();
  fakeApi({ "GET week-ahead": () => ({ ...READ, state: "rules", sentence: null, read_at: null }) });
  renderApp(<WeekAhead />);
  expect(await screen.findByText("A parcel of ink arrives")).toBeInTheDocument();
  expect(screen.queryByText(/read the week on/)).toBeNull();
});

test("the week's reading says which source it was made without, and stops once the source reads again", async () => {
  const mail = { source: "mail", label: "Home mail", status: "stale" as const, last_checked_at: "2026-10-18T20:10:00Z", unprocessed: 0, tied_older: 0 };
  const coverage: S["WeekAheadView"]["coverage"] = { state: "preparing", sources: [mail], gaps: ["mail"], unprocessed: 0, new_unprocessed: 0, checked_by: mail.last_checked_at };
  fakeApi({ "GET week-ahead": () => ({ ...READ, coverage }) });
  renderApp(<WeekAhead />);
  expect(await screen.findByText(/^Home mail hasn't been read since .+\. This may leave something out\.$/)).toBeInTheDocument();
  cleanup();
  fakeApi({ "GET week-ahead": () => ({ ...READ, coverage: { ...coverage, state: "ready", sources: [{ ...mail, status: "current" }], gaps: [] } }) });
  renderApp(<WeekAhead />);
  expect(await screen.findByText("A light week with a parcel coming.")).toBeInTheDocument();
  expect(screen.queryByText(/hasn't been read since/)).toBeNull();
});

test("with no reading the rows show without a sentence", async () => {
  fakeApi({ "GET week-ahead": () => ({ ...READ, state: "rules", sentence: null, rows: [ROW] }) });
  renderApp(<WeekAhead />);
  expect(await screen.findByText("A parcel of ink arrives")).toBeInTheDocument();
  expect(document.querySelector("[data-week-ahead-sentence]")).toBeNull();
});

test("an empty week says so, and a reading under way or waiting for the go says that and cannot be asked for again", async () => {
  fakeApi({ "GET week-ahead": () => ({ ...READ, state: "empty", sentence: null, rows: [] }) });
  renderApp(<WeekAhead />);
  expect(await screen.findByText("Nothing dated this week.")).toBeInTheDocument();
  cleanup();
  fakeApi({ "GET week-ahead": () => ({ ...READ, state: "needs_go", asked: "needs_go", estimate_usd: 0.05, read_again: false }) });
  renderApp(<WeekAhead />);
  expect(await screen.findByText(/Waiting for your go to read the week/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Ask .* again$/ })).toBeDisabled();
});

test("a new reading asked for says where it stands above the reading already there, in the card and in the Schedule's line, and can't be asked for twice", async () => {
  const states: Array<[Partial<S["WeekAheadView"]>, RegExp, boolean]> = [
    [{ asked: "working", read_again: false }, /is reading the week\./, true],
    [{ asked: "needs_go", estimate_usd: 0.05, read_again: false }, /Waiting for your go to read the week \(.+\)/, true],
    [{ asked: "stopped", waiting: "No AI account can do this.", read_again: true }, /The new reading of the week stopped: No AI account can do this\./, false],
  ];
  for (const [over, said, off] of states) {
    fakeApi({ "GET week-ahead": () => ({ ...READ, ...over }) });
    renderApp(<WeekAhead />);
    const status = await screen.findByText(said);
    const sentence = screen.getByText("A light week with a parcel coming.");
    expect(status.compareDocumentPosition(sentence)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(screen.getByText("A parcel of ink arrives")).toBeInTheDocument();
    const again = screen.getByRole("button", { name: /^Ask .* again$/ });
    if (off) expect(again).toBeDisabled();
    else expect(again).toBeEnabled();
    cleanup();
    fakeApi({ "GET week-ahead": () => ({ ...READ, ...over }) });
    renderApp(<WeekAhead compact />);
    expect((await screen.findByRole("button", { expanded: false })).textContent).toMatch(said);
    cleanup();
  }
});

test("Leave out takes the row off with Undo, and Ask again reads the week once more", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET week-ahead": () => READ,
    "POST week-ahead/set-aside": () => ({ previous: [] }),
    "POST week-ahead/read": () => ({ request: "REQ-1" }),
  });
  renderApp(<WeekAhead />);
  await screen.findByText("A parcel of ink arrives");
  await user.click(screen.getAllByRole("button", { name: "Leave out" })[0]);
  await waitFor(() => expect(calls.some((c) => c.route === "POST week-ahead/set-aside")).toBe(true));
  expect(calls.find((c) => c.route === "POST week-ahead/set-aside")?.body).toEqual({ source: "EVT-1" });
  await user.click(screen.getByRole("button", { name: /^Ask .* again$/ }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST week-ahead/read")).toBe(true));
});

test("under a side's filter the card shows only that side's rows and those on no side, saying Every side on the latter, and no sentence", async () => {
  const sides: S["SideView"][] = [
    { project: "PRJ-first", kind: "business", name: "Orchard Press", removable: false, filed: 0 },
    { project: "PRJ-second", kind: "job", name: "Lantern Works", removable: false, filed: 0 },
  ];
  const mine = { ...ROW, side: "PRJ-first", words: "Proofs arrive", link: { kind: "event", id: "EVT-A" } };
  const other = { ...ROW, side: "PRJ-second", words: "Venue deposit due", link: { kind: "event", id: "EVT-B" } };
  const loose = { ...ROW, side: null, words: "Renew the passport", link: { kind: "event", id: "EVT-C" } };
  fakeApi({
    "GET week-ahead": () => ({ ...READ, rows: [mine, other, loose] }),
    "GET setup/business": () => ({ business: true, name: "Orchard Press", personal: "PRJ-personal", sides, chosen: "work" }),
  });
  setSideChoice("PRJ-first");
  renderApp(<WeekAhead />);
  await screen.findByText("Proofs arrive");
  await waitFor(() => expect(document.querySelectorAll("[data-week-ahead-row]")).toHaveLength(2));
  expect(screen.queryByText("Venue deposit due")).toBeNull();
  expect(screen.queryByText("A light week with a parcel coming.")).toBeNull();
  expect(document.querySelector("[data-week-ahead-row=EVT-C] [data-every-side]")).not.toBeNull();
  expect(document.querySelector("[data-week-ahead-row=EVT-A] [data-every-side]")).toBeNull();
  setSideChoice("all");
  cleanup();
  renderApp(<WeekAhead />);
  expect(await screen.findByText("A light week with a parcel coming.")).toBeInTheDocument();
  expect(document.querySelectorAll("[data-week-ahead-row]")).toHaveLength(3);
  expect(document.querySelector("[data-every-side]")).toBeNull();
});

test("a row's words read as Today shows them: a day written as year-month-day is a day, never the raw date", async () => {
  const dated: S["WeekAheadRowView"] = { ...ROW, kind: "task", words: "Lend us the trailer on 2026-10-22", from_day: "2026-10-22" };
  fakeApi({ "GET week-ahead": () => ({ ...READ, rows: [dated] }) });
  renderApp(<WeekAhead />);
  await screen.findByRole("link", { name: /Open Lend us the trailer/ });
  const row = document.querySelector("[data-week-ahead-row]")!;
  expect(row.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
  expect(row.querySelector("a")?.getAttribute("aria-label") ?? "").not.toMatch(/\d{4}-\d{2}-\d{2}/);
});

test("on Today the card leaves out a row whose record Today's agenda lists, says so when none is left, and the Schedule's card stays whole", async () => {
  const entry = { snapshot: "SNAP-1", source: "", title: "The print offer is open", start: "2026-10-20", all_day: true, cancelled: false, days: ["2026-10-20"] };
  fakeApi({ "GET week-ahead": () => READ, "GET today/agenda": () => [entry] });
  renderApp(<WeekAhead leaveOutAgenda />);
  expect(await screen.findByText("A parcel of ink arrives")).toBeInTheDocument();
  expect(screen.queryByText("The print offer is open")).toBeNull();
  expect(document.querySelector("[data-week-ahead-sentence]")).toBeNull();
  cleanup();
  fakeApi({ "GET week-ahead": () => ({ ...READ, rows: [WINDOW] }), "GET today/agenda": () => [entry] });
  renderApp(<WeekAhead leaveOutAgenda />);
  expect(await screen.findByText("Nothing dated this week.")).toBeInTheDocument();
  cleanup();
  fakeApi({ "GET week-ahead": () => READ, "GET today/agenda": () => [entry] });
  renderApp(<WeekAhead />);
  expect(await screen.findByText("The print offer is open")).toBeInTheDocument();
});

test("on the Schedule the card is one line that opens in place: days off, working days left, and what is worth a look (S-1370)", async () => {
  const user = userEvent.setup();
  const off = [{ day: "2026-10-21", reason: "Veterans Day" }];
  fakeApi({ "GET week-ahead": () => ({ ...READ, days_off: off, working_days: 3 }) });
  renderApp(<WeekAhead compact />);
  const line = await screen.findByText(/Veterans Day/);
  const head = document.querySelector("[data-week-ahead-line]") as HTMLElement;
  expect(head).toHaveTextContent("3 working days left");
  expect(head).toHaveTextContent("2 things worth a look");
  expect(line.closest("[data-week-ahead-line]")).toBe(head);
  // Closed it holds no rows and no sentence; the one button opens them under the line, on the same page.
  expect(document.querySelectorAll("[data-week-ahead-row]")).toHaveLength(0);
  const toggle = document.querySelector("[data-week-ahead-toggle]") as HTMLElement;
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  await user.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(document.querySelectorAll("[data-week-ahead-row]")).toHaveLength(2);
  expect(screen.getByText("A light week with a parcel coming.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Ask .* again$/ })).toBeInTheDocument();
});

test("on the Schedule the card is not drawn at all when it has nothing to say, so it can never say nothing is dated while entries show (S-1370)", async () => {
  fakeApi({ "GET week-ahead": () => ({ ...READ, state: "empty", sentence: null, rows: [], days_off: [], working_days: 0 }) });
  renderApp(<WeekAhead compact entries={5} />);
  await waitFor(() => expect(document.querySelector("[data-week-ahead-line]")).toBeNull());
  expect(screen.queryByText(/Nothing dated/)).toBeNull();
});

test("a card whose week starts after the days drawn is Next week, and says nothing of the days beside it (S-1301)", async () => {
  // A Sunday: the days drawn are the week that ends today, and the card's week is the one that starts tomorrow.
  fakeApi({ "GET week-ahead": () => ({ ...READ, first: "2026-10-26", last: "2026-11-01", state: "empty", sentence: null, rows: [], days_off: [], working_days: 5 }) });
  renderApp(<WeekAhead shown={{ first: "2026-10-19", last: "2026-10-25" }} entries={12} />);
  expect(await screen.findByRole("heading", { level: 2, name: "Next week" })).toBeInTheDocument();
  expect(screen.queryByText(/entries this week/)).toBeNull();
  expect(screen.getByText("Nothing dated next week.")).toBeInTheDocument();
});

test("a card whose week is the days drawn keeps its This week name and its count of the days beside it (S-1301)", async () => {
  fakeApi({ "GET week-ahead": () => ({ ...READ, state: "empty", sentence: null, rows: [], days_off: [], working_days: 0 }) });
  renderApp(<WeekAhead shown={{ first: "2026-10-19", last: "2026-10-25" }} entries={12} />);
  expect(await screen.findByRole("heading", { level: 2, name: "This week" })).toBeInTheDocument();
  expect(screen.getByText("12 entries this week, listed by day below.")).toBeInTheDocument();
});
