import { BESIDE_MIN, breakable, byWeek, DATE_MIN, LABEL_MAX, LABEL_PAD, labelMaxFor, labelWidth, measuredLabelWidth, packLane, panelBeside, TOUCH, weekOrder, type Weighed } from "./timeline";

const one = (title: string, start: string) => ({ title, start, end: start });

test("a mark on one day takes room for its title, so a neighbor goes to the next row", () => {
  const { placed, rows } = packLane([one("Send the quote", "2026-11-03"), one("Pay the deposit", "2026-11-04")], "2026-11-02", 14, 40, (i) => i.title);
  expect(placed[0].w).toBe(TOUCH + LABEL_PAD + labelWidth("Send the quote"));
  expect(placed[0].point).toBe(true);
  expect(rows).toBe(2);
});

test("a title that has no room on the right goes on the mark's left", () => {
  const { placed } = packLane([one("Last day of the quarter", "2026-11-15")], "2026-11-02", 14, 40, (i) => i.title);
  expect(placed[0].flip).toBe(true);
  expect(placed[0].x + placed[0].w).toBeLessThanOrEqual(14 * 40);
});

test("with no titles asked for, a one-day mark is only its own day's width", () => {
  const { placed } = packLane([one("Send the quote", "2026-11-03")], "2026-11-02", 14, 10);
  expect(placed[0].w).toBe(TOUCH);
  expect(placed[0].point).toBeUndefined();
});

test("the room a title may take widens with the page: 172 px at 1024 and below, 240 px at 1440 and above", () => {
  expect([labelMaxFor(null), labelMaxFor(800), labelMaxFor(1024)]).toEqual([LABEL_MAX, LABEL_MAX, 172]);
  expect(labelMaxFor(1440)).toBe(240);
  expect(labelMaxFor(2000)).toBe(240);
  expect(labelMaxFor(1232)).toBeGreaterThan(172);
  expect(labelMaxFor(1232)).toBeLessThan(240);
});

test("a long title takes the room it is given and the rest is a second line, never a wider label", () => {
  const long = "Quarterly planning review with the whole leadership group";
  expect(labelWidth(long, 240)).toBe(240);
  const { placed } = packLane([one(long, "2026-11-03")], "2026-11-02", 28, 40, (i) => i.title, 240);
  expect(placed[0].w).toBe(TOUCH + LABEL_PAD + 240);
});

test("past items, all held at one place, stack by the date they were due, earliest on top, whatever their words' widths", () => {
  const titles = ["A rather long title for the middle one", "Short", "A title of middling length", "Tiny"];
  const dues = ["2026-10-21", "2026-10-14", "2026-10-19", "2026-10-16"];
  // Each is held at today (the stack), and says its own day in `detail`.
  const items = titles.map((title, n) => ({ ...one(title, "2026-11-02"), detail: dues[n] }));
  const { placed } = packLane(items, "2026-11-02", 14, 40, (i) => i.title, undefined, (i) => i.detail);
  expect([...placed].sort((a, b) => a.row - b.row).map((p) => p.item.detail)).toEqual([...dues].sort());
});

const range = (title: string, start: string, end: string) => ({ title, start, end });

test("a range too short for its words keeps its bar and takes room beside it for the dates and title", () => {
  const { placed } = packLane([range("Trade fair", "2026-11-03", "2026-11-04")], "2026-11-02", 14, 40, (i) => i.title);
  expect(placed[0].stub).toBe(80);
  expect(placed[0].w).toBeGreaterThan(80 + labelWidth("Trade fair"));
  expect(placed[0].point).toBeUndefined();
});

test("a short range with no room on the right has its words on the left of its bar", () => {
  const { placed } = packLane([range("Trade fair", "2026-11-14", "2026-11-15")], "2026-11-02", 14, 40, (i) => i.title);
  expect(placed[0].flip).toBe(true);
  expect(placed[0].x + placed[0].w).toBeLessThanOrEqual(14 * 40);
});

test("in a narrow frame a week-long range has its words on the roomier side of its bar or, with no room beside it, under it", () => {
  // A phone: 14 days at about 15 px is a 214 px track, and a week's bar of 107 px leaves 107 px to share between its two sides.
  const pitch = 214 / 14;
  for (const startDay of [0, 1, 2, 3, 4, 5, 6, 7]) {
    const from = `2026-11-${String(2 + startDay).padStart(2, "0")}`;
    const to = `2026-11-${String(2 + startDay + 6).padStart(2, "0")}`;
    const { placed, rows } = packLane([range("Build week for the fair", from, to)], "2026-11-02", 14, pitch, (i) => i.title);
    const one = placed[0];
    const bar = one.stub ?? 0;
    expect(one.x).toBeGreaterThanOrEqual(0);
    expect(one.x + one.w, `inside the track when the bar starts on day ${startDay}`).toBeLessThanOrEqual(214 + 0.001);
    // Beside the bar there is never a sliver: either the words have the room they need or they are under the bar, on a row of their own.
    if (one.below) {
      expect(one.w).toBeCloseTo(214);
      expect(one.stubAt! + bar).toBeLessThanOrEqual(214 + 0.001);
      expect(rows).toBe(2);
    } else {
      expect(one.w - bar - LABEL_PAD, `the room for the words when the bar starts on day ${startDay}`).toBeGreaterThanOrEqual(BESIDE_MIN);
    }
  }
});

test("two ranges whose words go under their bars take two rows each and never overlap", () => {
  const pitch = 214 / 14;
  const { placed, rows } = packLane([range("Build week", "2026-11-04", "2026-11-10"), range("Fair stand", "2026-11-04", "2026-11-10")], "2026-11-02", 14, pitch, (i) => i.title);
  expect(placed.every((p) => p.below)).toBe(true);
  expect(placed.map((p) => p.row).sort()).toEqual([0, 2]);
  expect(rows).toBe(4);
});

test("a long range is only its own bar, which holds its words", () => {
  const { placed } = packLane([range("Build week", "2026-11-03", "2026-11-09")], "2026-11-02", 14, 40, (i) => i.title);
  expect(placed[0].stub).toBeUndefined();
  expect(placed[0].w).toBe(7 * 40);
});

test("a label measured in the page's fonts is given the room its words take: the day whole and the title up to the most a title may take", () => {
  // A short title the letter count would squeeze gets its measured width, so it stays on one line.
  const words = { date: 50, title: 135 };
  const { placed } = packLane([one("Venue walk-through", "2026-11-03")], "2026-11-02", 14, 40, (i) => i.title, LABEL_MAX, undefined, () => words);
  expect(placed[0].w).toBe(TOUCH + LABEL_PAD + measuredLabelWidth(words));
  expect(measuredLabelWidth(words)).toBe(50 + 135 + 4);
  // A day narrower than its column's least is counted at the least; a title past the most goes to a second line.
  expect(measuredLabelWidth({ date: 30, title: 400 }, 172)).toBe(DATE_MIN + 172 + 4);
  // Nothing measured: the letters are counted, as before.
  const counted = packLane([one("Venue walk-through", "2026-11-03")], "2026-11-02", 14, 40, (i) => i.title, LABEL_MAX, undefined, () => null);
  expect(counted.placed[0].w).toBe(TOUCH + LABEL_PAD + labelWidth("Venue walk-through"));
});

describe("a busy week", () => {
  const thing = (title: string, start: string, over: Partial<Weighed> = {}): Weighed => ({ title, start, end: start, must: false, over: false, ...over });

  test("puts payments and deadlines still ahead first, then what else is open by day, then what has arrived or is done", () => {
    const week = [
      thing("Parcel arrived", "2026-10-26", { over: true }),
      thing("Bill already done", "2026-10-26", { must: true, over: true }),
      thing("Walk", "2026-10-26"),
      thing("Bill of a day gone by", "2026-10-27", { must: true }),
      thing("Lunch", "2026-10-30"),
      thing("Form due", "2026-10-31", { must: true }),
      thing("Bill", "2026-10-28", { must: true }),
      thing("Bill past due", "2026-10-28", { must: true, due: "2026-10-01" }),
    ];
    expect(weekOrder(week, "2026-10-28", (w) => w).map((w) => w.title)).toEqual(["Bill past due", "Bill", "Form due", "Walk", "Bill of a day gone by", "Lunch", "Bill already done", "Parcel arrived"]);
  });

  test("holds a thing over several weeks in each of them", () => {
    const weeks = byWeek([thing("Trip", "2026-10-30", { end: "2026-11-03" }), thing("Lunch", "2026-11-09")], "2026-10-26", 21);
    expect(weeks.map((w) => [w.first, w.items.map((i) => i.title)])).toEqual([["2026-10-26", ["Trip"]], ["2026-11-02", ["Trip"]], ["2026-11-09", ["Lunch"]]]);
  });
});

test("the panel stands beside the lanes where a list could have a pane and a week still holds its count", () => {
  expect(panelBeside(null, 70)).toBe(true);
  expect(panelBeside(960, 70)).toBe(true); // ten weeks in a window 1280 wide, beside the menu
  expect(panelBeside(900, 70)).toBe(false);
  expect(panelBeside(900, 14)).toBe(true);
  expect(panelBeside(860, 14)).toBe(false);
  expect(panelBeside(1040, 91)).toBe(false);
});

test("a long word of a narrow column's title can break between its syllables, and a short one stays whole", () => {
  const at = (title: string) => breakable(title).replaceAll("\u00ad", "-");
  expect(at("Chimney sweep")).toBe("Chim-ney sweep");
  expect(at("Autumn fair")).toBe("Au-tumn fair");
  expect(at("Concert")).toBe("Con-cert");
  expect(at("Boat inspection")).toBe("Boat in-spec-tion");
  expect(at("Glass Orchard")).toBe("Glass Or-chard");
  expect(at("Pay the deposit")).toBe("Pay the de-po-sit");
  expect(at("Pay Ana $42.50")).toBe("Pay Ana $42.50");
});
