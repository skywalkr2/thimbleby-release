// "Hand something in" from any screen: a screen whose empty page says how things get there offers the button that starts it. The
// screen asks; the shell that owns Hand in answers, as it does for a pasted part (paste-it.ts).
const EVENT = "open-hand-in";

/** What is being handed in about: a project the page that asks is about, and any files picked there. */
export type HandInAbout = { project: string; name: string; files?: File[] };

/** Ask for Hand in to open. */
export function requestHandIn(): void {
  window.dispatchEvent(new Event(EVENT));
}

/** Ask for Hand in to open on a project, with the files picked for it. */
export function requestHandInAbout(about: HandInAbout): void {
  window.dispatchEvent(new CustomEvent<HandInAbout>(EVENT, { detail: about }));
}

/** Listen for the request; returns what stops listening. */
export function onHandInRequest(listener: (about: HandInAbout | null) => void): () => void {
  const handler = (event: Event) => listener((event as CustomEvent<HandInAbout | null>).detail ?? null);
  window.addEventListener(EVENT, handler);
  return () => window.removeEventListener(EVENT, handler);
}
