// Browser timing of Today on a seeded workspace (S-1188): when the first screen's ten reads have all answered, and when the
// page calls itself ready, from the page's load; and what a return to Today costs. It reports numbers; it is no pass or fail.
//
//   uv run python -m tools.perf.seed mature /path/to/new-folder
//   uv run python -m tools.perf.serve_seeded /path/to/copy-of-it 8831        (a server; stop it by its process id)
//   npm --prefix web run build; PLAYWRIGHT_CHROMIUM_EXECUTABLE=... node tools/perf/browser_today.mjs 8831 5
//
// The reads listed are `api/first_screen.py`.
//
// Optional flags after the run count (S-1199):
//   --pause [seed]        wait a random 4 to 8 s (seeded, so a run can be repeated) before each launch, as a person clicks
//   --steps <file>        the worker steps a served app wrote (`serve_seeded <copy> <port> worker steps=<file>`); each launch's
//                         window is compared with them as a reference count. The count that decides is made afterwards from the
//                         final file: `uv run python -m tools.perf.steps <file> <this output saved as JSON>`
//   --hold <seconds>      open Today once and leave it open, with nobody clicking, for that long (the drain-rate pass), then exit
import { createRequire } from "node:module";
const require = createRequire(new URL("../../web/package.json", import.meta.url));
const { chromium } = require("playwright");
import { readFileSync, existsSync } from "node:fs";
const port = process.argv[2], runs = Number(process.argv[3] || 3);
const flag = (name) => process.argv.indexOf(name);
const pauseAt = flag("--pause"), stepsAt = flag("--steps"), holdAt = flag("--hold");
let seed = pauseAt >= 0 && /^\d+$/.test(process.argv[pauseAt + 1] || "") ? Number(process.argv[pauseAt + 1]) : 1;
const random = () => { seed |= 0; seed = (seed + 0x6d2b79f5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
const stepsFile = stepsAt >= 0 ? process.argv[stepsAt + 1] : null;
const stepsOverlapping = (a, b) => {
  if (!stepsFile || !existsSync(stepsFile)) return null;
  const rows = readFileSync(stepsFile, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l)).filter((r) => r.end !== undefined);
  return rows.filter((r) => r.start * 1000 <= b && r.end * 1000 >= a).length;
};
const FIRST = ["/api/today/queue","/api/plugin-today","/api/watch/account-health","/api/stages/records","/api/stages/ready","/api/stages/requests","/api/acts","/api/setup","/api/status","/api/me"];
const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE });
const out = [];
if (holdAt >= 0) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  await page.goto(`http://127.0.0.1:${port}/?token=e2e-token#today`);
  await page.waitForFunction(() => { const m = document.getElementById("main"); return m && m.getAttribute("data-ready") === location.hash.split("?", 1)[0]; }, undefined, { timeout: 180000 });
  await new Promise((done) => setTimeout(done, Number(process.argv[holdAt + 1]) * 1000));
  await ctx.close();
  await browser.close();
  process.exit(0);
}
for (let i = 0; i < runs; i++) {
  let pausedS = 0;
  if (pauseAt >= 0) { pausedS = 4 + random() * 4; await new Promise((done) => setTimeout(done, pausedS * 1000)); }
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  let count = 0; const reqs = [];
  page.on("request", (r) => { if (r.url().includes("/api/")) reqs.push({ t: Date.now(), p: new URL(r.url()).pathname, m: r.method() }); });
  await page.addInitScript(() => {
    // When Today's lines (or its empty card) are first on screen, from the start of the page.
    new MutationObserver(() => {
      if (window.__drawn === undefined && document.querySelector("[data-queue-line], [data-queue-list]")) window.__drawn = Math.round(performance.now());
    }).observe(document, { childList: true, subtree: true });
  });
  const t0 = Date.now();
  await page.goto(`http://127.0.0.1:${port}/?token=e2e-token#today`);
  await page.waitForFunction(() => { const m = document.getElementById("main"); return m && m.getAttribute("data-ready") === location.hash.split("?", 1)[0]; }, undefined, { timeout: 180000 });
  const launchReady = Date.now() - t0;
  const launchEnd = Date.now();
  const launch = await page.evaluate((FIRST) => {
    const e = performance.getEntriesByType("resource").filter((x) => FIRST.includes(new URL(x.name).pathname));
    const ends = e.map((x) => x.responseEnd);
    return { firstScreen: Math.max(...ends), n: e.length, firstStart: Math.min(...e.map((x) => x.startTime)) };
  }, FIRST);
  // return to Today: go to Schedule then back
  await page.evaluate(() => { location.hash = "#schedule"; });
  await page.waitForFunction(() => document.getElementById("main")?.getAttribute("data-ready") === "#schedule", undefined, { timeout: 180000 });
  const mark = await page.evaluate(() => performance.now());
  const back0 = Date.now();
  await page.evaluate(() => { location.hash = "#today"; });
  await page.waitForFunction(() => document.getElementById("main")?.getAttribute("data-ready") === "#today", undefined, { timeout: 180000 });
  const backReady = Date.now() - back0;
  const back = await page.evaluate((a) => {
    const e = performance.getEntriesByType("resource").filter((x) => x.startTime >= a.mark && ["/api/today/queue","/api/plugin-today","/api/watch/account-health","/api/stages/records","/api/stages/ready","/api/stages/requests","/api/acts","/api/setup","/api/status","/api/me"].includes(new URL(x.name).pathname));
    return { n: e.length, firstScreen: e.length ? Math.max(...e.map((x) => x.responseEnd)) - a.mark : 0 };
  }, { mark });
  out.push({ launchStartMs: t0, launchEndMs: launchEnd, backStartMs: back0, backEndMs: back0 + backReady, pausedBeforeS: pauseAt >= 0 ? Math.round(pausedS * 100) / 100 : undefined, stepsOverlappedLaunch: stepsOverlapping(t0, launchEnd) ?? undefined, stepsOverlappedBack: stepsOverlapping(back0, back0 + backReady) ?? undefined, launchDrawnMs: await page.evaluate(() => window.__drawn ?? null), launchFirstScreenMs: Math.round(launch.firstScreen), launchReadyMs: launchReady, firstScreenReads: launch.n, backFirstScreenMs: Math.round(back.firstScreen), backReadyMs: backReady, backReads: back.n, totalApiRequests: reqs.length });
  await ctx.close();
}
console.log(JSON.stringify(out, null, 1));
await browser.close();
