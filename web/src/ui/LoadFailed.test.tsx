import "@testing-library/jest-dom/vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderApp } from "../test-utils";
import { LoadFailed } from "./LoadFailed";

test("a failed load says what failed, that nothing is lost and where to go if it keeps happening, with Try again beside the message", async () => {
  const retry = vi.fn();
  renderApp(<LoadFailed message="The files couldn't be loaded." onRetry={retry} />);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("The files couldn't be loaded.");
  expect(alert).toHaveTextContent("Nothing is lost. If it keeps happening after Try again, send feedback from the Help menu (?).");
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(retry).toHaveBeenCalledTimes(1);
  // The button follows the message at the start of the row, not at the far edge.
  expect(alert.querySelector("[class*=line]")).not.toBeNull();
});

test("where the screen has no menu (setup) the failure does not send the person to one", async () => {
  renderApp(<LoadFailed menu={false} message="The setup steps couldn't be loaded." onRetry={() => undefined} />);
  const alert = await screen.findByRole("alert");
  expect(alert).not.toHaveTextContent(/menu|feedback/);
  expect(alert).toHaveTextContent("Nothing is lost. Try again in a moment.");
});

test("every couldn't-load line says it one way, and every line that sends the person to feedback names the Help menu (S-1684)", async () => {
  const sheet = (await import("../wording/en.json")).default as Record<string, string>;
  const loadFailed = Object.entries(sheet).filter(([key, value]) => /(^|\.)load_failed$/.test(key) && /load/.test(value));
  expect(loadFailed.length).toBeGreaterThan(10);
  // One wording for the same failure: "X couldn't be loaded.", never "X didn't load." or "could not be loaded".
  for (const [key, value] of loadFailed) expect(`${key}: ${value}`).not.toMatch(/didn't load|could not be loaded/);
  // Feedback is in the Help menu (the "?" button), not the person's own menu.
  const toFeedback = Object.values(sheet).filter((value) => /send feedback from/.test(value));
  expect(toFeedback.length).toBeGreaterThanOrEqual(3);
  for (const value of toFeedback) expect(value).toMatch(/send feedback from the Help menu \(\?\)/);
});

test("a failed load links to the guide's section on what to do when something goes wrong (S-1851)", async () => {
  renderApp(<LoadFailed message="The files couldn't be loaded." onRetry={() => undefined} />);
  const link = within(await screen.findByRole("alert")).getByRole("link", { name: "What to do when something goes wrong" });
  expect(link.getAttribute("href")).toMatch(/#guide\/when-something-goes-wrong$/);
});
