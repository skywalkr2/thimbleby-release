// The browser's Back closes what is open on top of a screen (a drawer, a pane, a sheet) and leaves the screen as it was. Opening adds
// one history entry that Back takes off; closing any other way takes the entry off again. Several open at once close from the top:
// each Back closes one.
import { useEffect, useRef } from "react";

interface Entry {
  id: number;
  close: () => boolean | void;
  /** The address the entry was added at. */
  url: string;
  /** The address of the screen the person moved to through a link while this was open, or null while they have not. */
  moved: string | null;
}
const stack: Entry[] = [];
let next = 0;
/** Set while an entry is being taken off by closing, so the pop it causes closes nothing else. */
let quiet = false;

/** Silences the entries for the one pop that the caller's own history call is about to cause. The guard is lifted just after that pop
 * has reached every listener (one opened in the meantime included), or after a moment when it never comes. */
function holdQuiet(): void {
  quiet = true;
  const lift = () => {
    window.removeEventListener("popstate", lift);
    window.clearTimeout(timer);
    window.setTimeout(() => {
      quiet = false;
    }, 0);
  };
  const timer = window.setTimeout(lift, 500);
  window.addEventListener("popstate", lift);
}

/** Takes our own entry off, closing nothing else. The browser steps back a moment later, and a page the person opens in that moment would
 * be where it steps back from: they would land on the screen they just left. So the page they asked for is opened again once the
 * browser is done, in the place of our entry when that is where the browser stopped. */
function takeOff({ id, url }: Entry): void {
  let asked: string | null = null;
  quiet = true;
  const done = () => {
    window.removeEventListener("popstate", onPop);
    window.clearTimeout(timer);
    window.setTimeout(() => {
      quiet = false;
      if (asked === null || window.location.hash === asked) return;
      if ((window.history.state as { backCloses?: number } | null)?.backCloses === id) window.location.replace(asked);
      else window.location.hash = asked;
    }, 0);
  };
  const onPop = () => {
    // The person's move comes first; our step back, which lands where the entry was added, is still to come. The last move counts.
    if (window.location.href !== url) asked = window.location.hash;
    else done();
  };
  const timer = window.setTimeout(done, 500);
  window.addEventListener("popstate", onPop);
  window.history.back();
}

/** Adds a history entry that the browser's Back takes off; `close` runs then and returns false to keep it (the entry is put back).
 * Returns the release, which takes the entry off again when it was closed some other way. */
function register(close: () => boolean | void): () => void {
  const entry: Entry = { id: ++next, close, url: window.location.href, moved: null };
  let own = true;
  stack.push(entry);
  window.history.pushState({ backCloses: entry.id }, "");
  const onPop = () => {
    if (quiet) return;
    if (stack[stack.length - 1] !== entry) return;
    const here = window.location.href;
    if ((window.history.state as { backCloses?: number } | null)?.backCloses === entry.id) {
      // Back lands on our entry. With no move made, this is a pop that is not Back (a late pop of an earlier close). After a move
      // it is Back from a screen reached through a link while this was open: close, and let the entry stand for that screen, so a
      // second Back goes to the screen before.
      const to = entry.moved;
      if (to === null) return;
      if (entry.close() === false) {
        holdQuiet();
        window.history.forward();
        return;
      }
      own = false;
      stack.pop();
      window.history.replaceState(null, "", to);
      return;
    }
    if (here !== entry.url) {
      // A link to another address (a menu entry) is a move, not Back: everything open stays open, and Back closes it afterwards.
      for (const open of stack) open.moved = here;
      return;
    }
    if (entry.close() === false) {
      window.history.pushState({ backCloses: entry.id }, "");
      return;
    }
    own = false;
    stack.pop();
  };
  window.addEventListener("popstate", onPop);
  return () => {
    window.removeEventListener("popstate", onPop);
    const at = stack.indexOf(entry);
    if (at >= 0) stack.splice(at, 1);
    if (own && (window.history.state as { backCloses?: number } | null)?.backCloses === entry.id) {
      takeOff(entry);
    }
  };
}

/** `onClose` returns false to keep it open (a drawer with unsaved text asks first): the entry Back took off is put back. */
export function useBackCloses(active: boolean, onClose: () => boolean | void): void {
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    if (!active) return;
    return register(() => closeRef.current());
  }, [active]);
}

/** A change a person made by following an offer (taking another side to see a target) that the browser's Back takes back. The
 * returned function drops the entry when the change is undone some other way. */
export function backUndoes(undo: () => void): () => void {
  return register(() => {
    undo();
  });
}
