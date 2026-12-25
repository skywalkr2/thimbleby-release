// A screen opens Ask with words already in the box (design 6.32): nothing is sent or drafted until the person presses send there.
// The screen that offers the fix asks; the shell that owns Ask answers.
const EVENT = "ask-with-words";

/** Ask for Ask to open with `question` written in its box. */
export function requestAsk(question: string): void {
  window.dispatchEvent(new CustomEvent<string>(EVENT, { detail: question }));
}

/** Listen for the request; returns what stops listening. */
export function onAskRequest(listener: (question: string) => void): () => void {
  const handler = (event: Event) => listener((event as CustomEvent<string>).detail);
  window.addEventListener(EVENT, handler);
  return () => window.removeEventListener(EVENT, handler);
}
