import { readFileSync } from "node:fs";
import { join } from "node:path";
import { beforeEach, expect, test } from "vitest";
import sheet from "../wording/en.json";
import { readableSource } from "../components/SafeText";
import { day } from "./dates";
import { spoken } from "./queue-words";
import { plain, plainDates, plainText } from "./read";
import { answerTitle, fullTitle, plainTitle, setTitleWords, shortTitle, wholeShortTitle } from "./title-dates";
import { firstLine } from "./title-lines";
import { format } from "./wording";

// One list of ordinary to-dos, notes and subjects runs through every function that shows words, here, and through the engine's own
// readers and writers (`tests/test_todo_title.py`): what a person wrote is shown as they wrote it.
const words = (JSON.parse(readFileSync(join(__dirname, "../../../tests/shared/ordinary_words.json"), "utf-8")) as { text: string }[]).map((w) => w.text);
const ISO = "2026-11-12";

beforeEach(() => setTitleWords(12));

const SHOWN: Record<string, (text: string) => string> = {
  plain,
  plainDates,
  plainText: (text) => plainText(text, () => undefined),
  plainTitle: (text) => plainTitle(text),
  "plainTitle with a due day": (text) => plainTitle(text, "2026-12-30"),
  shortTitle: (text) => shortTitle(text),
  fullTitle: (text) => fullTitle(text),
  answerTitle,
  wholeShortTitle: (text) => wholeShortTitle(text),
  firstLine: (text) => firstLine(text),
  spoken,
  readableSource: (text) => readableSource(text, (key, vars) => format(sheet, key, vars)),
  "a value in a sentence": (text) => format({ said: "{text}" }, "said", { text }),
};

test.each(Object.keys(SHOWN))("%s shows a person's words as they were written", (name) => {
  expect(words.length).toBeGreaterThanOrEqual(50);
  for (const text of words) {
    // A date that stands alone is a day in words, everywhere but in what a message or a person wrote.
    const want = ["firstLine", "readableSource", "spoken"].includes(name) ? text : text.replace(ISO, day(ISO));
    expect(SHOWN[name](text), text).toBe(want);
  }
});

test("a quote put into a sentence is shown as it was written, and a title there has its date in words", () => {
  const quote = "Order NL-2025-03-04, due 2026-11-12";
  expect(format(sheet, "queue.held.quote", { quote })).toBe(`“${quote}”`);
  expect(format(sheet, "queue.no_effect.said", { words: quote })).toBe(`You said: “${quote}”`);
  expect(format(sheet, "open.merge", { text: quote })).toContain(day(ISO));
});
