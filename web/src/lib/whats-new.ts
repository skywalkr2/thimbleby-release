// What's new (design 7.0, S-3233): Today's line about an update asks for the page, and the shell that owns the page opens it. Here
// too is when the page may open by itself: only while nothing else is open, asked of the person or under way.
const EVENT = "whats-new";

/** Ask for the page to open. */
export function requestWhatsNew(): void {
  window.dispatchEvent(new Event(EVENT));
}

/** Listen for the request; returns what stops listening. */
export function onWhatsNewRequest(listener: () => void): () => void {
  window.addEventListener(EVENT, listener);
  return () => window.removeEventListener(EVENT, listener);
}

/** What a person types words into. */
const WORDS = 'textarea, input:not([type]), input:is([type="text"], [type="search"], [type="email"], [type="url"]), [contenteditable="true"]';

/** Whether the person is writing something (an answer, a to-do): the cursor is in a field for words, or one on the screen holds some. */
export function writing(root: ParentNode = document): boolean {
  if (document.activeElement?.matches(WORDS)) return true;
  return Array.from(root.querySelectorAll<HTMLElement>(WORDS)).some((field) => (field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement ? field.value : (field.textContent ?? "")).trim() !== "");
}

/** Whether a dialog, a drawer, a menu or a list to pick from is open over the page. */
export const somethingOpen = (): boolean => !!document.querySelector('[data-modal-open], [role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]');
