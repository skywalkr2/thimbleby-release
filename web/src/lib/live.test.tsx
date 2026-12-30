import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { ApiError } from "./api";
import { readWith, tagRead } from "./read-version";
import { BACKGROUND_READ_WINDOW_MS, BURST_HOLD_MS, CONNECT_LIMIT_MS, PROBE_RETRY_MS, REOPEN_MS, RETRY_BEFORE_OFFLINE_MS, catchUp, familiesFor, familiesOf, inFamilies, invalidateFor, kindsOf, queueEvent, readInOrder, readsFailed, servedHere, unmapped, useLive } from "./live";

/** Whether a change to these kinds reads this query again. */
const reads = (kinds: string[], ...key: string[]) => inFamilies(key, new Set(familiesFor(kinds)));

test("each kind of record names the queries it affects", () => {
  expect(familiesFor(["request", "changeset"])).toEqual(expect.arrayContaining(["changes", "today/queue", "plugin-today"]));
  // A request or change is not shown by Today's agenda, the mail that arrived or the stage records; a source is shown by them.
  for (const key of [["today", "agenda"], ["today", "arrived"], ["stages", "records"]]) {
    expect(reads(["request", "changeset", "signal"], ...key)).toBe(false);
    expect(reads(["source"], ...key)).toBe(true);
  }
  for (const kind of ["question", "action"]) expect([reads([kind], "followups"), reads([kind], "today", "queue")]).toEqual([true, true]);
  // A question's or a to-do's own page shows its record, so a change to it is read there too.
  for (const kind of ["question", "action"]) expect(reads([kind], "record", kind, "one")).toBe(true);
  expect(familiesFor(["person"])).toEqual(expect.arrayContaining(["people"]));
  expect(familiesFor(["organization"])).toEqual(expect.arrayContaining(["organizations"]));
  expect(familiesFor(["project"])).toEqual(expect.arrayContaining(["projects"]));
  // A person's or a project's name is on the rows of the other lists, and an open to-do or question is counted on theirs.
  for (const list of ["open-items", "changes", "followups"]) for (const kind of ["person", "project"]) expect(reads([kind], list)).toBe(true);
  for (const counted of ["people", "projects", "open-items"]) for (const kind of ["action", "question"]) expect(reads([kind], counted)).toBe(true);
  // A side counts what is filed under it: the server names it when a to-do comes under a project or leaves one, not for its new date.
  expect([reads(["question"], "business"), reads(["action"], "business")]).toEqual([true, false]);
  // What was learned today is not on a change's row, nor is a stage task's go on any other request's (the server names that one).
  expect([reads(["changeset"], "learned-today"), reads(["lesson"], "learned-today"), reads(["request", "changeset"], "stages", "requests")]).toEqual([false, true, false]);
  // An account says when it last worked, from the runs.
  expect([reads(["run"], "ai-accounts"), reads(["action"], "ai-accounts")]).toEqual([true, false]);
  // A plugin's own kind refreshes the plugin's screens.
  expect(familiesFor(["demo/goal"])).toEqual(expect.arrayContaining(["panel-rows", "plugin-today"]));
});

test("a query about one record reads again when a record of its kind is written, and not for another kind", () => {
  expect([reads(["action"], "record", "action", "a1"), reads(["question"], "record", "action", "a1")]).toEqual([true, false]);
  expect([reads(["action"], "plugin-actions", "action", "a1"), reads(["action"], "plugin-actions", "file", "f1")]).toEqual([true, false]);
  expect(reads(["demo/goal"], "record", "demo/goal", "g1")).toBe(true);
  // A record's own page shows any kind (its activity, what names it), so it always reads again.
  expect([unmapped(["record-page", "action", "a1"]), unmapped(["record", "action", "a1"])]).toEqual([true, false]);
});

test("a signal refreshes Today's lines, and Follow-ups and the people views only when the stream names them for a put-off", () => {
  expect(familiesFor(["signal"])).toEqual(expect.arrayContaining(["today/queue"]));
  expect(familiesFor(["signal"])).not.toContain("followups");
  expect(familiesFor(["signal"])).not.toContain("people");
  const kept = seeded();
  invalidateFor(kept.client, '{"version": 2, "kinds": ["changeset", "signal"]}');
  expect(kept.stale()).toMatchObject({ changes: true, followups: false, people: false });
  const putOff = seeded();
  invalidateFor(putOff.client, '{"version": 2, "kinds": ["signal"], "families": ["followups", "people"]}');
  expect(putOff.stale()).toMatchObject({ changes: true, followups: true, people: true });
});

test("a correction and what was learned from it refresh the lines under cards and the review lists", () => {
  expect(familiesFor(["signal"])).toEqual(expect.arrayContaining(["learned"]));
  for (const kind of ["lesson", "glossary_entry", "routing_entry", "style_note", "rule"]) {
    expect(familiesFor([kind])).toEqual(expect.arrayContaining(["learned", "changes", "today/queue"]));
  }
});

test("the week ahead reads again after what the week is made from, and after what changes what Today holds a line for", () => {
  expect(unmapped(["week-ahead"])).toBe(false);
  for (const kind of ["action", "event", "fact", "person", "snapshot", "glossary_entry", "week_plan", "setting_change"]) {
    expect(reads([kind], "week-ahead")).toBe(true);
  }
  // The card leaves out what Today holds a line for, so a thing whose line went (its ending waits for a Keep) comes back to it.
  for (const kind of ["request", "changeset", "signal"]) expect(reads([kind], "week-ahead")).toBe(true);
  for (const kind of ["job_run", "file"]) expect(reads([kind], "week-ahead")).toBe(false);
});

test("no kinds, or a kind nobody knows, means refresh everything", () => {
  expect(familiesFor([])).toBeNull();
  expect(familiesFor(["person", "something_new"])).toBeNull();
});

test("an event's data is read as kinds, and a bare number names none", () => {
  expect(kindsOf('{"version": 3, "kinds": ["request", "changeset"]}')).toEqual(["request", "changeset"]);
  expect(kindsOf('{"version": 3, "kinds": []}')).toEqual([]);
  expect(kindsOf("7")).toBeNull();
  expect(kindsOf("not json")).toBeNull();
});

function seeded() {
  const client = new QueryClient();
  for (const key of ["changes", "followups", "people", "projects", "settings"]) client.setQueryData([key], []);
  const stale = () => Object.fromEntries(["changes", "followups", "people", "projects", "settings"].map((k) => [k, client.getQueryState([k])!.isInvalidated]));
  return { client, stale };
}

test("an event invalidates only the queries its kinds affect", () => {
  const { client, stale } = seeded();
  invalidateFor(client, '{"version": 2, "kinds": ["organization"]}');
  expect(stale()).toEqual({ changes: false, followups: true, people: true, projects: false, settings: false });
});

test("a screen the table says nothing of reads again after any change, so it is never left stale", () => {
  const client = new QueryClient();
  for (const key of [["people"], ["projects"], ["held"], ["record-page", "action", "a1"]]) client.setQueryData(key, []);
  invalidateFor(client, '{"version": 2, "kinds": ["organization"]}');
  expect(client.getQueryState(["people"])!.isInvalidated).toBe(true);
  expect(client.getQueryState(["projects"])!.isInvalidated).toBe(false); // named by other kinds, and not by this one
  expect(client.getQueryState(["held"])!.isInvalidated).toBe(true);
  expect(client.getQueryState(["record-page", "action", "a1"])!.isInvalidated).toBe(true);
  expect([unmapped(["held"]), unmapped(["people"]), unmapped(["today", "queue"])]).toEqual([true, false, false]);
});

// S-1118: the note about learning from older mail is read from its own query (today/learning). A request finishing is how the
// batch ends, so a request event reads it again; before, it stayed as the last read had it until the page was reloaded.
test("the learning note reads again when a request changes, so it follows the older mail being read", () => {
  const client = new QueryClient();
  client.setQueryData(["today", "learning"], { active: true, state: "reading" });
  client.setQueryData(["today", "queue"], []);
  invalidateFor(client, '{"version": 2, "kinds": ["request"]}');
  expect(client.getQueryState(["today", "learning"])!.isInvalidated).toBe(true);
  expect(reads(["watch_run"], "today", "learning")).toBe(true);
});

test("Handled for you reads again when mail is handed in or set aside", () => {
  const client = new QueryClient();
  client.setQueryData(["handled", "set-aside", null, "", null, null], []);
  client.setQueryData(["handled", "counts"], {});
  invalidateFor(client, '{"version": 2, "kinds": ["request"]}');
  expect(client.getQueryState(["handled", "set-aside", null, "", null, null])!.isInvalidated).toBe(true);
  expect(client.getQueryState(["handled", "counts"])!.isInvalidated).toBe(true);
  expect(familiesFor(["source"])).toContain("handled");
});

test("an empty or unknown kind list, and an older server's bare number, invalidate everything", () => {
  for (const data of ['{"version": 2, "kinds": []}', '{"version": 2, "kinds": ["mystery"]}', "5"]) {
    const { client, stale } = seeded();
    invalidateFor(client, data);
    expect(Object.values(stale()).every(Boolean)).toBe(true);
  }
});

// The stream is read by `AuthEventSource` (event-stream.test.ts); here it is a stand-in whose events the test sends.
const stand = vi.hoisted(() => {
  class FakeSource {
    static last: FakeSource | null = null;
    readyState = 0;
    onerror: (() => void) | null = null;
    listeners = new Map<string, (event: unknown) => void>();
    constructor(public url: string) {
      FakeSource.last = this;
    }
    addEventListener(name: string, fn: (event: unknown) => void) {
      this.listeners.set(name, fn);
    }
    close() {
      this.readyState = 2;
    }
  }
  return { FakeSource };
});
vi.mock("./event-stream", () => ({ AuthEventSource: stand.FakeSource }));
const { FakeSource } = stand;

function wrapper(client: QueryClient) {
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** Runs `body` as a page served from `hostname`. */
function servedFrom(hostname: string, body: () => void) {
  const real = window.location;
  Object.defineProperty(window, "location", { configurable: true, value: { ...real, hostname } });
  try {
    body();
  } finally {
    Object.defineProperty(window, "location", { configurable: true, value: real });
  }
}

test("only an address on this computer counts as served here", () => {
  for (const name of ["localhost", "app.localhost", "127.0.0.1", "127.1.2.3", "::1", "[::1]"]) expect(servedHere(name)).toBe(true);
  for (const name of ["example.com", "192.168.1.5", "127.example.com", ""]) expect(servedHere(name)).toBe(false);
});

test("the stream's hello makes it live, and for a hosted app the browser going offline shows at once", () => {
  servedFrom("app.example.com", () => {
    const client = new QueryClient();
    const { result } = renderHook(() => useLive(), { wrapper: wrapper(client) });
    expect(result.current.state).toBe("connecting");
    act(() => FakeSource.last!.listeners.get("hello")!({}));
    expect(result.current.state).toBe("live");
    expect(result.current.hellos).toBe(1);
    act(() => {
      window.dispatchEvent(new Event("offline"));
    });
    expect(result.current.state).toBe("offline");
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    expect(result.current.state).toBe("connecting");
    act(() => FakeSource.last!.listeners.get("hello")!({}));
    expect(result.current.state).toBe("live");
  });
  vi.unstubAllGlobals();
});

test("an app served on this computer stays connected when the browser says the network is gone but the server answers", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200 })));
  const real = window.location;
  Object.defineProperty(window, "location", { configurable: true, value: { ...real, hostname: "localhost" } });
  try {
    const client = new QueryClient();
    const { result } = renderHook(() => useLive(), { wrapper: wrapper(client) });
    act(() => FakeSource.last!.listeners.get("hello")!({}));
    await act(async () => {
      window.dispatchEvent(new Event("offline"));
    });
    expect(fetch).toHaveBeenCalled();
    expect(result.current.state).toBe("live");
  } finally {
    Object.defineProperty(window, "location", { configurable: true, value: real });
  }
  vi.unstubAllGlobals();
});

test("an app served on this computer says offline only after the server fails to answer twice", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
  const real = window.location;
  Object.defineProperty(window, "location", { configurable: true, value: { ...real, hostname: "127.0.0.1" } });
  try {
    const client = new QueryClient();
    const { result } = renderHook(() => useLive(), { wrapper: wrapper(client) });
    act(() => FakeSource.last!.listeners.get("hello")!({}));
    await act(async () => {
      window.dispatchEvent(new Event("offline"));
    });
    expect(result.current.state).toBe("live"); // one failed try is not enough
    await act(async () => {
      await vi.advanceTimersByTimeAsync(PROBE_RETRY_MS);
    });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(result.current.state).toBe("offline");
  } finally {
    Object.defineProperty(window, "location", { configurable: true, value: real });
    vi.useRealTimers();
  }
  vi.unstubAllGlobals();
});

test("a lost stream is retried first and shows offline only when nothing comes back in time", () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const { result } = renderHook(() => useLive(), { wrapper: wrapper(client) });
  act(() => FakeSource.last!.listeners.get("hello")!({}));
  act(() => FakeSource.last!.onerror!());
  expect(result.current.state).toBe("connecting");
  act(() => {
    vi.advanceTimersByTime(RETRY_BEFORE_OFFLINE_MS - 1);
  });
  expect(result.current.state).toBe("connecting");
  act(() => FakeSource.last!.listeners.get("hello")!({}));
  expect(result.current.state).toBe("live");
  act(() => FakeSource.last!.onerror!());
  act(() => {
    vi.advanceTimersByTime(RETRY_BEFORE_OFFLINE_MS);
  });
  expect(result.current.state).toBe("offline");
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("connecting always ends: with no hello it becomes offline, and a closed stream is opened afresh meanwhile", () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const { result } = renderHook(() => useLive(), { wrapper: wrapper(client) });
  const first = FakeSource.last!;
  expect(result.current.state).toBe("connecting");
  first.readyState = 2; // the browser gave up on this stream
  act(() => {
    vi.advanceTimersByTime(REOPEN_MS);
  });
  expect(FakeSource.last).not.toBe(first);
  act(() => {
    vi.advanceTimersByTime(CONNECT_LIMIT_MS);
  });
  expect(result.current.state).toBe("offline");
  act(() => FakeSource.last!.listeners.get("hello")!({}));
  expect(result.current.state).toBe("live");
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("coming back online opens a new stream when the old one closed", () => {
  const client = new QueryClient();
  const { result } = renderHook(() => useLive(), { wrapper: wrapper(client) });
  const first = FakeSource.last!;
  act(() => first.onerror!());
  first.readyState = 2;
  act(() => {
    window.dispatchEvent(new Event("online"));
  });
  expect(FakeSource.last).not.toBe(first);
  expect(result.current.state).toBe("connecting");
  vi.unstubAllGlobals();
});

test("a changed event refreshes by kind and updates the time", async () => {
  const { client, stale } = seeded();
  const { result } = renderHook(() => useLive(), { wrapper: wrapper(client) });
  act(() => FakeSource.last!.listeners.get("changed")!({ data: '{"version": 4, "kinds": ["question"]}' }));
  expect(stale().followups).toBe(true);
  expect(stale().settings).toBe(false);
  await waitFor(() => expect(result.current.lastUpdate).not.toBeNull());
  vi.unstubAllGlobals();
});

test("a family names a whole screen's queries by the first part of their key, or one of them by its first two parts", () => {
  const changeFamilies = new Set(familiesFor(["request", "changeset"]) ?? []);
  expect(inFamilies(["today", "queue"], changeFamilies)).toBe(true);
  expect(inFamilies(["today", "agenda"], changeFamilies)).toBe(false);
  expect(inFamilies(["today", "arrived"], changeFamilies)).toBe(false);
  expect(inFamilies(["stages", "requests"], new Set(["stages/requests"]))).toBe(true);
  expect(inFamilies(["stages", "records"], changeFamilies)).toBe(false);
  expect(inFamilies(["changes"], changeFamilies)).toBe(true);
  expect(inFamilies(["today", "agenda"], new Set(["today"]))).toBe(true);
});

test("news of a later change of the same kind, arriving while a screen re-reads after the person's own write, reads it again", async () => {
  // After Go, the app's worker writes the first lines moments after the person's own write; their news came while Today
  // was still reading for that write, was taken for its echo, and Today kept the read that had none of the lines.
  const { noteOwnRefresh } = await import("./live");
  const client = new QueryClient();
  let calls = 0;
  // Today watches its queue and already shows lines, as the screen does: a watched query with data reads again when
  // it is invalidated, even while a read is out.
  client.setQueryData(["today", "queue"], 0);
  const watching = new QueryObserver(client, {
    queryKey: ["today", "queue"],
    queryFn: () => new Promise<number>((resolve) => setTimeout(() => resolve(++calls), 30)),
  });
  const stop = watching.subscribe(() => undefined);
  await new Promise((r) => setTimeout(r, 5)); // its read is out now
  noteOwnRefresh(client, ["request"], Date.now(), 5);
  invalidateFor(client, '{"version": 2, "kinds": ["request"], "position": 9}');
  await new Promise((r) => setTimeout(r, 120));
  stop();
  expect(calls).toBeGreaterThan(1);
});

test("the echo of the person's own write, at or before its answered place, still reads nothing again", async () => {
  const { noteOwnRefresh } = await import("./live");
  const client = new QueryClient();
  client.setQueryData(["today", "queue"], 1);
  noteOwnRefresh(client, ["request"], Date.now(), 5, null); // the write read everything again
  invalidateFor(client, '{"version": 2, "kinds": ["request"], "position": 5}');
  expect(client.getQueryState(["today", "queue"])!.isInvalidated).toBe(false);
});

test("a change that wrote no record and names its screens reads only those, never everything", () => {
  const { client, stale } = seeded();
  invalidateFor(client, '{"version": 4, "kinds": [], "position": 9, "families": ["setup", "today"]}');
  expect(familiesOf('{"kinds": [], "families": ["setup"]}')).toEqual(["setup"]);
  expect(familiesOf("7")).toBeNull();
  // Settings, people and the rest of the record screens stay as they were: a step of setup changed none of them.
  expect(stale()).toEqual({ changes: false, followups: false, people: false, projects: false, settings: false });
});

test("a change that names no screens still reads everything", () => {
  const { client, stale } = seeded();
  invalidateFor(client, '{"version": 5, "kinds": [], "position": 9}');
  expect(Object.values(stale()).every(Boolean)).toBe(true);
});

test("the add-on list read in the background at start reads again on the Add-ons screen and setup's Mail step, and nothing else", () => {
  const client = new QueryClient();
  for (const key of [["packs"], ["settings"], ["today", "queue"]]) client.setQueryData(key, []);
  invalidateFor(client, '{"version": 6, "kinds": [], "position": 9, "families": ["packs"]}');
  expect(client.getQueryState(["packs"])!.isInvalidated).toBe(true); // both screens read this one query
  expect(client.getQueryState(["settings"])!.isInvalidated).toBe(false);
  expect(client.getQueryState(["today", "queue"])!.isInvalidated).toBe(false);
});

// S-0599: a burst of the assistant's request events reads Today's queue a handful of times, never once per event.
test("a burst of 50 request events reads each Today query a handful of times, not once per event (S-0599)", async () => {
  vi.useFakeTimers();
  try {
    const client = new QueryClient();
    const reads = { queue: 0, brief: 0, waiting: 0 };
    const answer = (name: keyof typeof reads) => async () => {
      reads[name] += 1;
      await new Promise((resolve) => setTimeout(resolve, 1000));
      return [];
    };
    const observers = [
      new QueryObserver(client, { queryKey: ["today", "queue"], queryFn: answer("queue") }),
      new QueryObserver(client, { queryKey: ["brief"], queryFn: answer("brief") }),
      new QueryObserver(client, { queryKey: ["waiting"], queryFn: answer("waiting") }),
    ];
    const unsubscribe = observers.map((o) => o.subscribe(() => {}));
    await vi.advanceTimersByTimeAsync(1100);
    expect(reads).toEqual({ queue: 1, brief: 1, waiting: 1 });
    const before = { ...reads };
    for (let i = 0; i < 50; i += 1) {
      queueEvent(client, `{"version": ${i + 1}, "kinds": ["request"]}`);
      await vi.advanceTimersByTimeAsync(40);
    }
    // 50 events over 2 seconds (measured before the join: 50 reads of the queue): the first reads at once, the other 49
    // read together once the first read has answered.
    await vi.advanceTimersByTimeAsync(5000);
    expect(reads.queue - before.queue).toBeLessThanOrEqual(3);
    expect(reads.brief - before.brief).toBeLessThanOrEqual(3);
    // And the last read began after the last event, so what is on screen is never older than the news.
    const last = client.getQueryState(["today", "queue"])!;
    expect(last.isInvalidated).toBe(false);
    unsubscribe.forEach((u) => u());
  } finally {
    vi.useRealTimers();
  }
});

// S-1202: every read restarts the worker's quiet window, so an open Today must not read again for each finished item.
test("twenty events in a burst read a query at most twice, an event after the window reads again, and the person's own write reads at once (S-1202)", async () => {
  vi.useFakeTimers();
  try {
    const client = new QueryClient();
    let reads = 0;
    const observer = new QueryObserver(client, { queryKey: ["today", "queue"], queryFn: async () => { reads += 1; return []; } });
    const stop = observer.subscribe(() => undefined);
    await vi.advanceTimersByTimeAsync(100);
    expect(reads).toBe(1);
    for (let i = 0; i < 20; i += 1) {
      queueEvent(client, `{"version": ${i + 1}, "kinds": ["request"]}`);
      await vi.advanceTimersByTimeAsync(150);
    }
    await vi.advanceTimersByTimeAsync(BACKGROUND_READ_WINDOW_MS);
    expect(reads - 1).toBeLessThanOrEqual(2);
    const settled = reads;
    // An event after the window has passed reads again, at once.
    await vi.advanceTimersByTimeAsync(BACKGROUND_READ_WINDOW_MS);
    queueEvent(client, '{"version": 99, "kinds": ["request"]}');
    await vi.advanceTimersByTimeAsync(50);
    expect(reads).toBe(settled + 1);
    // The person's own write reads at once, whatever the window.
    const { refreshFamilies } = await import("./write");
    await vi.advanceTimersByTimeAsync(BURST_HOLD_MS + 10);
    queueEvent(client, '{"version": 100, "kinds": ["request"]}');
    await vi.advanceTimersByTimeAsync(10);
    const before = reads;
    void refreshFamilies(client, ["today/queue"]);
    await vi.advanceTimersByTimeAsync(10);
    expect(reads).toBeGreaterThan(before);
    stop();
  } finally {
    vi.useRealTimers();
  }
});

test("news that arrives while a read is out does not throw that read's answer away: a line the person closed leaves when the first read answers, and is read once more after (S-0776)", async () => {
  vi.useFakeTimers();
  try {
    const client = new QueryClient();
    // The server's answer is what stood when the read began; a read takes a second, as it does while the assistant works.
    const server = { held: true };
    let reads = 0;
    const observer = new QueryObserver(client, {
      queryKey: ["today", "queue"],
      queryFn: async () => {
        reads += 1;
        const seen = server.held;
        await new Promise((resolve) => setTimeout(resolve, 1000));
        return seen;
      },
    });
    const stop = observer.subscribe(() => undefined);
    await vi.advanceTimersByTimeAsync(1100);
    expect(client.getQueryData(["today", "queue"])).toBe(true);
    // The person closes the line; the answer is in, and the write's own read begins after it.
    server.held = false;
    const { refreshFamilies } = await import("./write");
    void refreshFamilies(client, ["today/queue"]);
    // Four hundred milliseconds later the stream's news of the assistant's later work (past the write's place) arrives.
    await vi.advanceTimersByTimeAsync(400);
    invalidateFor(client, '{"version": 9, "kinds": ["request"], "position": 99}');
    // The write's own read answers: its answer is on screen now, not after a second read that the news started.
    await vi.advanceTimersByTimeAsync(650);
    expect(client.getQueryData(["today", "queue"])).toBe(false);
    // And the news is not lost: the query is read once more after that read.
    await vi.advanceTimersByTimeAsync(1500);
    expect(reads).toBe(3);
    expect(client.getQueryState(["today", "queue"])!.isInvalidated).toBe(false);
    stop();
  } finally {
    vi.useRealTimers();
  }
});

test("after a write the lines read first and the other screens only once they have answered, so a closed line never waits behind every other read (S-0776)", async () => {
  vi.useFakeTimers();
  try {
    const client = new QueryClient();
    const started: string[] = [];
    const answer = (name: string) => async () => {
      started.push(name);
      await new Promise((resolve) => setTimeout(resolve, 500));
      return name;
    };
    const keys = [["status"], ["changes"], ["today", "queue"], ["brief"]];
    const observers = keys.map((key) => new QueryObserver(client, { queryKey: key, queryFn: answer(key.join("/")) }));
    const stops = observers.map((o) => o.subscribe(() => undefined));
    await vi.advanceTimersByTimeAsync(600);
    started.length = 0;
    const { refreshFamilies } = await import("./write");
    void refreshFamilies(client, ["status", "changes", "today/queue", "brief"]);
    expect(started).toEqual(["today/queue"]);
    await vi.advanceTimersByTimeAsync(600);
    expect(started.slice(1).sort()).toEqual(["brief", "changes", "status"]);
    // Every one of them is marked out of date at once, whatever order they are read in.
    stops.forEach((stop) => stop());
  } finally {
    vi.useRealTimers();
  }
});

test("a to-do added on another screen is read back before Today's lines, which the menu's count keeps on every screen, and Today's lines go first again once that screen is gone", async () => {
  vi.useFakeTimers();
  try {
    const client = new QueryClient();
    const started: string[] = [];
    const answer = (name: string) => async () => {
      started.push(name);
      await new Promise((resolve) => setTimeout(resolve, 500));
      return name;
    };
    const keys = [["status"], ["today", "queue", "all"], ["open-items"], ["record-pages", "ACT-1"]];
    const observers = keys.map((key) => new QueryObserver(client, { queryKey: key, queryFn: answer(key.join("/")) }));
    const stops = observers.map((o) => o.subscribe(() => undefined));
    await vi.advanceTimersByTimeAsync(600);
    const { useReadsFirst } = await import("./live");
    const { refreshFamilies } = await import("./write");
    const shown = renderHook(() => useReadsFirst(["open-items"]));
    started.length = 0;
    void refreshFamilies(client, ["status", "today/queue", "open-items", "record-pages"]);
    expect(started).toEqual(["open-items"]);
    await vi.advanceTimersByTimeAsync(600);
    expect(started.slice(1).sort()).toEqual(["record-pages/ACT-1", "status", "today/queue/all"]);
    await vi.advanceTimersByTimeAsync(600);
    // The screen goes: Today's lines are first again.
    shown.unmount();
    started.length = 0;
    void refreshFamilies(client, ["status", "today/queue", "open-items", "record-pages"]);
    expect(started).toEqual(["today/queue/all"]);
    await vi.advanceTimersByTimeAsync(600);
    stops.forEach((stop) => stop());
  } finally {
    vi.useRealTimers();
  }
});

test("the first hello reads again only what was read before the version it carries, and a later hello reads everything", async () => {
  const client = new QueryClient();
  const reads: Record<string, number> = { early: 0, late: 0, slow: 0, untagged: 0 };
  const watch = (key: string, headerVersion: string | null) => {
    const observer = new QueryObserver(client, {
      queryKey: [key],
      queryFn: async () => {
        reads[key] += 1;
        return tagRead({ n: reads[key] }, headerVersion);
      },
    });
    observer.subscribe(() => undefined);
    return observer;
  };
  watch("early", "3");
  watch("late", "7");
  watch("untagged", null);
  await act(async () => {
    await client.refetchQueries();
  });
  Object.keys(reads).forEach((k) => (reads[k] = 0));
  await act(async () => {
    catchUp(client, "5");
    await client.isFetching();
  });
  // Read at 7 is up to date at a hello of 5; read at 3 and one with no version are read again.
  expect(reads).toMatchObject({ early: 1, late: 0, untagged: 1 });
  // A hello with no version asks everything again.
  Object.keys(reads).forEach((k) => (reads[k] = 0));
  await act(async () => {
    catchUp(client, "");
  });
  await vi.waitFor(() => expect(reads).toMatchObject({ early: 1, late: 1, untagged: 1 }));
});

test("a read still under way at the first hello is judged by its answer: read at the hello's version it is left, earlier it is read again", async () => {
  const client = new QueryClient();
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => (release = resolve));
  // `made` keeps a read's answer inside data of its own, and is judged by that answer.
  const counts = { fresh: 0, old: 0, made: 0 };
  for (const [key, header] of [["fresh", "9"], ["old", "2"], ["made", "9"]] as const) {
    new QueryObserver(client, {
      queryKey: [key],
      queryFn: async () => {
        counts[key] += 1;
        if (counts[key] === 1) await gate;
        const answer = tagRead({ n: counts[key] }, header);
        return key === "made" ? readWith({ answer }, answer) : answer;
      },
    }).subscribe(() => undefined);
  }
  await vi.waitFor(() => expect(counts).toEqual({ fresh: 1, old: 1, made: 1 }));
  catchUp(client, "5");
  release();
  await vi.waitFor(() => expect(counts.old).toBe(2));
  await vi.waitFor(() => expect(client.isFetching()).toBe(0));
  expect(counts).toEqual({ fresh: 1, old: 2, made: 1 });
});

// S-1202: one owed repeat per query. Rounds that ask while a read is out share the one repeat, which starts after that read.
describe("a read that is out", () => {
  function held() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
    const calls: { resolve: (value: string) => void }[] = [];
    // A query with data is the case a replacing read cancels (one with none joins the read out either way).
    client.setQueryData(["brief"], "seed", { updatedAt: 0 });
    const observer = new QueryObserver(client, {
      queryKey: ["brief"],
      queryFn: () => new Promise<string>((resolve) => calls.push({ resolve })),
    });
    const unsubscribe = observer.subscribe(() => undefined);
    return { client, calls, observer, unsubscribe };
  }
  const flush = async () => {
    for (let i = 0; i < 10; i++) await Promise.resolve();
  };
  const isBrief = (query: { queryKey: readonly unknown[] }) => query.queryKey[0] === "brief";

  test("five refresh rounds during one read send exactly one repeat, after it, and its answer is the one shown", async () => {
    const { client, calls, observer, unsubscribe } = held();
    await flush();
    expect(calls).toHaveLength(1);
    const rounds = Array.from({ length: 5 }, () => readInOrder(client, isBrief, true));
    await flush();
    expect(calls).toHaveLength(1); // nothing new started while the read is out
    calls[0].resolve("old");
    await flush();
    expect(calls).toHaveLength(2); // one repeat for all five rounds
    calls[1].resolve("news");
    await Promise.all(rounds);
    expect(calls).toHaveLength(2);
    expect(observer.getCurrentResult().data).toBe("news");
    unsubscribe();
  });

  test("a round that asks during the repeat owes the next one", async () => {
    const { client, calls, unsubscribe } = held();
    await flush();
    const first = readInOrder(client, isBrief, true);
    calls[0].resolve("a");
    await flush();
    expect(calls).toHaveLength(2);
    const second = readInOrder(client, isBrief, true);
    calls[1].resolve("b");
    await flush();
    expect(calls).toHaveLength(3);
    calls[2].resolve("c");
    await Promise.all([first, second]);
    unsubscribe();
  });

  test("a person's own write during a read still replaces the read that is out", async () => {
    const { client, calls, observer, unsubscribe } = held();
    await flush();
    const own = readInOrder(client, isBrief, false);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(calls).toHaveLength(2); // replaced, not joined
    calls[1].resolve("mine");
    await own;
    expect(observer.getCurrentResult().data).toBe("mine");
    unsubscribe();
  });

  test("a round, the person's own write, then another round, all during one read, end on the latest data with nothing owed", async () => {
    const { client, calls, observer, unsubscribe } = held();
    await flush();
    expect(calls).toHaveLength(1);
    // All in the same moment: the second round's news came after the write's read began, so that read may not hold it.
    const before = readInOrder(client, isBrief, true);
    const own = readInOrder(client, isBrief, false);
    const after = readInOrder(client, isBrief, true);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(calls).toHaveLength(2); // the write replaced the read that was out
    calls[1].resolve("mine");
    await flush();
    expect(calls).toHaveLength(3); // the round after the write reads once more, after the write's read
    calls[2].resolve("latest");
    await Promise.all([before, own, after]);
    expect(calls).toHaveLength(3); // nothing else was owed
    expect(observer.getCurrentResult().data).toBe("latest");
    // A later round still reads.
    const later = readInOrder(client, isBrief, true);
    await flush();
    expect(calls).toHaveLength(4);
    calls[3].resolve("later");
    await later;
    expect(observer.getCurrentResult().data).toBe("later");
    unsubscribe();
  });
});

// The mark says "read again before you show this". Only a read that began after it may take it off.
describe("a read that began before the mark", () => {
  const NEVER_STALE = 30_000;
  /** A list whose reads the test answers by hand, with the app's own time of staying fresh. `open` puts it on screen. */
  function list(seed?: string) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: NEVER_STALE } } });
    const calls: ((value: string) => void)[] = [];
    if (seed !== undefined) client.setQueryData(["followups"], seed, { updatedAt: 0 });
    const open = () => {
      const observer = new QueryObserver<string>(client, { queryKey: ["followups"], queryFn: () => new Promise<string>((resolve) => calls.push(resolve)) });
      const close = observer.subscribe(() => undefined);
      return { close, shown: () => observer.getCurrentResult().data };
    };
    return { client, calls, open };
  }
  const settle = () => act(async () => void (await new Promise((resolve) => setTimeout(resolve, 20))));
  const isList = (query: { queryKey: readonly unknown[] }) => query.queryKey[0] === "followups";

  test.each([
    ["the person's own write", false],
    ["news from the server", true],
  ])("a closed list still being read is read again when it is opened, after %s", async (_name, joinOut) => {
    const { client, calls, open } = list("seed");
    open().close(); // its row went while the read was out
    await readInOrder(client, isList, joinOut);
    calls[0]("before the change");
    await settle();
    expect(calls).toHaveLength(1); // nobody is looking at it: nothing is read yet
    const again = open();
    await settle();
    expect(calls).toHaveLength(2);
    calls[1]("after the change");
    await settle();
    expect(again.shown()).toBe("after the change");
    again.close();
  });

  test("a list opened again while the early read is still out does not stay on its answer", async () => {
    const { client, calls, open } = list("seed");
    open().close();
    await readInOrder(client, isList, false);
    await readInOrder(client, isList, true);
    const again = open();
    await settle();
    expect(calls).toHaveLength(1); // it waits for the read that is out
    calls[0]("before the change");
    await settle();
    expect(calls).toHaveLength(2); // and is read once more, however often it was marked
    calls[1]("after the change");
    await settle();
    expect(again.shown()).toBe("after the change");
    expect(calls).toHaveLength(2);
    again.close();
  });

  test("the first read of a list on screen, begun before the person's own write, is followed by another", async () => {
    const { client, calls, open } = list();
    const shown = open();
    void readInOrder(client, isList, false);
    calls[0]("before the change");
    await settle();
    expect(calls).toHaveLength(2);
    calls[1]("after the change");
    await settle();
    expect(shown.shown()).toBe("after the change");
    shown.close();
  });

  test("a read that began after the mark takes it off, and nothing more is read", async () => {
    const { client, calls, open } = list("seed");
    const shown = open();
    void readInOrder(client, isList, false); // replaces the read that is out
    await settle();
    expect(calls).toHaveLength(2);
    calls[0]("before the change");
    calls[1]("after the change");
    await settle();
    shown.close();
    const again = open();
    await settle();
    expect(again.shown()).toBe("after the change");
    expect(calls).toHaveLength(2);
    again.close();
  });
});

/** A screen's read the test answers or fails by hand, on screen (something watches it). */
function heldRead(client: QueryClient, key: string) {
  const reads: { answer: (value: string) => void; fail: () => void }[] = [];
  const observer = new QueryObserver(client, {
    queryKey: [key],
    retry: false,
    queryFn: () =>
      new Promise<string>((resolve, reject) => {
        reads.push({ answer: resolve, fail: () => reject(new Error("no")) });
      }),
  });
  const stop = observer.subscribe(() => undefined);
  return { reads, stop };
}

test("the time says when the data arrived: not at the click, not at the event, but when the screen's reads have answered", async () => {
  const client = new QueryClient();
  const { reads, stop } = heldRead(client, "projects");
  const { result } = renderHook(() => useLive(), { wrapper: wrapper(client) });
  await act(async () => reads[0].answer("first"));
  // The person's click starts a read; no time is noted until it answers.
  act(() => result.current.refresh());
  expect(result.current.refreshing).toBe(true);
  expect(result.current.lastUpdate).toBeNull();
  await waitFor(() => expect(reads.length).toBe(2));
  await new Promise((resolve) => setTimeout(resolve, 5));
  expect(result.current.lastUpdate).toBeNull();
  await act(async () => reads[1].answer("second"));
  await waitFor(() => expect(result.current.refreshing).toBe(false));
  const first = result.current.lastUpdate;
  expect(first).not.toBeNull();
  expect(result.current.failed).toBe(false);
  // A change event starts a read too: the time moves only when it has answered.
  act(() => FakeSource.last!.listeners.get("changed")!({ data: '{"version": 4, "kinds": ["project"]}' }));
  await waitFor(() => expect(reads.length).toBe(3));
  await new Promise((resolve) => setTimeout(resolve, 5));
  expect(result.current.lastUpdate).toBe(first);
  await act(async () => reads[2].answer("third"));
  await waitFor(() => expect(result.current.lastUpdate).not.toBe(first));
  stop();
  vi.unstubAllGlobals();
});

test("a read that fails says so and keeps the old time; the next good read clears it", async () => {
  const client = new QueryClient();
  const { reads, stop } = heldRead(client, "projects");
  const { result } = renderHook(() => useLive(), { wrapper: wrapper(client) });
  await act(async () => reads[0].answer("first"));
  act(() => result.current.refresh());
  await waitFor(() => expect(reads.length).toBe(2));
  await act(async () => reads[1].answer("second"));
  await waitFor(() => expect(result.current.lastUpdate).not.toBeNull());
  const first = result.current.lastUpdate;
  act(() => result.current.refresh());
  await waitFor(() => expect(reads.length).toBe(3));
  await act(async () => reads[2].fail());
  await waitFor(() => expect(result.current.failed).toBe(true));
  expect(result.current.refreshing).toBe(false);
  expect(result.current.lastUpdate).toBe(first);
  act(() => result.current.refresh());
  await waitFor(() => expect(reads.length).toBe(4));
  await act(async () => reads[3].answer("fourth"));
  await waitFor(() => expect(result.current.failed).toBe(false));
  expect(result.current.lastUpdate).not.toBe(first);
  stop();
  vi.unstubAllGlobals();
});

test("a part the page has none of is no failed refresh; a read the server could not answer is (S-2812)", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const watch = async (key: string, status: number) => {
    const observer = new QueryObserver(client, { queryKey: [key], queryFn: () => Promise.reject(new ApiError(status, "")) });
    const stop = observer.subscribe(() => undefined);
    await waitFor(() => expect(client.getQueryState([key])!.status).toBe("error"));
    return stop;
  };
  await watch("missing", 404);
  expect(readsFailed(client)).toBe(false);
  const stop = await watch("broken", 500);
  expect(readsFailed(client)).toBe(true);
  stop();
  expect(readsFailed(client)).toBe(false);
});

test("Refresh pressed twice reads once: the second press does nothing while the first is out", async () => {
  const client = new QueryClient();
  const { reads, stop } = heldRead(client, "projects");
  const { result } = renderHook(() => useLive(), { wrapper: wrapper(client) });
  await act(async () => reads[0].answer("first"));
  act(() => result.current.refresh());
  act(() => result.current.refresh());
  await waitFor(() => expect(reads.length).toBe(2));
  await new Promise((resolve) => setTimeout(resolve, 5));
  expect(reads.length).toBe(2);
  await act(async () => reads[1].answer("second"));
  await waitFor(() => expect(result.current.refreshing).toBe(false));
  stop();
  vi.unstubAllGlobals();
});

test("many change events while a read is out share one wait for the reads: the query cache gains one listener, not one per event", { timeout: 15000 }, async () => {
  const client = new QueryClient();
  const { reads, stop } = heldRead(client, "projects");
  const { result } = renderHook(() => useLive(), { wrapper: wrapper(client) });
  await act(async () => reads[0].answer("first"));
  await new Promise((resolve) => setTimeout(resolve, 5));
  const cache = client.getQueryCache() as unknown as { listeners: Set<unknown> };
  act(() => FakeSource.last!.listeners.get("changed")!({ data: '{"version": 4, "kinds": ["project"]}' }));
  await waitFor(() => expect(reads.length).toBe(2));
  const afterOne = cache.listeners.size;
  for (let version = 5; version < 55; version++) {
    act(() => FakeSource.last!.listeners.get("changed")!({ data: `{"version": ${version}, "kinds": ["project"]}` }));
  }
  expect(cache.listeners.size).toBe(afterOne);
  // It still ends: the held events read together after the window, and once every read has answered, the time is noted.
  let answered = 1;
  const deadline = Date.now() + BACKGROUND_READ_WINDOW_MS + 3000;
  while (result.current.lastUpdate === null && Date.now() < deadline) {
    while (answered < reads.length) {
      const read = reads[answered++];
      await act(async () => read.answer(`read ${answered}`));
    }
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  expect(result.current.lastUpdate).not.toBeNull();
  // The wait has let go of the cache.
  expect(cache.listeners.size).toBe(afterOne - 1);
  stop();
  vi.unstubAllGlobals();
});
