// A drawer or a dialog that scrolls may tell a refusal (a save that failed, a box that isn't filled in) at the end of what scrolls, out
// of sight of the button that was pressed. Whatever is told as an alert after the person pressed something inside is brought into view,
// for every form alike. An alert that comes while the person is typing moves nothing: the page never scrolls under a person's typing.
import { useEffect, type RefObject } from "react";

const ALERT = '[role="alert"]';

const alertIn = (record: MutationRecord): Element | null => {
  const within = record.target instanceof Element ? record.target : record.target.parentElement;
  const around = within?.closest(ALERT);
  if (around) return around;
  for (const node of record.addedNodes) {
    if (!(node instanceof Element)) continue;
    const found = node.matches(ALERT) ? node : node.querySelector(ALERT);
    if (found) return found;
  }
  return null;
};

export function useRefusalInView(frame: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const at = frame.current;
    if (!at) return;
    let pressed = false;
    const press = () => void (pressed = true);
    const typing = () => void (pressed = false);
    const watch = new MutationObserver((records) => {
      if (!pressed) return;
      const told = records.map(alertIn).find((el) => el !== null);
      // As it is once this change is drawn: "nearest" leaves one that already shows where it is.
      if (told) requestAnimationFrame(() => told.isConnected && told.scrollIntoView?.({ block: "nearest" }));
    });
    // A press of a button, or Enter in a field, which submits the form without one.
    at.addEventListener("click", press, true);
    at.addEventListener("submit", press, true);
    at.addEventListener("input", typing, true);
    watch.observe(at, { childList: true, subtree: true, characterData: true });
    return () => {
      at.removeEventListener("click", press, true);
      at.removeEventListener("submit", press, true);
      at.removeEventListener("input", typing, true);
      watch.disconnect();
    };
  }, [frame]);
}
