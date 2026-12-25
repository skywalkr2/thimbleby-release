import { ANSWER_WITHIN_MS, ASK_EVERY_MS, SharedEventSource, openLiveSource, type LiveSource } from "./shared-stream";

// The stream itself is `AuthEventSource` (event-stream.test.ts); here it is a stand-in whose events the test sends, and the
// browser's lock and channel are stand-ins that hand over in order, so each test is several tabs of one browser.
const stand = vi.hoisted(() => {
  class FakeStream {
    static open: FakeStream[] = [];
    readyState = 0;
    onerror: (() => void) | null = null;
    private listeners = new Map<string, (event: { data: string }) => void>();
    constructor(public url: string) {
      FakeStream.open.push(this);
    }
    addEventListener(name: string, fn: (event: { data: string }) => void) {
      this.listeners.set(name, fn);
    }
    send(name: string, data: string) {
      this.listeners.get(name)?.({ data });
    }
    close() {
      this.readyState = 2;
      FakeStream.open = FakeStream.open.filter((one) => one !== this);
    }
  }
  return { FakeStream };
});
vi.mock("./event-stream", () => ({ AuthEventSource: stand.FakeStream }));
const { FakeStream } = stand;

class FakeChannel {
  static all: FakeChannel[] = [];
  /** A tab the browser froze: it neither hears nor answers. */
  frozen = false;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  constructor(public name: string) {
    FakeChannel.all.push(this);
  }
  postMessage(data: unknown) {
    if (this.frozen) return;
    // As in a browser, the others hear it after the one that posts has gone on.
    for (const other of [...FakeChannel.all]) {
      if (other !== this && other.name === this.name) void Promise.resolve().then(() => FakeChannel.all.includes(other) && !other.frozen && other.onmessage?.({ data }));
    }
  }
  close() {
    FakeChannel.all = FakeChannel.all.filter((one) => one !== this);
  }
}

const queues = new Map<string, (() => void)[]>();
const locks = {
  request: (name: string, options: { signal: AbortSignal }, body: () => Promise<void>) =>
    new Promise<void>((resolve, reject) => {
      const line = queues.get(name) ?? [];
      queues.set(name, line);
      const next = () => {
        line.shift();
        line[0]?.();
      };
      const turn = () => void body().then(() => (next(), resolve()));
      line.push(turn);
      options.signal.addEventListener("abort", () => {
        const at = line.indexOf(turn);
        if (at > 0) line.splice(at, 1);
        reject(new DOMException("closed", "AbortError"));
      });
      if (line.length === 1) turn();
    }),
};

beforeEach(() => {
  vi.useFakeTimers();
  FakeStream.open = [];
  FakeChannel.all = [];
  queues.clear();
  vi.stubGlobal("BroadcastChannel", FakeChannel);
  vi.stubGlobal("navigator", { ...navigator, locks });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

/** One tab, and all it heard. */
function tab() {
  const heard: string[] = [];
  const source: LiveSource = openLiveSource("api/events");
  for (const name of ["hello", "changed"]) source.addEventListener(name, (event) => heard.push(`${name} ${event.data}`));
  source.onerror = () => heard.push("lost");
  return { source, heard, channel: FakeChannel.all.at(-1)! };
}
const hello = (run: string, version: number) => {
  FakeStream.open.at(-1)!.send("run", run);
  FakeStream.open.at(-1)!.send("hello", String(version));
};
const news = (version: number) => `{"version": ${version}, "kinds": ["action"]}`;
const settle = () => vi.advanceTimersByTimeAsync(0);

test("eight tabs hold one connection between them, and each hears the hello and every change", async () => {
  const tabs = Array.from({ length: 7 }, tab);
  expect(FakeStream.open).toHaveLength(1);
  hello("r1", 3);
  await settle();
  FakeStream.open[0].send("changed", news(4));
  await settle();
  const late = tab(); // opened once the stream had long said hello: it is told where the news stands
  await settle();
  expect(late.heard).toEqual(["hello 4"]);
  for (const one of tabs) expect(one.heard).toEqual(["hello 3", `changed ${news(4)}`]);
  expect([FakeStream.open.length, late.source.readyState]).toEqual([1, 1]);
});

test("when the tab that holds the stream closes, the next takes it up, and nobody reads again when nothing was missed", async () => {
  const [first, second, third] = [tab(), tab(), tab()];
  hello("r1", 3);
  await settle();
  first.source.close();
  await settle();
  expect(FakeStream.open).toHaveLength(1);
  hello("r1", 3);
  await settle();
  FakeStream.open[0].send("changed", news(4));
  await settle();
  for (const one of [second, third]) expect(one.heard).toEqual(["hello 3", `changed ${news(4)}`]);
});

test("a change missed while the stream changed hands, or a server started again, is a hello for every tab", async () => {
  for (const [run, version] of [["r1", 5], ["r2", 3]] as const) {
    const [first, second, third] = [tab(), tab(), tab()];
    hello("r1", 3);
    await settle();
    first.source.close();
    await settle();
    hello(run, version);
    await settle();
    for (const one of [second, third]) expect(one.heard).toEqual(["hello 3", `hello ${version}`]);
    second.source.close();
    third.source.close();
    await settle();
  }
});

test("a lost stream is lost for every tab, and its return is a hello for every tab, whatever it says", async () => {
  const tabs = [tab(), tab()];
  hello("r1", 3);
  await settle();
  FakeStream.open[0].onerror!();
  await settle();
  hello("r1", 3);
  await settle();
  for (const one of tabs) expect(one.heard).toEqual(["hello 3", "lost", "hello 3"]);
});

test("a tab shown again is told what it missed while the browser had it frozen, and reads nothing when it missed nothing", async () => {
  const [, hidden] = [tab(), tab()];
  hello("r1", 3);
  await settle();
  document.dispatchEvent(new Event("visibilitychange"));
  await settle();
  expect(hidden.heard).toEqual(["hello 3"]);
  hidden.channel.frozen = true;
  FakeStream.open[0].send("changed", news(4));
  await settle();
  hidden.channel.frozen = false;
  document.dispatchEvent(new Event("visibilitychange"));
  await settle();
  expect(hidden.heard).toEqual(["hello 3", "hello 4"]);
});

test("when the tab that holds the stream answers no more, a tab reads a stream of its own", async () => {
  const [holder, other] = [tab(), tab()];
  hello("r1", 3);
  await settle();
  holder.channel.frozen = true;
  await vi.advanceTimersByTimeAsync(ASK_EVERY_MS + ANSWER_WITHIN_MS);
  expect(FakeStream.open).toHaveLength(2);
  hello("r1", 6);
  await settle();
  expect(other.heard).toEqual(["hello 3", "hello 6"]);
  // The other is heard again: one stream serves both, and what this tab may have missed between the two is a hello.
  holder.channel.frozen = false;
  FakeStream.open[0].send("changed", news(7));
  await settle();
  expect(FakeStream.open).toHaveLength(1);
  expect(other.heard).toEqual(["hello 3", "hello 6", "hello 7"]);
  FakeStream.open[0].send("changed", news(8));
  await settle();
  expect(other.heard.at(-1)).toBe(`changed ${news(8)}`);
});

test("a tab that hears a change after one it missed, or before it was told where the news stands, gets a hello", async () => {
  const [, other] = [tab(), tab()];
  hello("r1", 3);
  await settle();
  other.channel.frozen = true;
  FakeStream.open[0].send("changed", news(4));
  await settle();
  other.channel.frozen = false;
  FakeStream.open[0].send("changed", news(5));
  const late = tab(); // the change reaches it before the answer to its question does
  await settle();
  expect(other.heard).toEqual(["hello 3", "hello 5"]);
  FakeStream.open[0].send("changed", news(6));
  await settle();
  expect(late.heard).toEqual(["hello 5", `changed ${news(6)}`]);
});

test("a tab that is waiting for a stream still being opened doesn't open another", async () => {
  tab();
  const waiting = tab();
  await vi.advanceTimersByTimeAsync(ASK_EVERY_MS * 2);
  expect([FakeStream.open.length, waiting.heard.length]).toEqual([1, 0]);
});

test("a closed tab lets everything go, also while it waits in line", async () => {
  const [first, second, third] = [tab(), tab(), tab()];
  second.source.close();
  first.source.close();
  await settle();
  expect([FakeStream.open.length, FakeChannel.all.length]).toEqual([1, 1]);
  third.source.close();
  await settle();
  await vi.advanceTimersByTimeAsync(ASK_EVERY_MS * 2);
  expect([FakeStream.open.length, FakeChannel.all.length]).toEqual([0, 0]);
});

test("a browser that can't share gives the tab its own stream", async () => {
  vi.stubGlobal("navigator", { onLine: true });
  expect(openLiveSource("api/events")).toBeInstanceOf(FakeStream);
  vi.stubGlobal("navigator", { onLine: true, locks });
  expect(openLiveSource("api/events")).toBeInstanceOf(SharedEventSource);
});

test("what the app's window is told reaches the page that reads the stream, and no other tab", async () => {
  const heard: string[] = [];
  const first = openLiveSource("api/events");
  first.addEventListener("window", (event) => heard.push(`first ${event.data}`));
  await vi.waitFor(() => expect(FakeStream.open).toHaveLength(1));
  const second = openLiveSource("api/events");
  second.addEventListener("window", (event) => heard.push(`second ${event.data}`));
  FakeStream.open[0].send("window", "open-failed");
  await Promise.resolve();
  expect(heard).toEqual(["first open-failed"]);
  first.close();
  second.close();
});
