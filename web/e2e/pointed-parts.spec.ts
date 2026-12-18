// A question that points at a link nobody saved (design 6.25): the answer's row says which part couldn't be read, with the one
// plain reason and Paste it, and Paste it opens Hand in on the same side with a line naming the part. The server is the side
// filter's (`--sides`: a job and a business beside Personal); /__e2e/sides says what the sides are called.
import { expect } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { pickSide } from "./side-pick";

const LOADED = { timeout: 20_000 };

test("an Ask naming a link nobody saved says which part couldn't be read and Paste it opens Hand in on the same side", async ({ page, request }) => {
  const seeded = (await (await request.get("__e2e/sides")).json()) as { sides: Record<"job", { id: string; name: string }> };
  const side = seeded.sides.job;
  const link = `${"https://"}example.com/pages/never-saved`;
  await openScreen(page);
  await pickSide(page, side.name);
  const field = page.getByRole("banner").getByRole("searchbox");
  await field.click();
  await page.getByRole("list", { name: "Results" }).getByRole("button", { name: /^Ask / }).click();
  const ask = page.getByRole("dialog", { name: /^Ask / }).or(page.getByRole("complementary", { name: /^Ask / }));
  await expect(ask).toBeVisible(LOADED);
  await ask.getByLabel("Your question").fill(`Please judge ${link}`);
  await ask.getByRole("button", { name: "Ask", exact: true }).click();
  const row = ask.getByRole("listitem", { name: `Please judge ${link}` });
  // The part is named as the person wrote it, with one plain reason, as soon as the question is asked.
  const gap = row.locator("[data-pointed-parts]");
  await expect(gap.getByText(`“${link}”`)).toBeVisible(LOADED);
  await expect(gap.getByText("couldn't be read here")).toBeVisible();
  await gap.getByRole("button", { name: /Paste it/ }).click();
  // Hand in opens on the same side, with a line naming the part, the cursor in the box ready for the paste.
  const handIn = page.getByRole("dialog", { name: "Hand something in" });
  await expect(handIn).toBeVisible(LOADED);
  await expect(handIn.locator("[data-paste-explain]")).toContainText(link);
  await expect(handIn.getByLabel("Paste or type it here")).toBeFocused();
  // The place list shows the choice as its button's text: the side the question was asked on.
  await expect(handIn.locator("#handin-project")).toContainText(side.name);
});
