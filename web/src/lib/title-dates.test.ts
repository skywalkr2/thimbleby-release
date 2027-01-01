import { plainTitle, saysDay, setTitleWords, shortTitle, answerTitle, wholeShortTitle, withoutDay } from "./title-dates";
import { day, holdPresentYear, soonDay } from "./dates";

const DUE = "2026-11-02";

test("a due date the meta line already shows is left out of the title", () => {
  expect(plainTitle(`Send the venue list by ${DUE}.`, DUE)).toBe("Send the venue list.");
  expect(plainTitle(`Send the headcount by ${DUE}`, `${DUE}T00:00:00`)).toBe("Send the headcount");
});

test("a date the meta line doesn't show is written as a day", () => {
  expect(plainTitle(`Send the venue list by ${DUE}.`)).toBe(`Send the venue list by ${day(DUE)}.`);
  expect(plainTitle(`Send the venue list by ${DUE}.`, "2026-11-09")).toBe(`Send the venue list by ${day(DUE)}.`);
});

test("a date in the middle of a title is written as a day, and a title without one is unchanged", () => {
  expect(plainTitle(`By ${DUE}, send the list`, DUE)).toBe(`By ${day(DUE)}, send the list`);
  expect(plainTitle("Send the venue list", DUE)).toBe("Send the venue list");
  expect(plainTitle(DUE, DUE)).toBe(day(DUE));
});

test("a date with its time is a day and a time in a title, and a date inside a name stays as it is", () => {
  expect(plainTitle("Call the bank 2026-11-02T10:00")).toBe(`Call the bank ${day(DUE)}, 10:00 AM`);
  for (const text of ["File scan-2024-11-02.pdf", "Order NL-2025-03-04 arrived", "Open 2024-11-02.pdf", "Order 114-2025-03-04"]) expect(plainTitle(text)).toBe(text);
});

describe("a short title (X86)", () => {
  beforeEach(() => setTitleWords(12));

  test("a title that fits is left as it is", () => {
    expect(shortTitle("Send the venue list")).toBe("Send the venue list");
  });

  test("a pasted note of three sentences is titled by its first sentence, with an ellipsis for the rest", () => {
    const note = `Send the florist order by ${DUE}. We need a table booked at The Old Mill by 2026-11-10. Decided: Mum will bring the cake and the plates for everyone.`;
    expect(shortTitle(note)).toBe(`Send the florist order by ${day(DUE)}…`);
    expect(wholeShortTitle(note)).toBe(`Send the florist order by ${day(DUE)}…`);
  });

  test("a sentence that says too little is no title, and a stop after a short form ends none", () => {
    expect(shortTitle("Call. Ask whether the blood test results are back and if a follow-up visit is needed this month")).toBe("Call. Ask whether the blood test results are back and if a…");
    for (const long of [
      "Ask Dr. Patel whether the blood test results are back and if a follow-up visit is needed",
      "Send Mrs. Okafor the revised quote for the kitchen before she leaves for her holiday on Friday",
      "Book a table at St. Marks for the whole team after the meeting on the last day of the month",
      "Send the signed lease to Acme Inc. Attn Robin with a copy for the landlord and the agent",
      "Pay invoice No. A-331 from the roofers once the last of the tiles is on and checked",
    ]) {
      const out = shortTitle(long);
      expect(out).toBe(`${long.split(" ").slice(0, 12).join(" ")}…`);
    }
  });

  test("a long single sentence is cut at a word with an ellipsis, never in the middle of one", () => {
    const long = "Print, sign and mail the form to the council office at P.O. Box 1004 in Springfield before the end of the week";
    const out = shortTitle(long);
    expect(out.endsWith("…")).toBe(true);
    expect(out.split(/\s+/).length).toBeLessThanOrEqual(12);
    expect(long.startsWith(out.slice(0, -1))).toBe(true);
    expect(out).not.toMatch(/[.,;:]…$/);
  });

  test("an abbreviation's stop does not end the sentence", () => {
    const out = shortTitle("Send it to P.O. Box 1004 in Springfield and wait for the stamped copy to come back by post");
    expect(out.startsWith("Send it to P.O. Box 1004")).toBe(true);
  });

  test("a date the meta line shows is left out, so the day is said once and no stop stands before a comma", () => {
    expect(shortTitle(`Get a catering quote by ${DUE}.`, DUE)).toBe("Get a catering quote.");
    expect(shortTitle(`Get a catering quote by ${DUE}.`)).toBe(`Get a catering quote by ${day(DUE)}.`);
    expect(shortTitle("Get a quote by Wed, Nov 4., due Wed, Nov 4")).toBe("Get a quote by Wed, Nov 4, due Wed, Nov 4");
  });

  test("the words allowed come from the configuration", () => {
    setTitleWords(4);
    expect(shortTitle("One two three four five six")).toBe("One two three four…");
  });
});

test("a run of letters with no space in it is cut by its length, so no title is thousands of characters (X86)", () => {
  setTitleWords(12);
  const out = shortTitle("a".repeat(3000));
  expect(out.length).toBeLessThanOrEqual(145);
  expect(out.endsWith("…")).toBe(true);
  expect(shortTitle("Cover finish for the hardcover: matte or soft-touch?")).toBe("Cover finish for the hardcover: matte or soft-touch?");
});

test("a decision's or a question's own words show whole up to 240 characters by default, and a pasted wall of text is cut", () => {
  const long = "Reconcile the print-run invoice, the proof approvals and the warehouse delivery schedule for the autumn catalogue, then send the signed-off figures to the whole production group";
  expect(answerTitle(long)).toBe(long);
  const wall = "Confirm the venue and the catering ".repeat(40).trim();
  expect(answerTitle(wall).length).toBeLessThan(260);
  expect(answerTitle(wall).endsWith("…")).toBe(true);
  const run = "x".repeat(3000);
  expect(answerTitle(run).length).toBeLessThan(260);
});

describe("a title that is never left on a cut (S-1262)", () => {
  beforeEach(() => setTitleWords(12));
  const subject = "Shipped: Wizards of The Coast - Magic: The Gathering Foundations Beyond Booster Box 36 Packs Order 1234";

  test("a long mail subject stops at its own break, with no ellipsis", () => {
    expect(shortTitle(subject).endsWith("…")).toBe(true);
    expect(wholeShortTitle(subject)).toBe("Shipped: Wizards of The Coast");
  });

  test("a sentence that goes on after a comma keeps its ellipsis, and a date's own comma is no break", () => {
    expect(wholeShortTitle("Ask the new clinic, the one by the station, whether they take the blood test results from the old one")).toBe("Ask the new clinic, the one by the station…");
    const dated = `Send the florist order that is due by ${DUE} together with the list of all the names and tables`;
    expect(wholeShortTitle(dated)).toBe(shortTitle(dated));
  });

  test("a title that fits, or has no break to stop at, is as shortTitle gives it", () => {
    expect(wholeShortTitle("Send the venue list")).toBe("Send the venue list");
    const plain = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen";
    expect(wholeShortTitle(plain)).toBe(shortTitle(plain));
  });
});

describe("a row that says its day beside its words", () => {
  beforeEach(() => holdPresentYear(2027));
  afterEach(() => holdPresentYear(null));

  test("words that leave out the year of a day in another year don't say it (S-3269)", () => {
    for (const day of ["Jan 2", "Saturday, January 2", "2 January"]) expect(saysDay(`Payment date ${day} at the bank`, "2032-01-02"), day).toBe(false);
    for (const day of ["Jan 2, 2032", "2032-01-02", "01/02/32"]) expect(saysDay(`Payment date ${day} at the bank`, "2032-01-02"), day).toBe(true);
    // A row that writes near days without their year takes the same from the words.
    expect(saysDay("Payment date Jan 2 at the bank", "2032-01-02", () => "Fri, Jan 2")).toBe(true);
    expect(saysDay("Payment date Jan 2 at the bank", "2032-01-02", soonDay)).toBe(false);
  });

  test("a day at the end of the words is left out, however it is written", () => {
    for (const day of ["2027-01-02", "01/02/2027", "2/1/2027", "Sat, Jan 2, 2027", "Saturday, January 2", "January 2, 2027", "2 January 2027"]) {
      expect(withoutDay(`Payment date ${day}`, "2027-01-02"), day).toBe("Payment date");
      expect(saysDay(`Payment date ${day} at the bank`, "2027-01-02"), day).toBe(true);
    }
    expect(withoutDay("The points expire on Friday, January 1.", "2027-01-01")).toBe("The points expire");
  });

  test("another day, a day the words lean on and a text that is only its day are left as they are", () => {
    for (const text of ["Payment date 01/03/2027", "Open until Jan 2", "January 2", "Room 12 on floor 2"]) expect(withoutDay(text, "2027-01-02")).toBe(text);
    expect(saysDay("Payment date Jan 20", "2027-01-02")).toBe(false);
  });

  test("a title given two lines holds twice the words, and still stops at a break of its own", () => {
    const words = (n: number) => Array.from({ length: n }, (_, i) => `word${i}`).join(" ");
    expect(wholeShortTitle(words(24), null, 2)).toBe(words(24));
    expect(wholeShortTitle(`${words(20)} - ${words(20)}`, null, 2)).toBe(words(20));
  });
});
