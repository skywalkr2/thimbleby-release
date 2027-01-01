// A whole week in which the person presses nothing (S-1795): the app is opened each morning, mail and the person's own notes and one
// correction come in each day, and no question is ever answered. A workspace made as a person makes it, with a job beside Personal and
// the mail add-on on. The server's own clock is moved on to each next morning, which to the app is a night the computer slept. Every
// day: nothing asks to be approved, everyone unknown who wrote is asked about the same day, and each question asked before is still
// there, once. At the end of the week what the assistant was sure of is saved and in use, every doubt is one question about one
// thing and nothing it is about has changed, everything that came in is a row of what the assistant did, and nothing was sent.
import { writeFile } from "node:fs/promises";
import { expect } from "@playwright/test";
import { followServer, serverNow, test } from "./test";
import { ASIDE, collectProblems, fakeAddress, nothingToApprove, openView, openWork, postTo, setUpWithMail, type Info, type MailActsSeen } from "./journey-helpers";
import { mondayAt } from "./clock";

const FAKE = fakeAddress("JOURNEY_WEEK_FAKE_PORT", 8874);
const post = postTo(FAKE);
const LOADED = { timeout: 60_000 };
const READ = { timeout: 120_000 };
const JOB = "Example Imprint";
/** The kinds of line that ask about people, which Today keeps in one group. */
const ABOUT_PEOPLE = ["whose", "same_person"];
/** The kinds of line that ask the person something the assistant is not sure of. */
const ASKS = [...ABOUT_PEOPLE, "held", "who_is"];
const DAY = 86_400_000;
/** The day `n` days after the week's Monday. */
const on = (n: number) => new Date(new Date(mondayAt).getTime() + n * DAY).toISOString().slice(0, 10);

type Sender = readonly [string, string];
/** On file from the person's own sent mail; put on a side before the week's mail arrives. */
const MORGAN: Sender = ["Morgan Voss", "morgan.voss@example.com"];
const TAYLOR: Sender = ["Taylor Brandt", "taylor.brandt@example.com"];
/** Nobody the workspace knows. */
const new_ = (name: string): Sender => [name, `${name.toLowerCase().replace(" ", ".")}@quarryfold.example.com`];

interface Todo { id: string; text: string; project: string | null; due?: string | null; owners: Array<{ person: string; name: string; team: string | null }> }
interface QueueLine { key: string; kind: string; state?: string | null; count: number; copies?: number; sender_address?: string | null; text?: string | null; subject?: string | null; changeset?: string | null; op?: number | null; replaces?: string[] }
interface Step { index: number; status: string; title: string }
interface Change { title: { topic: string }; changeset: { id: string; ops: Step[] } | null }
interface Known { id: string; kind: string; text: string; status: string; given: number; activated?: string | null }
interface Mail { from: Sender; subject: string; text: string; ops: () => object[]; asked?: number; form?: string }
interface Note { text: string; ops: () => object[] }

/** What the assistant says it did, from its steps. */
const SAID: Record<string, string> = { "action.close": "Finished a to-do.", "action.move": "A day may have moved.", "action.drop": "A to-do may not be needed any more." };
const summary = (ops: object[]) => (ops as Array<{ op: string; text?: string }>).map((op) => op.text ?? SAID[op.op]).join(" ");
/** The newsletters and notices of the first read (`--notice-mail`), set aside before the assistant reads them. */
const SET_ASIDE = ["Three neighbors posted today", "Spring sale", "This week's digest"];

const problems: string[] = [];

test.describe.serial("journey: a week with nothing pressed", () => {
  // The journey changes its server's state, so a re-run would start from that used server and prove nothing.
  test.describe.configure({ retries: 0 });
  test.use({ actionTimeout: 30_000 });
  test.afterAll(() => {
    expect(problems.filter((p) => !p.includes("Failed to load resource"))).toEqual([]);
  });

  test("a week with nothing pressed: what is sure is saved and in use, every doubt is one question that stays, and nothing is lost or sent", async ({ page, browser, baseURL }, info) => {
    test.setTimeout(1_200_000);
    collectProblems(page, problems);
    await page.setViewportSize({ width: 1440, height: 900 });
    const made = (await (await fetch(`${FAKE}/__e2e/info`)).json()) as Info;
    const headers = { Authorization: `Bearer ${made.token}`, ...ASIDE };
    const request = page.request;
    const get = async <T>(path: string): Promise<T> => (await (await request.get(`api/${path}`, { headers })).json()) as T;
    const put = async (path: string, data: object) => {
      const sent = await request.post(`api/${path}`, { headers, data });
      expect(sent.ok(), `${path}: ${await sent.text()}`).toBe(true);
      return sent.json();
    };
    const idle = () =>
      expect
        .poll(async () => {
          const { requests } = await get<{ requests: { queued: number; running: number } }>("status");
          return requests.queued + requests.running;
        }, READ)
        .toBe(0);
    const todos = async () => (await get<{ actions: Todo[] }>("open-items")).actions;
    const todo = async (starts: string) => {
      const found = (await todos()).find((a) => a.text.startsWith(starts));
      if (!found) throw new Error(`no open to-do "${starts}" in ${JSON.stringify((await todos()).map((a) => a.text))}`);
      return found;
    };

    // Setup, and the two people the person already writes to put on their side, as anyone would who knows them.
    await setUpWithMail(page, made, JOB);
    await expect.poll(async () => (await get<Array<{ name: string }>>("people")).map((p) => p.name), READ).toEqual(expect.arrayContaining([MORGAN[0], TAYLOR[0]]));
    const { personal, sides } = await get<{ personal: string; sides: Array<{ project: string; name: string }> }>("setup/business");
    const job = sides[0].project;
    for (const [who, side] of [[MORGAN, job], [TAYLOR, personal]] as const) {
      const them = (await get<Array<{ id: string; name: string; version: number }>>("people")).find((p) => p.name === who[0])!;
      await put(`people/${them.id}`, { sides: [side], read_version: them.version });
    }
    await idle();
    await page.close();

    // What each day brings, each with the answer the assistant's reading gives.
    const ids: Record<string, string> = {};
    const say = (quote: string) => ({ evidence: { quote } });
    /** Something asked for by someone nobody knows: the assistant can't tell which side it is for, asked twice, and leaves it open. */
    const form = (from: Sender, what: string): Mail => ({ from, subject: what, text: `Please send back the form for ${what}.`, form: `Send back the form for ${what}`, asked: 2, ops: () => [{ op: "action.add", text: `Send back the form for ${what}`, owners: ["me"], basis: "said", ...say(`Please send back the form for ${what}.`) }] });
    const VAN = `The van for the fair is now wanted on ${on(11)}.`;
    const CORRECTION = "Print checks are always done by Morgan Voss, never by me.";
    const LESSON = "Print checks are done by Morgan Voss, not by the person.";
    const week: Array<{ mail: Mail[]; notes: Note[]; correct?: string }> = [
      {
        mail: [
          { from: MORGAN, subject: "Print order", text: `Please send the print order to the mill by ${on(2)}.`, ops: () => [{ op: "action.add", text: "Send the print order to the mill", project: job, owners: ["me"], due: on(2), basis: "said", ...say(`Please send the print order to the mill by ${on(2)}.`) }] },
          { from: TAYLOR, subject: "Hall key", text: "Please return the hall key.", ops: () => [{ op: "action.add", text: "Return the hall key", project: personal, owners: ["me"], basis: "said", ...say("Please return the hall key.") }] },
          form(new_("Wren Aldous"), "the visit"),
          form(["Idris", "idris@quarryfold.example.com"], "the rota"),
          form(new_("Ottoline Pask"), "the parking"),
          form(new_("Bram Venn"), "the lights"),
        ],
        notes: [
          { text: `Book the van for the fair on ${on(9)}`, ops: () => [{ op: "action.add", text: "Book the van for the fair", owners: ["me"], due: on(9), basis: "said", ...say(`Book the van for the fair on ${on(9)}`) }] },
          { text: "The mill means Harbor Paper Mill", ops: () => [{ op: "glossary.add", text: "The mill means Harbor Paper Mill.", term: "the mill", meaning: "Harbor Paper Mill", ...say("The mill means Harbor Paper Mill") }] },
        ],
      },
      {
        mail: [
          { from: MORGAN, subject: "Print order sent", text: "I sent the print order to the mill this morning.", ops: () => [{ op: "action.close", id: ids.order, ...say("I sent the print order to the mill this morning.") }] },
          { from: MORGAN, subject: "Second print order", text: "Please check the second print order.", ops: () => [{ op: "action.add", text: "Check the second print order", project: job, owners: ["me"], basis: "said", ...say("Please check the second print order.") }] },
          form(new_("Sunniva Hale"), "the stage"),
          form(new_("Wren Aldous"), "the second visit"),
        ],
        notes: [],
      },
      {
        mail: [
          { from: MORGAN, subject: "The van", text: VAN, ops: () => [{ op: "action.move", id: ids.van, due: on(11), ...say(VAN) }] },
          form(new_("Corin Tarn"), "the ladder"),
          form(new_("Maren Holt"), "the chairs"),
        ],
        notes: [],
        correct: "Second print order",
      },
      {
        mail: [
          { from: TAYLOR, subject: "Hall key again", text: "Maybe the hall key isn't needed back any more.", ops: () => [{ op: "action.drop", id: ids.key, reason: "Not needed any more", ...say("Maybe the hall key isn't needed back any more.") }] },
          { from: MORGAN, subject: "The van, once more", text: `Once more: the van for the fair is now wanted on ${on(11)}.`, ops: () => [{ op: "action.move", id: ids.van, due: on(11), ...say(`the van for the fair is now wanted on ${on(11)}`) }] },
        ],
        notes: [],
      },
      {
        mail: [
          form(["Idris", "idris@quarryfold.example.com"], "the banners"),
          { from: MORGAN, subject: "Lanterns", text: "Robin Vale will bring the lanterns.", ops: () => [{ op: "action.add", text: "Bring the lanterns", project: job, owners: ["Robin Vale"], basis: "said", ...say("Robin Vale will bring the lanterns.") }] },
        ],
        notes: [{ text: "Sweep the shed on Saturday", ops: () => [{ op: "action.add", text: "Sweep the shed", owners: ["me"], due: on(5), basis: "said", ...say("Sweep the shed on Saturday") }] }],
      },
      { mail: [form(new_("Tamsin Orrell"), "the signs"), form(new_("Bram Venn"), "the spare lights")], notes: [] },
      {
        mail: [{ from: MORGAN, subject: "Third print order", text: "Please check the third print order.", asked: 2, ops: () => [{ op: "action.add", text: "Check the third print order", owners: ["Morgan Voss"], basis: "said", ...say("Please check the third print order.") }] }],
        notes: [],
      },
    ];

    /** Each question let in, with the day it was first seen. */
    const asked = new Map<string, { day: number; kind: string; text: string }>();
    const record: object[] = [];
    let last: QueueLine[] = [];

    for (const [index, today] of week.entries()) {
      const day = index + 1;
      // The night passes: the mail is there when the app wakes, and is read on its own schedule.
      const now = await serverNow(baseURL!);
      const morning = new Date(mondayAt).getTime() - 3 * 3_600_000 + index * DAY;
      const at = Math.max(morning, now);
      for (const mail of today.mail) {
        // Given no project, the assistant is asked for one once before its answer stands, so the same answer waits for both.
        for (let round = 0; round < (mail.asked ?? 1); round++) await post("script", { when: mail.text, answer: { summary: summary(mail.ops()), ops: mail.ops() } });
        await post("mail-later", { sender: mail.from, subject: mail.subject, text: mail.text, at });
      }
      if (index) expect((await request.post(new URL("/__e2e/move-clock", baseURL).href, { data: { minutes: (at - now) / 60_000 } })).ok()).toBe(true);
      else {
        // The first day is under way: its mail is read again hours later, which only the reads' own times can say.
        const accounts = [...new Set((await get<Array<{ account?: string | null }>>("watch")).map((s) => s.account).filter(Boolean))];
        for (const account of accounts) await request.post(new URL("/__e2e/age-runs", baseURL).href, { data: { account, minutes: 6 * 60 } });
      }

      // The app is opened: a page of its own, whose clock is the server's.
      const context = await browser.newContext({ baseURL, ignoreHTTPSErrors: true, viewport: { width: 1440, height: 900 } });
      await followServer(context, baseURL);
      const opened = await context.newPage();
      collectProblems(opened, problems);
      await opened.goto(`?token=${made.token}#today`);
      await expect(opened.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeVisible(LOADED);

      // What the person types themselves: a note, and once, words about what the assistant got wrong.
      for (const note of today.notes) {
        await post("script", { when: note.text, answer: { summary: summary(note.ops()), ops: note.ops() } });
        await put("handin", { note: note.text, pasted: "" });
      }
      if (today.correct) {
        const wrong = (await get<Change[]>("changes")).find((c) => c.title.topic.includes(today.correct!) && c.changeset)!;
        // The learning run says what kind of correction it is; the message read again holds the person's words alone.
        await post("script", { when: "The person sent the assistant's work back with a note.", answer: { summary: "A lesson.", topic: "print checks", ops: [{ op: "lesson.add", text: LESSON, guard: "Name Morgan Voss for a print check.", ...say(CORRECTION) }] } });
        await post("script", { when: CORRECTION, answer: { summary: "Read again.", ops: [{ op: "action.add", text: "Check the second print order", project: job, owners: ["Morgan Voss"], basis: "said", ...say("Please check the second print order.") }] } });
        await put(`changesets/${wrong.changeset!.id}/send-back`, { note: CORRECTION });
      }

      // Everything of the day has been read.
      const readToday = async () => {
        const rows = (await get<Change[]>("changes")).filter((r) => r.changeset);
        return [...today.mail.map((m) => m.subject), ...today.notes.map((n) => n.text)].filter((s) => !rows.some((r) => r.title.topic.includes(s)));
      };
      await expect.poll(readToday, { ...READ, message: `day ${day}: everything that came in was read` }).toEqual([]);
      await idle();
      if (day === 1) {
        ids.order = (await todo("Send the print order")).id;
        ids.key = (await todo("Return the hall key")).id;
        ids.van = (await todo("Book the van")).id;
      }

      // Today: what was asked before is still there, and so is one question about everyone unknown who has written so far.
      last = await get<QueueLine[]>("today/queue");
      const questions = last.filter((line) => ASKS.includes(line.kind));
      const fresh = questions.filter((line) => !asked.has(line.key) && !(line.replaces ?? []).some((key) => asked.has(key)));
      record.push({ day, new: fresh.map((l) => [l.kind, l.state, l.subject, l.text, l.count]), standing: questions.length, others: last.filter((l) => !ASKS.includes(l.kind)).map((l) => [l.kind, l.state, l.subject ?? l.text]) });
      await writeFile(info.outputPath("week.json"), JSON.stringify(record, null, 1));
      const wrote = new Set(week.slice(0, day).flatMap((d) => d.mail).filter((m) => m.form).map((m) => m.from[1]));
      for (const address of wrote) expect(last.filter((l) => ABOUT_PEOPLE.includes(l.kind) && l.sender_address === address), `day ${day}: one question about ${address}`).toHaveLength(1);
      for (const [key, was] of asked) expect(questions.some((line) => line.key === key || (line.replaces ?? []).includes(key)), `day ${day}: "${was.text}", asked on day ${was.day}, is still asked`).toBe(true);
      for (const line of fresh) asked.set(line.key, { day, kind: line.kind, text: line.subject ?? line.text ?? line.key });
      expect(new Set(last.map((line) => line.key)).size, `day ${day}: no line twice`).toBe(last.length);

      // And what the person sees: the same questions, each about one thing, nothing to approve, nothing that says it goes away.
      await expect(opened.getByText(/^Reading \d+ new items?/), `day ${day}: the page has caught up with what was read`).toHaveCount(0, LOADED);
      // Lines that came while the page was open wait behind "Show new items", so nothing moves under the person; opened again, they are there.
      await opened.reload();
      // The questions about people are one closed row that says how many there are, and opens them in place.
      const about = last.filter((l) => ABOUT_PEOPLE.includes(l.kind)).length;
      const group = opened.locator('[data-row-fold="questions"]');
      await expect(group).toContainText(`${about} questions about who people are`, LOADED);
      await expect(opened.locator('[data-queue-line="whose"]')).toHaveCount(0);
      await group.getByRole("button", { name: "Show all", exact: true }).click();
      const more = opened.getByRole("button", { name: /^Show \d+ more\b/ });
      if (await more.isVisible()) await more.click();
      for (const line of questions) await expect(opened.locator(`[data-queue-line="${line.kind}"]`), `day ${day}: a line for each question`).toHaveCount(last.filter((l) => l.kind === line.kind).length, LOADED);
      await nothingToApprove(opened);
      await expect(opened.getByText(/goes away/i)).toHaveCount(0);
      if ([1, 4, 7].includes(day)) await opened.screenshot({ path: info.outputPath(`today-day-${day}.png`), fullPage: true });
      if (day === week.length) {
        for (const width of [1440, 390]) {
          await opened.setViewportSize({ width, height: 900 });
          // The layout of the new width is drawn a moment after the window has it.
          await expect.poll(() => opened.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), { message: `no sideways scroll at ${width}` }).toBe(true);
        }
        await opened.screenshot({ path: info.outputPath("today-day-7-390.png"), fullPage: true });
        await opened.setViewportSize({ width: 1440, height: 900 });
        await expect((await openWork(opened)).first()).toBeVisible(LOADED);
        await nothingToApprove(opened);
        await opened.screenshot({ path: info.outputPath("handled-day-7.png"), fullPage: true });
        await openView(opened, "Knowledge");
        await expect(opened.getByText(LESSON)).toBeVisible(LOADED);
        await nothingToApprove(opened);
        await opened.screenshot({ path: info.outputPath("knowledge-day-7.png"), fullPage: true });
      }
      await context.close();
    }

    // What the words said plainly is saved: finished, filed on the side of whoever it is from, and put right as the person said.
    const open = await todos();
    await writeFile(info.outputPath("todos.json"), JSON.stringify(open, null, 1));
    await writeFile(info.outputPath("today-queue.json"), JSON.stringify(last, null, 1));
    expect(open.some((a) => a.id === ids.order), "what the message said is done is finished").toBe(false);
    const morgan = (await get<Array<{ id: string; name: string }>>("people")).find((p) => p.name === MORGAN[0])!.id;
    for (const which of ["second", "third"]) {
      const check = await todo(`Check the ${which} print order`);
      expect(check.owners, `the ${which} print check is Morgan's`).toEqual([{ person: morgan, name: MORGAN[0], team: null }]);
      expect(check.project, `the ${which} print check is the job's`).toBe(job);
    }
    // What it learned is in use: the person's word and the lesson of their correction, given to what was read after.
    const known = await get<Known[]>("knowledge");
    await writeFile(info.outputPath("knowledge.json"), JSON.stringify(known, null, 1));
    for (const text of [LESSON, "Harbor Paper Mill"]) {
      const learned = known.filter((k) => k.text.includes(text));
      expect(learned.map((k) => k.status), `"${text}" is in use`).toEqual(["active"]);
      expect(learned[0].given, `"${text}" was given to a later reading`).toBeGreaterThan(0);
    }

    // What was in doubt stands as it was: the day the person set, the to-do that may not be needed, and no side on a guess.
    expect((await todo("Book the van")).due, "the person's own day stands").toBe(on(9));
    expect((await todo("Return the hall key")).id).toBe(ids.key);
    const forms = week.flatMap((d) => d.mail).filter((m) => m.form);
    for (const { form: what } of forms) expect((await todo(what!)).project, `"${what}" is on no side on a guess`).toBeNull();
    // Each doubt is one question about one thing: one for the van however often it was said, one for the key, one for each sender.
    const questions = last.filter((line) => ASKS.includes(line.kind));
    expect(questions.filter((l) => l.kind === "held" && (l.text ?? "").includes("van")), "one question about the van").toHaveLength(1);
    expect(questions.filter((l) => l.kind === "held" && (l.text ?? "").includes("hall key")), "one question about the key").toHaveLength(1);
    for (const line of questions.filter((l) => l.kind === "held")) expect(line.count, `"${line.text}" is about one thing`).toBe(1);
    const about = last.filter((l) => ABOUT_PEOPLE.includes(l.kind));
    for (const [name, address] of new Map(forms.map((m) => [m.from[1], m.from])).values()) expect(about.filter((l) => l.sender_address === address), `one question about ${name}`).toHaveLength(1);
    // Every step that waits is behind one of those lines: a second message that said the same joined the first one's (`copies`).
    const waiting = (await get<Change[]>("changes")).flatMap((c) => (c.changeset?.ops ?? []).filter((op) => op.status === "held"));
    const held = questions.filter((l) => l.kind === "held");
    expect(held.reduce((n, l) => n + (l.copies ?? 1), 0), `each of ${JSON.stringify(waiting.map((op) => op.title))} is behind a question`).toBe(waiting.length);
    expect(held.find((l) => (l.text ?? "").includes("van"))!.copies, "both messages about the van are one question").toBe(2);

    // Nothing was lost, and nothing went out.
    // Each input by the change it made: Handled for you titles a note by what was done with it, not by the note's own words.
    const did = new Set((await get<{ days: Array<{ items: Array<{ changeset: string }> }> }>("handled/work")).days.flatMap((d) => d.items.map((i) => i.changeset)));
    const all = (await get<Change[]>("changes")).filter((c) => c.changeset);
    for (const [index, today] of week.entries())
      for (const came of [...today.mail.map((m) => m.subject), ...today.notes.map((n) => n.text)]) expect(all.some((c) => c.title.topic.includes(came) && did.has(c.changeset!.id)), `day ${index + 1}: "${came}" is a row of what was done`).toBe(true);
    // And the mail it chose not to read is listed as set aside.
    const aside = (await get<{ groups: Array<{ items: Array<{ title: string }> }> }>("handled?tab=set_aside")).groups.flatMap((g) => g.items.map((i) => i.title));
    expect(aside.filter((title) => SET_ASIDE.some((words) => title.includes(words))), "the newsletters and notices are listed").toHaveLength(SET_ASIDE.length);
    const seen = (await (await fetch(`${FAKE}/__e2e/mail-acts`)).json()) as MailActsSeen;
    expect({ acts: seen.acts, undone: seen.undone }).toEqual({ acts: [], undone: [] });
  });
});
