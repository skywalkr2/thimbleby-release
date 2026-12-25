// "Hand something in" from any screen: a screen whose empty page says how things get there offers the button that starts it. The
// screen asks; the shell that owns Hand in answers, as it does for a pasted part (paste-it.ts).
const EVENT = "open-hand-in";

/** Ask for Hand in to open. */
export function requestHandIn(): void {
  window.dispatchEvent(new Event(EVENT));
}

/** Listen for the request; returns what stops listening. */
export function onHandInRequest(listener: () => void): () => void {
  window.addEventListener(EVENT, listener);
  return () => window.removeEventListener(EVENT, listener);
}
