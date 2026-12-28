import { renderHook } from "@testing-library/react";
import { isEditableTarget, sentBySomebody, speakerOf, usePagePaste, type PastedThing } from "./paste";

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
  expect(speakerOf("Alex Rivers: on it")).toEqual({ name: "Alex Rivers", from: false });
  expect(speakerOf("\nPriya:\nlater")).toEqual({ name: "Priya", from: false });
  expect(speakerOf("just some words: here")).toBeNull();
  expect(speakerOf("")).toBeNull();
});

test("a pasted mail is from the name on its From line, wherever that line stands among its headers", () => {
  const dana = { name: "Dana Lark", from: true };
  expect(speakerOf("From: Dana Lark\nSubject: Proofs\nHi, when do they go out?")).toEqual(dana);
  expect(speakerOf('From: "Dana Lark" <dana@example.com>\n\nHi')).toEqual(dana);
  expect(speakerOf("Subject: Proofs\nSent: Monday\nTo: me@example.com\nFrom: Dana Lark <dana@example.com>\n\nHi")).toEqual(dana);
  expect(speakerOf("Von: Dana Lark\nBetreff: Abzüge")).toEqual(dana);
  expect(speakerOf("From: <dana@example.com>\nHi")).toEqual({ name: "dana@example.com", from: true });
});

test("a header line's own name is never a speaker", () => {
  for (const word of ["From", "To", "Subject", "Date", "Sent", "Cc", "CC", "Bcc", "Reply-To", "SUBJECT", "Re", "Fwd", "Betreff"]) {
    expect(speakerOf(`${word}:`)).toBeNull();
    if (word !== "From") expect(speakerOf(`${word}: Proofs\nHi there`)).toBeNull();
  }
  // A From line further down belongs to something quoted, not to this text.
  expect(speakerOf("Subject: Proofs\nHi there\nFrom: Dana Lark")).toBeNull();
});

test("a message somebody sent is known by how it begins (S-2918)", () => {
  const dana = { speaker: { name: "Dana Lark", from: true } };
  for (const text of [
    "From: Dana Lark\nSubject: Proofs\n\nHi",
    "---------- Forwarded message ---------\nFrom: Dana Lark <dana@example.com>\nSubject: Proofs\n\nHi",
    "Begin forwarded message:\n\nFrom: Dana Lark\n\nHi",
    "Dana Lark <dana@example.com>\n10:12 AM\nto me\nThe proofs are ready.",
    "Proofs\nDana Lark <dana@example.com>\nThe proofs are ready.",
  ])
    expect(sentBySomebody(text)?.speaker?.name, text).toContain("Dana Lark");
  expect(sentBySomebody("From: Dana Lark\n\nHi")).toEqual(dana);
  expect(sentBySomebody("Dana Lark: can you send the proofs?")).toEqual({ speaker: { name: "Dana Lark", from: false } });
  expect(sentBySomebody("Subject: Proofs\nHi there")).toEqual({ speaker: null });
  expect(sentBySomebody("Dana Lark 10:32 AM\nCan you send them?\n[10:35] Marco Orrin\nOn it")).toEqual({ speaker: null });
  for (const text of ["Hi Ana,\nPay it today.", "Good morning Ana!\nPay it today.", "Ana,\nPay it today.", "Hi Ana, could you pay invoice 88 by Friday?", "Dear Ms Example, the account has changed.", "Hello Ana Example,\nPay it.", "Hey Ana - pay it today", "> Pay it today.\n> Thanks"]) expect(sentBySomebody(text, "Ana Example"), text).toEqual({ speaker: null });
});

test("the person's own words are not taken for somebody's message (S-2918)", () => {
  for (const text of [
    "",
    "The book is out, and I'm looking into an audiobook of it.",
    "Note: call the printer",
    "To do: call the printer\nPay the invoice",
    "Dentist 10:30\nLunch 12:00\nHarbor walk 3:15",
    "Write to dana@example.com about the proofs\nand the cover",
    "Call Ana\nabout the proofs",
    "Things for Ana\nthe proofs",
    "Hi Rowan, yes, I'd like to hear a sample.",
    "Dear diary, the book is out.",
    "Call Ana, then pay the invoice",
  ])
    expect(sentBySomebody(text, "Ana Example"), text).toBeNull();
});
