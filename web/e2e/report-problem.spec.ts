// Report a problem, end to end (S-0610, design 7 Help): the person opens it from Help, writes what happened, sees in what will be
// sent the version, the system and the recent problem lines, and nothing leaves before Send. After Send the report reaches the
// form (this project's server plays the website's form and says what it received). A form that is down is told in words, with
// Try again and Copy the report, and the report is sent once it answers.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { checkAccessibility, collectProblems } from "./journey-helpers";

interface Reports {
  enabled: boolean;
  received: Array<{ kind: string; words: string; reply_to: string; version: string; system: string; problems: string; details?: string }>;
  status: number;
  failed_read: string;
  failed_read_kind: string;
  log_line: string;
  stopped_answer: string;
}

const reports = async (page: Page): Promise<Reports> => (await page.request.get("/__e2e/reports")).json();
const answerWith = (page: Page, code: number) => page.request.post(`/__e2e/reports?code=${code}`);

async function openFeedback(page: Page, choice: string, title: string) {
  await openScreen(page);
  await page.getByRole("button", { name: "Help" }).click();
  // One feedback entry in Help; what kind it is, is asked inside (S-1367).
  await page.getByRole("menuitem", { name: "Send feedback" }).click();
  await page.getByRole("button", { name: choice }).click();
  const dialog = page.getByRole("dialog", { name: title });
  await expect(dialog).toBeVisible();
  return dialog;
}

const openReport = (page: Page) => openFeedback(page, "Something isn't working", "Report a problem");
const openIdea = (page: Page) => openFeedback(page, "An idea or a comment", "Your idea or comment");

test.describe("Report a problem", () => {
  test("a report shows its version, system and problem lines before anything leaves, and reaches the form only after Send", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const seeded = await reports(page);
    expect(seeded.enabled).toBe(true);
    const before = seeded.received.length;

    const dialog = await openReport(page);
    // The cursor is in the first field.
    const words = dialog.getByLabel("What happened?");
    await expect(words).toBeFocused();
    await expect(dialog.getByRole("button", { name: "Send to the makers" })).toBeDisabled();
    await words.fill("Today stayed empty after I connected my mail");

    const preview = dialog.locator("textarea[readonly]").first();
    await expect(preview).toHaveValue(/Today stayed empty after I connected my mail/);
    await expect(preview).toHaveValue(/App version: (?!added)\S+/);
    await expect(preview).toHaveValue(/System: (?!added)\S+/);
    await expect(preview).toHaveValue(/Recent problems/);
    // The line names the error's kind; the error's own words never leave (the #68 re-check, N-1).
    await expect(preview).toHaveValue(new RegExp(`: ${seeded.failed_read_kind}`));
    await expect(preview).not.toHaveValue(new RegExp(seeded.failed_read));
    // The technical details are shown before anything leaves.
    await expect(dialog.getByLabel("Technical details", { exact: true })).toHaveValue(new RegExp(seeded.log_line.slice(-30)));
    await checkAccessibility(page);
    // Everything is on screen and nothing has left.
    expect((await reports(page)).received).toHaveLength(before);

    await dialog.getByRole("button", { name: "Send to the makers" }).click();
    await expect(page.getByText("Sent. Thank you: the makers have your report.")).toBeVisible();
    await expect(dialog).toHaveCount(0);
    const { received } = await reports(page);
    expect(received).toHaveLength(before + 1);
    const got = received[before];
    expect(got.kind).toBe("problem");
    expect(got.words).toBe("Today stayed empty after I connected my mail");
    expect(got.version).toMatch(/\S/);
    expect(got.system).toMatch(/\S/);
    expect(got.problems).toContain(`: ${seeded.failed_read_kind}`);
    expect(got.problems).not.toContain(seeded.failed_read);
    // The technical details reached the form as they were shown.
    expect(got.details).toContain(seeded.log_line);
    expect(Object.keys(got).sort()).toEqual(["details", "kind", "problems", "reply_to", "system", "version", "words"]);
    expect(problems).toEqual([]);
  });

  test("with the technical details taken out, none are shown and the form receives none", async ({ page }) => {
    const before = (await reports(page)).received.length;
    const dialog = await openReport(page);
    await dialog.getByLabel("What happened?").fill("Mail stopped arriving");
    await expect(dialog.getByLabel("Technical details", { exact: true })).toBeVisible();
    await dialog.getByRole("checkbox", { name: "Include technical details" }).uncheck();
    await expect(dialog.getByLabel("Technical details", { exact: true })).toHaveCount(0);
    await dialog.getByRole("button", { name: "Send to the makers" }).click();
    await expect(page.getByText("Sent. Thank you: the makers have your report.")).toBeVisible();
    const got = (await reports(page)).received[before];
    expect(got.words).toBe("Mail stopped arriving");
    expect(got).not.toHaveProperty("details");
  });

  test("the assistant's last answer is offered off, previewed as the exact text, and reaches the form only when turned on", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const seeded = await reports(page);
    const choice = "Include the assistant's last answer: it contains your material";

    // Off by default: no preview of it, and a send carries none of it.
    let before = seeded.received.length;
    let dialog = await openReport(page);
    await dialog.getByLabel("What happened?").fill("The request stopped");
    await expect(dialog.getByRole("checkbox", { name: choice })).not.toBeChecked();
    await expect(dialog.getByLabel("The assistant's last answer", { exact: true })).toHaveCount(0);
    await dialog.getByRole("button", { name: "Send to the makers" }).click();
    await expect(page.getByText("Sent. Thank you: the makers have your report.")).toBeVisible();
    let got = (await reports(page)).received[before];
    expect(JSON.stringify(got)).not.toContain(seeded.stopped_answer);

    // On: the exact text is shown, and the same text is sent.
    before = (await reports(page)).received.length;
    dialog = await openReport(page);
    await dialog.getByLabel("What happened?").fill("The request stopped again");
    await expect(dialog.getByRole("checkbox", { name: choice })).not.toBeChecked(); // off again each time it opens
    await dialog.getByRole("checkbox", { name: choice }).check();
    const shown = dialog.getByLabel("The assistant's last answer", { exact: true });
    await expect(shown).toHaveValue(new RegExp(seeded.stopped_answer));
    await checkAccessibility(page);
    expect((await reports(page)).received).toHaveLength(before);
    const text = await shown.inputValue();
    await dialog.getByRole("button", { name: "Send to the makers" }).click();
    await expect(page.getByText("Sent. Thank you: the makers have your report.")).toBeVisible();
    got = (await reports(page)).received[before];
    expect(got.details).toContain(text);
    expect(Object.keys(got).sort()).toEqual(["details", "kind", "problems", "reply_to", "system", "version", "words"]);
    expect(problems).toEqual([]);
  });

  test("a form that is down is told in words, nothing is lost, and Try again sends once it answers", async ({ page }) => {
    const before = (await reports(page)).received.length;
    await answerWith(page, 503);
    const dialog = await openReport(page);
    await dialog.getByLabel("What happened?").fill("The schedule would not load");
    await dialog.getByRole("button", { name: "Send to the makers" }).click();
    await expect(dialog.getByRole("alert")).toContainText("isn't answering right now. Nothing was sent.");
    await expect(dialog.getByLabel("What happened?")).toHaveValue("The schedule would not load");
    await expect(dialog.getByRole("button", { name: "Copy the report" })).toBeVisible();
    expect((await reports(page)).received).toHaveLength(before);

    await answerWith(page, 200);
    await dialog.getByRole("button", { name: "Try again" }).click();
    await expect(dialog).toHaveCount(0);
    const { received } = await reports(page);
    expect(received.slice(before).map((r) => r.words)).toEqual(["The schedule would not load"]);
  });

  test("Escape closes it without sending, and no sideways scroll at a phone width", async ({ page }) => {
    const before = (await reports(page)).received.length;
    await page.setViewportSize({ width: 360, height: 740 });
    await openScreen(page);
    // Exactly the bar's More (or the header's Help): a row's "More actions for ..." button also starts with the word.
    await page.getByRole("button", { name: /^(Help|More)$/ }).first().click();
    await page.getByRole("button", { name: "Send feedback" }).or(page.getByRole("menuitem", { name: "Send feedback" })).click();
    await page.getByRole("button", { name: "Something isn't working" }).click();
    const dialog = page.getByRole("dialog", { name: "Report a problem" });
    await expect(dialog).toBeVisible();
    await dialog.getByLabel("What happened?").fill("Nothing to send");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    expect((await reports(page)).received.length).toBe(before);
  });

  test("an idea reaches the form as a comment, with only what was shown: the words, the address, the version and the system (S-1993)", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const seeded = await reports(page);
    const before = seeded.received.length;
    const dialog = await openIdea(page);
    const words = dialog.getByLabel("What happened, or what would help?");
    await expect(words).toBeFocused();
    await expect(dialog.getByRole("button", { name: "Send to the makers" })).toBeDisabled();
    await words.fill("A weekly view of my promises would help");
    await dialog.getByLabel(/Your email address/).fill("tester@example.com");
    // This server has problems, log lines and a kept answer to offer; with an idea none is offered or shown.
    await expect(dialog.getByRole("checkbox")).toHaveCount(0);
    await expect(dialog.locator("textarea[readonly]")).toHaveCount(1);
    const preview = dialog.locator("textarea[readonly]");
    await expect(preview).toHaveValue(/^A weekly view of my promises would help\n\nReply to: tester@example\.com\nApp version: (?!added).+\nSystem: (?!added).+$/);
    await checkAccessibility(page);
    const shown = await preview.inputValue();
    expect((await reports(page)).received).toHaveLength(before);

    // The form is down: it is said in words, what was typed stays, and Try again sends it once.
    await answerWith(page, 503);
    await dialog.getByRole("button", { name: "Send to the makers" }).click();
    await expect(dialog.getByRole("alert")).toHaveText("Your message did not go: the makers' form isn't answering right now. Nothing was sent.");
    await expect(words).toHaveValue("A weekly view of my promises would help");
    expect((await reports(page)).received).toHaveLength(before);
    await answerWith(page, 200);
    await dialog.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByText("Sent. Thank you: the makers have your message.")).toBeVisible();
    await expect(dialog).toHaveCount(0);

    const { received } = await reports(page);
    expect(received).toHaveLength(before + 1);
    const got = received[before];
    expect(got).toEqual({ kind: "comment", words: "A weekly view of my promises would help", reply_to: "tester@example.com", version: got.version, system: got.system, problems: "" });
    expect(shown).toBe(`${got.words}\n\nReply to: ${got.reply_to}\nApp version: ${got.version}\nSystem: ${got.system}`);
    expect(JSON.stringify(got)).not.toContain(seeded.failed_read_kind);
    expect(problems).toEqual([]);
  });

  test("the alpha numbers are shown on this computer, and sharing them sends exactly the previewed text only after Send", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const before = (await reports(page)).received.length;
    await openScreen(page);
    await page.getByRole("button", { name: "Help" }).click();
    await page.getByRole("menuitem", { name: "How the test version is doing for you" }).click();
    const numbers = page.getByRole("dialog", { name: "How the test version is doing for you" });
    await expect(numbers).toBeVisible();
    await expect(numbers.getByText(/^Days used: \d+ of \d+$/)).toBeVisible();
    await expect(numbers.getByText(/^Cost per day: /)).toBeVisible();
    await expect(numbers.getByText(/^Corrections per day: /)).toBeVisible();
    await expect(numbers.getByText(/^Drafts sent as written: \d+\. Edited first: \d+\.$/)).toBeVisible();
    await expect(numbers.getByText(/^Time from install to a first result: /)).toBeVisible();
    await checkAccessibility(page);
    // Looking at the numbers sends nothing.
    expect((await reports(page)).received).toHaveLength(before);

    await numbers.getByRole("button", { name: "Share these with the makers" }).click();
    const dialog = page.getByRole("dialog", { name: "Share your numbers with the makers" });
    await expect(dialog).toBeVisible();
    const preview = dialog.locator("textarea[readonly]").first();
    await expect(preview).toHaveValue(/My numbers from the alpha/);
    await expect(preview).toHaveValue(/Days used: \d+ of \d+/);
    await expect(preview).toHaveValue(/App version: (?!added)\S+/);
    // This server has problems and log lines to offer; with the numbers none is offered or shown.
    await expect(preview).not.toHaveValue(/Recent problems/);
    await expect(dialog.getByRole("checkbox")).toHaveCount(0);
    await expect(dialog.locator("textarea[readonly]")).toHaveCount(1);
    await checkAccessibility(page);
    const shown = await preview.inputValue();
    expect((await reports(page)).received).toHaveLength(before);

    await dialog.getByRole("button", { name: "Send to the makers" }).click();
    await expect(page.getByText("Sent. Thank you: the makers have your numbers.")).toBeVisible();
    const { received } = await reports(page);
    expect(received).toHaveLength(before + 1);
    const got = received[before];
    expect(got).toMatchObject({ kind: "numbers", problems: "" });
    expect(Object.keys(got).sort()).toEqual(["kind", "problems", "reply_to", "system", "version", "words"]);
    expect(got.words).toContain("Days used:");
    // What the form received is the previewed words, first, then the lines the preview adds.
    expect(shown.startsWith(got.words)).toBe(true);
    expect(problems).toEqual([]);
  });
});
