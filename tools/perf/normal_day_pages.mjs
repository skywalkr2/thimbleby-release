// The page a person has open on a normal day (S-1205), kept open for a whole run and driven by `normal_day.py`.
//
//   node tools/perf/normal_day_pages.mjs <port>
//
// One page, signed in, which stays on Today. Today has no add box, so a to-do is saved on the to-dos screen the way a
// person does: the page goes there, one side is picked, the to-do is typed into the add box and saved, and the page goes
// back to Today. Commands come as JSON lines on stdin, each with an `id`; each is answered by one JSON line with the
// same `id`. It reports numbers and changes nothing in the app but what the commands do.
//
//   {"cmd":"save","text":T}            go to the to-dos screen, type T into its add box and press Enter; ms until the page
//                                      says T was added and its list counts one more (a long list comes in pages, so the row
//                                      itself may stand on a later one); then take it back (Undo) and return to Today (not timed)
//   {"cmd":"refresh","text":T,...}     add a to-do over the API (a second client) due today; ms until Today counts it,
//                                      then take it back (Undo) and wait for the list to drop it
//   {"cmd":"quiet","ms":N}             wait until the page has had no read out and none answered for N ms
//   {"cmd":"counts"}                   what Today shows now
//   {"cmd":"dump"}                     every API request the page made, and every change of Today, since the last dump
//   {"cmd":"resign"}                   open Today again with the token (a new session, as the browser's next visit would): the
//                                      app keeps the newest 20 sessions and each timed opening signs in as one
//   {"cmd":"quit"}
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
const require = createRequire(new URL("../../web/package.json", import.meta.url));
const { chromium } = require("playwright");
const port = process.argv[2];
const base = `http://127.0.0.1:${port}`;
const H = { Authorization: "Bearer e2e-token", "Content-Type": "application/json" };
const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE });

async function open(hash) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  const log = [];
  const started = new Map();
  page.on("request", (r) => { if (r.url().includes("/api/") && !r.url().includes("/api/events")) started.set(r, Date.now()); });
  const done = (r, ok) => {
    const t = started.get(r);
    if (t === undefined) return;
    started.delete(r);
    const u = new URL(r.url());
    log.push({ p: u.pathname + u.search, m: r.method(), start: t, end: Date.now(), ok, background: r.headers()["x-thimbleby-read"] === "background" });
  };
  page.on("requestfinished", (r) => done(r, true));
  page.on("requestfailed", (r) => done(r, false));
  const changes = [];
  await page.exposeFunction("__changed", (t, s) => changes.push({ t, s }));
  await page.addInitScript(() => {
    // Every change of what the main area shows, so a measurement can say when the news arrived.
    let last = "";
    let queued = false;
    const tick = () => {
      queued = false;
      const m = document.getElementById("main");
      if (!m) return;
      const t = m.innerText;
      let h = 0;
      for (let i = 0; i < t.length; i++) h = (h * 31 + t.charCodeAt(i)) | 0;
      const s = `${document.querySelectorAll("[data-queue-line]").length}|${t.length}|${h}`;
      if (s !== last) { last = s; window.__changed(Date.now(), s); }
    };
    new MutationObserver(() => { if (!queued) { queued = true; requestAnimationFrame(tick); } }).observe(document, { childList: true, subtree: true, characterData: true });
  });
  await page.goto(`${base}/?token=e2e-token#${hash}`);
  await page.waitForFunction((h) => document.getElementById("main")?.getAttribute("data-ready") === `#${h}`, hash, { timeout: 300000 });
  return { page, log, changes, forget: () => started.clear(), out: () => [...started.keys()].map((r) => `${r.method()} ${new URL(r.url()).pathname}`) };
}

const today = await open("today");
const ready = (page, hash) => page.waitForFunction((h) => document.getElementById("main")?.getAttribute("data-ready") === `#${h}`, hash, { timeout: 300000 });
async function pickSide(page, which) {
  // The header's one control opens the list of sides; the person clicks a row, then Done.
  await page.locator("[data-side-select]").first().click();
  await page.locator(`[data-side-option]${which}`).first().click();
  await page.locator("[data-side-done]").first().click();
  await page.waitForFunction(() => !document.querySelector("[role=dialog]"), undefined, { timeout: 30000 });
}
// What the to-dos tab counts: every open to-do of the list, whichever page of it shows. Above 99 the whole number is in the tab's own name.
const TAB = "[data-open-items] button[aria-pressed=true]";
const listed = (tab) => { const found = document.querySelector(tab); return Number((found?.getAttribute("aria-label") ?? found?.innerText ?? "").replace(/\D/g, "")); };
const shows = (page, text, before) => page.waitForFunction(([t, tab, n]) => { const found = document.querySelector(tab); return document.body.innerText.includes(t) && Number((found?.getAttribute("aria-label") ?? found?.innerText ?? "").replace(/\D/g, "")) > n; }, [text, TAB, before], { timeout: 120000, polling: "raf" });

// The number of open to-dos Today says under its lines. A year's Today has no room for one more to-do due today (the brief
// lists a few of them), so the count is what a new one changes on every such page.
const SAID = "([\\d,.]+) open to-dos";
const openCount = (said) => Number(((document.getElementById("main")?.innerText ?? "").match(new RegExp(said)) ?? ["", "0"])[1].replace(/\D/g, ""));
const counts = (page, moreThan) => page.waitForFunction(([said, n]) => Number(((document.getElementById("main")?.innerText ?? "").match(new RegExp(said)) ?? ["", "0"])[1].replace(/\D/g, "")) > n, [SAID, moreThan], { timeout: 120000, polling: "raf" });
const countsAgain = (page, atMost) => page.waitForFunction(([said, n]) => { const found = (document.getElementById("main")?.innerText ?? "").match(new RegExp(said)); return !!found && Number(found[1].replace(/\D/g, "")) <= n; }, [SAID, atMost], { timeout: 120000, polling: "raf" });

async function call(path, method = "GET", body) {
  const r = await fetch(base + path, { method, headers: H, body: body === undefined ? undefined : JSON.stringify(body) });
  return { status: r.status, json: await r.json().catch(() => null) };
}

const commands = {
  async save({ text }) {
    const page = today.page;
    await page.evaluate(() => { location.hash = "#work/open"; });
    await ready(page, "work/open");
    // A to-do typed into the add box with every side showing has no place and opens the full form, so, as a person does,
    // one side is picked first and the box then saves straight into it. The pick is the app's and shows on Today too, so it
    // is put back to every side afterwards.
    await pickSide(page, ":not([data-side-option=all])");
    const input = page.locator("[data-inline-add] input");
    // Typing a line takes a person longer than the page takes to read what it opened with, and the count is the list's own then.
    for (const stop = Date.now() + 10000; today.out().length && Date.now() < stop; ) await new Promise((d) => setTimeout(d, 50));
    await input.fill(text);
    const before = await page.evaluate(listed, TAB);
    // When the save's own answer arrived, so the figure splits into the save and the page's reads after it.
    let answeredAt = null;
    const answered = page
      .waitForResponse((r) => r.url().endsWith("/api/todos") && r.request().method() === "POST")
      .then((r) => { answeredAt = Date.now(); return r; })
      .catch(() => null);
    const t0 = Date.now();
    await input.press("Enter");
    let end = null;
    try {
      await shows(page, text, before);
      end = Date.now();
    } catch (e) {
      end = null;
    }
    // Taken back so the list does not grow with the run, and back to Today: not part of the figure.
    const made = await (await answered)?.json().catch(() => null);
    for (const cs of [...(made?.changesets ?? [])].reverse()) await call(`/api/changesets/${cs}/undo`, "POST", { ops: null });
    await pickSide(page, "[data-side-option=all]");
    await page.evaluate(() => { location.hash = "#today"; });
    await ready(page, "today");
    const answerMs = answeredAt === null ? null : answeredAt - t0;
    if (end === null) return { timedOut: true, answerMs, start: t0, end: Date.now() };
    return { ms: end - t0, answerMs, afterAnswerMs: answerMs === null ? null : end - answeredAt, start: t0, end };
  },
  async refresh({ text, person, when }) {
    const before = await today.page.evaluate(openCount, SAID);
    const t0 = Date.now();
    const made = await call("/api/todos", "POST", { text, owners: [person], when: when ?? "today" });
    const answered = Date.now();
    let shown = null;
    let state = null;
    try {
      await counts(today.page, before);
      shown = Date.now();
    } catch (e) {
      // The news never came in two minutes: said, with what the page says about its connection.
      state = await today.page.evaluate(() => (document.body.innerText.match(/Connection[^\n]*|Offline[^\n]*|Reconnecting[^\n]*/) ?? [""])[0]);
    }
    // Taken back so Today does not grow with the run: not part of the figure.
    for (const cs of [...(made.json?.changesets ?? [])].reverse()) await call(`/api/changesets/${cs}/undo`, "POST", { ops: null });
    await countsAgain(today.page, before).catch(() => null);
    if (shown === null) return { timedOut: true, state, start: t0, end: Date.now() };
    return { status: made.status, fromSentMs: shown - t0, fromAnsweredMs: shown - answered, answerMs: answered - t0, start: t0, end: shown };
  },
  async resign() {
    const t0 = Date.now();
    today.forget(); // what the page left behind had asked for is nobody's any more
    await today.page.goto(`${base}/?token=e2e-token#today`);
    await ready(today.page, "today");
    return { start: t0, end: Date.now() };
  },
  async quiet({ ms, timeout }) {
    const stop = Date.now() + (timeout ?? 60000);
    for (;;) {
      const now = Date.now();
      const last = Math.max(0, ...today.log.map((r) => r.end).slice(-40));
      if (today.out().length === 0 && now - last >= ms) return { waited: true };
      if (now > stop) return { waited: false, out: today.out() };
      await new Promise((d) => setTimeout(d, 100));
    }
  },
  async counts() {
    return { today: await today.page.evaluate(() => ({ lines: document.querySelectorAll("[data-queue-line]").length, header: (document.getElementById("main")?.innerText ?? "").split("\n").slice(0, 3).join(" | ") })) };
  },
  async dump() {
    return { today: today.log.splice(0), todayChanges: today.changes.splice(0) };
  },
};

const rl = createInterface({ input: process.stdin });
const reply = (id, body) => process.stdout.write(JSON.stringify({ id, ...body }) + "\n");
reply(0, { ready: true });
for await (const line of rl) {
  if (!line.trim()) continue;
  const msg = JSON.parse(line);
  if (msg.cmd === "quit") break;
  // Commands run one at a time for each page; the caller sends the next once an answer is back.
  commands[msg.cmd](msg).then((r) => reply(msg.id, { ok: true, ...r }), (e) => reply(msg.id, { ok: false, error: String(e).slice(0, 300) }));
}
await browser.close();
process.exit(0);
