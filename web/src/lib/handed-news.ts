// What the person just handed in and the assistant is reading: once it is read, the same message says what came of it
// (`components/HandedNews.tsx`). Kept for as long as the page is open; afterwards the row in What the assistant did has it.
import { useSyncExternalStore } from "react";

let following: readonly string[] = [];
const listeners = new Set<() => void>();
const set = (next: readonly string[]) => {
  following = next;
  listeners.forEach((told) => told());
};

/** The key both messages share, so what came of it takes the place of "is on it" when that still shows. */
export const handedKey = (request: string): string => `handed:${request}`;

export const followHanded = (request: string): void => {
  if (!following.includes(request)) set([...following, request]);
};

export const doneFollowing = (request: string): void => set(following.filter((one) => one !== request));

export function useHandedFollowed(): readonly string[] {
  return useSyncExternalStore(
    (told) => {
      listeners.add(told);
      return () => listeners.delete(told);
    },
    () => following,
  );
}
