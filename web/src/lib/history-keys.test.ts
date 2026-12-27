import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { historyKey, installHistoryKeys } from "./history-keys";

const key = (over: Partial<KeyboardEventInit>) => new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...over });
const app = window as unknown as { pywebview?: unknown };

test("Back and Forward are Command and the brackets on a Mac, Alt and the arrows elsewhere, and no other key (S-2830)", () => {
  expect(historyKey(key({ key: "[", metaKey: true }), true)).toBe("back");
  expect(historyKey(key({ key: "]", metaKey: true }), true)).toBe("forward");
  // A keyboard whose bracket keys type something else still has the keys in their place.
  expect(historyKey(key({ key: "\u00fc", code: "BracketLeft", metaKey: true }), true)).toBe("back");
  expect(historyKey(key({ key: "ArrowLeft", altKey: true }), false)).toBe("back");
  expect(historyKey(key({ key: "ArrowRight", altKey: true }), false)).toBe("forward");
  for (const [other, mac] of [[key({ key: "[" }), true], [key({ key: "[", metaKey: true, shiftKey: true }), true], [key({ key: "ArrowLeft", altKey: true }), true], [key({ key: "ArrowLeft" }), false], [key({ key: "[", metaKey: true }), false]] as const)
    expect(historyKey(other, mac)).toBeNull();
});

describe("in the app's window", () => {
  let stop: () => void = () => undefined;
  const back = vi.fn();
  const forward = vi.fn();
  beforeEach(() => {
    vi.spyOn(window.history, "back").mockImplementation(back);
    vi.spyOn(window.history, "forward").mockImplementation(forward);
    vi.spyOn(window.navigator, "platform", "get").mockReturnValue("MacIntel");
    app.pywebview = { api: { open_external: () => true } };
    window.history.replaceState(null, "");
    stop = installHistoryKeys();
    window.history.replaceState(null, "");
    document.body.innerHTML = '<button>Any</button><input><div role="listbox"><span tabindex="-1">A choice</span></div>';
  });
  afterEach(() => {
    stop();
    delete app.pywebview;
    document.body.innerHTML = "";
    vi.restoreAllMocks();
    back.mockClear();
    forward.mockClear();
  });
  const press = (on: Element, k: string) => {
    const event = key({ key: k, metaKey: true });
    on.dispatchEvent(event);
    return event;
  };

  test("the keys go back and forward from anywhere on the page (S-2830)", () => {
    press(document.body, "[");
    press(document.querySelector("button")!, "]");
    expect(back).toHaveBeenCalledTimes(1);
    expect(forward).toHaveBeenCalledTimes(1);
  });

  test("they do nothing while the person types in a field, or over an open dialog (S-2830)", () => {
    // The key is still the app's: the window itself must not go back either, with the words unsaved.
    for (const field of document.querySelectorAll("input, span")) expect(press(field, "[").defaultPrevented).toBe(true);
    document.body.insertAdjacentHTML("beforeend", "<div data-modal-open></div>");
    press(document.querySelector("button")!, "[");
    expect(back).not.toHaveBeenCalled();
  });

  test("Back stops at the page the visit began on (S-2830)", () => {
    stop();
    stop = installHistoryKeys();
    press(document.body, "[");
    expect(back).not.toHaveBeenCalled();
  });

  test("in a browser tab the keys stay the browser's own (S-2830)", () => {
    delete app.pywebview;
    expect(press(document.body, "[").defaultPrevented).toBe(false);
    expect(back).not.toHaveBeenCalled();
  });
});
