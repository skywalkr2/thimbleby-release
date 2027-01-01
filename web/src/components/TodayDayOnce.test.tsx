import "@testing-library/jest-dom/vitest";
import { waitFor } from "@testing-library/react";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { addDays, todayOn } from "../lib/dates";
import { fakeApi, renderApp, statusFixture } from "../test-utils";
import { RestartProvider } from "../lib/restart";
import { Today } from "./Today";

// S-3226: a line about a day says what the day asks of the person, or only what it is; it says the day once, and names an area once.

type Line = S["QueueLineView"];

const day = (over: Partial<Line>): Line => ({ key: "date_reminder:FACT-1", group: "risk", kind: "date_reminder", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, due: "2026-12-31", fact: "FACT-1", ...over });

function show(lines: Line[]) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  fakeApi({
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
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={vi.fn()} />
    </RestartProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

const rowsOf = async (n: number) => {
  await waitFor(() => expect(document.querySelectorAll('[data-queue-line="date_reminder"]')).toHaveLength(n));
  return [...document.querySelectorAll('[data-queue-line="date_reminder"]')];
};
/** The verb before each line's title, and its title. */
const titles = async (n: number) =>
  (await rowsOf(n)).map((row) => {
    const title = row.querySelector("[data-row-title]")!;
    const verb = title.querySelector("[data-row-type]")?.textContent ?? "";
    return [verb, (title.textContent ?? "").slice(verb.length).trim()];
  });

const VOUCHER = "Your $20 ride voucher expires Thu, Dec 31 at 4:44 PM.";

test("an offer that runs out is told as what it is, with its day once", async () => {
  show([day({ state: "deadline", asks: "use", text: VOUCHER })]);
  expect(await titles(1)).toEqual([["Check", "Your $20 ride voucher expires Thu, Dec 31 at 4:44 PM"]]);
});

test("a day nobody said anything about claims nothing to do", async () => {
  show([
    day({ key: "a", state: "expiry", text: "The garden club membership ends" }),
    day({ key: "b", state: "deadline", text: "The framer writes again by December 31, 2026" }),
    day({ key: "c", state: "renewal", text: "The studio plan renews on 2026-12-31" }),
  ]);
  const said = await titles(3);
  expect(said.map(([verb]) => verb)).toEqual(["Check", "Check", "Check"]);
  expect(said[0][1]).toMatch(/^The garden club membership ends \(.*Dec 31, 2026\)$/);
  expect(said[1][1]).toBe("The framer writes again by December 31, 2026");
  expect(said[2][1]).not.toContain("(");
});

test("a day that asks something says what to do, and the day once", async () => {
  show([
    day({ key: "a", state: "deadline", asks: "act", text: "The entry form is due by December 31." }),
    day({ key: "b", state: "expiry", asks: "act", text: "The parking permit" }),
  ]);
  const said = await titles(2);
  expect(said[0]).toEqual(["", "Meet the deadline: The entry form is due by December 31"]);
  expect(said[1][1]).toMatch(/^Renew before it expires: The parking permit \(.*Dec 31, 2026\)$/);
});

test("an area is named once on a line filed in it, and beside a project outside it", async () => {
  const other = day({ key: "z", text: "The hall", project: "PRJ-9", project_name: "Spring fair", area: "PRJ-11", area_name: "Garden" });
  show([day({ key: "a", text: "The permit", project: "PRJ-10", project_name: "Health", area: "PRJ-10", area_name: "Health" }), day({ key: "b", text: "The clinic", project: "PRJ-12", project_name: "Dentist", parent_name: "Health", area: "PRJ-10", area_name: "Health" }), other]);
  const rows = await rowsOf(3);
  expect(rows[0].textContent?.match(/Health/g)).toHaveLength(1);
  expect(rows[1].textContent?.match(/Health/g)).toHaveLength(1);
  expect(rows[2]).toHaveTextContent("Garden");
});

test("a day told in plain words is the line, with the day once and what there is to do (S-3260)", async () => {
  const on = todayOn(new Date());
  show([
    day({ key: "date_reminder:FACT-1", state: "expiry", asks: "use", due: on, plain: "Your $90 offer on The Lantern Keeper ends", text: "You submitted a $90.00 offer on The Lantern Keeper (item 440718225)" }),
    day({ key: "date_reminder:FACT-2", state: "bill", asks: "use", due: addDays(on, 1), plain: "Your $80 payment to Harbor Bank goes out", text: "An $80 payment to Harbor Bank is scheduled" }),
    day({ key: "date_reminder:FACT-3", state: "renewal", asks: "act", due: "2031-03-04", plain: "Renew your library card by", text: "The library card ends" }),
    day({ key: "date_reminder:FACT-4", state: "bill", asks: "use", due: on, plain: "Your gym payment goes out on", text: "A gym payment goes out" }),
    day({ key: "date_reminder:FACT-5", state: "expiry", asks: "act", due: "2031-03-04", plain: "Your parking permit ends", text: "The parking permit ends" }),
    day({ key: "date_reminder:FACT-6", state: "deadline", asks: "act", due: "2031-03-05", plain: "The return window for your lamp closes", text: "The return window closes" }),
  ]);
  expect(await titles(6)).toEqual([
    ["", "Your $90 offer on The Lantern Keeper ends today"],
    ["", "Your $80 payment to Harbor Bank goes out tomorrow"],
    ["", expect.stringMatching(/^Renew your library card by Tue, Mar 4/)],
    ["", "Your gym payment goes out today"],
    ["", expect.stringMatching(/^Your parking permit ends on Tue, Mar 4/)],
    ["", expect.stringMatching(/^The return window for your lamp closes on Wed, Mar 5/)],
  ]);
  const [offer, payment, card, , permit, closes] = await rowsOf(6);
  expect(offer).toHaveTextContent("Nothing to do, unless you want to use it first");
  expect(payment).toHaveTextContent("Nothing to do if you expected it. If you didn't, open it to check it");
  expect(card).not.toHaveTextContent(/Nothing to do|before then/);
  expect(permit).toHaveTextContent("Renew it before then if you still need it");
  expect(closes).toHaveTextContent("Something has to be done before then. Open it to see what");
});

test("with no plain words the fact is told without its item number", async () => {
  show([day({ state: "expiry", asks: "use", text: "You submitted a $90.00 offer on The Lantern Keeper (item 440718225)" })]);
  expect((await titles(1))[0][1]).not.toContain("440718225");
});
