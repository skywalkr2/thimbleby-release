// Copy (design 7.5): the one place the app puts text on the clipboard. A message goes as its formatted version and its plain
// text together, so mail and documents paste the formatting and chat pastes clean text; the formatted version is made from
// the very text on screen and escapes every piece of it, so what is pasted is what was shown. "Copy as plain text" puts the
// plain text alone. A browser with no rich clipboard gets the plain text, and a refusal is told to the caller, which selects
// the text for a copy by hand.
//
// A copy that must first be checked against the server is given its text as a promise, and the clipboard write starts at once,
// inside the click: a browser that allows a clipboard write only during the click itself (WebKit, the Mac app's window) refuses
// one made after a network read. The write waits for the text; a check that says no resolves it to null and nothing is copied.

/** What reached the clipboard: formatted and plain together, the plain text alone, nothing because the browser refused, or
 * nothing because the caller's check withdrew the text. */
export type CopyResult = "formatted" | "plain" | "blocked" | "withdrawn";

/** Text to copy: given now, or on its way from a check that resolves it to null when nothing may be copied. A check that fails
 * (rejects) copies nothing, and its error reaches the caller. */
export type ToCopy = string | Promise<string | null>;

/** Text made safe to sit inside HTML: every character that could start a tag or end an attribute is written as an entity. */
export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

const ADDRESS = /https?:\/\/[^\s<>"']+/gi;
/** What may trail an address in running text without belonging to it. */
const TRAILING = /[.,;:!?)\]]+$/;

/** One line, escaped, with each web address a link. The address and the words of a link are both escaped; an address with
 * another scheme is plain text. */
function line(text: string): string {
  let out = "";
  let at = 0;
  for (const found of text.matchAll(ADDRESS)) {
    const start = found.index ?? 0;
    const trail = TRAILING.exec(found[0])?.[0] ?? "";
    const address = found[0].slice(0, found[0].length - trail.length);
    out += escapeHtml(text.slice(at, start));
    out += `<a href="${escapeHtml(address)}">${escapeHtml(address)}</a>${escapeHtml(trail)}`;
    at = start + found[0].length;
  }
  return out + escapeHtml(text.slice(at));
}

/** A message as HTML for mail and documents: a paragraph for each run of lines, a line break inside one, web addresses as
 * links. Nothing but those few tags is ever written; every piece of the text is escaped. */
export function messageHtml(text: string): string {
  return text
    .replace(/\r\n?/g, "\n")
    .split(/\n{2,}/)
    .map((paragraph) => paragraph.replace(/^\n+|\n+$/g, ""))
    .filter((paragraph) => paragraph.trim() !== "")
    .map((paragraph) => `<p>${paragraph.split("\n").map(line).join("<br>")}</p>`)
    .join("");
}

async function writeText(text: string): Promise<CopyResult> {
  try {
    await navigator.clipboard.writeText(text);
    return "plain";
  } catch {
    return "blocked";
  }
}

const WITHDRAWN = Symbol("withdrawn");

/** The text once its check is in: WITHDRAWN when the check said no. */
async function settled(text: Promise<string | null>): Promise<string | typeof WITHDRAWN> {
  const value = await text;
  return value === null ? WITHDRAWN : value;
}

/** Put text that is still on its way on the clipboard. The write is started before anything is awaited, so it belongs to the
 * click; each kind is a promise the browser waits for. A browser that cannot wait for it, or refuses, gets the plain text once
 * the text is in. */
async function copyPending(text: Promise<string | null>, html?: (text: string) => string): Promise<CopyResult> {
  const ready = settled(text);
  // The kinds below reject on a withdrawn or failed check, which ends the write: nothing reaches the clipboard.
  const kind = (make: (text: string) => string, type: string) => {
    const blob = ready.then((value) => {
      if (value === WITHDRAWN) throw new Error("withdrawn");
      return new Blob([make(value)], { type });
    });
    // The write reports the refusal; this one is not left unheard where the browser never takes the item.
    blob.catch(() => undefined);
    return blob;
  };
  let wrote: Promise<void> | null = null;
  if (typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
    const kinds: Record<string, Promise<Blob>> = { "text/plain": kind((value) => value, "text/plain") };
    if (html) kinds["text/html"] = kind(html, "text/html");
    try {
      wrote = navigator.clipboard.write([new ClipboardItem(kinds)]);
    } catch {
      wrote = null;
    }
  }
  if (wrote) {
    try {
      await wrote;
      return html ? "formatted" : "plain";
    } catch {
      // Refused, or the check said no: the check's answer decides which.
    }
  }
  const value = await ready;
  if (value === WITHDRAWN) return "withdrawn";
  return writeText(value);
}

/** Put `html` and `text` on the clipboard together, as one item with both kinds, so the place pasted into takes what it
 * understands. Falls back to the plain text when the browser cannot hold both or refuses to. */
export async function copyBoth(text: ToCopy, html: string | ((text: string) => string)): Promise<CopyResult> {
  if (typeof text !== "string") return copyPending(text, typeof html === "string" ? () => html : html);
  if (typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
    try {
      await navigator.clipboard.write([
        new ClipboardItem({
          "text/html": new Blob([typeof html === "string" ? html : html(text)], { type: "text/html" }),
          "text/plain": new Blob([text], { type: "text/plain" }),
        }),
      ]);
      return "formatted";
    } catch {
      // The browser refused the rich copy: the plain text still goes.
    }
  }
  return writeText(text);
}

/** Copy a message: formatted and plain together. */
export function copyMessage(text: ToCopy): Promise<CopyResult> {
  return copyBoth(text, messageHtml);
}

/** Copy as plain text: only the text, wherever it is pasted. Also what a secret or a command line is copied with. */
export function copyPlain(text: ToCopy): Promise<CopyResult> {
  return typeof text === "string" ? writeText(text) : copyPending(text);
}
