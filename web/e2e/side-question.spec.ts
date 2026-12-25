// A question on a to-do draws on its own side only (S-2420, design 6.32): with a job and a business beside Personal, both holding
// things about the same word, a question on the job's to-do is sent and answered with what the job holds, and nothing of the
// business. The server is one of its own, made as the capture journeys' is (`--capture`), with a stand-in AI: it answers with every
// line it was sent that holds the word, and /__e2e/sent-to-ai says all that was sent.
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const LOADED = { timeout: 20_000 };
const AUTH = { Authorization: "Bearer e2e-token" };

type Side = { id: string; name: string };

/** A side made as setup makes one; the one that is there on a second try. */
async function sideNamed(page: Page, name: string, kind: "job" | "business"): Promise<Side> {
  const known = (await (await page.request.get("api/setup/business", { headers: AUTH })).json()) as { sides: { project: string; name: string }[] };
  const there = known.sides.find((s) => s.name === name);
  if (there) return { id: there.project, name };
  const made = await page.request.post("api/setup/business", { headers: AUTH, data: { name, kind } });
  expect(made.ok(), await made.text()).toBe(true);
  return { id: ((await made.json()) as { project: string }).project, name };
}

/** A to-do of the person's own on a side; returns its id. */
async function todo(page: Page, text: string, project: string): Promise<string> {
  const people = (await (await page.request.get("api/people", { headers: AUTH })).json()) as Array<{ id: string; is_pm: boolean }>;
  const added = await page.request.post("api/todos", { headers: AUTH, data: { text, owners: [people.find((p) => p.is_pm)!.id], project } });
  expect(added.ok(), await added.text()).toBe(true);
  return ((await added.json()) as { action: string }).action;
}

test("a question on one side's to-do sends and answers nothing of the other side", async ({ page }) => {
  const job = await sideNamed(page, "Quarry Lane Doors", "job");
  const business = await sideNamed(page, "Lantern Paints", "business");
  const stamp = Date.now() % 100_000;
  const asked = `Order the varnish for the doors ${stamp}`;
  const mine = `Return the spare varnish tins ${stamp}`;
  const theirs = `Pay the varnish bill of the east store ${stamp}`;
  const letter = `The east store doubles its varnish price in May ${stamp}.`;
  const id = await todo(page, asked, job.id);
  const done = await todo(page, mine, job.id);
  await todo(page, theirs, business.id);
  // The other side holds something handed in as well, and the job's second to-do is finished, which the answer has to say.
  const handed = await page.request.post("api/handin", { headers: AUTH, data: { pasted: letter, project: business.id } });
  expect(handed.ok(), await handed.text()).toBe(true);
  const closed = await page.request.post(`api/actions/${done}/status`, { headers: AUTH, data: { status: "done" } });
  expect(closed.ok(), await closed.text()).toBe(true);

  await openScreen(page, `records/action/${id}`);
  const conversation = page.locator("main [data-conversation]").first();
  await conversation.getByRole("textbox").last().fill("What varnish do we have?");
  await conversation.getByRole("button", { name: "Send", exact: true }).click();

  // The answer names what the job holds, and that it is done.
  await expect(conversation.getByText(mine).first()).toBeVisible(LOADED);
  const { sent } = (await (await page.request.get("__e2e/sent-to-ai")).json()) as { sent: string[] };
  const all = sent.filter((each) => each.includes(asked)).join("\n");
  expect(all).toContain(mine);
  expect(all).toMatch(new RegExp(`done on [^\\n]*${mine}`));
  for (const other of [theirs, letter, business.name]) {
    expect(all, `sent: "${other}"`).not.toContain(other);
    await expect(conversation.getByText(other), `answered: "${other}"`).toHaveCount(0);
  }
});
