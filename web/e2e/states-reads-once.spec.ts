// A record's page reads each of its queries once on first load (S-1069): the live stream's hello says which version it connected
// at, and a read that began at or after it is up to date, so the page does not read it again. Project `layout`.
import { expect, type APIRequestContext } from "@playwright/test";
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

test("a record's page reads each query once on its first load, not again when the stream says hello", async ({ page, request }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const person = await firstPerson(request);
  const reads = new Map<string, number>();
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
  page.on("requestfinished", (one) => isRead(one) && (pending -= 1));
  page.on("requestfailed", (one) => isRead(one) && (pending -= 1));
  // The page notes when the stream's hello has come in: the stream's answer is read on a copy.
  await page.addInitScript(() => {
    const real = window.fetch.bind(window);
    window.fetch = async (...args: Parameters<typeof fetch>) => {
      const answer = await real(...args);
      const target = typeof args[0] === "string" ? args[0] : args[0] instanceof Request ? args[0].url : String(args[0]);
      if (target.includes("api/events") && answer.body) {
        const reader = answer.clone().body!.getReader();
        const decoder = new TextDecoder();
        void (async () => {
          let seen = "";
          for (;;) {
            const { done, value } = await reader.read();
            if (done) return;
            seen += decoder.decode(value, { stream: true });
            if (seen.includes("event: hello")) {
              (window as unknown as { __hello: boolean }).__hello = true;
              return;
            }
          }
        })();
      }
      return answer;
    };
  });
  await openScreen(page, `records/person/${person.id}`);
  await page.waitForFunction(() => (window as unknown as { __hello?: boolean }).__hello === true);
  // Two frames: the page has taken the hello in and started whatever it reads for it.
  await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
  await expect.poll(() => pending).toBe(0);
  await page.waitForFunction(() => document.getElementById("main")?.hasAttribute("data-ready") ?? false);
  const twice = [...reads].filter(([, n]) => n > 1);
  console.log(`requests on a record page's first load: ${[...reads.values()].reduce((a, b) => a + b, 0)} in ${reads.size} reads; more than once: ${twice.length}`);
  expect(twice, `read more than once: ${JSON.stringify(twice)}`).toEqual([]);
});
