// In the installed app's own window, a link to another address opens in the person's own browser, never in the window.
// The window (a system web view) offers `window.pywebview.api.open_external` to the page; in a browser tab there is no
// such function and links behave as usual.

type Bridge = {
  open_external?: (url: string) => unknown;
  open_file?: (file: string) => unknown;
  page_drawn?: () => unknown;
  zoom?: (factor: number) => unknown;
};
type Channel = (name: string, params: Array<string | number>) => void;

function bridge(): Bridge | undefined {
  return (window as unknown as { pywebview?: { api?: Bridge } }).pywebview?.api;
}

/** The window's own message channel: WebKit's on the Mac, WebView2's on Windows, each with the message in the form the
 * window library reads there. The library builds its functions on the page with `new Function`, which the app's script
 * policy refuses, so they never appear; a message on this channel reaches the same functions with no script built at
 * all. Absent in a browser: Chrome and Edge have a `chrome` object, but only a WebView2 window has its `webview`. */
function channel(): Channel | undefined {
  const w = window as unknown as {
    webkit?: { messageHandlers?: { jsBridge?: { postMessage: (body: string) => void } } };
    chrome?: { webview?: { postMessage: (body: unknown) => void } };
  };
  const id = () => Math.random().toString().slice(2);
  const mac = w.webkit?.messageHandlers?.jsBridge;
  if (mac) return (name, params) => mac.postMessage(JSON.stringify({ funcName: name, params, id: id() }));
  const windows = w.chrome?.webview;
  if (windows) return (name, params) => windows.postMessage([name, JSON.stringify(params), id()]);
  return undefined;
}

/** Ask the window to run one of the app's page functions: through the library's function when it is there, else through
 * the window's channel. True when the window was asked; false in a browser tab. */
export function ask(name: keyof Bridge, ...args: Array<string | number>): boolean {
  const own = bridge()?.[name] as ((...a: Array<string | number>) => unknown) | undefined;
  if (own) {
    if (name === "open_external") {
      Promise.resolve(own(...args)).then(
        (result) => {
          if (result === false) failedListener?.();
        },
        () => failedListener?.(),
      );
    } else void Promise.resolve(own(...args)).catch(() => undefined);
    return true;
  }
  const send = channel();
  if (!send) return false;
  send(name, args);
  return true;
}

/** True in the installed app's own window: pop-ups don't open there, and an outside page opens in the person's browser. */
export function inAppWindow(): boolean {
  return Boolean(bridge()?.open_external || channel());
}

/** In the app's own window, open an outside address in the person's own browser. False in a browser tab. */
export function openInBrowser(url: string): boolean {
  return inAppWindow() && ask("open_external", url);
}

let shownListener: (() => void) | null = null;
let failedListener: (() => void) | null = null;

/** Be told when the window could not open a kept file or an outside address. Returns what undoes it. */
export function onOpenFailed(listener: () => void): () => void {
  failedListener = listener;
  return () => {
    if (failedListener === listener) failedListener = null;
  };
}

/** Be told when the window only showed a kept file in its folder instead of opening it. Returns what undoes it. */
export function onFileShown(listener: () => void): () => void {
  shownListener = listener;
  return () => {
    if (shownListener === listener) shownListener = null;
  };
}

/** What the app says over its live stream of something this page asked the window to open: the window has no other way to answer a page
 * (its answers are scripts, which the app's content policy refuses). Nothing in a browser tab, which asked for nothing, and nothing where
 * the window's own function is on the page, since that one has answered already. */
export function toldByWindow(word: string): void {
  if (!channel() || bridge()?.open_external) return;
  if (word === "file-shown") shownListener?.();
  else if (word === "open-failed") failedListener?.();
}

/** The window's own event for a file from outside that was opened without the computer's mark for one. */
export const OPEN_UNMARKED = "thimbleby:open-unmarked";

/** The window's own event for a kept file opened as the person's own edited copy of it. */
export const OPEN_EDITED = "thimbleby:open-edited";

/** In the app's own window, hand a kept file (by its id) to the computer's own program for it; when the window answers
 * that it only showed the file in its folder (a kind that is never started), the person is told. False in a browser tab. */
export function openKeptFile(file: string): boolean {
  const own = bridge()?.open_file as ((id: string) => unknown) | undefined;
  if (own) {
    Promise.resolve(own(file)).then(
      (result) => {
        if (result === "shown") shownListener?.();
        else if (result !== "opened") failedListener?.();
      },
      () => failedListener?.(),
    );
    return true;
  }
  return inAppWindow() && ask("open_file", file);
}

function outside(href: string): string | null {
  try {
    const url = new URL(href, window.location.href);
    if (url.origin === window.location.origin) return null;
    return ["http:", "https:", "mailto:"].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

/** Hand outside links (clicks, and `window.open`) to the window's host. Returns what undoes it. */
export function installExternalLinks(): () => void {
  const onClick = (event: MouseEvent) => {
    if (event.defaultPrevented || (!bridge()?.open_external && !channel())) return;
    const link = (event.target as Element | null)?.closest?.("a[href]");
    const href = link?.getAttribute("href");
    const address = href ? outside(href) : null;
    if (!address) return;
    event.preventDefault();
    ask("open_external", address);
  };
  const original = window.open;
  window.open = (url?: string | URL, ...rest: unknown[]) => {
    const address = url ? outside(String(url)) : null;
    if (address && ask("open_external", address)) return null;
    return original.call(window, url, ...(rest as [string?, string?]));
  };
  document.addEventListener("click", onClick, true);
  return () => {
    document.removeEventListener("click", onClick, true);
    window.open = original;
  };
}

/** In the app's own window, tell the window the page has drawn, once it has painted: the window's check that the app
 * shows (rather than a blank page) reads this. The bridge may arrive after the page, and announces itself only once,
 * possibly before this listens, so it is also looked for a few times a second for a while. In a browser tab there is
 * no bridge and this stops by itself. */
export function reportDrawn(lookFor = 75, every = 200): void {
  let told = false;
  const tell = () => {
    if (!told) told = ask("page_drawn");
    return told;
  };
  requestAnimationFrame(() =>
    requestAnimationFrame(() => {
      if (tell()) return;
      window.addEventListener("pywebviewready", () => tell(), { once: true });
      let left = lookFor;
      const timer = setInterval(() => {
        if (tell() || --left <= 0) clearInterval(timer);
      }, every);
    }),
  );
}
