// A record's page reads each of its queries once on first load (S-1069): the live stream's hello says which version it connected
// at, and a read that began at or after it is up to date, so the page does not read it again. Project `layout`.
import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const AUTH = { Authorization: "Bearer e2e-token" };

async function firstPerson(request: APIRequestContext): Promise<{ id: string; name: string }> {
  const read = await request.get("api/people", { headers: AUTH });
  expect(read.ok()).toBe(true);
  const people = (await read.json()) as Array<{ id: string; name: string }>;
  expect(people.length).toBeGreaterThan(0);
  return people[0];
}

/** How many loads the test makes at most, waiting for one during which nothing changed on the server. */
const LOADS = 12;

type Load = {
  /** How often each read was asked for. */
  reads: Map<string, number>;
  /** What the server's live stream sent the page. */
  stream: string;
  /** The stream's version each read's answer says it began at. */
  versions: number[];
};

/** Opens the screen as if for the first time and waits until it has taken the stream's hello in and has nothing left to read. */
async function firstLoad(page: Page, path: string): Promise<Load> {
  const reads = new Map<string, number>();
  const versions: number[] = [];
  let pending = 0;
  const isRead = (one: { url(): string; method(): string }) => {
    const url = new URL(one.url());
    return one.method() === "GET" && url.pathname.includes("/api/") && !url.pathname.endsWith("/api/events");
  };
  page.on("request", (one) => {
    if (!isRead(one)) return;
    pending += 1;
    const url = new URL(one.url());
    const key = url.pathname + url.search;
    reads.set(key, (reads.get(key) ?? 0) + 1);
  });
  page.on("response", (one) => {
    const version = one.headers()["x-events-version"];
    if (isRead(one.request()) && version !== undefined) versions.push(Number(version));
  });
  page.on("requestfinished", (one) => isRead(one) && (pending -= 1));
  page.on("requestfailed", (one) => isRead(one) && (pending -= 1));
  await openScreen(page, path);
  await page.waitForFunction(() => ((window as unknown as { __stream?: string }).__stream ?? "").includes("event: hello"));
  // Two frames: the page has taken the hello in and started whatever it reads for it.
  await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
  await expect.poll(() => pending).toBe(0);
  await page.waitForFunction(() => document.getElementById("main")?.hasAttribute("data-ready") ?? false);
  const seen = new Map(reads); // before the stream is read, so a change that caused a read is always in it
  const stream = await page.evaluate(() => (window as unknown as { __stream: string }).__stream);
  return { reads: seen, stream, versions };
}

/** Whether nothing changed on the server from the load's first read to its end: every read began at the version the stream
 * connected at, and the stream has told of no change since. */
function stoodStill(load: Load): boolean {
  const hello = Number(/event: hello\ndata: (\d+)/.exec(load.stream)?.[1]);
  return !load.stream.includes("event: changed") && load.versions.length > 0 && load.versions.every((version) => version === hello);
}

test("a record's page reads each query once on its first load, not again when the stream says hello", async ({ context, request }) => {
  const person = await firstPerson(request);
  // What the stream sends is kept on the page: the stream's answer is read on a copy.
  await context.addInitScript(() => {
    const real = window.fetch.bind(window);
    window.fetch = async (...args: Parameters<typeof fetch>) => {
      const answer = await real(...args);
      const target = typeof args[0] === "string" ? args[0] : args[0] instanceof Request ? args[0].url : String(args[0]);
      if (target.includes("api/events") && answer.body) {
        const reader = answer.clone().body!.getReader();
        const decoder = new TextDecoder();
        const kept = window as unknown as { __stream?: string };
        void (async () => {
          for (;;) {
            const { done, value } = await reader.read();
            if (done) return;
            kept.__stream = (kept.__stream ?? "") + decoder.decode(value, { stream: true });
          }
        })();
      }
      return answer;
    };
  });
  // The page rightly reads again what may have changed since it was read, and the server changes on its own (its worker finishes a
  // request a few seconds after it starts) and through the tests beside this one. So the load that counts is one during which
  // nothing changed, and in that one no read at all may be made twice.
  for (let n = 1; n <= LOADS; n++) {
    const page = await context.newPage();
    await page.setViewportSize({ width: 1440, height: 900 });
    const load = await firstLoad(page, `records/person/${person.id}`);
    await page.close();
    if (!stoodStill(load)) continue;
    const twice = [...load.reads].filter(([, times]) => times > 1);
    console.log(`requests on a record page's first load (load ${n}): ${[...load.reads.values()].reduce((a, b) => a + b, 0)} in ${load.reads.size} reads; more than once: ${twice.length}`);
    expect(twice, `read more than once: ${JSON.stringify(twice)}`).toEqual([]);
    return;
  }
  throw new Error(`the server changed during each of ${LOADS} loads, so none could show whether a read is made twice`);
});
