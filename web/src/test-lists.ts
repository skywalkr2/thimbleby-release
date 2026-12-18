// Opening and closing the app's list to pick from (ui/Select) in a test, shared by `selectOptions` (test-setup.ts) and
// `snapshotOf` (test-utils.tsx). The list is a button that opens a panel; on a busy machine the panel draws a moment after
// the click and goes a moment after a choice, and while it is there the rest of the page is hidden from the accessible
// tree. Each wait ends inside the test's own 5 seconds, so a list that never opens fails with its own message.
import { waitFor } from "@testing-library/react";
import type userEvent from "@testing-library/user-event";

type User = ReturnType<typeof userEvent.setup>;

const panelOf = (select: Element) => document.getElementById(select.getAttribute("aria-controls") ?? "");

/** Opens the list and returns its panel. It waits until the list can take a click (no other panel still hides the page, not
 * disabled), and clicks once more when the first click opened nothing, as a person would. */
export async function openList(user: User, select: Element): Promise<HTMLElement> {
  const open = panelOf(select);
  if (open && select.getAttribute("aria-expanded") === "true") return open;
  await waitFor(
    () => {
      if (select.closest("[aria-hidden=true], [inert]") || select.matches(":disabled, [aria-disabled=true]")) throw new Error("The list can't be opened yet.");
    },
    { timeout: 1000 },
  );
  if (select.getAttribute("aria-expanded") !== "true") await user.click(select);
  const opened = (message: string, timeout: number) =>
    waitFor(
      () => {
        const found = panelOf(select);
        if (!found) throw new Error(message);
        return found;
      },
      { timeout },
    );
  try {
    return await opened("The list did not open.", 1500);
  } catch {
    if (select.getAttribute("aria-expanded") !== "true") await user.click(select);
    return opened("The list did not open. A second click opened nothing either.", 1500);
  }
}

/** Waits until the list's panel has gone, so the test's next lookup finds the page. It does not wait for the page to be shown
 * again: a choice that opens a form or drawer ("Add a person…") leaves the page behind it hidden, rightly. */
export async function listClosed(select: Element, listId: string): Promise<void> {
  await waitFor(
    () => {
      if (!select.isConnected) return;
      if (select.getAttribute("aria-expanded") === "true" || document.getElementById(listId)) {
        throw new Error("The list did not close.");
      }
    },
    { timeout: 3000 },
  );
}
