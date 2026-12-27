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

/** The names a message's header lines have, in the common mail languages: none of them is ever somebody's name. */
const FROM_WORDS = ["From", "Von", "De", "Da", "Van", "Från"];
const HEADER_WORDS = new Set(
  [
    ...FROM_WORDS,
    ...["Sent", "Date", "Received", "Gesendet", "Datum", "Envoyé", "Enviado", "Enviado el", "Enviada", "Enviada em", "Inviato", "Verzonden", "Data", "Skickat"],
    ...["To", "An", "À", "A", "Para", "Aan", "Till", "Cc", "Bcc", "Kopie", "Copie", "Con copia", "Cópia", "Kopia"],
    ...["Subject", "Re", "Fw", "Fwd", "Betreff", "Objet", "Asunto", "Oggetto", "Assunto", "Onderwerp", "Ämne"],
    ...["Reply-To", "Sender", "Importance", "Priority", "Attachments", "Labels", "Message-ID"],
  ].map((word) => word.toLowerCase()),
);
const FROM_LINE = new RegExp(`^(?:${FROM_WORDS.join("|")}):\\s*(.*)$`, "iu");
const FIELD = /^([\p{L}][\p{L}-]*(?: \p{L}+)?):/u;

/** Who a From line names: the name as written, or the address when it gives no name. */
function namedOn(value: string): string | null {
  const address = /<([^<>]*)>/.exec(value)?.[1] ?? "";
  const name = value.replace(/<[^<>]*>|\[mailto:[^\]]*\]/gi, " ").replace(/["\u201c\u201d]/g, "").replace(/\s+/g, " ").trim();
  return name || address.trim() || null;
}

/** Who a text says it is from, for display only; the text itself is never changed: the From line of the header lines it starts with
 * (`from`), or else the name of a leading "Name:" line, as a chat or notes write it. A header line's own name is never a speaker. */
export function speakerOf(text: string): { name: string; from: boolean } | null {
  const lines = text.split(/\r?\n/).map((line) => line.trim());
  const start = lines.findIndex((line) => line !== "");
  if (start < 0) return null;
  if (HEADER_WORDS.has(FIELD.exec(lines[start])?.[1].toLowerCase() ?? "")) {
    for (const line of lines.slice(start)) {
      if (!HEADER_WORDS.has(FIELD.exec(line)?.[1].toLowerCase() ?? "")) return null;
      const from = FROM_LINE.exec(line);
      const name = from ? namedOn(from[1]) : null;
      if (from) return name ? { name, from: true } : null;
    }
    return null;
  }
  const match = /^(\p{Lu}[\p{L}'’.-]*(?: \p{Lu}[\p{L}'’.-]*){0,3}):(?:\s|$)/u.exec(lines[start]);
  return match ? { name: match[1], from: false } : null;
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
