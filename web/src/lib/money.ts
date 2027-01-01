// Amounts of money: the one place an amount is written or read. Every amount on screen goes through `useWriteAmount`: the
// number follows the number format of the workspace's language (its decimal mark and its thousands), and the sign and the
// words around it come from the wording sheet (`money.usd`, so a workspace can word them its own way). A money setting is
// marked once in the schema (`money` on its item); a person may type it with or without the sign, in their own number
// format: "1.5" and "$1.50" are the same amount.
import { useWords } from "./wording";

/** A number in a number format with between `least` and `most` decimals. A language tag the computer doesn't know is
 * written plainly, never an error. */
export function formatNumber(value: number, locale: string | undefined, least = 2, most = least): string {
  const top = Math.max(least, most);
  try {
    return new Intl.NumberFormat(locale, { minimumFractionDigits: least, maximumFractionDigits: top }).format(value);
  } catch {
    return value.toFixed(least);
  }
}

/** A plain number, with a point before the cents: "2", "1.5", ".5", and "1." while it is being typed. */
const PLAIN = /^-?(\d+\.?\d*|\.\d+)$/;

/** The mark a number format puts before the cents: a point or a comma. */
function decimalMark(locale: string | undefined): "." | "," {
  try {
    const found = new Intl.NumberFormat(locale).formatToParts(1.5).find((p) => p.type === "decimal")?.value;
    return found === "," ? "," : ".";
  } catch {
    return ".";
  }
}

/** The amount someone typed, or null when it isn't one. A currency sign, a currency word or spaces around the digits are left
 * out, and a "-" before them is the sign; any letter between the digits ("1e3") makes it not an amount, never a different one.
 * A plain number with a point ("1.5") is read as it is, whatever the language; otherwise the number format's own decimal mark is
 * the decimal and the other mark is a group mark, which must group thousands in threes: "1,50" is not an amount in a format whose
 * decimal mark is a point, and is refused. */
export function parseAmount(text: string, locale?: string): number | null {
  const first = text.search(/[\d.,]/);
  if (first < 0 || !/\d/.test(text)) return null;
  let last = text.length;
  while (last > first && !/[\d.,]/.test(text[last - 1])) last -= 1;
  const prefix = text.slice(0, first);
  const body = text.slice(first, last);
  // Only digits, the two marks and the spaces and apostrophes numbers are grouped with may be inside; a letter or a second sign is not an amount.
  if (/\d/.test(prefix) || !/^[\d.,\s'\u00a0\u202f\u2019]+$/.test(body)) return null;
  if ((prefix.match(/-/g) ?? []).length > 1) return null;
  const kept = `${prefix.includes("-") ? "-" : ""}${body.replace(/[\s'\u00a0\u202f\u2019]/g, "")}`;
  if (PLAIN.test(kept)) return Number(kept);
  // Any other group mark was left out above, so only a point and a comma remain.
  const mark = decimalMark(locale);
  const other = mark === "." ? "," : ".";
  let normal: string;
  if (kept.includes(mark)) {
    const at = kept.lastIndexOf(mark);
    normal = `${kept.slice(0, at).split(other).join("")}.${kept.slice(at + 1)}`;
  } else if (kept.includes(other)) {
    // The other mark only groups thousands, in threes ("1,250"); anywhere else it is not part of an amount in this number
    // format, so "1,50" is refused instead of being read as 150 or as a dollar fifty.
    const groups = kept.replace(/^-/, "").split(other);
    const grouped = groups[0].length >= 1 && groups[0].length <= 3 && groups.slice(1).every((g) => g.length === 3);
    if (!grouped) return null;
    normal = kept.split(other).join("");
  } else {
    normal = kept;
  }
  return PLAIN.test(normal) ? Number(normal) : null;
}

/** An amount as plain digits, never in the exponent form a tiny or a huge number takes ("1e-7"). The one place it is made, for a
 * box that shows an amount and for the draft a form keeps. */
export function plainDigits(n: number): string {
  const text = String(n);
  return /e/i.test(text) ? n.toLocaleString("en-US", { useGrouping: false, maximumFractionDigits: 20 }) : text;
}

/** The one writer of an amount: the number in the person's number format, inside the sheet's words for an amount. Every
 * other formatter here, and every screen, goes through it. */
export function useWriteAmount() {
  const { t, locale } = useWords();
  // A negative amount puts its minus before the sign, "-$5.00", never between the sign and the number.
  return (usd: number, least = 2, most = least) => {
    const written = t("money.usd", { amount: formatNumber(Math.abs(usd), locale, least, most) });
    return usd < 0 ? `-${written}` : written;
  };
}

/** An amount to two decimals, or "less than a cent" when it would round to nothing. */
export function useMoney() {
  const { t } = useWords();
  const write = useWriteAmount();
  return (usd: number) => (usd < 0.005 ? t("money.under_cent") : write(usd));
}

/** A total to two decimals; zero is $0.00 and a sum under a cent is still shown as an amount. */
export function useTotal() {
  return useWriteAmount();
}

/** "About $0.80" for an estimate, or null when there isn't one. */
export function useEstimate() {
  const { t } = useWords();
  const money = useMoney();
  return (usd: number | null | undefined) =>
    usd == null ? null : usd < 0.005 ? t("cost.under_cent") : t("cost.about", { amount: money(usd) });
}

/** How many times the cost an estimate may reach and still be said beside it. */
const ESTIMATE_NEAR = 4;

/** What a finished request cost beside what it was estimated to cost, or null when nothing priced ran. */
export function useSpent() {
  const { t } = useWords();
  const money = useMoney();
  return (spent: number | null | undefined, range: number[] | null | undefined, maybe?: number | null) => {
    if (spent == null) return null;
    const [low, high] = range ?? [];
    // The estimate is said only where it stands near the cost: one that reached far above it tells nothing about work that is
    // done, and one of a cent or less beside a cost under a cent would only repeat it.
    const top = high ?? low ?? 0;
    const beside = low != null && top <= ESTIMATE_NEAR * spent && !(spent < 0.005 && top < 0.015);
    const line =
      !beside
        ? t("cost.spent", { spent: money(spent) })
        : high == null || money(high) === money(low)
          ? t("cost.spent_estimated", { spent: money(spent), low: money(low) })
          : t("cost.spent_range", { spent: money(spent), low: money(low), high: money(high) });
    // A call that got no answer counts its estimate: the line says how much of the cost that is.
    return maybe != null && maybe >= 0.005 ? t("cost.with_maybe", { line, maybe: money(maybe) }) : line;
  };
}

/** An amount with at least two significant digits, so a small price is not lost to rounding: 0.004 stays 0.004. */
export function useSmallMoney() {
  const write = useWriteAmount();
  return (usd: number) => write(usd, 2, usd > 0 ? Math.min(8, Math.max(2, 1 - Math.floor(Math.log10(usd)))) : 2);
}

/** What one check of an account costs, as the words after "costs" or in a button's brackets: "about $0.02", or "less than a cent" when it is. */
export function useCheckCost() {
  const { t } = useWords();
  const write = useWriteAmount();
  return (usd: number) => (usd < 0.005 ? t("money.under_cent") : t("money.about", { amount: write(usd, 2, usd < 0.1 ? 3 : 2) }));
}

/** An amount the person sets, as they would write it: 2 stays "$2" and 0.1 reads "$0.10". */
export function useAmount() {
  const write = useWriteAmount();
  return (usd: number) => write(usd, Number.isInteger(usd) ? 0 : 2, 2);
}

/** An amount in the currency a catalog names: US dollars like any other, another currency with its code from the sheet. */
export function usePrice() {
  const { t, locale } = useWords();
  const write = useWriteAmount();
  return (value: number, currency?: string | null) =>
    !currency || currency.toUpperCase() === "USD" ? write(value) : t("money.other", { amount: formatNumber(value, locale), currency });
}

/** Reads what is typed into a money box in the workspace's number format. */
export function useParseAmount() {
  const { locale } = useWords();
  return (text: string) => parseAmount(text, locale);
}
