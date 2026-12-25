// One live stream for every tab of the app in a browser. A browser keeps six connections to one address, so with a stream
// to each tab the sixth tab had none left to load with. The tabs share one: the tab that holds the browser's lock reads
// the stream and passes on what it hears, and when it closes the next tab in line takes the lock and the stream up. Every
// tab, seen or not, hears of each change as it did with a stream of its own.
//
// What can go wrong ends in reading again, never in old data left on screen:
// - a tab that takes the stream up, or is shown again, compares where the news stands (the server's run and its version)
//   with the last it heard, and says hello, which reads everything again, when it missed any;
// - a tab that gets no word from the one holding the stream (it hangs, or the browser froze it) opens a stream of its own,
//   and lets it go when the other is heard again;
// - a browser without locks or channels gives each tab its own stream.
import { AuthEventSource } from "./event-stream";

/** How long a tab waits for the one that holds the stream to answer before it opens a stream of its own. */
export const ANSWER_WITHIN_MS = 5000;
/** How often a tab that only listens asks whether it missed anything. */
export const ASK_EVERY_MS = 30_000;

type Listener = (event: { data: string }) => void;
export type LiveSource = Pick<AuthEventSource, "readyState" | "onerror" | "addEventListener" | "close">;
/** Where the news stands: which run of the server, and the version of the last change heard of. */
interface Place {
  run: string;
  version: string;
}
type Message =
  /** `after`: where the news stood before it, so a tab that missed a piece of it knows. */
  | { type: "news"; name: "hello" | "changed"; data: string; run: string; after: Place | null }
  | { type: "lost" }
  | { type: "ask" }
  /** The answer to a tab that asks: where the news stands, or null while the stream has not said hello. */
  | { type: "here"; place: Place | null };

/** The stream of the page's live news: shared with the browser's other tabs where the browser can, else its own. */
export function openLiveSource(url: string): LiveSource {
  const shares = typeof navigator !== "undefined" && !!navigator.locks && typeof BroadcastChannel !== "undefined";
  return shares ? new SharedEventSource(url) : new AuthEventSource(url);
}

/** The version a piece of news carries: a hello is the bare number, a change names it among other things. */
function versionOf(data: string): string {
  try {
    const parsed: unknown = JSON.parse(data);
    if (parsed && typeof parsed === "object" && "version" in parsed) return String(parsed.version);
  } catch {
    // Not a piece of JSON: taken as it stands.
  }
  return data;
}

export class SharedEventSource implements LiveSource {
  readyState = 0;
  onerror: (() => void) | null = null;
  private readonly listeners = new Map<string, Listener[]>();
  private readonly channel: BroadcastChannel;
  private readonly leaving = new AbortController();
  /** This tab's own stream: it holds the lock, or no tab that does answered. */
  private own: AuthEventSource | null = null;
  /** Whether this tab holds the lock, and so passes its stream on. */
  private holds = false;
  private letGo: (() => void) | null = null;
  private place: Place | null = null;
  private run = "";
  private unanswered: ReturnType<typeof setTimeout> | undefined;
  private readonly asking: ReturnType<typeof setInterval>;

  constructor(private readonly url: string) {
    const name = `thimbleby-live ${new URL(url, document.baseURI).href}`;
    this.channel = new BroadcastChannel(name);
    this.channel.onmessage = (event: MessageEvent<Message>) => this.heard(event.data);
    navigator.locks
      .request(name, { signal: this.leaving.signal }, () => this.hold())
      .catch(() => {
        // Closed before its turn came.
        if (this.readyState !== 2) this.openOwn();
      });
    this.asking = setInterval(this.ask, ASK_EVERY_MS);
    document.addEventListener("visibilitychange", this.shown);
    this.ask();
  }

  addEventListener(name: string, fn: Listener): void {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), fn]);
  }

  close(): void {
    this.readyState = 2;
    clearTimeout(this.unanswered);
    clearInterval(this.asking);
    document.removeEventListener("visibilitychange", this.shown);
    this.own?.close();
    this.channel.close();
    this.leaving.abort();
    this.letGo?.();
  }

  private readonly shown = () => {
    if (document.visibilityState === "visible") this.ask();
  };

  /** Asks the tab that holds the stream where the news stands; with no answer this tab reads a stream of its own. */
  private readonly ask = () => {
    if (this.own || this.readyState === 2) return;
    this.unanswered ??= setTimeout(() => this.openOwn(), ANSWER_WITHIN_MS);
    this.channel.postMessage({ type: "ask" } satisfies Message);
  };

  private answered(): void {
    clearTimeout(this.unanswered);
    this.unanswered = undefined;
  }

  /** The lock is this tab's: it reads the stream for all of them until it closes. */
  private hold(): Promise<void> {
    if (this.readyState === 2) return Promise.resolve();
    this.holds = true;
    if (this.own) this.channel.postMessage({ type: "here", place: this.place } satisfies Message);
    else this.openOwn();
    return new Promise((resolve) => {
      this.letGo = resolve;
    });
  }

  private openOwn(): void {
    this.answered();
    if (this.own || this.readyState === 2) return;
    const stream = new AuthEventSource(this.url);
    this.own = stream;
    stream.addEventListener("run", (event) => {
      this.run = event.data;
    });
    stream.addEventListener("hello", (event) => this.pass("hello", event.data));
    stream.addEventListener("changed", (event) => this.pass("changed", event.data));
    // For the page in the app's own window, which is the only one there: not passed on to a browser's other tabs.
    stream.addEventListener("window", (event) => (this.listeners.get("window") ?? []).forEach((fn) => fn(event)));
    stream.onerror = () => {
      if (this.holds) this.channel.postMessage({ type: "lost" } satisfies Message);
      this.lost(stream.readyState);
    };
  }

  /** News from this tab's own stream, given to this tab and, when it holds the lock, to the others. */
  private pass(name: "hello" | "changed", data: string): void {
    if (this.holds) this.channel.postMessage({ type: "news", name, data, run: this.run, after: this.place } satisfies Message);
    this.news(name, data, this.run, this.place);
  }

  private news(name: "hello" | "changed", data: string, run: string, after: Place | null): void {
    const before = this.place;
    this.place = { run, version: versionOf(data) };
    this.readyState = 1;
    // This tab didn't hear all that came before the change, so the change alone would leave old data: it is a hello here.
    if (name === "changed" && !this.own && !(before && after && same(before, after))) {
      this.emit("hello", this.place.version);
      return;
    }
    // Another tab took the stream up where this one had heard it end: nothing was missed, and nothing is read again.
    if (name === "hello" && before && same(before, this.place)) return;
    this.emit(name, data);
  }

  private emit(name: string, data: string): void {
    for (const fn of this.listeners.get(name) ?? []) fn({ data });
  }

  private lost(readyState: number): void {
    this.readyState = readyState;
    this.place = null; // the next hello is news, whatever it says
    this.onerror?.();
  }

  private heard(message: Message): void {
    if (message.type === "ask") {
      if (this.holds) this.channel.postMessage({ type: "here", place: this.place } satisfies Message);
      return;
    }
    if (this.holds || this.readyState === 2) return;
    if (this.own) {
      if (message.type === "lost" || (message.type === "here" && !message.place)) return; // its own stream serves it better
      this.own.close();
      this.own = null;
    }
    this.answered();
    if (message.type === "news") this.news(message.name, message.data, message.run, message.after);
    else if (message.type === "lost") this.lost(0);
    else if (message.place && !(this.place && same(this.place, message.place))) this.news("hello", message.place.version, message.place.run, null);
  }
}

/** Whether the news stands at the same place. A server that doesn't say which run it is never does. */
function same(one: Place, other: Place): boolean {
  return one.run !== "" && one.run === other.run && one.version === other.version;
}
