// "Paste it": a part the assistant couldn't read opens Hand in on the same project (the side of an ask is its top project), with a
// line saying which part, ready for the paste. The screen that shows the part asks; the shell that owns Hand in answers.
export type PasteIt = { project?: string | null; words: string };

const EVENT = "paste-it";

/** Ask for Hand in to open for the part written as `words`, on `project` when there is one. */
export function requestPasteIt(request: PasteIt): void {
  window.dispatchEvent(new CustomEvent<PasteIt>(EVENT, { detail: request }));
}

/** Listen for the request; returns what stops listening. */
export function onPasteIt(listener: (request: PasteIt) => void): () => void {
  const handler = (event: Event) => listener((event as CustomEvent<PasteIt>).detail);
  window.addEventListener(EVENT, handler);
  return () => window.removeEventListener(EVENT, handler);
}
