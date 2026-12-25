// Puts words into a box as a paste does. The box tells typed words from ones brought in by what the browser calls the change, and
// Playwright's own `fill` is named typing, so a test that hands in someone else's words says so here. The computer's clipboard is
// not touched: tests that run side by side share it. The real paste, by keyboard, is `faults-shell.spec.ts`'s (S-1461).
import type { Locator } from "@playwright/test";

export async function pasteIn(box: Locator, text: string): Promise<void> {
  await box.evaluate((field, words) => {
    const area = field as HTMLTextAreaElement;
    area.focus();
    // The browser's own setter, so the page's framework sees the value change as it does for a person.
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(area, words);
    area.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertFromPaste", data: null }));
  }, text);
}
