// What the person types as an answer is kept, in the real app: words that only put a question off hold it to their day, say that
// day and go back with Undo; a yes with a later step in it is the answer, never a put-off. Its own server, since it uses up the
// one open decision of the demo.
import { expect, type Response } from "@playwright/test";
import { openScreen, PAGE_LOAD } from "./open-screen";
import { test } from "./test";

const YES = "Yes, approve it. I'll follow up with the printer on Friday";

test("a yes that also names a later day is taken as the answer, and words that only put it off say until when", async ({ page }) => {
  test.setTimeout(120_000);
  // The form opens under the line where Today is one column, where these checks look for it.
  await page.setViewportSize({ width: 960, height: 900 });
  await openScreen(page, "today");
  const answers: Response[] = [];
  page.on("response", (r) => {
    if (r.request().method() === "POST" && /\/api\/questions\/[^/]+\/answer$/.test(r.url())) answers.push(r);
  });
  const line = page.locator('[data-queue-line="decision"]').first();
  const box = line.getByRole("textbox", { name: "Your answer" });
  const answer = async (words: string): Promise<Record<string, unknown>> => {
    if (!(await box.isVisible())) await line.getByRole("button", { name: "Answer", exact: true }).first().click();
    await box.fill(words);
    const before = answers.length;
    // A second press on one question a moment after the first is taken for a double press and ignored, so it is pressed until it goes.
    await expect(async () => {
      if (answers.length === before) await line.locator("form.answer-form").getByRole("button", { name: "Answer", exact: true }).click({ timeout: 2_000 });
      expect(answers.length).toBe(before + 1);
    }).toPass(PAGE_LOAD);
    return (await answers[before].json()) as Record<string, unknown>;
  };

  // Only a put-off: nothing is handed in, the screen says the day, and Undo brings the question back.
  const off = await answer("Follow up on Friday");
  expect(off).toMatchObject({ request: null, held_until: expect.any(String) });
  await expect(page.getByText(/^Kept for later, until /)).toBeVisible(PAGE_LOAD);
  await expect(page.getByText("Answered.")).toHaveCount(0);
  await expect(line).toHaveCount(0, PAGE_LOAD);
  await page.getByRole("button", { name: "Undo", exact: true }).first().click();
  await expect(line).toBeVisible(PAGE_LOAD);

  // A yes and a later step: the answer, in the person's own words, handed to the assistant.
  const yes = await answer(YES);
  expect(yes.held_until ?? null).toBeNull();
  expect(yes.request).toEqual(expect.any(String));
  await expect(page.getByText(/^Answered\./)).toBeVisible(PAGE_LOAD);
  // What the assistant was handed holds the words whatever its run then does: one that settles nothing opens the question again.
  const read = async (path: string) => {
    const got = await page.request.get(path);
    expect(got.ok(), await got.text()).toBe(true);
    return (await got.json()) as { source: string; text: string };
  };
  const handed = await read(`api/changes/${String(yes.request)}`);
  expect((await read(`api/sources/${handed.source}`)).text).toContain(YES);
});
