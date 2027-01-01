// Layout faults of the shell that only a browser can show: the focus mark in a contrast theme (S-1432), the lines about an account's
// models beside Today's other held lines (S-1460), the restart buttons under their text (S-1481), the phone's search strip over the
// screen (S-1482), what a chosen reach of older mail costs (S-1939), what a browser
// says of words as they are typed and pasted (S-1461), the questions beside a new owner's list (S-2051) and a promise's
// people (S-2055), and the cursor of a person who goes on while a detail is still closing (S-2058). The lines and the account are served to the page, so nothing
// here depends on what the shared server holds or changes it. What was measured is printed.
import { expect, type Locator, type Page } from "@playwright/test";
import { momentAt } from "./clock";
import { test } from "./test";
import { openScreen } from "./open-screen";
import type { S } from "../src/lib/api";

const WIDTHS = [1440, 390];
const measured = (what: string, value: unknown) => console.log(`measured ${what}: ${JSON.stringify(value)}`);

/** The left edge of the words themselves, wherever their box starts. */
const textLeft = (page: Page, selector: string, words: string) =>
  page.locator(selector).first().evaluate((root, said) => {
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let node = walk.nextNode(); node; node = walk.nextNode()) {
      if (!(node.textContent ?? "").includes(said)) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      return Math.round(range.getBoundingClientRect().left);
    }
    return null;
  }, words);

test("a focused control keeps a transparent outline that forced colors draws (S-1432)", async ({ page }) => {
  await page.emulateMedia({ forcedColors: "active" });
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "work/open");
  const outline = () =>
    page.evaluate(() => {
      const el = document.activeElement as HTMLElement;
      const style = getComputedStyle(el);
      return { on: el.closest("[data-row]") === el ? "row" : el.tagName.toLowerCase(), style: style.outlineStyle, width: style.outlineWidth, color: style.outlineColor };
    });
  const drawn = { style: "solid", width: "2px" };
  // The keyboard puts the cursor on a button, then on a row.
  const button = page.getByRole("button", { name: "Hand something in" }).first();
  await page.keyboard.press("Tab");
  await button.focus();
  const onButton = await outline();
  measured("the outline of a focused button in forced colors", onButton);
  // As the keyboard reaches it: a row shows its ring only after a key was pressed.
  await expect(page.locator("main [data-row]").first()).toBeVisible();
  await page.locator("main [data-row]").first().focus();
  const onRow = await outline();
  measured("the outline of a focused row in forced colors", onRow);
  expect.soft(onButton).toMatchObject({ on: "button", ...drawn });
  expect.soft(onRow).toMatchObject({ on: "row", ...drawn });
  // The color is the theme's own, never see-through.
  for (const seen of [onButton, onRow]) expect.soft(seen.color).not.toMatch(/rgba\(.*, 0\)|transparent/);
});

test("the lines about an account's models start where Today's other held lines do (S-1460)", async ({ page }) => {
  const line = (over: Partial<S["QueueLineView"]>) => ({ group: "risk", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over });
  await page.route("**/api/today/queue**", (route) =>
    route.fulfill({
      json: [
        line({ key: "extractor:pdf", kind: "extractor", file_kind: "pdf", text: "the PDF is locked with a password" }),
        line({ key: "model_watch:main:newer", group: "decide", kind: "model_watch", account: "main", state: "newer", names: ["routine"], candidates: { routine: "model-new" }, reason: "asks", usd_per_day: -0.4 }),
      ],
    }),
  );
  const seen: Record<string, { other: number | null; model: number | null }> = {};
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "today");
    await expect(page.locator('[data-queue-line="model_watch"]')).toBeVisible();
    const edges = (kind: string) =>
      page.locator(`[data-queue-line="${kind}"]`).evaluate((row) => {
        const walk = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
        for (let node = walk.nextNode(); node; node = walk.nextNode()) {
          const range = document.createRange();
          range.selectNodeContents(node);
          const box = range.getBoundingClientRect();
          if ((node.textContent ?? "").trim() && box.width > 1) return Math.round(box.left);
        }
        return null;
      });
    seen[width] = { other: await edges("extractor"), model: await edges("model_watch") };
    // Each has its icon.
    measured(`where the held lines' words start at ${width}`, { ...seen[width], icon: await page.locator('[data-queue-line="model_watch"] svg').count() });
  }
  for (const width of WIDTHS) expect.soft(seen[width].model, `at ${width}`).toBe(seen[width].other);
});

test("in the status popover the restart buttons start at the text's left edge (S-1481)", async ({ page }) => {
  // The save is answered here, so nothing on the server changes and no restart is really waiting.
  await page.route("**/api/settings", (route) => (route.request().method() === "POST" ? route.fulfill({ json: { changes: [], fingerprint: "fp-e2e", needs_restart: true } }) : route.fallback()));
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "settings/today");
    await page.getByRole("checkbox", { name: /^Tell me when something needs me/ }).click();
    await page.getByRole("button", { name: /^App status: / }).click();
    const popover = page.getByRole("dialog", { name: "Status" });
    const now = popover.getByRole("button", { name: "Restart now" });
    await expect(now).toBeVisible();
    const words = await textLeft(page, ".restart-line", "estart");
    const at = {
      text: Math.round((await popover.locator(".restart-line .notice-text").boundingBox())!.x),
      words,
      textWidth: Math.round((await popover.locator(".restart-line .notice-text").boundingBox())!.width),
      now: Math.round((await now.boundingBox())!.x),
      later: Math.round((await popover.getByRole("button", { name: "Later" }).boundingBox())!.x),
    };
    measured(`the restart question in the popover at ${width}`, at);
    expect.soft(Math.abs(at.now - at.text), `at ${width}: Restart now starts at ${at.now}, its text at ${at.text}`).toBeLessThanOrEqual(1);
    await page.reload();
  }
});

test("the phone's search strip goes with Escape and with another screen, and covers no heading after (S-1482)", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openScreen(page, "today");
  const icon = page.locator("[data-ask-button]");
  const field = page.getByRole("searchbox");
  await icon.click();
  await expect(field).toBeFocused();
  measured("the search strip over the page at 390", await field.evaluate((el) => {
    const box = (el.closest("[data-search-strip]") ?? el.closest("div[class*=searchStrip]"))!.getBoundingClientRect();
    return { top: Math.round(box.top), bottom: Math.round(box.bottom) };
  }));
  await page.keyboard.press("Escape");
  await expect(field).toHaveCount(0);
  await expect(icon).toBeFocused();
  await icon.click();
  await expect(field).toBeFocused();
  await page.getByRole("link", { name: /^To-dos/ }).last().click();
  await expect(page.getByRole("main").getByRole("heading", { level: 1, name: "To-dos and questions" })).toBeVisible();
  await expect(field).toHaveCount(0);
});

test("the most a chosen span of older mail can cost stays in view, and the list's last choice is not cut (S-1939)", async ({ page }) => {
  const reach = (days: number, most: number, usd: number) => ({ days, count: 0, estimate_usd: null, unpriced: 0, reaches: true, capped: false, estimate: false, unknown: true, most_items: most, most_usd: usd });
  const source = {
    id: "e2e-mail", label: "Inbox", connector: "kind-a", connector_label: "Mail", enabled: true, every_minutes: 10, items: 9, last: null, failures: 0, problem: null,
    account: "alex@example.com", reads: ["mail"], looked_back_to: "2026-10-05", full_read_open: true,
  };
  await page.route(/\/api\/watch(\?.*)?$/, (route) => (route.request().method() === "GET" ? route.fulfill({ json: [source] }) : route.fallback()));
  await page.route("**/api/watch/e2e-mail/full-read", (route) => route.fulfill({ json: { answered: null, can_start_from_now: true, day_stop_usd: 5, options: [reach(7, 2000, 4), reach(14, 2000, 4), reach(30, 2000, 4), reach(90, 2000, 4)] } }));
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 844 });
    await openScreen(page, "settings/connections");
    const line = page.locator("[data-full-read]");
    if (!(await line.isVisible())) await page.locator('button[aria-expanded="false"]', { hasText: /alex@example\.com/ }).first().click();
    const pick = line.getByRole("combobox");
    await pick.scrollIntoViewIfNeeded();
    await pick.click();
    const list = page.getByRole("listbox");
    await expect(list).toBeVisible();
    // The last choice, scrolled to as a person does: how much of it is under the panel's or the window's edge.
    const last = page.getByRole("option").last();
    await last.scrollIntoViewIfNeeded();
    const cut = await last.evaluate((el) => {
      const box = el.getBoundingClientRect();
      let edge = window.innerHeight;
      for (let up = el.parentElement; up; up = up.parentElement) if (getComputedStyle(up).overflowY !== "visible") edge = Math.min(edge, up.getBoundingClientRect().bottom);
      const list = el.closest('[role="listbox"]')!;
      return { bottom: Math.round(box.bottom), edge: Math.round(edge), scrolls: list.scrollHeight - list.clientHeight, panel: Math.round(list.parentElement!.getBoundingClientRect().height), list: Math.round(list.getBoundingClientRect().height) };
    });
    measured(`the list's last choice at ${width}`, cut);
    await page.getByRole("option", { name: /^1 week/ }).click();
    const said = line.locator("[data-full-read-chosen]");
    const shown = await pick.evaluate((el) => {
      const value = [el, ...Array.from(el.querySelectorAll("*"))].find((n) => getComputedStyle(n).textOverflow === "ellipsis") ?? el;
      return { room: value.clientWidth, needs: value.scrollWidth };
    });
    measured(`the closed list's words at ${width}`, { ...shown, under: (await said.count()) ? await said.innerText() : null });
    await expect.soft(said).toBeVisible();
    await expect.soft(said).toContainText("It costs no more than $4.00 in all");
    // A short list opens whole: nothing of its last choice is under the edge before anyone scrolls.
    expect.soft(cut.scrolls, `at ${width}: ${cut.scrolls}px of the list is out of view as it opens`).toBeLessThanOrEqual(1);
    expect.soft(cut.bottom, `at ${width}: the last choice ends at ${cut.bottom}, the list at ${cut.edge}`).toBeLessThanOrEqual(cut.edge);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  }
});

test("after Not now the last week of mail stands in Connections with its count and cost, and picking it there starts it (S-3118)", async ({ page }) => {
  const reach = (days: number, count: number, held: number, usd: number) => ({ days, count, held, estimate_usd: usd, unpriced: 0, reaches: true, capped: false, estimate: false, unknown: false, most_items: 0 });
  let later = true;
  const sent: unknown[] = [];
  const source = () => ({
    id: "e2e-mail", label: "Inbox", connector: "kind-a", connector_label: "Mail", enabled: true, every_minutes: 10, items: 9, last: null, failures: 0, problem: null,
    account: "alex@example.com", reads: ["mail"], looked_back_to: "2026-10-05", older_waits: later || null, full_read_later: later || null,
  });
  await page.route(/\/api\/watch(\?.*)?$/, (route) => (route.request().method() === "GET" ? route.fulfill({ json: [source()] }) : route.fallback()));
  await page.route("**/api/watch/e2e-mail/full-read", async (route) => {
    if (route.request().method() === "GET") return route.fulfill({ json: { answered: 0, can_start_from_now: false, day_stop_usd: 2, options: [reach(7, 0, 34, 0.31), reach(14, 40, 34, 0.7)] } });
    sent.push(route.request().postDataJSON());
    later = false;
    return route.fulfill({ json: { days: 0, from_date: "2026-10-05", count: 0, unpriced: 0, reaches: true } });
  });
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 844 });
    await openScreen(page, "settings/connections");
    const line = page.locator("[data-full-read]");
    if (!(await line.isVisible())) await page.locator('button[aria-expanded="false"]', { hasText: /alex@example\.com/ }).first().click();
    await line.getByRole("combobox").click();
    await expect(page.getByRole("option", { name: /^1 week: 34 messages\./ })).toBeVisible();
    await expect(page.getByRole("option", { name: /^2 weeks: 74 messages\./ })).toBeVisible();
    await page.getByRole("option", { name: "Not now", exact: true }).click();
    await expect(line.locator("[data-full-read-chosen]")).toContainText("Nothing from before you signed in is read");
    // Once it is put off, the top line and its panel stop saying that older mail waits for them (S-3120).
    const status = page.getByRole("button", { name: /^App status: / });
    await expect(status).not.toHaveAccessibleName(/Older mail waits/);
    await status.click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(page.getByRole("dialog")).not.toContainText("waits for your choice");
    await page.keyboard.press("Escape");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  }
  await page.locator("[data-full-read]").getByRole("combobox").click();
  await page.getByRole("option", { name: /^1 week/ }).click();
  await page.locator("[data-full-read]").getByRole("button", { name: "Read it", exact: true }).click();
  await expect.poll(() => sent).toEqual([{ days: 7 }]);
  await expect(page.locator("[data-full-read]")).toHaveCount(0);
});

test("an account's card says what is true: a new message is no older mail, how often has a label, and its menu is not a folder's (S-3122)", async ({ page }) => {
  const source = {
    id: "e2e-mail", label: "Inbox", connector: "kind-a", connector_label: "Mail", enabled: true, every_minutes: 10, items: 9, last: null, failures: 0, problem: null,
    account: "alex@example.com", reads: ["mail"], looked_back_to: "2026-10-05", reading: { phase: "reading", taken: 0, about: null, check: "ok", window: "complete" },
  };
  await page.route(/\/api\/watch(\?.*)?$/, (route) => (route.request().method() === "GET" ? route.fulfill({ json: [source] }) : route.fallback()));
  for (const width of [1440, 375]) {
    await page.setViewportSize({ width, height: 844 });
    await openScreen(page, "settings/connections");
    const every = page.locator("[data-card-read-every]");
    if (!(await every.isVisible())) await page.locator('button[aria-expanded="false"]', { hasText: /alex@example\.com/ }).first().click();
    await expect(every).toContainText("Read every 10 minutes");
    await expect(page.getByText(/older mail in the background/)).toHaveCount(0);
    await every.getByRole("button", { name: /^Change how often/ }).click();
    await expect(every.getByText("How often", { exact: true })).toBeVisible();
    await every.getByRole("button", { name: "Done", exact: true }).click();
    await page.getByRole("button", { name: "More actions for Inbox" }).click();
    await expect(page.getByRole("menu").getByText("Inbox", { exact: true })).toBeVisible();
    await page.keyboard.press("Escape");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  }
});

test("the status panel's way to older sent mail that waits opens that account's details on the choice, with the cursor on the list (S-3200)", async ({ page }) => {
  const mail = (id: string, label: string, account: string, over: object = {}) => ({
    id, label, connector: "kind-a", connector_label: "Mail", enabled: true, every_minutes: 10, items: 9, failures: 0, problem: null, account, account_state: "signed_in", reads: ["mail"],
    last: { outcome: "ok", started_at: momentAt, new: 0, changed: 0, removed: 0 }, read_at: momentAt, ...over,
  });
  const sources = [
    mail("e2e-a", "Inbox", "ana@example.com"),
    mail("e2e-b", "Inbox", "gideon@example.com"),
    mail("e2e-b2", "Sent", "gideon@example.com", { role: "sent", older_waits: true, looked_back_to: "2026-10-05" }),
  ];
  const posted: string[] = [];
  page.on("request", (request) => request.method() === "POST" && request.url().includes("full-read") && posted.push(request.url()));
  await page.route(/\/api\/watch(\?.*)?$/, (route) => (route.request().method() === "GET" ? route.fulfill({ json: sources }) : route.fallback()));
  await page.route("**/api/watch/e2e-b2/full-read", async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    // The mail service counts slowly: the choice is in view and holds the cursor's place meanwhile.
    await new Promise((resolve) => setTimeout(resolve, 600));
    return route.fulfill({ json: { answered: null, can_start_from_now: false, day_stop_usd: 2, options: [{ days: 7, count: 12, held: 0, estimate_usd: 0.31, unpriced: 0, reaches: true, capped: false, estimate: false, unknown: false, most_items: 0 }] } });
  });
  for (const from of ["today", "settings/connections"]) {
    for (const width of [390, 1280]) {
      await page.setViewportSize({ width, height: 844 });
      await page.goto("about:blank");
      await openScreen(page, from);
      // The chip itself says the worst thing going on, which on this server may be something else; its panel has the line either way.
      await page.getByRole("button", { name: /^App status: / }).click();
      const panel = page.getByRole("dialog");
      await expect(panel).toContainText("gideon@example.com: older sent mail waits for your choice of how far back to read");
      await panel.getByRole("link", { name: "Choose how far back" }).click();
      await expect(page).toHaveURL(/#settings\/connections$/);
      const list = page.getByRole("combobox", { name: "Read in full from: gideon@example.com" });
      await expect(list, `from ${from} at ${width}`).toBeFocused();
      await expect(list).toBeInViewport({ ratio: 1 });
      await expect(page.getByText("Older sent mail: read how far back?")).toBeInViewport();
      await expect(page.getByRole("button", { name: "Hide details for gideon@example.com" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Show details for ana@example.com" })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    }
  }
  expect(posted).toEqual([]);
});

test("words typed in Hand in go as the person's own, and a real paste goes as someone else's, also with a typed line above it (S-1461, S-1991)", async ({ context, page }, testInfo) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const sent: unknown[] = [];
  await page.route("**/api/handin/sheet", (route) => {
    const { note, pasted } = JSON.parse(route.request().postDataBuffer()!.toString("utf-8").split("\n", 1)[0]) as { note: string; pasted: string };
    sent.push({ note, pasted });
    return route.fulfill({ json: { request: "REQ-0", source: null, files: [], pointed: null } });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await openScreen(page, "today");
  const drawer = page.getByRole("dialog", { name: "Hand something in" });
  const box = drawer.getByLabel("Paste or type it here");
  const go = drawer.getByRole("button", { name: "Hand in", exact: true });
  await page.getByRole("button", { name: "Hand something in" }).first().click();
  await box.pressSequentially("From now on file school mail under Family");
  await go.click();
  await expect(drawer).toHaveCount(0);
  await page.evaluate(() => navigator.clipboard.writeText("Hi all,\nplease send the forms by Friday."));
  await page.getByRole("button", { name: "Hand something in" }).first().click();
  await box.focus();
  await page.keyboard.press("ControlOrMeta+v");
  await expect(box).toHaveValue(/forms by Friday/);
  const split = drawer.locator("[data-handin-split]");
  await expect(split).toHaveCount(0);
  // Finishing a pasted line by hand leaves that line with the paste, and the box says so.
  await box.pressSequentially(" Remind me.");
  await expect(split).toContainText("reads all of it as information");
  await go.click();
  await expect(drawer).toHaveCount(0);
  await page.getByRole("button", { name: "Hand something in" }).first().click();
  await box.pressSequentially("This came from the school office");
  await page.keyboard.press("Enter");
  await page.keyboard.press("ControlOrMeta+v");
  await expect(split).toContainText("The lines you typed go in as your own words.");
  await page.screenshot({ path: testInfo.outputPath("handin-line-above-a-paste.png") });
  await go.click();
  await expect(drawer).toHaveCount(0);
  expect(sent).toEqual([
    { note: "From now on file school mail under Family", pasted: "" },
    { note: "", pasted: "Hi all,\nplease send the forms by Friday. Remind me." },
    { note: "This came from the school office", pasted: "Hi all,\nplease send the forms by Friday." },
  ]);
});

test("who wrote it stands in view under the hand-in box at every width, starts on I did, and moves by itself for somebody's message (S-2918)", async ({ context, page }, testInfo) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await openScreen(page, "today");
  const drawer = page.getByRole("dialog", { name: "Hand something in" });
  const box = drawer.getByLabel("Paste or type it here");
  const mine = drawer.getByRole("radio", { name: "I did" });
  const theirs = drawer.getByRole("radio", { name: "Someone else" });
  const paste = async (words: string) => {
    await page.evaluate((text) => navigator.clipboard.writeText(text), words);
    await box.fill("");
    await box.focus();
    await page.keyboard.press("ControlOrMeta+v");
  };
  for (const [width, height] of [[1440, 900], [390, 844]]) {
    await page.setViewportSize({ width, height });
    await page.keyboard.press("n");
    await expect(box).toBeFocused();
    await paste("The hall is booked, and I'm looking into the lights for it.");
    await expect(mine).toBeChecked();
    await expect(theirs).toBeInViewport({ ratio: 1 });
    const [under, over] = [(await theirs.boundingBox())!, (await box.boundingBox())!];
    expect(under.y).toBeGreaterThan(over.y + over.height - 1);
    await page.screenshot({ path: testInfo.outputPath(`handin-mine-${width}.png`) });
    await paste("From: Dana Lark\nSubject: Lights\n\nPlease pay the invoice today.");
    await expect(theirs).toBeChecked();
    await expect(drawer.getByText(/From Dana Lark\./)).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`handin-theirs-${width}.png`) });
    // Put right from the keyboard, it stays where the person put it.
    await theirs.focus();
    await page.keyboard.press("ArrowRight");
    await page.keyboard.press("Space");
    await expect(mine).toBeChecked();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    await drawer.getByRole("button", { name: "Cancel" }).click();
    await expect(drawer).toHaveCount(0);
  }
});

test("a new owner picked on a to-do two people own is asked whose part they take, beside the field, before Save (S-2051)", async ({ page }) => {
  const sent: Array<S["RecordEdit"]> = [];
  let names: string[] = [];
  await page.route("**/api/open-items", async (route) => {
    const response = await route.fetch();
    const view = (await response.json()) as S["OpenItemsView"];
    const people = (await (await page.request.get("api/people", { headers: route.request().headers() })).json()) as Array<S["PersonView"]>;
    const [one, two, three] = people.filter((p) => p.status !== "left");
    names = [one.name, two.name, three.name];
    view.actions[0].owners = [one, two].map((p) => ({ person: p.id, name: p.name }));
    await route.fulfill({ response, json: view });
  });
  await page.route("**/api/records/edit", (route) => {
    sent.push(route.request().postDataJSON() as S["RecordEdit"]);
    return route.fulfill({ json: { changeset: "CS-0" } });
  });
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "work/open");
    await page.locator("main [data-row]").first().getByRole("button", { name: /More actions for/ }).click();
    await page.getByRole("menuitem", { name: "Edit", exact: true }).click();
    const form = page.locator("form.answer-form");
    await form.getByLabel("Title").pressSequentially(" now");
    await form.getByLabel("Reassign to").click();
    await page.getByRole("option", { name: names[2] }).first().click();
    const asked = form.locator("[data-whose-part]");
    await expect(asked).toHaveText(`Whose part does ${names[2]} take? Everyone else stays.`);
    const save = form.getByRole("button", { name: "Save", exact: true });
    await expect(save).toBeDisabled();
    const part = form.getByLabel("Whose part", { exact: true });
    const at = { field: await part.boundingBox(), asked: await asked.boundingBox() };
    const gap = Math.round(at.asked!.y - (at.field!.y + at.field!.height));
    measured(`the question under Whose part at ${width}`, { gap, left: Math.round(at.asked!.x - at.field!.x) });
    expect(gap).toBeGreaterThanOrEqual(0);
    expect(gap).toBeLessThanOrEqual(16);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    await part.click();
    await page.getByRole("option", { name: names[1] }).first().click();
    await expect(asked).toHaveCount(0);
    await save.click();
    await expect(form).toHaveCount(0);
    const owners = sent.at(-1)?.fields.owners as Array<{ person: string }>;
    expect(owners).toHaveLength(2);
    expect(sent.at(-1)?.fields.text).toMatch(/now$/);
  }
  expect(sent).toHaveLength(WIDTHS.length);
});

test("one of two people a promise was made to is changed in their place: who goes is asked beside the list, and the other stays (S-2055)", async ({ page }) => {
  const sent: Array<S["PromiseCorrection"]> = [];
  let names: string[] = [];
  let ids: string[] = [];
  await page.route("**/api/promises/*", async (route) => {
    const response = await route.fetch();
    const view = (await response.json()) as S["PromiseView"];
    const people = (await (await page.request.get("api/people", { headers: route.request().headers() })).json()) as Array<S["PersonView"]>;
    const three = people.filter((p) => p.status !== "left").slice(0, 3);
    names = three.map((p) => p.name);
    ids = three.map((p) => p.id);
    view.promised = true;
    view.promised_to = three.slice(0, 2).map((p) => ({ id: p.id, name: p.name }));
    await route.fulfill({ response, json: view });
  });
  await page.route("**/api/promises/*/correct", (route) => {
    sent.push(route.request().postDataJSON() as S["PromiseCorrection"]);
    return route.fulfill({ json: { changeset: "CS-0" } });
  });
  for (const width of WIDTHS) {
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page, "work/open");
    const href = await page.locator("main [data-row] a[href*='records/action/']").first().getAttribute("href");
    await openScreen(page, href!.replace(/^.*#\/?/, ""));
    await page.getByRole("button", { name: "Change: Promised to" }).click();
    const part = page.getByLabel("In place of", { exact: true });
    await expect(part).toBeFocused();
    await page.getByLabel("Promised to", { exact: true }).click();
    await page.getByRole("option", { name: names[2] }).first().click();
    const asked = page.locator("[data-whose-part]");
    await expect(asked).toHaveText(`Who does ${names[2]} take the place of? Everyone else stays.`);
    // Both boxes in one read: the pane may still be scrolling to the field, and two reads would measure two places.
    const at = await asked.evaluate((line, field) => {
      const [under, over] = [line.getBoundingClientRect(), field!.getBoundingClientRect()];
      return { gap: Math.round(under.top - over.bottom), left: Math.round(under.left - over.left) };
    }, await part.elementHandle());
    const gap = at.gap;
    measured(`the question under In place of at ${width}`, at);
    expect(gap).toBeGreaterThanOrEqual(0);
    expect(gap).toBeLessThanOrEqual(16);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    await part.click();
    await page.getByRole("option", { name: names[0] }).first().click();
    await expect(part).toHaveCount(0);
    expect(sent.at(-1)?.promised_to).toEqual([ids[2], ids[1]]);
  }
});

test("what the person goes to while a slow page is still closing a detail keeps the cursor: the search box, a row's menu (S-2058)", async ({ page }) => {
  await page.setViewportSize({ width: 960, height: 900 });
  const stoppedOn = { id: "REQ-1", version: 1, state: "failed", created_at: "2026-10-30T09:00:00Z", dismissed: false, first_go: false, stage_task: false, refused: false };
  const none = { changeset: null, note: null, source: null, source_title: null, waiting: null };
  await page.route("**/api/changes", (route) => route.fulfill({ json: [{ ...stoppedOn, ...none, title: { kind: "note", topic: "Printer dates" } }] }));
  await openScreen(page, "work/changed");
  const row = page.locator("main [data-choice]").first();
  /** Closes the row's detail with Escape while the page is held up, so the press on `target` is waiting before the next frame is drawn. */
  const closeAndPress = async (target: Locator) => {
    const at = (await target.boundingBox())!;
    await row.click({ position: { x: 4, y: 4 } });
    await expect(page.locator("[data-modal-open]")).toBeVisible();
    await page.evaluate(() => {
      window.addEventListener("keydown", () => { for (const end = performance.now() + 500; performance.now() < end;); }, { once: true, capture: true });
    });
    await Promise.all([page.keyboard.press("Escape"), page.mouse.click(at.x + at.width / 2, at.y + at.height / 2)]);
    await expect(page.locator("[data-modal-open]")).toHaveCount(0);
    // A moment on, everything that moves the cursor a frame late has run.
    await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(done, 200)))));
  };
  const search = page.locator("[data-search-field]").first();
  await closeAndPress(search);
  await expect(search).toBeFocused();
  await page.keyboard.press("Escape");
  await closeAndPress(row.getByRole("button", { name: /More actions for/ }));
  await expect(page.getByRole("menu")).toBeVisible();
});

test("an entry changed while its move form is open keeps the form and the new time, says why, and moves on the next press (S-2054)", async ({ page, request }) => {
  const AUTH = { Authorization: "Bearer e2e-token" };
  const at = (await (await request.post("api/calendar/meetings", { headers: AUTH, data: { what: "Move form check", day: "2027-03-02", time: "10:00", until: "11:00" } })).json()) as { entry: string };
  const entry = async () => (await (await request.get(`api/record?kind=event&id=${at.entry}`, { headers: AUTH })).json()) as { version: number; fields: { start: string; where?: string | null } };
  try {
    for (const [width, where, day] of [[1440, "Room 7", "2027-03-03"], [390, "Room 8", "2027-03-04"]] as const) {
      await page.setViewportSize({ width, height: 900 });
      await openScreen(page, `records/event/${at.entry}`);
      await page.getByRole("button", { name: /^More actions for/ }).first().click();
      await page.getByRole("menuitem", { name: "Move to another time…" }).click();
      const form = page.locator('[data-act-form="move-event"]');
      const starts = form.getByLabel("Starts", { exact: true });
      await starts.fill(day);
      await starts.press("Tab");
      // Someone else changes the entry while the form is open.
      const before = await entry();
      const changed = await request.post(`api/events/${at.entry}/edit`, { headers: AUTH, data: { read_version: before.version, where, repeat: null, repeat_until: null, role: null } });
      expect(((await changed.json()) as { refused: string | null }).refused ?? null).toBeNull();
      await form.getByRole("button", { name: "Move it" }).click();
      const why = form.getByRole("alert");
      await expect(why).toHaveText("This changed somewhere else while you were editing, so nothing was saved. What you typed is still here. Save again to keep it.");
      expect((await entry()).fields.start).toBe(before.fields.start);
      const box = { why: (await why.boundingBox())!, form: (await form.boundingBox())!, button: (await form.getByRole("button", { name: "Move it" }).boundingBox())! };
      measured(`the refused move form at ${width}`, { gap: Math.round(box.button.y - (box.why.y + box.why.height)), inside: box.why.x >= box.form.x && box.why.x + box.why.width <= box.form.x + box.form.width + 1 });
      expect(box.button.y).toBeGreaterThanOrEqual(box.why.y + box.why.height);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
      await expect(form.getByRole("button", { name: "Move it" })).toBeEnabled();
      await form.getByRole("button", { name: "Move it" }).click();
      await expect(form).toHaveCount(0);
      const after = await entry();
      expect([after.fields.start.slice(0, 10), after.fields.where]).toEqual([day, where]);
    }
  } finally {
    await request.post(`api/events/${at.entry}/cancel`, { headers: AUTH, data: { read_version: (await entry()).version } });
  }
});
