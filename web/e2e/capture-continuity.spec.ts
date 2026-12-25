import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { collectProblems } from "./journey-helpers";
import { choose } from "./choose";

/** Sends a paste to the element (or the page when none is given) the way a browser does, and says whether the page took it over. */
async function paste(page: Page, text: string, selector?: string): Promise<{ defaultPrevented: boolean }> {
  return page.evaluate(
    ({ text, selector }) => {
      const data = new DataTransfer();
      data.setData("text/plain", text);
      const event = new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true });
      (selector ? (document.querySelector(selector) as Element) : (document.activeElement ?? document.body)).dispatchEvent(event);
      return { defaultPrevented: event.defaultPrevented };
    },
    { text, selector },
  );
}

test("paste on Today previews and paste in a to-do's field edits the field", async ({ page }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  await openScreen(page);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());

  // In a field the page leaves the paste to the browser: the box that was used is the Search box, which is any field.
  const field = page.getByRole("banner").getByRole("searchbox");
  await field.click();
  const inField = await paste(page, "Sam Ortiz: words for a field");
  expect(inField.defaultPrevented).toBe(false);
  await expect(page.getByRole("dialog", { name: "Hand something in" })).toHaveCount(0);

  // Outside every field it opens Hand in with the words as a source and the cursor on the person's own line.
  await field.blur();
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  const outside = await paste(page, "Sam Ortiz: please book the review for Friday");
  expect(outside.defaultPrevented).toBe(true);
  const drawer = page.getByRole("dialog", { name: "Hand something in" });
  await expect(drawer).toBeVisible();
  const source = drawer.getByLabel("Paste or type it here");
  await expect(source).toHaveValue("Sam Ortiz: please book the review for Friday");
  await expect(source).toHaveAttribute("readonly", "");
  await expect(drawer.getByText(/Said by Sam Ortiz\./)).toBeVisible();
  await expect(drawer.getByLabel("Anything to do with it? (optional)")).toBeFocused();
  const noScroll = await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);
  expect(noScroll).toBe(true);

  // Cancel discards both boxes; nothing was handed in.
  await drawer.getByRole("button", { name: "Cancel" }).click();
  await expect(drawer).toHaveCount(0);
  await paste(page, "second paste");
  await expect(drawer.getByLabel("Paste or type it here")).toHaveValue("second paste");
  await expect(drawer.getByLabel("Anything to do with it? (optional)")).toHaveValue("");
  expect(problems).toEqual([]);
});

test("real clipboard text pasted into a to-do's own field lands in that field, and the page-wide paste does not take it", async ({ context, page }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await openScreen(page, "work/open");
  await expect(page.getByRole("main").getByRole("heading", { level: 1, name: "To-dos and questions" })).toBeVisible({ timeout: 20_000 });
  const field = page.getByRole("textbox", { name: "Add a to-do" });
  await field.click();
  await expect(field).toBeFocused();
  const text = "Sam Ortiz: please book the review for Friday";
  await page.evaluate((words) => navigator.clipboard.writeText(words), text);
  // Whether the page-wide listener took the paste is read from the real event, as the browser sends it.
  await page.evaluate(() => {
    (window as unknown as { __pasteTaken: boolean | null }).__pasteTaken = null;
    document.addEventListener("paste", (event) => setTimeout(() => ((window as unknown as { __pasteTaken: boolean | null }).__pasteTaken = event.defaultPrevented)), { once: true });
  });
  await page.keyboard.press("ControlOrMeta+V");
  await expect(field).toHaveValue(text);
  // The listener answers just after the event, so its answer is waited for.
  await expect.poll(() => page.evaluate(() => (window as unknown as { __pasteTaken: boolean | null }).__pasteTaken)).toBe(false);
  await expect(page.getByRole("dialog", { name: "Hand something in" })).toHaveCount(0);
  await expect(field).toBeFocused();
  expect(problems).toEqual([]);
});

test("a quick Ask that asks back continues in a conversation and the reply goes in the same thread", async ({ page }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  await openScreen(page);
  const LOADED = { timeout: 20_000 };
  // Ask from the header's field; the words come over unsent.
  const field = page.getByRole("banner").getByRole("searchbox");
  await field.click();
  await field.fill("Please ask me back which printer to use");
  await page.getByRole("list", { name: "Results" }).getByRole("button", { name: /^Ask / }).click();
  const ask = page.getByRole("dialog", { name: /^Ask / }).or(page.getByRole("complementary", { name: /^Ask / }));
  await expect(ask).toBeVisible(LOADED);
  // Before it is sent, the line says where it goes and what it may cost, and reading it asked nobody.
  const line = ask.getByRole("region", { name: "Before you send" });
  await expect(line).toBeVisible(LOADED);
  await expect(line).toContainText("this waits until you add one"); // no account of the person's own is set up here
  await ask.getByRole("button", { name: "Ask", exact: true }).click();
  const row = ask.getByRole("listitem", { name: "Please ask me back which printer to use" });
  // What the assistant asks is apart from its answer, and Continue is offered because it asks.
  await expect(row.locator("[data-ask-back]")).toContainText("Which printer is it?", LOADED);
  await row.getByRole("button", { name: "Continue in a conversation" }).click();
  // Opening the thread sent nothing: the reply box is there, and the only question asked so far is the first.
  const reply = row.getByLabel("Your reply");
  await expect(reply).toBeVisible(LOADED);
  await expect(row.getByRole("button", { name: "Continue in a conversation" })).toHaveCount(0);
  await reply.fill("The one upstairs");
  await row.getByRole("button", { name: "Reply" }).click();
  // The reply lands in the same row, as the next message of the thread, and is answered there.
  await expect(row.locator("[data-ask-thread]").getByText("The one upstairs")).toBeVisible(LOADED);
  await expect(ask.getByRole("listitem", { name: "Please ask me back which printer to use" })).toHaveCount(1);
  await expect(row.locator("[data-ask-thread] .ask-answer")).toBeVisible(LOADED);
  const noScroll = await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);
  expect(noScroll).toBe(true);
  expect(problems).toEqual([]);
});

const AUTH = { Authorization: "Bearer e2e-token" };

/** A to-do on a business side of its own (made as setup makes one, named from the fixtures), and its page open. */
async function todoOnASide(page: Page, text: string): Promise<{ id: string; side: string }> {
  const fixture = (await (await page.request.get("__e2e/capture")).json()) as { business: string };
  const known = (await (await page.request.get("api/setup/business", { headers: AUTH })).json()) as { sides: { project: string; name: string }[] };
  let side = known.sides.find((s) => s.name === fixture.business)?.project;
  if (!side) {
    const made = await page.request.post("api/setup/business", { headers: AUTH, data: { name: fixture.business, kind: "business" } });
    expect(made.ok(), await made.text()).toBe(true);
    side = ((await made.json()) as { project: string }).project;
  }
  const me = ((await (await page.request.get("api/people", { headers: AUTH })).json()) as Array<{ id: string; is_pm: boolean }>).find((p) => p.is_pm)!.id;
  const added = await page.request.post("api/todos", { headers: AUTH, data: { text, owners: [me], project: side } });
  expect(added.ok(), await added.text()).toBe(true);
  const open = (await (await page.request.get("api/open-items", { headers: AUTH })).json()) as { actions: Array<{ id: string; text: string }> };
  return { id: open.actions.find((a) => a.text === text)!.id, side: fixture.business };
}

/** Sends one message with one file in the open conversation, and waits until the message is shown. */
async function sendWithFile(page: Page, message: string, file: string, words: string) {
  await page.getByLabel("Add a file or picture").setInputFiles({ name: file, mimeType: "text/plain", buffer: Buffer.from(words) });
  await expect(page.getByRole("list", { name: "Files and pictures to send with your message" })).toContainText(file);
  await page.getByRole("textbox", { name: /^Ask about/ }).or(page.getByRole("textbox").last()).fill(message);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByText(message).first()).toBeVisible({ timeout: 20_000 });
}

test("a discussion lists the file sent with a message, Inspect source opens it read-only, and closing it keeps what is staged", async ({ page }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  const stamp = Date.now() % 100_000;
  await openScreen(page);
  const todo = await todoOnASide(page, `Plan the fitting ${stamp}`);
  await openScreen(page, `records/action/${todo.id}`);
  await sendWithFile(page, `What does the note say ${stamp}?`, "route-note.txt", "A fictional route goes east.");
  const sources = page.getByRole("region", { name: "Sources in this discussion" });
  await expect(sources).toContainText("route-note.txt", { timeout: 20_000 });
  // Stage another file; opening a source must neither send it nor drop it.
  await page.getByLabel("Add a file or picture").setInputFiles({ name: "later-note.txt", mimeType: "text/plain", buffer: Buffer.from("later") });
  await sources.getByRole("button", { name: "Inspect source route-note.txt" }).click();
  const dialog = page.getByRole("dialog", { name: "Where it came from" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText("A fictional route goes east.")).toBeVisible();
  await expect(dialog.locator("textarea, input")).toHaveCount(0);
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(sources.getByRole("button", { name: "Inspect source route-note.txt" })).toBeFocused();
  await expect(page.getByRole("list", { name: "Files and pictures to send with your message" })).toContainText("later-note.txt");
  const noScroll = await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);
  expect(noScroll).toBe(true);
  expect(problems).toEqual([]);
});

test("a private discussion becomes work on one side from the confirmed words and the ticked original only, and stays open", async ({ page }) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  const stamp = Date.now() % 100_000;
  await openScreen(page);
  const todo = await todoOnASide(page, `Plan the review ${stamp}`);
  await openScreen(page, `records/action/${todo.id}`);
  await sendWithFile(page, `Book the review for Friday ${stamp}`, "review-note.txt", "A fictional review note.");
  await expect(page.getByRole("region", { name: "Sources in this discussion" })).toContainText("review-note.txt", { timeout: 20_000 });
  const turnsBefore = ((await (await page.request.get(`api/records/action/${todo.id}/conversation`, { headers: AUTH })).json()) as { turns: unknown[] }).turns.length;
  const side = page.getByLabel("Side for the work");
  if (await side.count()) await choose(side, { label: todo.side });
  await page.getByRole("button", { name: `Make this work on ${todo.side}` }).click();
  const step = page.getByRole("dialog", { name: `Make this work on ${todo.side}` });
  await expect(step).toBeVisible();
  // The words start as the person's own, and what stays private is said before anything is made.
  await expect(step.getByLabel("What the work is")).toHaveValue(`Book the review for Friday ${stamp}`, { timeout: 20_000 });
  await expect(step).toContainText("Stays private: every message and answer in this discussion");
  await step.getByRole("checkbox", { name: /review-note\.txt/ }).check();
  await step.getByRole("button", { name: "Make this work" }).click();
  await expect(step).toHaveCount(0);
  await expect(page.getByText(`Started work on ${todo.side}`)).toBeVisible();
  // The private discussion is still there, untouched.
  const turnsAfter = ((await (await page.request.get(`api/records/action/${todo.id}/conversation`, { headers: AUTH })).json()) as { turns: unknown[] }).turns.length;
  expect(turnsAfter).toBe(turnsBefore);
  expect(problems).toEqual([]);
});
