// The wording sheet: every user-facing string comes from here, with overrides from the workspace's config/ui.yaml.
import { createContext, useContext, useMemo, type ReactNode } from "react";
import sheet from "../wording/en.json";
import { plainDates } from "./read";

export type Words = Record<string, string>;
export type Vars = Record<string, string | number>;

const WordsContext = createContext<{ words: Words; base: Vars; overrides: Words; unnamed: boolean; justMe: boolean; locale: string | undefined }>({
  words: sheet,
  base: {},
  overrides: {},
  unnamed: false,
  justMe: false,
  locale: undefined,
});

/** The suffix of a variant of an entry used while the assistant still has the default name. */
const UNNAMED = ".unnamed";
/** The suffix of a variant of an entry used for a person whose workspace holds only their own life: no job, no business, no team. */
const JUST_ME = ".just_me";

/** The names a sentence gives to somebody's exact words. Set between quotation marks, they are shown as they were written, so they
 * can be checked against the message or the note they come from. */
const EXACT_WORDS = new Set(["quote", "words", "evidence", "phrase", "typed", "query"]);

/** A value put into a sentence: a text's dates are written as words, so a label made from a title reads as the title does. A quote
 * of somebody's exact words is left as it is. */
const readable = (value: string | number, exact: boolean): string => (typeof value === "string" && !exact ? plainDates(value) : String(value));

/** A value put into a sentence where punctuation follows it: its own closing full stop is dropped, so a title that ends with one
 * never reads "Send the headcount.: ..." or "title..". This is the one rule for every entry that quotes a title. A value that ends
 * in an ellipsis keeps its dots, and a question or exclamation mark is dropped only before a full stop. */
export function beforePunctuation(value: string, next: string): string {
  if (!next) return value;
  if (/(?:\.{2,}|\u2026)$/.test(value)) return value;
  if (next === ".") return value.replace(/[.!?]+$/, "");
  if (/[,;:)]/.test(next)) return value.replace(/\.+$/, "");
  return value;
}

export function format(words: Words, key: string, vars: Vars = {}): string {
  const template = words[key] ?? key;
  return template.replace(/\{(\w+)\}/g, (match, name: string, at: number) => {
    if (!(name in vars)) return match;
    const quoted = template.charAt(at - 1) === "“" && template.charAt(at + match.length) === "”";
    const value = readable(vars[name], quoted && EXACT_WORDS.has(name));
    return typeof vars[name] === "string" ? beforePunctuation(value, template.charAt(at + match.length)) : value;
  });
}

export function WordingProvider(props: {
  overrides?: Words;
  base?: Vars;
  /** The assistant still has the default name: an entry with an `.unnamed` variant reads that one. */
  unnamed?: boolean;
  /** The workspace holds only the person's own life: an entry with a `.just_me` variant reads that one, so no screen speaks of work. */
  justMe?: boolean;
  /** The language tag whose number format the screens write numbers and amounts of money in; none uses the computer's. */
  locale?: string;
  children: ReactNode;
}) {
  const value = useMemo(
    () => ({
      words: { ...sheet, ...(props.overrides ?? {}) },
      base: props.base ?? {},
      overrides: props.overrides ?? {},
      unnamed: !!props.unnamed,
      justMe: !!props.justMe,
      locale: props.locale || undefined,
    }),
    [props.overrides, props.base, props.unnamed, props.justMe, props.locale],
  );
  return <WordsContext.Provider value={value}>{props.children}</WordsContext.Provider>;
}

export function useWords() {
  const { words, base, overrides, unnamed, justMe, locale } = useContext(WordsContext);
  return useMemo(() => {
    // A workspace's own wording for an entry wins over the sheet's variants: the one for a person with only their own life
    // first, then the one for an unnamed assistant.
    const pick = (key: string) => {
      if (key in overrides) return key;
      if (justMe && !key.endsWith(JUST_ME) && `${key}${JUST_ME}` in words) return `${key}${JUST_ME}`;
      return unnamed && `${key}${UNNAMED}` in words ? `${key}${UNNAMED}` : key;
    };
    const t = (key: string, vars: Vars = {}) => format(words, pick(key), { ...base, ...vars });
    // An entry with a `.zero` form says nothing at all differently for none ("No time between them", never "Only 0 minutes").
    const tn = (key: string, n: number, vars: Vars = {}) =>
      t(`${key}.${n === 0 && `${key}.zero` in words ? "zero" : n === 1 ? "one" : "other"}`, { n, ...vars });
    const has = (key: string) => key in words;
    return { t, tn, has, locale };
  }, [words, base, overrides, unnamed, justMe, locale]);
}
