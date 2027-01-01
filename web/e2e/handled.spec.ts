// Handled for you is never wider than the window (the project's UI rules): at the phone, laptop and wide desktop widths, with
// long unbroken text from outside (the layout stress strings) as a subject, a sender, a reason and a group's sender name, both
// tabs, all three groupings, the kind filter and every group open, and again with the text set wider. The lists are answered here (the layout server holds no
// mail), so the measure is of the screen, not of the data. It runs with the layout project's server.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect } from "@playwright/test";
import { test } from "./test";
import { overflow, plantClipped, tooWide } from "./overflow";

const strings: Record<string, string> = Object.fromEntries(
  (JSON.parse(readFileSync(fileURLToPath(new URL("./fixtures/layout-strings.json", import.meta.url)), "utf8")) as Array<{ id: string; text: string }>).map(
    (s) => [s.id, s.text],
  ),
);

const LOADED = { timeout: 20_000 };
const SIZES = [
  { width: 390, height: 844 },
  { width: 1024, height: 768 },
  { width: 1440, height: 900 },
];
const KINDS = ["bills", "orders", "deliveries", "personal", "sales", "notices", "other"] as const;

type Tab = "set_aside" | "read";
/** How a row was handled: the Set aside tab holds mail set aside and changes a rule closed. */
type How = "set_aside" | "closed" | "read";
type Grouping = "kind" | "reason" | "sender";
const ITEMS = ["mail", "calendar", "file", "page", "action", "question", "other"] as const;
const row = (how: How, kind: (typeof KINDS)[number], n: number) => ({
  id: `SNAP-${how}-${kind}-${n}`,
  item: how === "closed" ? ITEMS[KINDS.indexOf(kind)] : "mail",
  rule: how === "closed" ? "Spacing" : null,
  change: how === "closed" ? "changed" : null,
  version: 2,
  tab: how,
  kind,
  title: n === 0 ? strings["web-01"] : `A short subject ${n}`,
  sender: n === 0 ? strings["token-01"] : "Sender <sender@example.com>",
  source: "Inbox",
  received: "2026-10-11T08:30:00+00:00",
  reason: how === "read" ? null : n === 0 ? strings["web-02"] : `it is ${kind} mail`,
  link: null,
  saved: `SRC-${n}`,
  address: n === 0 ? "" : "sender@example.com",
  domain: null,
  section: "sales",
  request: how === "set_aside" ? null : `REQ-${n}`,
});

type Row = ReturnType<typeof row>;
const rowsOf = (how: How) => KINDS.flatMap((kind) => [row(how, kind, 0), row(how, kind, 1)]);
/** The rows each tab holds: the Set aside tab holds set-aside mail and what a rule closed, of every kind of item. */
const rowsIn = (tab: Tab): Row[] => (tab === "read" ? rowsOf("read") : [...rowsOf("set_aside"), ...rowsOf("closed")]);

/** The key a row is grouped under, as the app's are: one group for each key, so no two groups of a view share one. */
const keyOf = (r: Row, group: Grouping): { key: string; label: string | null } => {
  if (group === "kind") return { key: r.item === "mail" ? `kind:${r.kind}` : `item:${r.item}`, label: null };
  if (group === "reason") return r.tab === "read" ? { key: `kind:${r.kind}`, label: null } : { key: String(r.reason), label: String(r.reason) };
  return r.title === strings["web-01"] ? { key: "long", label: strings["token-02"] } : { key: "sender@example.com", label: "Sender" };
};

const view = (tab: Tab, group: Grouping) => {
  const rows = rowsIn(tab);
  const found = new Map<string, { key: string; label: string | null; count: number; items: Row[] }>();
  for (const r of rows) {
    const { key, label } = keyOf(r, group);
    const g = found.get(key) ?? { key, label, count: 0, items: [] };
    g.items.push(r);
    g.count += 1;
    found.set(key, g);
  }
  const counts = { work: 0, set_aside: rowsIn("set_aside").length, read: rowsIn("read").length };
  return {
    tab,
    group,
    query: "",
    item: null,
    kept_days: 30,
    more_groups: 0,
    counts,
    kinds: [...new Set(rows.map((r) => r.item))].map((item) => ({ item, count: rows.filter((r) => r.item === item).length })),
    groups: [...found.values()],
  };
};

test("the width check refuses an element inside the window that is wider than the box clipping it", async ({ page }) => {
  await page.goto("?token=e2e-token");
  await expect(page.getByRole("heading", { level: 2, name: "Needs you", exact: true })).toBeVisible(LOADED);
  expect(tooWide(await overflow(page))).toBe(false);
  await plantClipped(page);
  const found = await overflow(page);
  expect(found.cut.join()).toContain("300.0 wide in a clipping box of 200.0");
  expect(tooWide(found)).toBe(true);
});

test("Handled for you stays inside the window at every width, on both tabs and all three groupings, with every group open", async ({ page }) => {
  test.setTimeout(180_000);
  await page.route(/\/api\/handled\?/, async (route) => {
    const query = new URL(route.request().url()).searchParams;
    const tab: Tab = query.get("tab") === "read" ? "read" : "set_aside";
    const asked = query.get("group");
    const group: Grouping = asked === "sender" || asked === "reason" ? asked : "kind";
    await route.fulfill({ json: view(tab, group) });
  });
  const wide: string[] = [];
  for (const size of SIZES) {
    await page.setViewportSize(size);
    await page.goto("?token=e2e-token#work/handled");
    await expect(page.getByRole("heading", { level: 2, name: "Taken care of", exact: true })).toBeVisible(LOADED);
    // The cursor starts on the heading, not in the search box.
    await expect(page.getByRole("heading", { level: 2, name: "Taken care of", exact: true })).toBeFocused(LOADED);
    for (const tab of [/^Set aside/, /^Read/]) {
      for (const group of ["Kind", "Reason", "Sender"]) {
        await page.getByRole("button", { name: tab }).click();
        await page.getByRole("radio", { name: group, exact: true }).click();
        const collapsed = page.locator("[data-group] > h2 button[aria-expanded=false]");
        await expect(collapsed.first()).toBeVisible(LOADED);
        // Every group of a view has a key of its own.
        const keys = await page.locator("[data-group]").evaluateAll((els) => els.map((e) => e.getAttribute("data-group")));
        if (new Set(keys).size !== keys.length) wide.push(`${tab} by ${group}: group keys repeat: ${keys.join(", ")}`);
        for (let closed = await collapsed.count(); closed > 0; closed = await collapsed.count()) await collapsed.first().click();
        await expect(page.locator("main [data-row-list] > li").first()).toBeVisible(LOADED);
        const found = await overflow(page);
        if (tooWide(found)) wide.push(`${tab} by ${group} at ${size.width}: ${JSON.stringify(found)}`);
        if (size.width === SIZES[0].width) {
          // Another computer's fonts may run wider than this one's: measure again with the text set a little wider.
          await page.evaluate(() => document.querySelectorAll<HTMLElement>("body *").forEach((e) => (e.style.letterSpacing = "0.08em")));
          const wider = await overflow(page);
          if (tooWide(wider)) wide.push(`${tab} by ${group} at ${size.width} with wider text: ${JSON.stringify(wider)}`);
          await page.evaluate(() => document.querySelectorAll<HTMLElement>("body *").forEach((e) => (e.style.letterSpacing = "")));
        }
      }
    }
  }
  expect(wide).toEqual([]);
});

// S-1265 and S-1266: the set-aside list is grouped by sender, fits on a screen, and a message opens readable in the side panel.
const SHOPS = 30;
const SALE_ROWS = Array.from({ length: SHOPS * 3 }, (_, n) => {
  const shop = n % SHOPS;
  return {
    ...row("set_aside", "sales", n + 10),
    id: `SNAP-sale-${n}`,
    title: `Spring offer ${n} from shop ${shop}`,
    sender: `Shop ${shop} <hello@news.shop-${shop}.example>`,
    address: `hello@news.shop-${shop}.example`,
    sender_group: `shop-${shop}.example`,
    sender_name: `Shop ${shop}`,
    domain: `news.shop-${shop}.example`,
    reason: "the assistant sorted it as sales mail",
    saved: `SRC-sale-${n}`,
    received: `2026-10-11T${String(8 + (n % 10)).padStart(2, "0")}:30:00+00:00`,
  };
});
const WEB = "https" + "://";
const TRACKING = `${WEB}click.mailer.shop-0.example/f/a/hHQWabcdefghijklmnopqrstuvwxyz0123456789?epic_creator_id=585fabcdef`;
const SENTENCES = ["Spring is here and the whole shop is half price.", "Pick up your order on Saturday morning.", "Thank you for shopping with us."];

test("S-1265, S-1266: 90 sales messages from 30 senders fit in under two screens, no row holds an address or the reason, and a message opens readable in the side panel", async ({ page }) => {
  test.setTimeout(120_000);
  await page.route(/\/api\/handled\?/, async (route) => {
    const query = new URL(route.request().url()).searchParams;
    const tab = query.get("tab") === "read" ? "read" : "set_aside";
    await route.fulfill({
      json: {
        tab,
        group: "kind",
        query: "",
        item: null,
        kept_days: 30,
        more_groups: 0,
        counts: { work: 0, set_aside: tab === "set_aside" ? SALE_ROWS.length : 0, read: 0 },
        kinds: [{ item: "mail", count: SALE_ROWS.length }],
        groups: tab === "set_aside" ? [{ key: "kind:sales", label: null, count: SALE_ROWS.length, items: SALE_ROWS }] : [],
      },
    });
  });
  await page.route(/\/api\/handled\/[^/]+\/message$/, async (route) => {
    await route.fulfill({
      json: {
        id: "SNAP-sale-0",
        title: "Spring offer 0 from shop 0",
        sender: "Shop 0 <hello@news.shop-0.example>",
        received: "2026-10-11T08:30:00+00:00",
        text: `${SENTENCES[0]}\n\nShop now [${TRACKING}]\n${TRACKING}\n(${TRACKING})\n${SENTENCES[1]}\n[${WEB}click.mailer.shop-0.example/f/a/hHQWabcdefghijklmnopqrstuvwxyz0123456789-\nabcdefghijklmnopqrstuvwxyz0123456789zzabcdef]\n${SENTENCES[2]}`,
        empty: false,
        link: `${WEB}mail.example.com/m/sale-0`,
      },
    });
  });
  await page.setViewportSize({ width: 1500, height: 1000 });
  await page.goto("?token=e2e-token#work/handled");
  await expect(page.getByRole("heading", { level: 2, name: "Taken care of", exact: true })).toBeVisible(LOADED);
  await page.getByRole("group", { name: "Which list" }).getByRole("button", { name: /^Set aside/ }).click();
  const group = page.locator("[data-group='kind:sales']");
  await expect(group).toBeVisible(LOADED);
  if ((await group.locator("> h2 button").getAttribute("aria-expanded")) === "false") await group.locator("> h2 button").click();
  // A page of senders, each one line with its messages shut, and the rest of the thirty on the next page.
  const senders = group.locator("[data-senders] > li[data-sender]");
  const PAGE = 25;
  await expect(senders).toHaveCount(PAGE);
  const text: string[] = [];
  const read = async () => text.push(...(await senders.evaluateAll((els) => els.map((e) => (e as HTMLElement).innerText))));
  const tall = () => group.evaluate((el) => el.getBoundingClientRect().height);
  await read();
  let height = await tall();
  await page.getByRole("button", { name: "Next page" }).click();
  await expect(senders).toHaveCount(SHOPS - PAGE);
  await read();
  // The group's heading stands again on the second page: only its rows are added.
  height += await group.locator("[data-senders]").evaluate((el) => el.getBoundingClientRect().height);
  await page.getByRole("button", { name: "Previous page" }).click();
  await expect(senders).toHaveCount(PAGE);
  const screen = 1000;
  console.log(`set-aside list height with the groups shut: ${Math.round(height)}px (a screen is ${screen}px)`);
  expect(height, "30 senders fit under two screens").toBeLessThan(2 * screen);
  expect(text).toHaveLength(SHOPS);
  for (const line of text) {
    expect(line, "no row holds an address").not.toContain("@");
    expect(line, "no row holds the reason").not.toMatch(/sorted it|Set aside because|never sent/i);
  }
  // A message opens in the side panel, with every sentence and no address.
  await senders.first().getByRole("button", { name: /^Shop \d+$/ }).click();
  const first = senders.first().locator("[data-sender-messages] li").first();
  await first.getByRole("button", { name: /^Spring offer/ }).click();
  const pane = page.locator("[data-detail-pane]");
  await expect(pane).toContainText(SENTENCES[2], LOADED);
  const shown = await pane.innerText();
  for (const sentence of SENTENCES) expect(shown).toContain(sentence);
  expect(shown, "no link address on the screen").not.toContain("http");
  expect(shown).not.toContain("hHQW");
  await expect(pane.getByRole("link", { name: "Open in your mail" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
});
