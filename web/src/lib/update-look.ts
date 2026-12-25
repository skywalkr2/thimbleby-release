// How the last look for a newer version of the app ended, in words: said in the window when the person asked for the look from
// the app's menu, and kept in Settings beside the version running.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { api, type S } from "./api";
import { whenText } from "./dates";
import { useToasts } from "./toasts";
import { useWords } from "./wording";

type T = (key: string, vars?: Record<string, string | number>) => string;

/** The event the app's window sends when a look asked for from the menu has ended ("failed": it couldn't be made at all). */
export const UPDATE_LOOKED = "thimbleby:update-looked";

/** The answer to a look just made: the version found, the newest already, or why there is nothing to offer. */
export function lookAnswer(look: S["UpdateLook"], t: T): string {
  const key = look.state === "failed" || !look.state ? (look.reason ?? "other") : look.state;
  return t(`update_look.${key}`, { app: t("app.name"), version: look.version ?? "", running: look.running });
}

/** The last look as one line for Settings: how it ended and when; none before the first look. */
export function lookLine(look: S["UpdateLook"], t: T): string | null {
  if (!look.at || !look.state) return null;
  const key = look.state === "found" || look.state === "newest" || look.state === "failed" ? look.state : "other";
  return t(`update_look.at.${key}`, { version: look.version ?? "", when: whenText(look.at) });
}

/** Answers every Check for a new version from the menu; a version found is on Today, so the page goes there. */
export function useUpdateLooked(openToday: () => void): void {
  const { push } = useToasts();
  const { t } = useWords();
  const client = useQueryClient();
  useEffect(() => {
    const failed = () => push({ message: t("update_look.other"), tone: "warn", key: UPDATE_LOOKED });
    const answer = async (event: Event) => {
      if ((event as CustomEvent<unknown>).detail === "failed") return failed();
      try {
        const look = await api.updateLook();
        void client.invalidateQueries({ queryKey: ["update-look"] });
        void client.invalidateQueries({ queryKey: ["today"] });
        if (look.state === "found") openToday();
        push({ message: lookAnswer(look, t), tone: look.state === "found" || look.state === "newest" ? "done" : "warn", key: UPDATE_LOOKED });
      } catch {
        failed();
      }
    };
    const listen = (event: Event) => void answer(event);
    window.addEventListener(UPDATE_LOOKED, listen);
    return () => window.removeEventListener(UPDATE_LOOKED, listen);
  });
}
