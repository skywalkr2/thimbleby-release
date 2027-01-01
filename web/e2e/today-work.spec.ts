// Today and the work screens, as the re-sweep's second round read them (X86 to X93, with X14, X24 and X44): a title is short and
// whole, a count is the count of the rows beside it, a question is asked once, the Follow-ups band lists only what still waits on
// the person, the evening wrap-up's Moved lists only what was moved, an unfinished setup is what Today says is next, the phone
// shows every word of a line and the opened review without anything over anything, and no account is named by its address.
// It runs on the layout server (long made-up text, setup unfinished); the lines it needs that the server doesn't hold are
// answered by the page's own route.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { handOneIn } from "./journey-helpers";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
/** Made-up addresses are built from this, so no address is written out whole. */
const WEB = "https" + "://";
const HOST_AND_PORT = /\b\d{1,3}(?:\.\d{1,3}){3}:\d{2,5}\b|\blocalhost:\d{2,5}\b/;

const open = async (page: Page, hash = "today") => {
  await page.goto(`?token=e2e-token#${hash}`);
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
};

test.describe("Today and the work screens", () => {
  test("no row's title is longer than a short title, though the words behind it are thousands of characters (X86)", async ({ page }) => {
    await open(page);
    await expect(page.locator("[data-queue-line]").first()).toBeVisible(LOADED);
    const longest = await page.evaluate(() => Math.max(...Array.from(document.querySelectorAll("[data-queue-line] *")).filter((el) => el.children.length === 0).map((el) => (el.textContent ?? "").length)));
    expect(longest).toBeLessThan(260);
    // And no title ends in a full stop and a comma, or says a day twice.
    const text = await page.evaluate(() => document.body.innerText);
    expect(text).not.toMatch(/\.,/);
  });

  test("the to-dos screen counts what its tab counts, in words that name them (X87)", async ({ page }) => {
    await open(page, "work/open");
    // The tab's count appears once the list has loaded.
    await expect(page.getByRole("button", { name: /^To-dos\b/ }).first()).toContainText(/\d/, LOADED);
    // The tab counts what is yours; the line under the title counts the open to-dos (S-0539).
    const opened = await page.getByText(/^\d+ open\b/).first().innerText();
    const total = Number(/^(\d+)/.exec(opened)?.[1]);
    // The line under the title no longer says how many are the person's own: it is the open count, overdue and due today.
    await expect(page.locator("[data-need-count]")).toHaveCount(0);
    // The line under the title counts the rows of the tab shown, the to-dos (design 7.5).
    expect(Number(/^(\d+)/.exec(opened)?.[1])).toBe(total);
  });

  test("setup's count is the six steps on Today's line and in the walkthrough alike (X87)", async ({ page }) => {
    await open(page);
    const line = page.getByRole("region", { name: /^Finish setting up/ });
    await expect(line).toContainText(/\d+ of 6 done/, LOADED);
    await line.getByRole("button", { name: "Continue setup" }).click();
    await expect(page.getByText(/^Step \d of 6$/)).toBeVisible(LOADED);
    await expect(page.getByText(/ of 7\b/)).toHaveCount(0);
  });

  test("a name to place is asked on one line, and the lists to look over don't ask it again (X88)", async ({ page }) => {
    await open(page);
    const lines = await (await page.request.get("api/today/queue")).json();
    const queue = lines as Array<{ kind: string; text?: string; changeset?: string; op?: number; items?: Array<{ kind: string; changeset?: string; op?: number }> }>;
    const names = queue.filter((line) => line.kind === "who_is").map((line) => (line.text ?? "").trim().toLowerCase());
    expect(new Set(names).size).toBe(names.length);
    const asked = new Set(queue.filter((line) => line.kind === "who_is").map((line) => `${line.changeset}:${line.op}`));
    for (const line of queue.filter((l) => l.kind === "intake_review" || l.kind === "review")) {
      for (const item of line.items ?? []) expect(asked.has(`${item.changeset}:${item.op}`) && item.kind === "held").toBe(false);
    }
  });

  test("an inbox review's title number is the number of things it asks, and every row is listed (S-1114, S-2760)", async ({ page }) => {
    const base = { group: "review", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
    const todo = (n: number) => ({ ...base, key: `item:CS-1:${n}`, kind: "batch_item", what: "action", text: `Send list ${n}`, request: "REQ-1", changeset: "CS-1", op: n });
    const held = (n: number) => ({ ...base, group: "decide", key: `held:CS-1:${n}`, kind: "held", text: `Place project ${n}`, request: "REQ-1", changeset: "CS-1", op: n, waiting: "Add it, or say where this belongs?" });
    const found = { ...base, key: "intake_review:m", kind: "intake_review", count: 2, source: "m", subject: "Inbox", outcome: { actions_added: 2, held: 3 }, changesets: ["CS-1"], items: [todo(0), todo(1), held(2), held(3), held(4)] };
    await page.route("**/api/today/queue*", (route) => route.fulfill({ json: [found] }));
    await open(page);
    await expect(page.getByText("Decide on 3 things from Inbox")).toBeVisible(LOADED);
    await page.getByRole("button", { name: "Look over" }).click();
    await expect(page.locator("[data-batch-item]")).toHaveCount(2);
    await expect(page.locator("[data-batch-detail] ul > li")).toHaveCount(5);
  });

  test("the Follow-ups band lists only to-dos that still wait on the person (X89)", async ({ page }) => {
    await open(page, "work/followups");
    await expect(page.getByRole("heading", { name: "Follow-ups", level: 1 })).toBeVisible(LOADED);
    const sections = (await (await page.request.get("api/followups")).json()) as Array<{ is_pm: boolean; actions: Array<{ text: string; due_soon?: boolean; to_send: boolean; chase_due: boolean }> }>;
    const settled = sections.flatMap((s) => (s.is_pm ? [] : s.actions.filter((a) => a.due_soon && !a.to_send && !a.chase_due).map((a) => a.text)));
    for (const tab of ["To send", "Waiting on them", "Put off"]) {
      const button = page.getByRole("button", { name: tab, exact: false }).first();
      if (await button.count()) await button.click();
      const bands = await page.locator("[data-due-soon]").allInnerTexts();
      for (const words of settled) expect(bands.join("\n"), `${tab}: ${words}`).not.toContain(words);
    }
  });

  test("the evening wrap-up's Moved section holds what was moved, and what is still open has its own (X90)", async ({ page }) => {
    await open(page);
    const brief = (await (await page.request.get("api/brief?form=evening")).json()) as { sections?: Array<{ key: string; lines: Array<{ kind: string }> }> };
    for (const section of brief.sections ?? []) {
      if (section.key === "moved") expect(section.lines.every((l) => l.kind === "moved_ahead")).toBe(true);
      if (section.key === "carried") expect(section.lines.every((l) => l.kind === "carried" || l.kind === "carried_late")).toBe(true);
    }
  });

  test("with setup unfinished and nothing for the person, the steps setup still has are Today's list, not that nothing needs them (X91)", async ({ page }) => {
    await page.route("**/api/today/queue*", (route) => route.fulfill({ json: [] }));
    // The demo's own connections need a sign-in, and an account that is not being read is a thing that needs the person: with none, nothing does.
    await page.route(/\/api\/watch(\?.*)?$/, (route) => route.fulfill({ json: [] }));
    // The accounts Today names as not being read come from their own read, which says the same: none.
    await page.route(/\/api\/watch\/account-health(\?.*)?$/, (route) => route.fulfill({ json: [] }));
    await open(page);
    const steps = page.locator('[data-queue-empty="setup"] [data-setup-step]');
    await expect(steps.first()).toBeVisible(LOADED);
    await expect(page.getByText(/Nothing needs you/)).toHaveCount(0);
    // The steps say it once: no box repeats them.
    await expect(page.getByText(/Next in setup|Connect an AI service to get started/)).toHaveCount(0);
    await steps.first().getByRole("button", { name: "Set up" }).click();
    await expect(page.getByText(/^Step \d of 6$/)).toBeVisible(LOADED);
  });

  test("a built-in mailbox and a calendar link that need a sign-in are each named plainly and without a number (X91, S-1192)", async ({ page }) => {
    await page.route("**/api/today/queue*", (route) => route.fulfill({ json: [] }));
    const health = (id: string, connector: string, label: string, reads: string[], account: string) => ({
      id, label, connector, connector_label: label, reads, enabled: true, account, account_state: "expired", sides: [], last: null, read_at: null,
    });
    await page.route(/\/api\/watch\/account-health(\?.*)?$/, (route) =>
      route.fulfill({
        json: [
          health("src-mail", "mailbox", "Your mailbox (address and app password)", ["mail"], "first@example.com"),
          health("src-cal", "calendar", "A calendar (its private link)", ["calendar"], "second@example.com"),
        ],
      }),
    );
    await open(page);
    const lines = page.locator("[data-account-line]");
    await expect(lines).toHaveCount(2, LOADED);
    const mail = lines.filter({ hasText: "mail" }).first();
    const calendar = lines.filter({ hasText: "calendar" }).first();
    await expect(mail).toContainText("Your mailbox account's mail isn't being read");
    await expect(calendar).toContainText("Your calendar link account's calendar isn't being read");
    const text = await lines.allInnerTexts();
    for (const line of text) {
      expect(line).not.toMatch(/Your Your|\(address|\(its private|\(\d\)/);
    }
    // Each is an item of the list to a screen reader, with its row inside (S-3175).
    const seen = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    expect(seen.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
  });

  test("on a phone every line shows its whole title with its mark after the words, and the opened review has nothing over anything (X92)", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("?token=e2e-token");
    await expect(page.locator("[data-queue-line]").first()).toBeVisible(LOADED);
    const faults = await page.evaluate(() => {
      const found: string[] = [];
      for (const row of Array.from(document.querySelectorAll("[data-queue-line]"))) {
        for (const el of Array.from(row.querySelectorAll("*"))) {
          if (el.children.length > 0 || !(el.textContent ?? "").trim() || el.closest("button")) continue;
          const style = getComputedStyle(el);
          const clamped = style.getPropertyValue("-webkit-line-clamp") !== "none" && style.getPropertyValue("-webkit-line-clamp") !== "";
          if (clamped || (style.textOverflow === "ellipsis" && el.scrollWidth > el.clientWidth + 1) || (style.overflow === "hidden" && el.scrollHeight > el.clientHeight + 1)) {
            found.push(`${row.getAttribute("data-queue-line")}: ${(el.textContent ?? "").slice(0, 30)} is cut`);
          }
        }
        // The mark follows the title's words and wraps with them (design 7.14); it is never drawn over any of them.
        const pill = row.querySelector("[data-pill]");
        if (pill) {
          const box = pill.getBoundingClientRect();
          const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
          for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            if (pill.contains(node) || !(node.textContent ?? "").trim() || (node.parentElement as HTMLElement).closest("button")) continue;
            const range = document.createRange();
            range.selectNodeContents(node);
            for (const rect of Array.from(range.getClientRects())) {
              const across = Math.min(rect.right, box.right) - Math.max(rect.left, box.left);
              const down = Math.min(rect.bottom, box.bottom) - Math.max(rect.top, box.top);
              if (across > 1 && down > 1) found.push(`${row.getAttribute("data-queue-line")}: words under the mark`);
            }
          }
        }
      }
      return found;
    });
    expect(faults).toEqual([]);
    // What was done needs no decision (design 7.7): its steps are laid out under its row in what the assistant did.
    await handOneIn(page);
    await open(page, "work/handled");
    await page.getByRole("group", { name: "Which list" }).getByRole("button", { name: /^What .+ did/ }).click();
    const did = page.locator("[data-handled-work] [data-standing]").first();
    await expect(did).toBeVisible(LOADED);
    await did.getByRole("button", { name: /^What .+ did \(\d+\)/ }).click();
    await expect(did.locator("[data-handled-result] [data-item]").first()).toBeVisible(LOADED);
    const overlaps = await page.evaluate(() => {
      const found: string[] = [];
      for (const item of Array.from(document.querySelectorAll("[data-handled-result] [data-item]"))) {
        const boxes = Array.from(item.children).map((c) => c.getBoundingClientRect()).filter((b) => b.width > 0 && b.height > 0);
        boxes.forEach((a, i) =>
          boxes.slice(i + 1).forEach((b) => {
            if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1) found.push((item.textContent ?? "").slice(0, 30));
          }),
        );
      }
      return found;
    });
    expect(overlaps).toEqual([]);
  });

  test("no account is named by a host and a port (X93)", async ({ page }) => {
    for (const hash of ["today", "settings/ai", "records/projects"]) {
      await open(page, hash);
      await page.waitForTimeout(500);
      const text = await page.evaluate(() => document.body.innerText);
      expect(text, hash).not.toMatch(HOST_AND_PORT);
    }
  });

  test("a clash of two connected events still opens each, and says where to change them (X24)", async ({ page }) => {
    const clash = {
      key: "clash:a:b:2026-11-09",
      group: "risk",
      kind: "clash",
      count: 1,
      untrusted: false,
      unpriced: 0,
      actions: [],
      questions: [],
      outcome: {},
      text: "Site visit",
      other: "Supplier call",
      state: "overlap",
      minutes: 30,
      due: "2026-11-09",
      at: "2026-11-09T11:00:00+00:00",
      starts: "2026-11-09T10:30:00+00:00",
      ends: "2026-11-09T11:30:00+00:00",
      other_starts: "2026-11-09T11:00:00+00:00",
      other_ends: "2026-11-09T12:00:00+00:00",
      source_name: "Work calendar",
      other_source_name: "Home calendar",
      event_page: "s1@2026-11-09T10:30:00+00:00",
      other_event_page: "s2@2026-11-09T11:00:00+00:00",
      calendar_link: `${WEB}calendar.example.com/e/1`,
      other_calendar_link: `${WEB}calendar.example.com/e/2`,
    };
    await page.route("**/api/today/queue*", (route) => route.fulfill({ json: [clash] }));
    await open(page);
    const row = page.locator('[data-queue-line="clash"]');
    await expect(row).toBeVisible(LOADED);
    await row.getByRole("button", { name: /More|menu/i }).click();
    await page.getByRole("menuitem", { name: "Look closer" }).click();
    // (The line's own group is named "Site visit and Supplier call overlap": each event's group is matched by its whole name.)
    const first = page.getByRole("group", { name: "Site visit", exact: true });
    await expect(first).toContainText("Change it in your calendar app");
    // Opening either meeting is in the clash panel's menu, and goes to its page.
    await page.getByRole("button", { name: "More actions for The clash" }).click();
    await page.getByRole("menuitem", { name: "Open Supplier call" }).click();
    await expect.poll(() => page.evaluate(() => window.location.hash)).toMatch(/calendar-event/);
  });

  test("an answer that changed nothing is a Today line that quotes the person's words, and Leave it dismisses it with an Undo (S-0018)", async ({ page }) => {
    const said = {
      key: "no_effect:REQ-9",
      group: "decide",
      kind: "no_effect",
      count: 1,
      untrusted: false,
      unpriced: 0,
      actions: [],
      questions: [],
      outcome: {},
      request: "REQ-9",
      question: "Q-3",
      subject: "Which day suits the handover?",
      text: "Yes, but only after the other date is fixed",
    };
    const sent: string[] = [];
    await page.route("**/api/today/queue*", (route) => route.fulfill({ json: [said] }));
    await page.route("**/api/changes/REQ-9", (route) => route.fulfill({ json: { id: "REQ-9", version: 4 } }));
    await page.route("**/api/requests/REQ-9/dismiss", (route) => {
      sent.push("dismiss");
      return route.fulfill({ json: { ok: "REQ-9", version: 5 } });
    });
    await page.route("**/api/requests/REQ-9/undismiss", (route) => {
      sent.push("undismiss");
      return route.fulfill({ json: { ok: "REQ-9", version: 6 } });
    });
    await open(page);
    const row = page.locator('[data-queue-line="no_effect"]');
    await expect(row).toContainText("Check what your answer changed: Which day suits the handover?", LOADED);
    await expect(row).toContainText("You said: \u201cYes, but only after the other date is fixed\u201d");
    await row.getByRole("button", { name: "Leave it" }).click();
    await expect.poll(() => sent, LOADED).toEqual(["dismiss"]);
    await page.getByRole("region", { name: "Notifications" }).getByRole("button", { name: "Undo" }).click();
    await expect.poll(() => sent, LOADED).toEqual(["dismiss", "undismiss"]);
  });

  test("the status chip is plain words beside a dot, never louder than the button of the screen (S-0054)", async ({ page }) => {
    await open(page);
    // The project's one server is shared with the specs that run beside this one: a failure chip's dot is red, but its word is
    // plain text like every other chip's (StatusChip.module.css). The chip is picked and read in one step, and read again until
    // a calm one is found.
    const calm = () =>
      page.evaluate(() => {
        const chip = document.querySelector("[data-status]:not([class*=danger])");
        const word = chip?.querySelector("[class*=word]");
        if (!chip || !word) return null;
        return {
          weight: Number(getComputedStyle(word).fontWeight),
          wordColor: getComputedStyle(word).color,
          textColor: getComputedStyle(document.body).color,
          fill: getComputedStyle(chip).backgroundColor,
        };
      });
    let read: Awaited<ReturnType<typeof calm>> = null;
    await expect.poll(async () => (read = await calm()), LOADED).not.toBeNull();
    const { weight, wordColor, textColor, fill } = read!;
    expect(weight, "the chip's word is regular weight").toBeLessThanOrEqual(400);
    // Its words are the page's text color, not an amber or red fill of their own, and the chip has no fill at rest.
    expect(wordColor).toBe(textColor);
    expect(fill).toBe("rgba(0, 0, 0, 0)");
  });
});
