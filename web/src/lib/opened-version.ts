// An editor saves against the version its person was looking at when they opened it, never the one a later read brought in: a change
// made somewhere else in between is then refused by the server and said, not written over. After a refusal the next save rests on what
// the screen shows by then, since the person has been told.
import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { ApiError } from "./api";
import { useWords } from "./wording";
import { refreshKinds } from "./write";

/** Whether a save was refused because the same thing changed since the version it rests on. */
export const changedSince = (err: unknown): boolean => err instanceof ApiError && err.status === 409 && err.needs === "look-again";

/** The words for a save refused because the thing changed since: "somewhere else" only when it was, and the person's own earlier save when it was that. */
export const staleWords = (err: unknown, base: "entry.edit.stale" | "in_place.changed" | "in_place.changed_box"): `${typeof base}${"" | "_own"}` =>
  err instanceof ApiError && err.own ? `${base}_own` : base;

export function useOpenedVersion(live: number, kind: string): {
  /** The version to send with a save. */
  version: number;
  /** The editor was opened: from now on it rests on what the screen shows at this moment. */
  open: () => void;
  /** A save worked and the editor stays open: from the next read on it rests on what was saved. */
  saved: () => void;
  /** A save was refused; true when it was because the record changed since, which is then read again. */
  refused: (err: unknown) => boolean;
  /** After a refusal, answers once the record has been read again (at once with none under way), so an editor that asks for a second
   * press offers it only when that press rests on what is saved now; pressed before, it would be refused a second time. */
  caughtUp: () => Promise<void>;
  /** For an act's `changed`: what to say when its save was refused so, or undefined for any other failure. */
  changed: (err: unknown) => string | undefined;
} {
  const client = useQueryClient();
  const { t } = useWords();
  const [opened, setOpened] = useState(live);
  // The version a save was refused on, until the screen shows a later one.
  const [behind, setBehind] = useState<number | null>(null);
  if (behind !== null && live !== behind) {
    setBehind(null);
    setOpened(live);
  }
  const reading = useRef<Promise<void> | null>(null);
  const refused = (err: unknown): boolean => {
    if (!changedSince(err)) return false;
    setBehind(opened);
    // A read that fails holds nothing up: the next press is then refused and said as this one was.
    reading.current = refreshKinds(client, [kind]).catch(() => undefined);
    return true;
  };
  return {
    version: opened,
    open: () => {
      setBehind(null);
      setOpened(live);
    },
    saved: () => setBehind(opened),
    refused,
    caughtUp: async () => {
      if (!reading.current) return;
      await reading.current;
      reading.current = null;
      // The screen draws what was read a turn after the read answers.
      await new Promise((drawn) => setTimeout(drawn));
    },
    changed: (err) => (refused(err) ? t(staleWords(err, "in_place.changed")) : undefined),
  };
}
