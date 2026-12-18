// Read now on a source whose read is already under way (S-0333): the toast says a read is under way, not the previous read's
// time as if it were this press's, and when the list shows that read ended, a second toast says what it found. The project is
// `layout`. The server's own answer to a press during a read is proven in tests/test_watch.py; here the answer is given as
// that route gives it, and the end of the other read is a real read of the same source.
import { expect, type Route } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";

const LOADED = { timeout: 20_000 };
const AUTH = { Authorization: "Bearer e2e-token" };

interface WatchSource {
  id: string;
  label: string;
  enabled: boolean;
  read_at: string | null;
  connector: string;
}

test("Read now during a read says it is under way, then says what that read found when the list shows it ended", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  const listed = (await (await page.request.get("api/watch", { headers: AUTH })).json()) as WatchSource[];
  const source = listed.find((s) => s.enabled && s.connector !== "mailbox");
  expect(source, "the workspace has an enabled source to read").toBeDefined();
  const { id, label } = source!;
  await openScreen(page, "settings/connections");
  // The press is answered as the server answers one made while its own read of the source runs: nothing read, the source as it stands.
  let pressed = 0;
  await page.route(`**/api/watch/${id}/read`, async (route: Route) => {
    pressed += 1;
    const now = (await (await page.request.get("api/watch", { headers: AUTH })).json()) as WatchSource[];
    await route.fulfill({ json: { ...now.find((s) => s.id === id), reading_now: true } });
  });
  await page.getByRole("button", { name: `More actions for ${label}` }).first().click();
  await page.getByRole("menuitem", { name: "Read now", exact: true }).click();
  await expect(page.getByText(`${label} is already being read.`)).toBeVisible(LOADED);
  expect(pressed).toBe(1);
  // The previous read's time is not given as this press's result.
  await expect(page.getByText(new RegExp(`^${label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}: `))).toHaveCount(0);
  // The other read ends (here: a real read of the source); the list shows a later read and the result is said.
  await page.unroute(`**/api/watch/${id}/read`);
  const done = await page.request.post(`api/watch/${id}/read`, { headers: AUTH });
  expect(done.ok()).toBe(true);
  await expect(page.getByText(new RegExp(`^${label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}: `))).toBeVisible(LOADED);
});
