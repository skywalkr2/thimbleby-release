// A whole day in which the person presses nothing (S-1975, S-1996, closing S-1795). A workspace made as a person makes it, with the
// mail add-on on, beside fake services whose mailbox holds real-life mess: work mail, the person's own sent mail, a booking, a
// bill, a one-time code, a notice to one person, sales mail and a mailing to many. Setup is walked once; from then on the
// page is only looked at. Mail keeps arriving: news that a to-do is done, a length, a repeat, a name nobody knows, a mention
// of who does what, words that aren't sure, and more mailings. At the end of the day nothing waits to be approved, every message
// can be found, and Today holds only questions about one thing each.
import { writeFile } from "node:fs/promises";
import { expect } from "@playwright/test";
import { test } from "./test";
import { collectProblems, fakeAddress, nothingToApprove, postTo, setUpWithMail, type Info } from "./journey-helpers";

const FAKE = fakeAddress("JOURNEY_NOTHING_FAKE_PORT", 8871);
const post = postTo(FAKE);
const LOADED = { timeout: 60_000 };
const READ = { timeout: 120_000 };
/** The two people the person writes to most in the made-up sent folder. */
const TAYLOR = ["Taylor Brandt", "taylor.brandt@example.com"] as const;
const problems: string[] = [];

interface Todo { id: string; text: string; status?: string; effort_minutes?: number | null; repeat?: unknown }
interface Step { index: number; status: string; title: string }
interface Row { title: { topic: string }; changeset: { id: string; ops: Step[] } | null }
interface QueueLine { key: string; kind: string; count: number; text?: string | null; changeset?: string | null; op?: number | null; parts?: QueueLine[] }

test.describe.serial("journey: a day with nothing pressed", () => {
  // The journey changes its server's state, so a re-run would start from that used server and prove nothing.
  test.describe.configure({ retries: 0 });
  test.use({ actionTimeout: 30_000 });
  test.afterAll(() => {
    expect(problems.filter((p) => !p.includes("Failed to load resource"))).toEqual([]);
  });

  test("a day with nothing pressed ends with nothing waiting, nothing lost and only questions about one thing each", async ({ page }, info) => {
    test.setTimeout(420_000);
    collectProblems(page, problems);
    await page.setViewportSize({ width: 1440, height: 900 });
    const made = (await (await fetch(`${FAKE}/__e2e/info`)).json()) as Info;
    const auth = { Authorization: `Bearer ${made.token}` };
    const get = async <T>(path: string): Promise<T> => (await (await page.request.get(`api/${path}`, { headers: auth })).json()) as T;
    const idle = () =>
      expect
        .poll(async () => {
          const { requests } = await get<{ requests: { queued: number; running: number } }>("status");
          return requests.queued + requests.running;
        }, READ)
        .toBe(0);
    const todos = async () => (await get<{ actions: Todo[] }>("open-items")).actions;

    await setUpWithMail(page, made);

    // The first read is done by itself. The people the person writes to are in People, with nobody asked about.
    await expect.poll(async () => (await get<Array<{ name: string }>>("people")).map((p) => p.name), READ).toEqual(expect.arrayContaining([TAYLOR[0], "Morgan Voss"]));
    await idle();
    const venue = (await todos()).find((a) => a.text.startsWith("Send the venue list"));
    const quote = (await todos()).find((a) => a.text.toLowerCase().includes("catering quote"));
    if (!venue || !quote) throw new Error(`the first read made: ${JSON.stringify((await todos()).map((a) => a.text))}`);
    const morgan = (await get<Array<{ id: string; name: string }>>("people")).find((p) => p.name === "Morgan Voss")!.id;

    // The day's mail, each with the answer the assistant's reading gives, taken in with nobody at the screen.
    const day: Array<{ subject: string; text: string; ops: object[] }> = [
      {
        subject: "Venue list",
        text: "I sent the venue list to everyone this morning.",
        ops: [{ op: "action.close", id: venue.id, evidence: { quote: "I sent the venue list to everyone this morning." } }],
      },
      {
        subject: "Lanterns",
        text: "Robin Vale will bring the lanterns by 2026-11-09.",
        ops: [{ op: "action.add", text: "Bring the lanterns", owners: ["Robin Vale"], due: "2026-11-09", basis: "said", evidence: { quote: "Robin Vale will bring the lanterns by 2026-11-09." } }],
      },
      {
        subject: "Signs for the door",
        text: "Please print the door signs every Friday. It is about 20 minutes of work.",
        ops: [
          { op: "action.add", text: "Print the door signs", owners: ["me"], due_words: "every Friday", basis: "said", evidence: { quote: "Please print the door signs every Friday." } },
          { op: "action.repeat", id: "@0", words: "every Friday", evidence: { quote: "Please print the door signs every Friday." } },
          { op: "record.set", kind: "action", id: "$new:0", field: "effort_minutes", value: 20, evidence: { quote: "It is about 20 minutes of work." } },
        ],
      },
      {
        subject: "Who does the printing",
        text: "Morgan Voss looks after the print orders these days.",
        ops: [{ op: "routing.add", text: "Morgan Voss looks after the print orders.", topic: "the print orders", person: morgan, evidence: { quote: "Morgan Voss looks after the print orders these days." } }],
      },
      {
        subject: "The quote",
        text: "Maybe the catering quote isn't needed any more.",
        ops: [{ op: "action.drop", id: quote.id, reason: "Not needed any more", evidence: { quote: "Maybe the catering quote isn't needed any more." } }],
      },
    ];
    // Each arrives at the app's own moment, in the working day, so its question is not kept for the next morning.
    const { now: at } = (await (await page.request.get(new URL("/__e2e/now", page.url()).href)).json()) as { now: number };
    for (const mail of day) {
      await post("script", { when: mail.text.slice(0, 30), answer: { summary: "Read by the journey's script.", ops: mail.ops } });
      await post("mail-later", { sender: TAYLOR, subject: mail.subject, text: mail.text, at });
    }
    await post("mail-later", { at });
    // Hours go by: the mail is read again on the app's own schedule.
    const accounts = [...new Set((await get<Array<{ account?: string | null }>>("watch")).map((s) => s.account).filter(Boolean))];
    for (const account of accounts) await page.request.post(new URL("/__e2e/age-runs", page.url()).href, { data: { account, minutes: 6 * 60 } });
    await expect.poll(async () => (await todos()).some((a) => a.text.startsWith("Print the door signs")), READ).toBe(true);
    const settled = async () => (await get<Row[]>("changes")).filter((r) => day.some((m) => r.title.topic.includes(m.subject)) && r.changeset);
    await expect.poll(async () => (await settled()).length, READ).toBeGreaterThanOrEqual(day.length);
    await idle();

    // What the words said is done, and what they left open is open.
    const now = await todos();
    expect(now.some((a) => a.id === venue.id), "a to-do the message said is done is closed").toBe(false);
    expect(now.some((a) => a.id === quote.id), "a to-do the message wasn't sure of stays open").toBe(true);
    const signs = now.find((a) => a.text.startsWith("Print the door signs"))!;
    expect(signs.effort_minutes).toBe(20);
    expect(signs.repeat).toBeTruthy();
    expect(now.some((a) => a.text.startsWith("Bring the lanterns")), "a to-do for a name nobody knows is made").toBe(true);

    // Nothing was lost: every message of the day is a row of what the assistant did, or of the mail it set aside.
    const work = (await get<{ days: Array<{ items: Array<{ title: string }> }> }>("handled/work")).days.flatMap((d) => d.items.map((i) => i.title));
    for (const mail of day) expect(work.some((title) => title.includes(mail.subject)), `"${mail.subject}" is a row of what was done`).toBe(true);

    // Today, at the end of the day: only questions, each about one thing, and nothing to approve or look over.
    const queue = await get<QueueLine[]>("today/queue");
    await writeFile(info.outputPath("today-queue.json"), JSON.stringify(queue, null, 1));
    const kinds = queue.map((line) => line.kind);
    for (const approval of ["people_offers", "review", "intake_review", "batch_item", "rule_review"]) expect(kinds, "nothing done waits to be looked over").not.toContain(approval);
    // The rest are the day itself (a date that passed, a clash, to-dos with no day or due today) and the way to what was done.
    expect(kinds.filter((k) => !["held", "endings", "who_is", "overdue", "clash", "needs_date", "todo_now", "since_yesterday"].includes(k)), "Today holds nothing else").toEqual([]);
    // A message that only mentions who does what asks nothing: it is on record, not used, and in no list to approve.
    expect(queue.some((line) => (line.text ?? "").includes("print orders")), "a mention of who does what is no line").toBe(false);
    // Every step that waits is asked once: on its own line, or in the one line for the endings its message asks for.
    const rows = await get<Row[]>("changes");
    const waiting = rows.flatMap((row) => (row.changeset?.ops ?? []).filter((op) => op.status === "held").map((op) => ({ change: row.changeset!.id, op: op.index, title: op.title })));
    expect(waiting.map((w) => w.title), "the to-do the message wasn't sure of is asked about").not.toHaveLength(0);
    const held = queue.flatMap((line) => (line.kind === "held" ? [line] : line.kind === "endings" ? (line.parts ?? []) : []));
    for (const w of waiting) expect(held.filter((line) => line.changeset === w.change && line.op === w.op), `one question for "${w.title}"`).toHaveLength(1);
    expect(kinds.filter((k) => k === "who_is"), "the name nobody knows is one question").toHaveLength(1);
    expect(new Set(queue.map((line) => line.key)).size).toBe(queue.length);
    for (const line of held) expect(line.count, `"${line.text}" is about one thing`).toBe(1);

    await page.goto(`?token=${made.token}#today`);
    await expect(page.locator('[data-queue-line="held"], [data-queue-line="endings"]').first()).toBeVisible(LOADED);
    await nothingToApprove(page);
    for (const text of await page.locator('[data-queue-line="held"], [data-queue-line="who_is"]').allTextContents()) expect(text.split("?").length - 1, `"${text}" asks one thing`).toBeLessThanOrEqual(1);
    // No line tells the person that a question goes away, or by when.
    await expect(page.getByText(/goes away/i)).toHaveCount(0);
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 900 });
      // The layout of the new width is drawn a moment after the window has it.
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), { message: `no sideways scroll at ${width}` }).toBe(true);
      await page.screenshot({ path: info.outputPath(`today-nothing-pressed-${width}.png`), fullPage: true });
    }
  });
});
