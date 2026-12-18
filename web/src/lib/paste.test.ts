import { renderHook } from "@testing-library/react";
import { isEditableTarget, speakerOf, usePagePaste, type PastedThing } from "./paste";

function pasteAt(target: Element, text: string, files: File[] = []) {
  const event = new Event("paste", { bubbles: true, cancelable: true }) as Event & { clipboardData: unknown };
  event.clipboardData = { getData: () => text, files };
  target.dispatchEvent(event);
  return event;
}

const KINDS: Array<[string, () => HTMLElement]> = [
  ["an input", () => Object.assign(document.createElement("input"), { type: "text" })],
  ["a date field", () => Object.assign(document.createElement("input"), { type: "date" })],
  ["a text area", () => document.createElement("textarea")],
  ["a list", () => document.createElement("select")],
  ["editable text", () => {
    const div = document.createElement("div");
    div.setAttribute("contenteditable", "true");
    return div;
  }],
  ["Ask's box", () => {
    const box = document.createElement("div");
    box.setAttribute("role", "textbox");
    return box;
  }],
  ["Hand in's own box", () => {
    const area = document.createElement("textarea");
    area.id = "handin-box";
    return area;
  }],
  ["anything inside an open drawer", () => {
    const drawer = document.createElement("div");
    drawer.setAttribute("role", "dialog");
    const inner = document.createElement("p");
    drawer.append(inner);
    document.body.append(drawer);
    return inner;
  }],
];

afterEach(() => {
  document.body.innerHTML = "";
});

test("a paste with the cursor in a field is never taken", () => {
  const taken: PastedThing[] = [];
  renderHook(() => usePagePaste((pasted) => taken.push(pasted)));
  for (const [, make] of KINDS) {
    const element = make();
    if (!element.isConnected) document.body.append(element);
    const event = pasteAt(element, "some words");
    expect(event.defaultPrevented).toBe(false);
    expect(isEditableTarget(element)).toBe(true);
  }
  expect(taken).toEqual([]);
});

test("a paste outside every field is taken with its words and files, and an empty one is left alone", () => {
  const taken: PastedThing[] = [];
  renderHook(() => usePagePaste((pasted) => taken.push(pasted)));
  const page = document.createElement("main");
  document.body.append(page);
  const picture = new File(["x"], "shot.png", { type: "image/png" });
  expect(pasteAt(page, "  words  ", [picture]).defaultPrevented).toBe(true);
  expect(taken).toEqual([{ text: "words", files: [picture] }]);
  expect(pasteAt(page, "   ").defaultPrevented).toBe(false);
  expect(taken).toHaveLength(1);
});

test("a paste is left alone while the listener is off", () => {
  const taken: PastedThing[] = [];
  renderHook(() => usePagePaste((pasted) => taken.push(pasted), false));
  expect(pasteAt(document.body, "words").defaultPrevented).toBe(false);
  expect(taken).toEqual([]);
});

test("a leading Name line is the speaker; other text has none", () => {
  expect(speakerOf("Alex Rivers: on it")).toBe("Alex Rivers");
  expect(speakerOf("\nPriya:\nlater")).toBe("Priya");
  expect(speakerOf("just some words: here")).toBeNull();
  expect(speakerOf("")).toBeNull();
});
