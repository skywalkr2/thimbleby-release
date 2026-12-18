// Packs in plain words: the price, what a pack adds, reaches and keeps, and the size of its AI work. Everything here
// takes text from outside as text and returns text; the wording around it comes from the sheet.
import type { S } from "./api";

type T = (key: string, vars?: Record<string, string | number>) => string;
type Tn = (key: string, n: number, vars?: Record<string, string | number>) => string;

export type Summary = S["PackSummary"];
export type Price = S["PackPrice"];

/** A price in the words the screen uses; the amount is formatted by the caller (it knows the currency). */
export function priceText(price: Price, amount: (value: number, currency: string) => string, t: T): string {
  const base = (() => {
    if (price.model === "free") return t("addons.price.free");
    if (price.amount == null || price.model === "see_publisher") return t("addons.price.see_publisher");
    const shown = amount(price.amount, price.currency);
    if (price.model === "one_time") return t("addons.price.one_time", { amount: shown });
    if (price.period === "month") return t("addons.price.month", { amount: shown });
    if (price.period === "year") return t("addons.price.year", { amount: shown });
    return t("addons.price.subscription", { amount: shown });
  })();
  const note = price.note.trim();
  return note ? t("addons.price.with_note", { price: base, note }) : base;
}

/** What a pack adds, one line per thing, with nothing listed for a zero. */
export function addsLines(adds: Summary["adds"], t: T, tn: Tn): string[] {
  const lines: string[] = [];
  if (adds.item_types.length) lines.push(t("addons.adds.item_types", { types: adds.item_types.join(", ") }));
  if (adds.screens) lines.push(tn("addons.adds.screens", adds.screens));
  if (adds.today) lines.push(tn("addons.adds.today", adds.today));
  if (adds.ai_work) lines.push(tn("addons.adds.ai_work", adds.ai_work));
  if (adds.actions) lines.push(tn("addons.adds.actions", adds.actions));
  if (adds.setup_steps) lines.push(tn("addons.adds.setup_steps", adds.setup_steps));
  if (adds.sources) lines.push(tn("addons.adds.sources", adds.sources));
  return lines;
}

/** The line for the services a pack signs in to, each by the label its add-on gives the sign-in ("your Microsoft account"),
 * never by an id. Where no label can be read (the add-on isn't running) it says only that it signs in to a service. */
export function signInLine(labels: string[], t: T): string {
  const named = labels.map((l) => l.trim()).filter(Boolean);
  return named.length ? t("addons.reaches.sign_ins", { names: named.join(", ") }) : t("addons.reaches.sign_ins_unnamed");
}

/** What a pack reaches outside the app; one line saying so when it reaches nothing. */
export function reachesLines(reaches: Summary["reaches"], t: T): string[] {
  const lines: string[] = [];
  if (reaches.sign_ins.length) lines.push(signInLine(reaches.sign_ins, t));
  if (reaches.hosts.length) lines.push(t("addons.reaches.hosts", { hosts: reaches.hosts.join(", ") }));
  if (reaches.programs.length) lines.push(t("addons.reaches.programs", { programs: reaches.programs.join(", ") }));
  if (reaches.keys) lines.push(t("addons.reaches.keys", { n: reaches.keys }));
  return lines.length ? lines : [t("addons.reaches.nothing")];
}

/** What a service reaches, in the plain words the walkthrough uses: no internal names, one line for each thing. */
export function serviceReachLines(reaches: Summary["reaches"], t: T, tn: Tn): string[] {
  const lines: string[] = [];
  if (reaches.sign_ins.length) lines.push(t("walkthrough.mail.reaches.sign_in"));
  if (reaches.hosts.length) lines.push(t("walkthrough.mail.reaches.hosts", { hosts: reaches.hosts.join(", ") }));
  if (reaches.programs.length) lines.push(t("walkthrough.mail.reaches.programs", { programs: reaches.programs.join(", ") }));
  if (reaches.keys) lines.push(tn("walkthrough.mail.reaches.keys", reaches.keys));
  return lines.length ? lines : [t("addons.reaches.nothing")];
}

export interface PermissionGroup {
  key: "stores" | "reaches" | "later";
  title: string;
  /** Said once under the group's title, for the group where installing grants nothing. */
  note?: string;
  lines: string[];
}

/** What an add-on will ask for, before it is installed: each group once, empty groups left out. What it reaches and
 * keeps comes from its catalog entry; what it will ask for later (a sign-in, a key, acting) is named apart because
 * installing grants none of it. An entry that reaches and asks for nothing says so in one line instead. */
export function permissionGroups(what: Summary, t: T, tn: Tn): { groups: PermissionGroup[]; nothingMore: string | null } {
  const stores = [keepsText(what.keeps, t)];
  for (const kind of what.reads ?? []) stores.push(t(`addons.perm.reads.${kind}`));
  for (const kind of what.core_reads ?? []) stores.push(t(`addons.perm.reads.${kind}`));
  const reaches: string[] = [];
  if (what.reaches.hosts.length) reaches.push(t("addons.reaches.hosts", { hosts: what.reaches.hosts.join(", ") }));
  if (what.reaches.programs.length) reaches.push(t("addons.reaches.programs", { programs: what.reaches.programs.join(", ") }));
  if (what.adds.ai_work) reaches.push(tn("addons.perm.ai_work", what.adds.ai_work));
  const later: string[] = [];
  if (what.reaches.sign_ins.length) later.push(signInLine(what.reaches.sign_ins, t));
  if (what.reaches.keys) later.push(tn("addons.perm.keys", what.reaches.keys));
  if (what.acts) later.push(tn("addons.perm.acts", what.acts));
  const groups: PermissionGroup[] = [{ key: "stores", title: t("addons.perm.stores"), lines: stores }];
  if (reaches.length) groups.push({ key: "reaches", title: t("addons.perm.reaches"), lines: reaches });
  if (later.length) groups.push({ key: "later", title: t("addons.perm.later"), note: t("addons.perm.later_note"), lines: later });
  return { groups, nothingMore: reaches.length || later.length ? null : t("addons.perm.nothing_more") };
}

export function keepsText(keeps: Summary["keeps"], t: T): string {
  return t(`addons.keeps.${keeps}`);
}

/** Tokens as words of AI work (0.75 words to a token), rounded to two significant figures. */
export function wordsOfWork(tokens: number): number {
  const words = Math.max(0, tokens) * 0.75;
  if (words < 100) return Math.max(1, Math.round(words));
  return Number(words.toPrecision(2));
}

/** One AI job's cost on the person's own accounts: a price, or the size of the work, or that nothing is set up for it. */
export function costText(
  cost: S["PackCost"],
  t: T,
  money: (usd: number) => string,
  size: (n: number) => string,
): string {
  if (!cost.account) return t("addons.cost.no_account", { label: cost.label });
  if (cost.usd != null) return t("addons.cost.usd", { label: cost.label, amount: money(cost.usd) });
  return t("addons.cost.size", { label: cost.label, size: size(wordsOfWork(cost.tokens)) });
}

/** The newer version a pack offers, when the one installed differs from it. */
export function updateOffered(pack: S["PackView"]): boolean {
  return pack.installed_version != null && !!pack.version && pack.installed_version !== pack.version;
}

/** An add-on whose saved setting and running state differ without a reason given: one just turned on isn't running yet,
 * one just turned off still is, and either changes at the next restart. */
export const waitsForRestart = (item: S["InstalledPackView"]) =>
  item.enabled ? item.state !== "enabled" && !item.reason : item.state === "enabled";

/** Items that come in one file (the same `file`), as groups in the order each file first appears, each item with its place
 * in the original list. An item with no file is a group of one. */
export function groupByFile<T extends { file?: string | null }>(items: T[]): { item: T; index: number }[][] {
  const groups: { item: T; index: number }[][] = [];
  const byFile = new Map<string, { item: T; index: number }[]>();
  items.forEach((item, index) => {
    const found = item.file ? byFile.get(item.file) : undefined;
    if (found) {
      found.push({ item, index });
      return;
    }
    const group = [{ item, index }];
    groups.push(group);
    if (item.file) byFile.set(item.file, group);
  });
  return groups;
}

/** Names in a list for a heading: "A", "A and B", "A, B and C". */
export function listOf(names: string[], and = "and"): string {
  if (names.length < 2) return names.join("");
  return `${names.slice(0, -1).join(", ")} ${and} ${names[names.length - 1]}`;
}
