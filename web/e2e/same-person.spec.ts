// One entry for each person (S-1775, design 6.11), the person's way: adding someone who is in the list already is said, with
// "That's them" and "Someone else with the same name"; two entries are made one from a person's page, after reading what moves;
// the to-dos of both are together on the page that opens; and one Undo gives both back. Then the assistant's own question: two
// entries with one address are asked about on Today, and No is kept. The server is a workspace with only Personal.
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
const AUTH = { Authorization: "Bearer e2e-token" };
const NAME = "Wren Aldous";
const SHORT = "W. Aldous";

test.describe.configure({ mode: "serial" });

const wider = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

async function clean(page: Page) {
  expect(await wider(page)).toBeLessThanOrEqual(0);
  const seen = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
  expect(seen.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
}

async function add(page: Page, full_name: string, email: string, todo?: string): Promise<string> {
  const made = await page.request.post("api/people", { headers: AUTH, data: { full_name, aliases: [], how_to_reach: { email: [email] } } });
  expect(made.ok(), await made.text()).toBe(true);
  const { id } = await made.json();
  if (todo) {
    const added = await page.request.post("api/todos", { headers: AUTH, data: { text: todo, owners: [id] } });
    expect(added.ok(), await added.text()).toBe(true);
  }
  return id;
}

const named = async (page: Page, name: string) => ((await (await page.request.get("api/people", { headers: AUTH })).json()) as Array<{ id: string; name: string; how_to_reach: Record<string, string[]> }>).filter((p) => p.name === name);

for (const width of [1280, 390]) {
  test(`someone who is on file is said before they are added, and two entries become one from a page, with Undo, at ${width}px`, async ({ page }, info) => {
    test.setTimeout(120_000);
    await page.setViewportSize({ width, height: 900 });
    // Each attempt joins people of its own: a re-run shares the server with the attempt before it.
    const last = (family: string) => `${family}${info.retry ? "ton" : ""}`;
    const [name, short] = width === 1280 ? [last(NAME), last(SHORT)] : [last("Tamsin Orrell"), last("T. Orrell")];
    const slug = `${name.split(" ")[0].toLowerCase()}${info.retry || ""}`;
    const [form, room] = [`Send ${name} the form`, `Ask ${name} for the room`];
    await add(page, name, `${slug}@quarryfold.example.com`, form);
    const second = await add(page, short, `${slug}@home.example.com`, room);

    // Adding them again: the form says who is saved, and nobody is added.
    await page.goto("?token=e2e-token#records/people");
    await page.getByRole("button", { name: "Add a person" }).first().click();
    const form1 = page.getByRole("dialog", { name: "Add a person" });
    await form1.getByLabel("Full name").fill(name.toLowerCase());
    await expect(form1.getByText(/ is saved already\. Is that them\?$/)).toContainText(name, LOADED);
    await expect(form1.getByRole("button", { name: "Add a person" })).toBeDisabled();
    await clean(page);
    await page.screenshot({ path: info.outputPath(`on-file-${width}.png`) });
    await form1.getByRole("button", { name: "That's them" }).click();
    await expect(page.getByText(`You had all of that about ${name} already. Nothing changed.`)).toBeVisible(LOADED);
    expect(await named(page, name)).toHaveLength(1);

    // From the second entry's page: pick the other, read what moves, press once.
    await page.goto(`?token=e2e-token#records/person/${second}`);
    await expect(page.getByRole("heading", { name: short, level: 1 })).toBeVisible(LOADED);
    await page.getByRole("button", { name: /^More/ }).first().click();
    await page.getByRole("menuitem", { name: "Same person as …" }).click();
    const dialog = page.getByRole("dialog", { name: `Who is the same person as ${short}?` });
    await dialog.getByLabel("Their other entry").click();
    await page.getByRole("option", { name: new RegExp(`^${name}`) }).click();
    await expect(dialog.locator("[data-same-moves]")).toHaveText(`What moves to ${name}: 1 to-do and 1 way to reach them.`, LOADED);
    await clean(page);
    await page.screenshot({ path: info.outputPath(`join-${width}.png`) });
    await dialog.getByRole("button", { name: "Make one entry" }).click();
    await expect(page.getByText(`${name} has one entry now`)).toBeVisible(LOADED);

    // The page of the entry that stands opens, with the to-dos of both.
    await expect(page.getByRole("heading", { name, level: 1 })).toBeVisible(LOADED);
    await page.getByRole("button", { name: /^2 things open with / }).click();
    await expect(page.getByRole("main").getByText(form).first()).toBeVisible(LOADED);
    await expect(page.getByRole("main").getByText(room).first()).toBeVisible(LOADED);
    await clean(page);
    await page.screenshot({ path: info.outputPath(`joined-${width}.png`) });
    expect(await named(page, short)).toHaveLength(0);
    expect((await named(page, name))[0].how_to_reach.email).toHaveLength(2);

    // One Undo gives both back.
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(page.getByRole("main").getByText(room)).toHaveCount(0, LOADED);
    await expect(page.getByRole("main").getByText(form).first()).toBeVisible();
    expect(await named(page, short)).toHaveLength(1);
    expect((await named(page, name))[0].how_to_reach.email).toHaveLength(1);
  });
}

test("two entries that look like one person are asked about on Today, and No is kept", async ({ page }, info) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 1280, height: 900 });
  await add(page, "Idris Venn", "idris@quarryfold.example.com");
  const made = await page.request.post("api/people", { headers: AUTH, data: { full_name: "Reception desk", aliases: [], how_to_reach: { email: ["idris.venn@quarryfold.example.com"] } } });
  expect(made.ok(), await made.text()).toBe(true);
  await page.goto("?token=e2e-token");
  const line = page.locator('[data-queue-line="same_person"]');
  await expect(line).toHaveCount(1, LOADED);
  await expect(line).toContainText("the same person?");
  await line.getByRole("button", { name: "Answer", exact: true }).click();
  await expect(page.getByText("The name of one is in an address of the other: idris.venn@quarryfold.example.com.")).toBeVisible(LOADED);
  await clean(page);
  await page.screenshot({ path: info.outputPath("question.png") });
  await page.getByRole("button", { name: "No, two people" }).click();
  await expect(line).toHaveCount(0, LOADED);
  await page.reload();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible(LOADED);
  await expect(line).toHaveCount(0);
  expect(((await (await page.request.get("api/same-person", { headers: AUTH })).json()) as { questions: unknown[] }).questions).toEqual([]);
});
