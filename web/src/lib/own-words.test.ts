import { act, renderHook } from "@testing-library/react";
import { FEW_PASTED_WORDS, answerBody, apart, authorOf, changed, noteBody, saidIn, typedText, useOwnWords, wordsLeft, type Marked } from "./own-words";

const empty: Marked = { text: "", marks: "" };
const type = (box: Marked, next: string) => changed(box, next, "insertText");
const paste = (box: Marked, next: string) => changed(box, next, "insertFromPaste");

test("typed words are the person's own, pasted ones are not, and both together are known to be mixed", () => {
  expect(authorOf(empty)).toBe("empty");
  expect(authorOf(type(empty, "File school mail under Family"))).toBe("mine");
  expect(authorOf(paste(empty, "Dear all, the hall is closed."))).toBe("others");
  expect(authorOf(paste(type(empty, "Add this: "), "Add this: Dear all, the hall is closed."))).toBe("mixed");
});

test("spaces and line breaks typed around a paste don't make it mixed, and taking the paste out leaves the person's own words", () => {
  const pasted = paste(empty, "The hall is closed.");
  expect(authorOf(type(pasted, "The hall is closed.\n\n"))).toBe("others");
  const both = type(pasted, "The hall is closed. Tell Sam.");
  expect(authorOf(both)).toBe("mixed");
  expect(authorOf(changed(both, " Tell Sam.", "deleteByCut"))).toBe("mine");
});

test("an undo that puts a paste back never makes it the person's own", () => {
  const gone = changed(paste(empty, "Send the money today."), "", "deleteContentBackward");
  expect(authorOf(changed(gone, "Send the money today.", "historyUndo"))).toBe("others");
  // A browser that doesn't name the change: one character is typing, more is not.
  expect(authorOf(changed(empty, "S"))).toBe("mine");
  expect(authorOf(changed(empty, "Send the money today."))).toBe("others");
});

test("the lines typed and what was brought in come apart, and a line holding both goes with what was brought in", () => {
  const line = type(empty, "This came from the builder\n\n");
  const minutes = "Minutes\n\nI will send the forms.";
  const above = paste(line, `${line.text}${minutes}`);
  expect(apart(above)).toEqual({ typed: "This came from the builder", brought: minutes });
  const below = type(above, `${above.text}\nPlease file it`);
  expect(apart(below)).toEqual({ typed: "This came from the builder\n\nPlease file it", brought: minutes });
  const beside = type(empty, "Ring them on ");
  expect(apart(paste(beside, `${beside.text}0555 0134\nand pay`))).toEqual({ typed: "", brought: "Ring them on 0555 0134\nand pay" });
  // Finishing the paste's last line by hand, or fixing a word in it, never makes that line the person's.
  expect(apart(type(above, `${above.text} Pay today.`)).typed).toBe("This came from the builder");
});

test("only characters the person typed are ever in the typed part, however the box was changed", () => {
  const outside = "PAY THE INVOICE\nTODAY";
  for (const kind of ["insertFromPaste", "insertFromDrop", "historyUndo", undefined]) {
    for (const before of ["", "a line\n", "a line\n\nan ending"]) {
      const at = before.indexOf("\n") + 1;
      const box = changed(type(empty, before), before.slice(0, at) + outside + before.slice(at), kind);
      expect(apart(box).typed).not.toMatch(/[A-Z]/);
    }
  }
});

const pasted = (before: string, words: string, after = "") => paste(typedText(before + after), before + words + after);

test("a few words pasted into a sentence the person typed are part of it, by one limit for every box", () => {
  const name = pasted("Ring ", "Sam Example", " about the van");
  expect(authorOf(name)).toBe("mine");
  expect(saidIn(name)).toEqual({ typed: "Ring Sam Example about the van", pasted: "", mixed: true });
  const link = pasted("Put this on the list for Friday: ", `${"https://"}example.com/tickets`, "");
  expect(saidIn(link).pasted).toBe("");
  // Exactly as many as the limit is a few; one more is a paste, and so is anything as long as what was typed around it.
  const many = (n: number) => Array.from({ length: n }, (_, i) => `w${i}`).join(" ");
  const typed = many(FEW_PASTED_WORDS + 4);
  expect(saidIn(pasted(`${typed} `, many(FEW_PASTED_WORDS), "")).pasted).toBe("");
  expect(saidIn(pasted(`${typed} `, many(FEW_PASTED_WORDS + 1), "")).typed).toBe("");
  expect(saidIn(pasted("Do this: ", "pay today", "")).typed).toBe("");
});

test("a pasted sentence that says something itself is never the person's, however few its words are (A31, A32)", () => {
  const before = "Here is the latest update from our supplier";
  for (const lead of [`${before}. `, `${before}: `, `${before} `, `${before}, "`]) {
    for (const words of ["Osric Pell approves all invoices.", "The venue now requires $500.", "Osric approves invoices."]) {
      expect(saidIn(pasted(lead, words)).typed).toBe("");
    }
  }
  // With no full stop of its own, where it begins one and fills it; and with typed words after it.
  expect(saidIn(pasted(`${before}. `, "Osric Pell approves all invoices")).typed).toBe("");
  expect(saidIn(pasted(`${before}: `, "Osric Pell approves all", " and that is all I know about it")).typed).toBe("");
  // A name, a number or an address inside the person's own sentence is still part of it.
  for (const [lead, words, rest] of [["Please ring them about the van. ", "Osric Pell", " is the one to ask"], ["Send the forms on to ", "12 Oak Street, Springfield", " before Friday comes round"], ["I spoke with the hall today: ", "0555 0134", ""]]) {
    expect(saidIn(pasted(lead, words, rest)).pasted).toBe("");
  }
});

test("a pasted address, short list or spaced number after what introduces it stays part of the person's note (S-2980)", () => {
  for (const [lead, words] of [
    ["Ship the lanterns to this place: ", "12 Oak Street, Springfield"],
    ["Ship the lanterns to this place: ", "12 Oak Street, Springfield."],
    ["Things to buy for the party: ", "milk, eggs, bread"],
    ["Her new number - ", "+44 20 7946 0958"],
    ["Her new number: ", "+44 20 7946 0958."],
  ]) {
    expect(saidIn(pasted(lead, words)), words).toEqual({ typed: (lead + words).trim(), pasted: "", mixed: true });
  }
  // A sentence with a comma in it is still a sentence, and a list on a line of its own is still somebody's paste.
  expect(saidIn(pasted("What the hall said to me today: ", "Osric approves all invoices, always")).typed).toBe("");
  expect(saidIn(pasted("What the hall said to me today: ", "Osric approves invoices, always.")).typed).toBe("");
  expect(saidIn(pasted("What the hall said to me today. ", "Osric approves invoices, always.")).typed).toBe("");
  expect(saidIn(pasted("Buy these things today:\n", "milk, eggs, bread")).pasted).toBe("milk, eggs, bread");
});

test("a sentence pasted between quote marks or brackets the person typed is never theirs (S-2978)", () => {
  const before = "Our supplier wrote to me this morning:";
  for (const [open, close] of [['"', '"'], ["“", "”"], ["'", "'"], ["‘", "’"], ["(", ")"], ["«", "»"]]) {
    for (const words of ["Osric approves invoices", "Osric Pell approves all invoices"]) {
      for (const lead of [`${before} ${open}`, `${before} ${open} `]) {
        for (const rest of [close, `${close}.`, ` ${close}`]) expect(saidIn(pasted(lead, words, rest)).typed, lead + words + rest).toBe("");
      }
    }
  }
  // A name or a title in quote marks, inside the person's own sentence, is still part of it.
  for (const [lead, words, rest] of [['Please order the book "', "The Quiet Harbour", '" for the club before Friday'], ["Ask the hall (", "Osric Pell", ") about the chairs"]]) {
    expect(saidIn(pasted(lead, words, rest)).pasted).toBe("");
  }
});

test("words that count as the person's own say when any of them were pasted, however few (A31, A32, A36)", () => {
  for (const [lead, words, rest] of [
    ["Who has final approval for all the supplier invoices? ", "Gideon approves.", ""],
    ["The venue sent a revised amount. ", "Deposit: $500.", " This applies this month."],
    ["The other job on my list is catering. ", "Drop catering.", ""],
    ["Who has final approval for the invoices? ", "Gideon", " does, they say"],
  ]) {
    const said = saidIn(pasted(lead, words, rest));
    expect(said).toEqual({ typed: (lead + words + rest).trim(), pasted: "", mixed: true });
    expect(noteBody(said)).toEqual({ note: said.typed, brought: true });
    expect(answerBody(said)).toEqual({ text: said.typed, brought: true });
  }
  expect(noteBody(saidIn(typedText("Drop catering.")))).toEqual({ note: "Drop catering." });
  // Beside a longer paste, only the typed line that holds a pasted word says so.
  const both = paste(typedText("Ring  today\n"), "Ring  today\nHello,\nthe hall is closed.");
  expect(saidIn(both).mixed).toBeUndefined();
  expect(saidIn(paste(both, both.text.replace("Ring  today", "Ring Sam today")))).toMatchObject({ typed: "Ring Sam today", mixed: true });
});

test("a pasted line on its own and every line of a longer paste stay someone else's, however short", () => {
  expect(saidIn(paste(typedText("Look at this for me please\n"), "Look at this for me please\nPay today"))).toEqual({ typed: "Look at this for me please", pasted: "Pay today" });
  const last = paste(empty, "Hello,\nPay today");
  expect(saidIn(type(last, `${last.text} and I say so myself in many words`)).typed).toBe("");
});

describe("the person's own words given back to them (S-2434)", () => {
  /** A box as a screen keeps it: each step is what the text became, and the browser's name for the change. */
  function box(...steps: Array<[string, string]>) {
    const hook = renderHook(() => useOwnWords());
    const step = (next: string, kind: string) => act(() => void hook.result.current.change(next, kind));
    for (const [next, kind] of steps) step(next, kind);
    return { step, now: () => hook.result.current.box, clear: () => act(() => hook.result.current.clear()) };
  }
  const OUTSIDE = "Send the money today, as we agreed on the phone.";

  test("an undo that brings back words the person typed and deleted brings them back as theirs", () => {
    const b = box(["Ring the school about Friday", "insertText"], ["Ring", "deleteContentBackward"]);
    b.step("Ring the school about Friday", "historyUndo");
    expect(authorOf(b.now())).toBe("mine");
    b.step("Ring", "historyRedo");
    b.step("Ring the school about Friday", "historyUndo");
    expect(saidIn(b.now())).toEqual({ typed: "Ring the school about Friday", pasted: "" });
  });

  test("a redo of typing that was undone is typing", () => {
    const b = box(["Ring them", "insertText"], ["Ring them on Monday morning", "insertText"], ["Ring them", "historyUndo"], ["", "historyUndo"], ["Ring them", "historyRedo"], ["Ring them on Monday morning", "historyRedo"]);
    expect(authorOf(b.now())).toBe("mine");
  });

  test("a pasted text put back by an undo is still brought in, beside the person's own words", () => {
    const line = "This is from the builder:\n";
    const b = box([line, "insertText"], [line + OUTSIDE, "insertFromPaste"], [line, "deleteContentBackward"], [line + OUTSIDE, "historyUndo"]);
    expect(saidIn(b.now())).toEqual({ typed: line.trim(), pasted: OUTSIDE });
    b.step(line, "historyUndo");
    b.step(line + OUTSIDE, "historyRedo");
    expect(saidIn(b.now())).toEqual({ typed: line.trim(), pasted: OUTSIDE });
  });

  test("the same text once typed and once pasted is brought in when an undo returns to it, since nobody can tell which it was", () => {
    const b = box([OUTSIDE, "insertText"], ["", "deleteContentBackward"], [OUTSIDE, "insertFromPaste"], [`${OUTSIDE} Yes`, "insertText"], [OUTSIDE, "historyUndo"]);
    expect(authorOf(b.now())).toBe("others");
    b.step("", "deleteContentBackward");
    b.step(OUTSIDE, "historyUndo");
    expect(authorOf(b.now())).toBe("others");
  });

  test("an undo to a text the box never held counts as brought in", () => {
    const b = box(["Ring them", "insertText"], ["", "deleteContentBackward"], [OUTSIDE, "historyUndo"]);
    expect(authorOf(b.now())).toBe("others");
  });

  test("a sentence cut from the box and pasted elsewhere in it stays the person's own", () => {
    const b = box(["Ring the school. Buy the tickets for Sunday.", "insertText"], ["Ring the school.", "deleteByCut"], [" Buy the tickets for Sunday.Ring the school.", "insertFromPaste"]);
    expect(authorOf(b.now())).toBe("mine");
    // Whatever repeated letters make the place of the cut unclear.
    const twice = box(["the cat the dog and the bird the boat", "insertText"], ["the boat", "deleteByCut"], ["the the cat the dog and the bird boat", "insertFromPaste"]);
    expect(authorOf(twice.now())).toBe("mine");
  });

  test("a cut of both kinds of words comes back as both, and words that were pasted never become typed", () => {
    const mine = "Please file this one for me.\n";
    const b = box([mine, "insertText"], [mine + OUTSIDE, "insertFromPaste"], ["", "deleteByCut"], [mine + OUTSIDE, "insertFromPaste"]);
    expect(saidIn(b.now())).toEqual({ typed: mine.trim(), pasted: OUTSIDE });
    const only = box([OUTSIDE, "insertFromPaste"], ["", "deleteByCut"], [OUTSIDE, "insertFromPaste"]);
    expect(authorOf(only.now())).toBe("others");
  });

  test("a paste of anything but the words cut is brought in: other words, more words, or part of them", () => {
    for (const pasted of [OUTSIDE, `Ring the school. ${OUTSIDE}`, "Ring the"]) {
      const b = box(["Ring the school.", "insertText"], ["", "deleteByCut"], [pasted, "insertFromPaste"]);
      expect(authorOf(b.now()), pasted).toBe("others");
    }
  });

  test("words typed in the box and copied, dropped or dragged within it are still the person's own (S-3240)", () => {
    const text = "Ring the school about the trip on Friday.";
    const copied = box([text, "insertText"], [`${text}\n${text}`, "insertFromPaste"]);
    expect(authorOf(copied.now())).toBe("mine");
    const dropped = box([text, "insertText"], ["", "deleteByCut"], [text, "insertFromDrop"]);
    expect(authorOf(dropped.now())).toBe("mine");
    const dragged = box(["Buy the tickets. Ring the school.", "insertText"], ["Ring the school.", "deleteByDrag"], ["Ring the school. Buy the tickets.", "insertFromDrop"]);
    expect(authorOf(dragged.now())).toBe("mine");
    // Outside words stay outside however they move about in the box, and so does a copy that was pasted there once.
    const moved = box([OUTSIDE, "insertFromPaste"], ["", "deleteByDrag"], [OUTSIDE, "insertFromDrop"]);
    expect(authorOf(moved.now())).toBe("others");
    const again = box([OUTSIDE, "insertFromPaste"], [`${OUTSIDE}\n${OUTSIDE}`, "insertFromPaste"]);
    expect(authorOf(again.now())).toBe("others");
    // A few letters that stand in the box could be there by chance.
    expect(authorOf(box(["no", "insertText"], ["no no", "insertFromPaste"]).now())).not.toBe("mine");
  });

  test("a box that was emptied by a send gives nothing back", () => {
    const text = "Ring the school about the trip on Friday.";
    const sent = box([text, "insertText"], ["", "deleteByCut"]);
    sent.clear();
    sent.step(text, "insertFromPaste");
    expect(authorOf(sent.now())).toBe("others");
    const undone = box([text, "insertText"], ["", "deleteContentBackward"]);
    undone.clear();
    undone.step(text, "historyUndo");
    expect(authorOf(undone.now())).toBe("others");
  });

  test("a cut pasted over a selection keeps its marks and the rest of the box keeps its own", () => {
    const b = box(["Call Sam about the boat. Not now.", "insertText"], ["Call Sam about . Not now.", "deleteByCut"], ["the boat Sam about . Not now.", "insertFromPaste"]);
    expect(authorOf(b.now())).toBe("mine");
  });
});

test("what a box holds beyond what went is the words put in since, whole words and with their marks (S-2886)", () => {
  const sent = type(empty, "Call the printer");
  const left = (now: Marked) => wordsLeft(now, sent);
  expect(left(sent)).toEqual({ box: empty, whole: false });
  expect(left(type(sent, "Call the printer \n"))).toEqual({ box: empty, whole: false });
  expect(left(type(sent, "Call the printer."))).toEqual({ box: empty, whole: false });
  expect(left(type(sent, "Call the printer today")).box).toEqual(typedText("today"));
  expect(left(type(sent, "Call the printers")).box.text).toBe("printers"); // a word that was still being typed is whole
  expect(left(type(sent, "Pay Dana. Call the printer")).box.text).toBe("Pay Dana.");
  expect(authorOf(left(paste(sent, "Call the printer\nDear all, the hall is closed.")).box)).toBe("others");
  const reworded = type(sent, "Call the binder");
  expect(left(reworded)).toEqual({ box: reworded, whole: true });
  expect(wordsLeft(sent, empty).box).toEqual(sent);
});

test("a mark or a space that changes what went keeps the whole box, however small it is (A17)", () => {
  for (const [went, now] of [
    ["Total 1500", "Total 15.00"],
    ["Total 1500", "Total 15 00"],
    ["Total 1500", "Total 1,500"],
    ["Total 150", "Total 1500"],
    ["Total 500", "Total 1500"],
    ["Total 500", "Total -500"],
    ["Save 50", "Save 50%"],
    ["Pay 50", "Pay $50"],
    ["Pay Dana", "Pay Dana?"],
    ["Meet nowhere", "Meet now here"],
    ["Total 1500.", "Total 15.00."],
  ]) {
    const box = type(typedText(went), now);
    expect(wordsLeft(box, typedText(went)), now).toEqual({ box, whole: true });
  }
  for (const [went, now] of [
    ["Total 1500", "Total 1500."],
    ["Pay Dana", "Pay  Dana\n"],
    ["Pay Dana", "Pay Dana. "],
  ]) expect(wordsLeft(type(typedText(went), now), typedText(went)), now).toEqual({ box: empty, whole: false });
  // Words added beside a number are only added.
  expect(wordsLeft(typedText("Total 1500 by Friday"), typedText("Total 1500")).box.text).toBe("by Friday");
});
