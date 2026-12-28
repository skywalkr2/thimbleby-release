import type { Page } from "@playwright/test";
import { expect, test } from "./test";
import { openScreen } from "./open-screen";

// What the person types after pressing Hand in is still there when the answer comes (S-2886), in the browser: the answer is held back, and
// made up, so nothing is really handed in on the demo the other specs share.
const PATH = "**/api/handin/sheet";

async function begin(page: Page) {
  let release!: () => void;
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route(PATH, async (route) => {
    await held;
    await route.fulfill({ json: { request: null, source: null, files: [], pointed: null } });
  });
  await openScreen(page, "today");
  const opener = page.getByRole("button", { name: "Hand something in" }).first();
  await opener.press("Enter");
  const panel = page.getByRole("dialog", { name: "Hand something in" });
  const box = panel.locator("#handin-box");
  await box.pressSequentially("Draft one");
  const send = panel.getByRole("button", { name: "Hand in", exact: true });
  await expect(send).toBeEnabled();
  const pressed = page.waitForRequest(PATH);
  await send.press("Enter");
  await pressed;
  return { opener, panel, box, send, release };
}

test("words typed in the open sheet stay when the answer comes, with the cursor where it was", async ({ page }) => {
  const { box, send, panel, release } = await begin(page);
  await expect(send).toBeDisabled();
  await expect(box).toBeFocused();
  await box.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(el.value.length, el.value.length));
  await page.keyboard.type(" plus correction");
  release();
  await expect(panel.locator("[data-handin-left]")).toBeVisible();
  await expect(box).toHaveValue("plus correction");
  await expect(box).toBeFocused();
  await expect(send).toBeEnabled();
});

test("so do words typed after it was closed and opened again, at 320 pixels, closed once more", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  const { opener, box, panel, release } = await begin(page);
  await page.keyboard.press("Escape");
  await expect(panel).toHaveCount(0);
  await opener.press("Enter");
  await expect(box).toHaveValue("Draft one");
  await box.evaluate((el: HTMLTextAreaElement) => el.setSelectionRange(el.value.length, el.value.length));
  await page.keyboard.type(" plus correction");
  await page.keyboard.press("Escape");
  await expect(panel).toHaveCount(0);
  release();
  await expect(page.getByText(/What you added after you pressed is kept\./)).toBeVisible();
  await opener.press("Enter");
  await expect(box).toHaveValue("plus correction");
  await expect(panel.locator("[data-handin-left]")).toBeVisible();
  expect(await panel.evaluate((p) => p.scrollWidth - p.clientWidth)).toBeLessThanOrEqual(0);
});
