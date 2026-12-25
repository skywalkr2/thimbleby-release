// A project's form is open while the project changes elsewhere (S-2275): saving sends only what the person changed, so the
// new day stays, and the save's Undo takes back the person's change alone. Names typed here are made-up ones.
import { expect } from "@playwright/test";
import { test } from "./test";

const LOADED = { timeout: 20_000 };
const AUTH = { Authorization: "Bearer e2e-token" };

test("a nickname saved from an open form leaves the day that changed meanwhile as it is now, and Undo takes back only the nickname", async ({ page, request }) => {
  const name = `Orchard survey ${Date.now()}`;
  const made = await request.post("api/projects", { headers: AUTH, data: { name, target: "2027-01-15" } });
  expect(made.ok(), await made.text()).toBeTruthy();
  const { id } = (await made.json()) as { id: string };
  const now = async () => {
    const all = (await (await request.get("api/projects", { headers: AUTH })).json()) as Array<{ id: string; target?: string | null; aliases?: string[] }>;
    const found = all.find((p) => p.id === id)!;
    return { target: found.target, aliases: found.aliases ?? [] };
  };

  await page.goto(`?token=e2e-token#records/project/${encodeURIComponent(id)}`);
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible(LOADED);
  await page.getByRole("button", { name: "Edit details", exact: true }).click();
  const form = page.getByRole("dialog", { name: "Edit project" });
  await expect(form.getByLabel("Other names")).toBeVisible(LOADED);

  // The day moves while the form is open: the assistant read it in a message, say, or another window saved it.
  const moved = await request.post(`api/projects/${encodeURIComponent(id)}`, { headers: AUTH, data: { target: "2027-02-02" } });
  expect(moved.ok(), await moved.text()).toBeTruthy();

  await form.getByLabel("Other names").fill("The Orchard");
  await form.getByRole("button", { name: "Save", exact: true }).click();
  await expect(form).toHaveCount(0, LOADED);
  await expect.poll(now, LOADED).toEqual({ target: "2027-02-02", aliases: ["The Orchard"] });

  await page.getByRole("button", { name: "Undo" }).first().click();
  await expect.poll(now, LOADED).toEqual({ target: "2027-02-02", aliases: [] });
});
