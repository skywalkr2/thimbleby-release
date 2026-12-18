import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { api, BACKGROUND_READ_HEADER } from "./api";
import { catchUp, invalidateFor } from "./live";
import { refreshFamilies } from "./write";

/** Every GET the fake server saw, with whether it carried the background mark. */
let seen: { path: string; background: boolean }[] = [];

beforeEach(() => {
  seen = [];
  globalThis.fetch = vi.fn(async (url: unknown, init?: RequestInit) => {
    const headers = (init?.headers ?? {}) as Record<string, string>;
    seen.push({ path: String(url), background: headers[BACKGROUND_READ_HEADER] === "background" });
    return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "content-type": "application/json" } });
  }) as unknown as typeof fetch;
});

/** A client with one mounted query that reads `status` (its family is "status"). */
function mounted() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  const observer = new QueryObserver(client, { queryKey: ["today/queue"], queryFn: () => api.status() });
  const stop = observer.subscribe(() => undefined);
  return { client, stop };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

test("the first read of a screen on mount is not marked", async () => {
  const { stop } = mounted();
  await settle();
  expect(seen).toEqual([{ path: "api/status", background: false }]);
  stop();
});

test("a read started by a stream event is marked", async () => {
  const { client, stop } = mounted();
  await settle();
  seen = [];
  invalidateFor(client, '{"version": 2, "kinds": ["request"]}');
  await settle();
  expect(seen.length).toBeGreaterThan(0);
  expect(seen.every((one) => one.background)).toBe(true);
  stop();
});

test("a read that joins one already out and then reads again marks both", async () => {
  const { client, stop } = mounted();
  await settle();
  seen = [];
  // Two events in a row: the second finds the first's read out, joins it, then reads once more.
  invalidateFor(client, '{"version": 2, "kinds": ["request"]}');
  invalidateFor(client, '{"version": 3, "kinds": ["request"]}');
  await settle();
  expect(seen.length).toBeGreaterThan(0);
  expect(seen.every((one) => one.background)).toBe(true);
  stop();
});

test("the refresh after the person's own write is not marked", async () => {
  const { client, stop } = mounted();
  await settle();
  seen = [];
  await refreshFamilies(client, ["today/queue"]);
  expect(seen).toEqual([{ path: "api/status", background: false }]);
  seen = [];
  await refreshFamilies(client, null);
  expect(seen.length).toBeGreaterThan(0);
  expect(seen.some((one) => one.background)).toBe(false);
  stop();
});

test("a read the person starts by hand is not marked", async () => {
  const { client, stop } = mounted();
  await settle();
  seen = [];
  await client.refetchQueries({ queryKey: ["today/queue"] });
  expect(seen).toEqual([{ path: "api/status", background: false }]);
  stop();
});

test("a mark never leaks to the read that follows an event's reads", async () => {
  const { client, stop } = mounted();
  await settle();
  invalidateFor(client, '{"version": 2, "kinds": ["request"]}');
  await settle();
  seen = [];
  await client.refetchQueries({ queryKey: ["today/queue"] });
  expect(seen).toEqual([{ path: "api/status", background: false }]);
  stop();
});

test("the hello's catch-up reads are not marked: the person is waiting for them", async () => {
  const { client, stop } = mounted();
  await settle();
  seen = [];
  catchUp(client, "");
  await settle();
  expect(seen.length).toBeGreaterThan(0);
  expect(seen.some((one) => one.background)).toBe(false);
  stop();
});
