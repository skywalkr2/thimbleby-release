// Mail and calendar acts, end to end (design 6.12, 7.4): on the core's stand-in channel serving a plain mailbox with acting
// switched on, the person replies to a saved message and sends the reply, files a message away and takes that back, and
// answers an invitation. Each time the person sees the act's exact content in Follow-ups' To send tab, its state in words, and the
// confirm before it goes; what the channel was handed (`/__e2e/acts`) is what was shown. Its server is started with `--acts`,
// which seeds the messages and the invitation, and the reply's words are the only thing the test makes up.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen, screenReady } from "./open-screen";
import { checkAccessibility, collectProblems, showEveryLine, widerThanWindow } from "./journey-helpers";

interface Handed {
  kind: string;
  action: string;
  parts: Record<string, string>;
  to: string[];
  about: string[];
  label: string | null;
  folder: string | null;
  answer: string | null;
  proposed_start: string | null;
  proposed_end: string | null;
}

interface Acts {
  enabled: boolean;
  account: string;
  reply: { id: string; title: string; sender: string };
  owed: { subject: string; ask: string; url: string };
  tidy: { id: string; title: string };
  /** Two messages in the mailbox that marks no archive folder, and which messages each of its folders holds. */
  unmarked: { id: string; title: string; key: string }[];
  unmarked_folders: Record<string, string[]>;
  invitation: { id: string; title: string; organizer: string };
  delivered: Handed[];
  undone: Handed[];
}

const seeded = async (page: Page): Promise<Acts> => (await page.request.get("/__e2e/acts")).json();

async function signIn(page: Page) {
  await openScreen(page);
}

/** Open a record's own page, as a link to it from anywhere in the app does. */
async function openRecord(page: Page, kind: string, id: string, heading: string) {
  await page.evaluate((hash) => {
    window.location.hash = hash;
  }, `records/${kind}/${id}`);
  await screenReady(page);
  await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
}

const waiting = (page: Page) => page.getByRole("list", { name: "Waiting to go out" }).getByRole("listitem");
const wentOut = (page: Page) => page.getByRole("list", { name: "Went out" }).getByRole("listitem");

test.describe.configure({ mode: "serial" });

test.describe("mail and calendar acts", () => {
  test("a reply owed on Today says what it answers, links to the message, opens Write reply with the message beside the box, and I already replied closes it", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const { owed } = await seeded(page);
    await signIn(page);
    await showEveryLine(page);
    const row = page.getByRole("group", { name: new RegExp(`^Reply to .*: ${owed.subject}$`) });
    await expect(row).toBeVisible();
    // The line is closed until it is opened by its words (S-3240).
    await expect(row).not.toContainText("No draft yet");
    await row.getByText(owed.subject).first().click();
    // With no draft the line says why, and shows the message's own words, marked as from the email.
    await expect(row).toContainText("No draft yet");
    await expect(row.getByText("From the email, in its own words:")).toBeVisible();
    await expect(row.getByText(owed.ask)).toBeVisible();
    // A link to the message in its mail service: it names the mailbox, and its real domain is the link's tooltip.
    const link = row.getByRole("link", { name: "Open the message" });
    await expect(link).toHaveAttribute("href", owed.url);
    await expect(row.getByTitle(new URL(owed.url).host)).toBeVisible();
    // Write reply opens with the message's words beside the box.
    await row.getByRole("button", { name: "Write reply" }).click();
    const box = page.getByRole("textbox", { name: "Your reply" });
    await expect(box).toBeVisible();
    await expect(box.locator("xpath=ancestor::form").getByText(owed.ask)).toBeVisible();
    await page.keyboard.press("Escape");
    // The menu says it plainly, and its toast and form label match.
    await row.getByRole("button", { name: /More actions for/ }).click();
    await expect(page.getByRole("menuitem", { name: "Answered another way" })).toHaveCount(0);
    await page.getByRole("menuitem", { name: "I already replied" }).click();
    await expect(page.getByLabel("How did you reply? (optional)")).toBeVisible();
    await expect(page.getByText("By phone, in person or from your mail.")).toBeVisible();
    await page.locator("form.answer-form").getByRole("button", { name: "Close it" }).click();
    await expect(page.getByText("Closed: you already replied.")).toBeVisible();
    await expect(row).toHaveCount(0);
    expect(problems).toEqual([]);
  });

  test("a reply is drafted from the message, read in full in the To send tab, approved and sent as shown", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const first = await seeded(page);
    expect(first.enabled).toBe(true);
    expect(first.delivered).toEqual([]);

    await signIn(page);
    await openRecord(page, "source", first.reply.id, first.reply.title);
    await page.getByRole("button", { name: "Reply", exact: true }).click();
    const words = page.getByRole("textbox", { name: "Your reply" });
    await expect(words).toBeFocused();
    await checkAccessibility(page);
    const reply = "The proofs ship on Monday.";
    await words.fill(reply);
    // One button stands out: the form's own. Cancel gives the cursor back to the button that opened it.
    await expect(page.locator('main [data-weight="filled"]')).toHaveText(["Draft the reply"]);
    await page.getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(page.getByRole("button", { name: "Reply", exact: true })).toBeFocused();
    await page.getByRole("button", { name: "Reply", exact: true }).click();
    await words.fill(reply);
    await page.getByRole("button", { name: "Draft the reply" }).click();

    // It opens in the To send tab, a draft to approve, with the exact words, who it goes to and the account's channel.
    await expect(page.getByRole("heading", { level: 1, name: "Follow-ups" })).toBeVisible();
    await expect(waiting(page)).toHaveCount(1);
    await expect(waiting(page)).toContainText(`Reply to ${first.reply.sender}`);
    await expect(waiting(page)).toContainText("To approve");
    const pane = page.getByRole("complementary", { name: `Reply to ${first.reply.sender}` });
    await expect(pane).toContainText(reply);
    await expect(pane).toContainText(`Re: ${first.reply.title}`);
    await expect(pane).toContainText(first.reply.sender);
    expect((await seeded(page)).delivered).toEqual([]); // drafting sent nothing

    // The sender was never written to: the yes waits for the acknowledgement by name, then a confirm in words.
    const send = pane.getByRole("button", { name: "Approve and send" });
    await expect(send).toBeDisabled();
    await pane.getByRole("checkbox", { name: new RegExp(`I know about ${first.reply.sender}`) }).check();
    await pane.getByRole("checkbox", { name: "I checked every recipient and address" }).check();
    await checkAccessibility(page);
    await send.click();
    const dialog = page.getByRole("dialog", { name: `Go ahead with this now: Reply to ${first.reply.sender}?` });
    await expect(dialog).toBeVisible();
    expect((await seeded(page)).delivered).toEqual([]);
    await dialog.getByRole("button", { name: "Send" }).click();

    await expect(page.getByText(`Sent the reply to ${first.reply.sender}.`)).toBeVisible();
    // Nothing waits any more, so the part of To send that lists what waits is gone, and what went out is listed below.
    await expect(page.getByRole("list", { name: "Waiting to go out" })).toHaveCount(0);
    await expect(wentOut(page)).toHaveCount(1);
    await expect(wentOut(page)).toContainText("Sent");

    // The channel was handed exactly what was shown, once, as a reply to the saved message.
    const after = await seeded(page);
    expect(after.delivered).toHaveLength(1);
    expect(after.delivered[0]).toMatchObject({
      kind: "message",
      action: "reply",
      to: [first.reply.sender],
      about: [first.reply.id],
      parts: { subject: `Re: ${first.reply.title}`, body: reply },
    });
    expect(problems).toEqual([]);
  });

  test("a message is filed away from its page and taken back from the toast, the channel asked once each way", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const first = await seeded(page);
    const before = first.delivered.length;

    await signIn(page);
    await openRecord(page, "source", first.tidy.id, first.tidy.title);
    await page.locator("[data-page-header]").getByRole("button", { name: /More actions for/ }).click();
    await page.getByRole("menuitem", { name: "Archive" }).click();

    // The act says what it does in words and lists the message it is about: its sender, subject and date.
    await expect(page.getByRole("heading", { level: 1, name: "Follow-ups" })).toBeVisible();
    await expect(waiting(page)).toHaveCount(1);
    await expect(waiting(page)).toContainText("Archive 1 message");
    const pane = page.getByRole("complementary", { name: "Archive 1 message" });
    const messages = pane.getByRole("region", { name: "The messages" });
    await expect(messages).toContainText("This changes 1 message.");
    await expect(messages).toContainText(`${first.reply.sender}: ${first.tidy.title}`);
    await checkAccessibility(page);

    await pane.getByRole("checkbox", { name: "I checked every recipient and address" }).check();
    await pane.getByRole("button", { name: "Approve the mail change" }).click();
    const dialog = page.getByRole("dialog", { name: "Go ahead with this now: Archive 1 message?" });
    await expect(dialog.getByText(/You can take it back afterward/)).toBeVisible();
    expect((await seeded(page)).delivered).toHaveLength(before);
    await dialog.getByRole("button", { name: "Change my mail" }).click();

    // Sent, with Undo while the service allows it; Undo takes it back and says so.
    await expect(page.getByText("Sent the change to your mail.")).toBeVisible();
    expect((await seeded(page)).delivered).toHaveLength(before + 1);
    await page.getByRole("button", { name: "Undo" }).click();
    await expect(page.getByText("Took back the change to your mail.")).toBeVisible();
    const after = await seeded(page);
    expect(after.delivered[before]).toMatchObject({ kind: "mailbox", action: "archive", about: [first.tidy.id], parts: {} });
    expect(after.undone).toHaveLength(1);
    expect(after.undone[0]).toMatchObject({ kind: "mailbox", action: "archive", about: [first.tidy.id] });
    await expect(wentOut(page).first()).toContainText("Undone");
    expect(problems).toEqual([]);
  });

  test("each form a message's menu opens has the cursor in its first field, so the person can type at once", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const first = await seeded(page);
    await signIn(page);
    await openRecord(page, "source", first.tidy.id, first.tidy.title);
    // The menu hands focus back to its button as it closes; the form it opened must still end with the cursor in it.
    for (const [item, form] of [
      ["Label…", "label"],
      ["Move to…", "move"],
      ["Reply to everyone", "reply"],
      ["Label…", "label"],
    ] as const) {
      await page.locator("[data-page-header]").getByRole("button", { name: /More actions for/ }).click();
      await page.getByRole("menuitem", { name: item }).click();
      const field = page.locator(`[data-act-form="${form}"]`).locator("input, [data-ui=select], textarea").first();
      await expect(field).toBeVisible();
      await expect(field).toBeFocused();
      // And it stays there: the menu's own hand-back comes a frame later.
      await page.waitForTimeout(300);
      await expect(field).toBeFocused();
      await page.locator(`[data-act-form="${form}"]`).getByRole("button", { name: "Cancel" }).click();
    }
    // The stand-in mailbox has no settings to read its folders from, so Move to's list request fails here; that is the
    // server's seeding, not what is checked.
    expect(problems.filter((p) => !p.includes("Failed to load resource"))).toEqual([]);
  });

  test("an invitation is answered from its entry: the answer is read in full, goes to the organizer after the yes and can't be taken back", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const first = await seeded(page);
    const before = first.delivered.length;

    await signIn(page);
    await openRecord(page, "event", first.invitation.id, first.invitation.title);
    await expect(page.getByRole("button", { name: "Accept", exact: true })).toBeVisible();
    // A meeting is no parcel, and when it starts is read before when it ends.
    await expect(page.getByText(/tracking number/i)).toHaveCount(0);
    const details = await page.getByRole("region", { name: "Details" }).innerText();
    expect(details.indexOf("Starts")).toBeGreaterThanOrEqual(0);
    expect(details.indexOf("Ends")).toBeGreaterThan(details.indexOf("Starts"));
    await checkAccessibility(page);
    await page.getByRole("button", { name: "Accept", exact: true }).click();

    await expect(page.getByRole("heading", { level: 1, name: "Follow-ups" })).toBeVisible();
    const title = `Answer to ${first.invitation.title}: accept`;
    await expect(waiting(page)).toHaveCount(1);
    await expect(waiting(page)).toContainText(title);
    await expect(waiting(page)).toContainText("To approve");
    const pane = page.getByRole("complementary", { name: title });
    await expect(pane.getByRole("region", { name: "The event" })).toContainText("Your answer: accept");
    await expect(pane).toContainText(first.invitation.organizer);
    await checkAccessibility(page);

    await pane.getByRole("checkbox", { name: new RegExp(`I know about ${first.invitation.organizer}`) }).check();
    await pane.getByRole("checkbox", { name: "I checked every recipient and address" }).check();
    await pane.getByRole("button", { name: "Approve and send the answer" }).click();
    const dialog = page.getByRole("dialog", { name: `Go ahead with this now: ${title}?` });
    await expect(dialog).toBeVisible();
    expect((await seeded(page)).delivered).toHaveLength(before);
    await dialog.getByRole("button", { name: "Send the answer" }).click();

    await expect(page.getByText(`Sent the answer to ${first.invitation.title}.`)).toBeVisible();
    await expect(page.getByRole("button", { name: "Undo" })).toHaveCount(0); // others are told of an answer
    const after = await seeded(page);
    expect(after.delivered).toHaveLength(before + 1);
    expect(after.delivered[before]).toMatchObject({
      kind: "calendar",
      action: "answer",
      answer: "accepted",
      to: [first.invitation.organizer],
      about: [first.invitation.id],
    });
    expect(problems).toEqual([]);
  });

  test("a plain mailbox can't propose another time: the invitation offers Maybe and Decline, and says why", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const first = await seeded(page);
    const before = first.delivered.length;

    await signIn(page);
    await openRecord(page, "event", first.invitation.id, first.invitation.title);
    await expect(page.getByText(/Proposing another time needs a calendar account/)).toBeVisible();
    await page.getByRole("button", { name: /More actions for the invitation's answers/ }).click();
    await expect(page.getByRole("menuitem")).toHaveText(["Maybe", "Decline"]);
    await expect(page.getByRole("menuitem", { name: "Propose a time…" })).toHaveCount(0);
    await checkAccessibility(page);

    // The choices it does offer draft the answer and send nothing: Maybe waits in the To send tab, read in full.
    await page.getByRole("menuitem", { name: "Maybe" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Follow-ups" })).toBeVisible();
    const title = `Answer to ${first.invitation.title}: maybe`;
    const pane = page.getByRole("complementary", { name: title });
    await expect(pane.getByRole("region", { name: "The event" })).toContainText("Your answer: maybe");
    expect((await seeded(page)).delivered).toHaveLength(before);

    // Taking it back is in its row's menu, once the detail that opened over the list is closed: it will not go.
    await pane.getByRole("button", { name: "Close" }).click();
    await waiting(page).filter({ hasText: title }).getByRole("button", { name: /More actions for/ }).click();
    await page.getByRole("menuitem", { name: "Take it back" }).click();
    await expect(waiting(page).filter({ hasText: title })).toHaveCount(0);
    expect((await seeded(page)).delivered).toHaveLength(before);
    expect(problems).toEqual([]);
  });

  test("an Archive in a mailbox that marks no archive folder offers its folders there; the pick files the message and is kept for the next one (S-1780)", async ({ page }) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const { unmarked, unmarked_folders: at } = await seeded(page);
    const [first, second] = unmarked;
    expect(at.INBOX).toEqual([first.key, second.key]);
    const pane = page.getByRole("complementary", { name: "Archive 1 message" });
    const archive = async (message: { id: string; title: string }) => {
      await openRecord(page, "source", message.id, message.title);
      await page.locator("[data-page-header]").getByRole("button", { name: /More actions for/ }).click();
      await page.getByRole("menuitem", { name: "Archive" }).click();
      await pane.getByRole("checkbox", { name: "I checked every recipient and address" }).check();
      await pane.getByRole("button", { name: "Approve the mail change" }).click();
      await page.getByRole("dialog", { name: /Archive 1 message/ }).getByRole("button", { name: "Change my mail" }).click();
    };

    await signIn(page);
    await archive(first);
    // Nothing has moved, the line says what to do, and the mailbox's folders are offered there, in their own spelling.
    await expect(pane).toContainText("Choose where archived mail goes in this mailbox. Nothing has been moved.");
    expect((await seeded(page)).unmarked_folders.INBOX).toEqual([first.key, second.key]);
    const go = pane.getByRole("button", { name: "Archive there" });
    await expect(go).toBeDisabled();
    await expect(pane.getByRole("button", { name: "Approve the mail change" })).toHaveCount(0);
    await checkAccessibility(page);
    expect(await widerThanWindow(page, "the folder to archive to")).toEqual([]);
    await pane.getByRole("combobox", { name: "Archive to" }).click();
    await expect(page.getByRole("option", { name: "INBOX" })).toHaveCount(0);
    await page.getByRole("option", { name: "Archivé" }).click();
    expect((await seeded(page)).unmarked_folders.INBOX).toEqual([first.key, second.key]);
    await go.click();
    await expect(page.getByText("Archived to Archivé. The next one goes there too.")).toBeVisible();
    const after = (await seeded(page)).unmarked_folders;
    expect(after.INBOX).toEqual([second.key]);
    expect(after["Archiv&AOk-"]).toEqual([first.key]);

    // The next Archive in that mailbox goes to the same folder, with nothing more to pick.
    await archive(second);
    await expect(page.getByText("Sent the change to your mail.")).toBeVisible();
    expect((await seeded(page)).unmarked_folders["Archiv&AOk-"]).toEqual([first.key, second.key]);
    expect(problems).toEqual([]);
  });
});
