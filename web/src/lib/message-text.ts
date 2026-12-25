// A message as a person reads it, from the words a service sent (design 7.20): every link's address, bare, in any bracket or
// wrapped over several lines, becomes a short "link to <its real domain>" in the place it stood. The words around it stay exactly as
// they were sent, and the result is plain text, never markup, so no address (and no tracking code in it) reaches the screen.

const ADDRESS = /https?:\/\/[^\s<>"')\]]*/gi;
/** What may continue an address: characters up to a space or the bracket that closes it. */
const RUN = /^[^\s<>"')\]]*/;
/** A continuation line shorter than this, with no bracket closing it, is a word of its own, not the rest of an address. */
const LONG_RUN = 20;

function hostOf(address: string): string | null {
  try {
    const parsed = new URL(address);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.host.replace(/^www\./, "") : null;
  } catch {
    return null;
  }
}

/** An address shorter than this is the message's own words, never cut by a service wrapping it. */
const WRAP_LENGTH = 70;
const CLOSERS: Record<string, string> = { "(": ")", "<": ">" };

function lineAt(text: string, at: number): string {
  const rest = text.slice(at + 1);
  const newline = rest.indexOf("\n");
  return (newline < 0 ? rest : rest.slice(0, newline)).replace(/\r$/, "");
}

/** The end of an address that ran to the end of its line. Lines under it join the address only when a `(` or `<` opened right
 * before it and unbroken runs lead to the matching closer, or when the address itself is wrap-length (a service wrapped it):
 * then the lines of one unbroken run each belong to it, up to the bracket that closes it. Anything else is the message's own words. */
function wrappedEnd(text: string, start: number, end: number): number {
  const closer = CLOSERS[text[start - 1] ?? ""];
  if (closer) {
    let at = end;
    while (text[at] === "\n") {
      const line = lineAt(text, at);
      let run = 0;
      while (run < line.length && !/\s/.test(line[run]) && line[run] !== closer) run++;
      if (!run || /^https?:\/\//i.test(line)) break;
      if (run < line.length) {
        if (line[run] === closer) return at + 1 + run;
        break;
      }
      at += 1 + run;
    }
  }
  if (end - start < WRAP_LENGTH) return end;
  let at = end;
  while (at < text.length && text[at] === "\n") {
    const line = lineAt(text, at);
    const run = RUN.exec(line)?.[0] ?? "";
    if (!run || /^\s/.test(line) || /^https?:\/\//i.test(line)) break;
    if (run.length < line.length) {
      // The run stopped at a closing bracket, which ends the address, or at a space, which means the line is words.
      if (/\s/.test(line[run.length])) break;
      return at + 1 + run.length;
    }
    if (run.length < LONG_RUN) break;
    at += 1 + run.length;
  }
  return at;
}

export function readableMessage(text: string, t: (key: string, vars?: Record<string, string>) => string): string {
  let out = "";
  let from = 0;
  ADDRESS.lastIndex = 0;
  for (let found = ADDRESS.exec(text); found; found = ADDRESS.exec(text)) {
    const first = found[0];
    const trailing = /[.,;:!?]+$/.exec(first)?.[0] ?? "";
    const whole = trailing ? found.index + first.length : wrappedEnd(text, found.index, found.index + first.length);
    const kept = trailing;
    const host = hostOf(trailing ? first.slice(0, -trailing.length) : first);
    out += text.slice(from, found.index) + (host ? t("handled.message.link", { domain: host }) : t("handled.message.link_unknown")) + kept;
    from = whole;
    ADDRESS.lastIndex = whole;
  }
  return out + text.slice(from);
}
