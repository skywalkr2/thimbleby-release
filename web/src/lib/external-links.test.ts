import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { installExternalLinks } from "./external-links";

describe("links to other addresses in the app's own window", () => {
  let undo: () => void;
  let opened: string[];

  beforeEach(() => {
    opened = [];
    (window as unknown as { pywebview: unknown }).pywebview = { api: { open_external: (u: string) => opened.push(u) } };
    undo = installExternalLinks();
    document.body.innerHTML = `<a id="out" href="http://192.0.2.1/a">out</a><a id="in" href="/today">in</a><a id="mail" href="mailto:a@example.com">m</a>`;
  });
  afterEach(() => {
    undo();
    delete (window as unknown as { pywebview?: unknown }).pywebview;
  });

  it("hands an outside link to the browser and stays on the page", () => {
    const event = new MouseEvent("click", { bubbles: true, cancelable: true });
    document.getElementById("out")!.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    expect(opened).toEqual(["http://192.0.2.1/a"]);
  });

  it("leaves links inside the app alone", () => {
    const event = new MouseEvent("click", { bubbles: true, cancelable: true });
    document.getElementById("in")!.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false);
    expect(opened).toEqual([]);
  });

  it("hands window.open to the browser too", () => {
    expect(window.open("http://192.0.2.1/b")).toBeNull();
    expect(opened).toEqual(["http://192.0.2.1/b"]);
  });

  it("does nothing in an ordinary browser tab", () => {
    delete (window as unknown as { pywebview?: unknown }).pywebview;
    const event = new MouseEvent("click", { bubbles: true, cancelable: true });
    document.getElementById("out")!.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false);
  });
});

test("in the app's own window the page tells the window it has drawn, after it paints, even when the bridge comes later", async () => {
  const { reportDrawn } = await import("./external-links");
  const told: string[] = [];
  const w = window as unknown as { pywebview?: { api?: Record<string, unknown> } };
  delete w.pywebview;
  reportDrawn();
  await new Promise((r) => setTimeout(r, 50)); // two paints pass with no bridge yet
  expect(told).toEqual([]);
  w.pywebview = { api: { page_drawn: () => told.push("drawn") } };
  window.dispatchEvent(new Event("pywebviewready"));
  expect(told).toEqual(["drawn"]);
  delete w.pywebview;
});

test("the page finds a bridge that announced itself before the page listened, and tells it only once", async () => {
  const { reportDrawn } = await import("./external-links");
  const told: string[] = [];
  const w = window as unknown as { pywebview?: { api?: Record<string, unknown> } };
  delete w.pywebview;
  reportDrawn(20, 10);
  await new Promise((r) => setTimeout(r, 40));
  w.pywebview = { api: { page_drawn: () => told.push("drawn") } }; // arrives with no event
  await new Promise((r) => setTimeout(r, 60));
  window.dispatchEvent(new Event("pywebviewready"));
  expect(told).toEqual(["drawn"]);
  delete w.pywebview;
});

test("in the Mac window, where the library's functions never appear, the page speaks on the window's own channel", async () => {
  const { installExternalLinks, reportDrawn } = await import("./external-links");
  const OUT = "http://192.0.2.1/page"; // a documentation address, as in the first test
  const posted: unknown[] = [];
  const w = window as unknown as { pywebview?: unknown; webkit?: unknown };
  delete w.pywebview;
  w.webkit = { messageHandlers: { jsBridge: { postMessage: (body: string) => posted.push(JSON.parse(body)) } } };
  const undo = installExternalLinks();
  reportDrawn(5, 10);
  await new Promise((r) => setTimeout(r, 50));
  window.open(OUT);
  undo();
  delete w.webkit;
  expect(posted.map((p) => (p as { funcName: string; params: string[] }).funcName)).toEqual(["page_drawn", "open_external"]);
  expect((posted[1] as { params: string[] }).params).toEqual([OUT]);
});

test("in the Windows window the page speaks on that window's channel, in the form the window library reads", async () => {
  const { ask, inAppWindow, installExternalLinks } = await import("./external-links");
  const OUT = "http://192.0.2.1/page";
  const posted: unknown[] = [];
  const w = window as unknown as { pywebview?: unknown; chrome?: unknown };
  w.pywebview = { api: {} }; // the library's functions never appear under the app's script policy
  w.chrome = { webview: { postMessage: (body: unknown) => posted.push(body) } };
  const undo = installExternalLinks();
  expect(inAppWindow()).toBe(true);
  expect(ask("zoom", 1.5)).toBe(true);
  window.open(OUT);
  undo();
  delete w.pywebview;
  delete w.chrome;
  expect(posted).toEqual([
    ["zoom", "[1.5]", expect.stringMatching(/^\d+$/)],
    ["open_external", JSON.stringify([OUT]), expect.stringMatching(/^\d+$/)],
  ]);
});

test("a browser tab that has Chrome's own object is not the app's window", async () => {
  const { ask, inAppWindow } = await import("./external-links");
  const w = window as unknown as { chrome?: unknown };
  w.chrome = { runtime: {} };
  expect(inAppWindow()).toBe(false);
  expect(ask("zoom", 1.5)).toBe(false);
  delete w.chrome;
});

describe("a failed open", () => {
  it("tells the person when the window answers that a kept file did not open", async () => {
    const { openKeptFile, onOpenFailed } = await import("./external-links");
    (window as unknown as { pywebview: unknown }).pywebview = { api: { open_file: () => Promise.resolve("") } };
    let told = 0;
    const off = onOpenFailed(() => told++);
    openKeptFile("file-1");
    await new Promise((r) => setTimeout(r, 0));
    off();
    delete (window as unknown as { pywebview?: unknown }).pywebview;
    expect(told).toBe(1);
  });

  it("tells the person what the app says of a file the Windows window was asked for, and says nothing in a browser tab", async () => {
    const { openKeptFile, onFileShown, onOpenFailed, toldByWindow } = await import("./external-links");
    const w = window as unknown as { chrome?: unknown };
    const told: string[] = [];
    const off = [onOpenFailed(() => told.push("failed")), onFileShown(() => told.push("shown"))];
    toldByWindow("open-failed");
    expect(told).toEqual([]);
    w.chrome = { webview: { postMessage: () => undefined } };
    expect(openKeptFile("file-1")).toBe(true);
    toldByWindow("open-failed");
    toldByWindow("file-shown");
    toldByWindow("something else");
    off.forEach((stop) => stop());
    delete w.chrome;
    expect(told).toEqual(["failed", "shown"]);
  });
});
