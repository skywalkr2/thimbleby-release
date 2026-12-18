import { api } from "./api";
import { FIRST_SCREEN_PATHS, holdOthersForFirstScreen, MAX_HOLD_MS, resetReadOrder } from "./read-order";

/** A server whose answers are let go by hand, in the order they are asked; `asked` is the order the requests reached it. */
function server() {
  const asked: string[] = [];
  const open: Array<{ path: string; answer: () => void }> = [];
  globalThis.fetch = vi.fn((url: unknown) => {
    const path = String(url).replace(/^api\//, "");
    asked.push(path);
    return new Promise((resolve) => {
      open.push({ path, answer: () => resolve(new Response("[]", { status: 200, headers: { "content-type": "application/json" } })) });
    });
  }) as unknown as typeof fetch;
  return { asked, answerAll: () => open.splice(0).forEach((r) => r.answer()) };
}

beforeEach(() => {
  vi.useFakeTimers();
  resetReadOrder();
});
afterEach(() => {
  resetReadOrder();
  vi.useRealTimers();
});

test("reads beside Today's first screen wait until its reads have answered, whatever order they were asked in", async () => {
  const s = server();
  holdOthersForFirstScreen();
  // The menu's counts and the brief are asked first, as a component that mounts earlier would.
  const other = [api.brief(), api.waiting()].map((p) => p.catch(() => null));
  const first = [api.todayQueue(), api.pluginToday(), api.accountHealth()].map((p) => p.catch(() => null));
  await vi.advanceTimersByTimeAsync(10);
  expect(s.asked).toEqual(["today/queue", "plugin-today", "watch/account-health"]);
  s.answerAll();
  await vi.advanceTimersByTimeAsync(10);
  expect(s.asked.slice(3)).toEqual(expect.arrayContaining([expect.stringContaining("brief"), expect.stringContaining("waiting")]));
  expect(s.asked.length).toBe(5);
  s.answerAll();
  await Promise.all([...first, ...other]);
});

test("a read the first screen asks for only after another answered still goes before the others", async () => {
  const s = server();
  holdOthersForFirstScreen();
  const a = api.me().catch(() => null);
  const b = api.brief().catch(() => null);
  await vi.advanceTimersByTimeAsync(10);
  expect(s.asked).toEqual(["me"]);
  s.answerAll();
  // The answer starts the next first-screen read within the same turn.
  await Promise.resolve();
  const c = api.setup().catch(() => null);
  await vi.advanceTimersByTimeAsync(10);
  expect(s.asked).toEqual(["me", "setup"]);
  s.answerAll();
  await vi.advanceTimersByTimeAsync(10);
  expect(s.asked).toEqual(["me", "setup", "brief"]);
  s.answerAll();
  await Promise.all([a, b, c]);
});

test("nothing is held when Today asks for none of its first-screen reads (all are fresh)", async () => {
  const s = server();
  holdOthersForFirstScreen();
  const other = api.brief().catch(() => null);
  await vi.advanceTimersByTimeAsync(200);
  expect(s.asked).toEqual(["brief"]);
  s.answerAll();
  await other;
});

test("a first-screen read that never answers holds the others for a limited time only", async () => {
  const s = server();
  holdOthersForFirstScreen();
  const first = api.status().catch(() => null);
  const other = api.brief().catch(() => null);
  await vi.advanceTimersByTimeAsync(MAX_HOLD_MS - 100);
  expect(s.asked).toEqual(["status"]);
  await vi.advanceTimersByTimeAsync(200);
  expect(s.asked).toEqual(["status", "brief"]);
  s.answerAll();
  await Promise.all([first, other]);
});

test("on another screen nothing waits for anything", async () => {
  const s = server();
  const first = api.status().catch(() => null);
  const other = api.brief().catch(() => null);
  await vi.advanceTimersByTimeAsync(10);
  expect(s.asked).toEqual(["status", "brief"]);
  s.answerAll();
  await Promise.all([first, other]);
});

test("the first screen's reads are the ten the server lists", () => {
  expect(FIRST_SCREEN_PATHS.size).toBe(10);
});

test("the small reads the first screen's lines are drawn with are not held behind it", async () => {
  const s = server();
  holdOthersForFirstScreen();
  const first = api.todayQueue().catch(() => null);
  const small = [api.business(), api.projects(), api.views()].map((p) => p.catch(() => null));
  await vi.advanceTimersByTimeAsync(10);
  expect(s.asked).toEqual(["today/queue", "setup/business", "projects", "views"]);
  s.answerAll();
  await Promise.all([first, ...small]);
});

test("a read made by opening Hand in, Ask or a conversation is asked at once while the first screen is pending", async () => {
  const s = server();
  holdOthersForFirstScreen();
  const first = api.todayQueue().catch(() => null);
  const opened = [
    api.disclosure("hand_in", {}),
    api.asks(),
    api.recordPage("project", "PRJ-1"),
    api.conversation("project", "PRJ-1"),
    api.change("REQ-1"),
    api.changeAsking("Q-1"),
  ].map((p) => p.catch(() => null));
  const other = api.brief().catch(() => null);
  // The header's yes or no is not something the person opened: it waits with the others.
  const header = api.anyChange().catch(() => null);
  await vi.advanceTimersByTimeAsync(10);
  expect(s.asked.map((p) => p.split("?")[0])).toEqual([
    "today/queue",
    "disclosure",
    "asks",
    "record-pages/PRJ-1",
    "records/project/PRJ-1/conversation",
    "changes/REQ-1",
    "changes/asking/Q-1",
  ]);
  s.answerAll();
  await vi.advanceTimersByTimeAsync(10);
  expect(s.asked.map((p) => p.split("?")[0])).toContain("changes/any");
  s.answerAll();
  await Promise.all([first, ...opened, other, header]);
});
