// A paste anywhere on a screen, outside every field, is shown before anything is handed in. One rule decides when the page
// takes a paste: nothing editable has the cursor. A paste into a field, a list, a date field, editable text, or anything
// inside an open dialog or drawer is left to the browser, so ordinary editing never changes. Mounted once, by the shell.
import { useEffect, useRef } from "react";

/** What was pasted: the words, and any files (a screenshot, a document). */
export type PastedThing = { text: string; files: File[] };

const EDITABLE = "input, textarea, select, [contenteditable]:not([contenteditable='false']), [role='textbox'], [role='combobox']";
const OPEN_PANEL = "[role='dialog'], [role='alertdialog'], dialog[open]";

/** True when the element is, or sits inside, something the person types or chooses in, or an open dialog or drawer. */
export function isEditableTarget(node: EventTarget | null): boolean {
  if (!(node instanceof Element)) return false;
  return node.closest(EDITABLE) !== null || node.closest(OPEN_PANEL) !== null;
}

/** The speaker named by a leading "Name:" line, for display only; the text itself is never changed. */
export function speakerOf(text: string): string | null {
  const first = text.split(/\r?\n/).find((line) => line.trim() !== "") ?? "";
  const match = /^\s*(\p{Lu}[\p{L}'’.-]*(?: \p{Lu}[\p{L}'’.-]*){0,3}):(?:\s|$)/u.exec(first);
  return match ? match[1] : null;
}

/** Takes a page-wide paste while `active`, when the cursor is in no field; calls `onPaste` with what was pasted. */
export function usePagePaste(onPaste: (pasted: PastedThing) => void, active = true): void {
  const latest = useRef(onPaste);
  latest.current = onPaste;
  useEffect(() => {
    if (!active) return;
    const listener = (event: ClipboardEvent) => {
      if (event.defaultPrevented) return;
      if (isEditableTarget(event.target) || isEditableTarget(document.activeElement)) return;
      const data = event.clipboardData;
      const text = (data?.getData("text/plain") ?? "").trim();
      const files = Array.from(data?.files ?? []);
      if (!text && files.length === 0) return;
      event.preventDefault();
      latest.current({ text, files });
    };
    document.addEventListener("paste", listener);
    return () => document.removeEventListener("paste", listener);
  }, [active]);
}
