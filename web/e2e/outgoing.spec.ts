// What waits to go out, in Follow-ups' To send tab, end to end (design 6.12, 7.4): a message drafted to a known person on the core's stand-in channel waits
// for the person's yes. The person opens the screen, reads the exact content and who it goes to, acknowledges the recipient
// called out, chooses Approve and send, confirms, and the message is handed to the channel exactly as shown. The project has a
// server of its own (`--fake-channel`), which says what the channel was handed.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { checkAccessibility, collectProblems } from "./journey-helpers";

interface Outgoing {
  enabled: boolean;
  name: string;
  address: string;
  subject: string;
  body: string;
  delivered: Array<{ parts: Record<string, string>; to: string[] }>;
}

async function signIn(page: Page) {
  await openScreen(page);
}

const handed = async (page: Page): Promise<Outgoing> => (await page.request.get("/__e2e/delivered")).json();

test.describe("To send", () => {
  test("a message is approved and sent as shown: the content, the target, the recipient acknowledged, a confirm, then the channel has it", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const first = await handed(page);
    expect(first.enabled).toBe(true);
    expect(first.delivered).toEqual([]);

    await signIn(page);
    // The side menu has no entry of its own for it: it is a tab of Follow-ups, and the old address lands there.
    await expect(page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: /^Waiting to go out/ })).toHaveCount(0);
    await page.goto("?token=e2e-token#work/outgoing");
    await expect(page.getByRole("heading", { level: 1, name: "Follow-ups" })).toBeVisible();
    await expect(page.getByRole("button", { name: /^To send/ })).toHaveAttribute("aria-pressed", "true");
    expect(new URL(page.url()).hash).toBe("#work/followups");

    // One line for the message, with its state in words, and its detail beside it with the exact content and the target.
    const line = page.getByRole("list", { name: "Waiting to go out" }).getByRole("listitem");
    await expect(line).toHaveCount(1);
    await expect(line).toContainText(`Message to ${first.name}`);
    await expect(line).toContainText("To approve");
    const pane = page.getByRole("complementary", { name: `Message to ${first.name}` });
    await expect(pane).toContainText(first.subject);
    await expect(pane).toContainText(first.body);
    await expect(pane).toContainText(`${first.name}, ${first.address}`);

    // A recipient never written to is called out: Approve and send waits for the acknowledgement by name.
    const send = pane.getByRole("button", { name: "Approve and send" });
    await expect(send).toBeDisabled();
    await pane.getByRole("checkbox", { name: new RegExp(`I know about ${first.name}`) }).check();
    await pane.getByRole("checkbox", { name: "I checked every recipient and address" }).check();
    await expect(send).toBeEnabled();
    await checkAccessibility(page);

    // A send confirms, in words, before anything leaves.
    await send.click();
    const dialog = page.getByRole("dialog", { name: `Send this message to ${first.name} now?` });
    await expect(dialog).toBeVisible();
    expect((await handed(page)).delivered).toEqual([]);
    await dialog.getByRole("button", { name: "Send" }).click();

    await expect(page.getByText(`Sent the message to ${first.name}.`)).toBeVisible();
    await expect(page.getByRole("list", { name: "Waiting to go out" })).toHaveCount(0);

    // The channel was handed exactly what was shown, once.
    const after = await handed(page);
    expect(after.delivered).toHaveLength(1);
    expect(after.delivered[0].to).toEqual([first.address]);
    expect(after.delivered[0].parts).toEqual({ subject: first.subject, body: first.body });
    expect(problems).toEqual([]);
  });

  test("a message that credits the assistant waits, and Edit draft clears it", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    await signIn(page);
    const drafted = await (await page.request.post("/__e2e/draft-crediting")).json();
    expect(drafted.enabled).toBe(true);
    await page.goto("?token=e2e-token#work/followups");
    await page.getByRole("button", { name: /^To send/ }).click();
    await expect(page.getByRole("list", { name: "Waiting to go out" }).getByRole("listitem").first()).toBeVisible();
    const pane = page.getByRole("complementary", { name: `Message to ${drafted.person}` });

    // It is held, with the two ways on: Edit draft, or the name is a person. Nothing can be approved meanwhile.
    await expect(pane).toContainText(`credits ${drafted.assistant}`);
    await expect(pane.getByRole("button", { name: "Approve and send" })).toBeDisabled();
    await pane.getByRole("button", { name: "Edit draft" }).click();
    await expect(pane.getByLabel("Subject")).toBeFocused(); // a form puts the cursor in its first field
    await pane.getByLabel("Message", { exact: true }).fill("The date moved to Tuesday.");
    await pane.getByRole("button", { name: "Save changes" }).click();
    await expect(pane).not.toContainText(`credits ${drafted.assistant}`);
    await pane.getByRole("checkbox", { name: "I checked every recipient and address" }).check();
    await expect(pane.getByRole("button", { name: "Approve and send" })).toBeEnabled();
    await checkAccessibility(page);
    expect((await handed(page)).delivered).toHaveLength(1); // only the first message went; this one waits for the yes

    // Who it goes to is the person's to change too, at any width: someone not on file, typed, as a copy. The review starts again.
    const added = `copy.${Date.now().toString(36)}@example.org`;
    await pane.getByRole("button", { name: "Edit draft" }).click();
    // The form puts the cursor in its first field a moment after it opens; an address typed before that would lose the cursor to it.
    await expect(pane.getByLabel("Subject")).toBeFocused();
    await pane.getByRole("textbox", { name: "Or type an email address" }).fill(added);
    await page.keyboard.press("Enter");
    await pane.getByRole("combobox", { name: `To or copy for ${added}` }).click();
    await page.getByRole("option", { name: "Copy", exact: true }).click();
    await checkAccessibility(page);
    await pane.getByRole("button", { name: "Save changes" }).click();
    // The form holds the address too, so the message is read once the form has closed on the saved draft.
    await expect(pane.locator("[data-reword]")).toHaveCount(0);
    await expect(pane).toContainText(added);
    await expect(pane.getByRole("button", { name: "Approve and send" })).toBeDisabled();
    // On a phone the message is open in a drawer, and the same lines stay inside the window.
    await page.setViewportSize({ width: 360, height: 800 });
    await page.getByRole("dialog").getByRole("button", { name: "Edit draft" }).click();
    const line = page.locator(`[data-who-line="${added}"]`);
    await expect(line).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    expect(await line.evaluate((li) => ({ inside: li.scrollWidth <= li.clientWidth, right: li.getBoundingClientRect().right <= window.innerWidth }))).toEqual({ inside: true, right: true });
    await checkAccessibility(page);
    expect((await handed(page)).delivered).toHaveLength(1);
    expect(problems).toEqual([]);
  });

  test("a message that uses information from other sides is approved only after the tick, and goes as shown", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    await signIn(page);
    const first = await handed(page);
    const drafted = await (await page.request.post("/__e2e/draft-across-sides")).json();
    expect(drafted.enabled).toBe(true);
    await page.goto("?token=e2e-token#work/followups");
    await page.getByRole("button", { name: /^To send/ }).click();
    const lines = page.getByRole("list", { name: "Waiting to go out" }).getByRole("listitem");
    await lines.first().getByRole("button", { name: "Review and send" }).click();
    const pane = page.getByRole("complementary", { name: `Message to ${first.name}` });
    await expect(pane).toContainText("Uses information from:");
    for (const name of drafted.names) await expect(pane).toContainText(name);

    // Approve waits for the tick.
    const send = pane.getByRole("button", { name: "Approve and send" });
    await expect(send).toBeDisabled();
    await pane.getByRole("checkbox", { name: /Allow information from/ }).check();
    await pane.getByRole("checkbox", { name: "I checked every recipient and address" }).check();
    await expect(send).toBeEnabled();
    await checkAccessibility(page);
    const before = (await handed(page)).delivered.length;
    await send.click();
    await page.getByRole("dialog", { name: `Send this message to ${first.name} now?` }).getByRole("button", { name: "Send" }).click();
    await expect(page.getByText(`Sent the message to ${first.name}.`)).toBeVisible();
    const after = await handed(page);
    expect(after.delivered).toHaveLength(before + 1);
    expect(after.delivered[before].parts).toEqual({ subject: "The week", body: "A line that draws on two sides." });
    expect(problems).toEqual([]);
  });

  // S-2611: a stored code goes only when the person ticks the line that names it and who it goes to.
  test("a message that holds a stored code goes only after the line that names it is ticked", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    await signIn(page);
    const first = await handed(page);
    const drafted = await (await page.request.post("/__e2e/draft-with-a-code")).json();
    expect(drafted.enabled).toBe(true);
    await page.goto("?token=e2e-token#work/followups");
    await page.getByRole("button", { name: /^To send/ }).click();
    const line = page.getByRole("list", { name: "Waiting to go out" }).getByRole("listitem").filter({ hasText: "Getting in" }).first();
    await line.locator('[data-key="primary"]').click();
    const pane = page.getByRole("complementary", { name: `Message to ${first.name}` });
    await expect(pane).toContainText(`Get in with ${drafted.code}.`);
    // In a narrow window the message opens over the list, and the line fits there too.
    const wide = page.viewportSize()!;
    await page.setViewportSize({ width: 390, height: wide.height });
    const over = page.getByRole("dialog", { name: `Message to ${first.name}` });
    await expect(over.getByRole("checkbox", { name: `Give the studio's alarm code to ${first.name}` })).toBeVisible();
    expect(await over.locator("[data-code]").evaluate((el) => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().right <= window.innerWidth)).toBe(true);
    await page.setViewportSize(wide);
    await expect(pane).toBeVisible();

    for (const known of await pane.getByRole("checkbox", { name: /^I know about / }).all()) await known.check();
    await pane.getByRole("checkbox", { name: "I checked every recipient and address" }).check();

    // Everything else is ticked, and it still waits: the line says which code and to whom, never the code itself.
    const send = pane.getByRole("button", { name: "Approve and send" });
    await expect(send).toBeDisabled();
    const tick = pane.getByRole("checkbox", { name: `Give the studio's alarm code to ${first.name}` });
    await expect(tick).not.toBeChecked();
    expect(await pane.locator("[data-code]").innerText()).not.toContain(drafted.code);
    await checkAccessibility(page);

    await tick.check();
    await expect(send).toBeEnabled();
    const before = (await handed(page)).delivered.length;
    await send.click();
    await page.getByRole("dialog", { name: `Send this message to ${first.name} now?` }).getByRole("button", { name: "Send" }).click();
    await expect(page.getByText(`Sent the message to ${first.name}.`)).toBeVisible();
    const after = await handed(page);
    expect(after.delivered).toHaveLength(before + 1);
    expect(after.delivered[before].parts).toEqual({ subject: "Getting in", body: `Get in with ${drafted.code}.` });
    expect(problems).toEqual([]);
  });

  // S-0956: Copy on a message the person sends themselves that uses information from other sides. Allowing the sides changes
  // only the permission, so the first Copy copies; an act whose address or content changed after the panel was drawn is
  // refused at the tick, so the clipboard is untouched and nothing is allowed or approved on the changed draft.
  async function openCopyAcross(page: Page, base: string) {
    // A subject of its own each time, so a retry on the same server finds only its own line.
    const subject = `${base} ${Date.now().toString(36)}`;
    await signIn(page);
    const first = await handed(page);
    const drafted = await (await page.request.post(`/__e2e/draft-across-sides?channel=copy&subject=${encodeURIComponent(subject)}`)).json();
    expect(drafted.enabled).toBe(true);
    await page.goto("?token=e2e-token#work/followups");
    await page.getByRole("button", { name: /^To send/ }).click();
    const line = page.getByRole("list", { name: "Waiting to go out" }).getByRole("listitem").filter({ hasText: subject });
    await line.locator('[data-key="primary"]').click();
    const pane = page.getByRole("complementary", { name: `Message to ${first.name}` });
    await expect(pane).toContainText(subject);
    await expect(pane).toContainText("Uses information from:");
    // A recipient called out (one not written to before, when this test runs on its own) is acknowledged by name, as the person does.
    for (const known of await pane.getByRole("checkbox", { name: /^I know about / }).all()) await known.check();
    await page.evaluate(() => navigator.clipboard.writeText("nothing copied yet"));
    return { pane, drafted, first, subject };
  }

  const readAct = async (page: Page, id: string) => (await page.request.get(`api/acts/${id}`)).json();

  test("a Copy message across sides copies on the first press once the person allows the sides and checks the recipient", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const { pane, drafted, subject } = await openCopyAcross(page, "Copy across, as reviewed");
    await pane.getByRole("checkbox", { name: /Allow information from/ }).check();
    await pane.getByRole("button", { name: "Copy", exact: true }).click();
    // Soft, so a run that fails here still reports what the clipboard and the act hold.
    await expect.soft(page.getByText("Copied exactly as shown.")).toBeVisible();
    // Exactly the act's parts as the server holds them, one after another (`copyText`).
    const now = await readAct(page, drafted.act);
    expect(Object.values(now.parts as Record<string, string>).sort()).toEqual(["A line that draws on two sides.", subject].sort());
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(Object.values(now.parts as Record<string, string>).join("\n\n"));
    expect(now.status).toBe("approved");
    expect(now.sides_allowed).toBe(true);
    expect(problems).toEqual([]);
  });

  async function changedSinceReview(page: Page, change: "address" | "content") {
    const { pane, drafted, first, subject } = await openCopyAcross(page, `Copy across, ${change} changed`);
    await pane.getByRole("checkbox", { name: /Allow information from/ }).check();
    const before = await readAct(page, drafted.act);
    // The draft changes after the person reviewed it and pressed Copy, before their tick reaches the server: the change is
    // made while the tick's request is held, so no live update can redraw the panel first.
    const tick = new RegExp(`/api/acts/${drafted.act}/allow-sides$`);
    let changed: { ok: boolean; text: string } | undefined;
    await page.route(tick, async (route) => {
      const made =
        change === "address"
          ? await page.request.post(`api/people/${drafted.person}`, { data: { how_to_reach: { email: [`moved.${Date.now()}@example.com`] } } })
          : await page.request.post(`api/acts/${drafted.act}/edit`, { data: { read_version: before.version, parts: { subject, body: "A changed line." } } });
      changed = { ok: made.ok(), text: await made.text() };
      await route.continue();
    });
    await pane.getByRole("button", { name: "Copy", exact: true }).click();
    // Soft, so a run that fails here still reports what the clipboard and the act hold.
    await expect.soft(page.getByText(/different from the one you were shown/)).toBeVisible();
    await expect.poll(() => changed !== undefined, { message: "the tick's request was sent and the draft changed" }).toBe(true);
    expect(changed?.ok, changed?.text).toBe(true);
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("nothing copied yet");
    await page.unroute(tick);
    const now = await readAct(page, drafted.act);
    expect(now.fingerprint, "the draft is different from the one reviewed").not.toBe(before.fingerprint);
    expect(now.status).not.toBe("approved");
    expect(now.sides_allowed).toBe(false);
    // The person's address goes back, so the project's other tests find it as it was.
    if (change === "address") await page.request.post(`api/people/${drafted.person}`, { data: { how_to_reach: { email: [first.address] } } });
  }

  test("a Copy message across sides whose address changed after review leaves the clipboard untouched and records no approval", async ({ page }) => {
    await changedSinceReview(page, "address");
  });

  test("a Copy message across sides whose content changed after review leaves the clipboard untouched and records no approval", async ({ page }) => {
    await changedSinceReview(page, "content");
  });
});
