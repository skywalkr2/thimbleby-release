// A refusal from the server in plain words: its own text when it gave one, otherwise a general message.
import { ApiError, MAY_STILL_FINISH } from "./api";

type T = (key: string, vars?: Record<string, string | number>) => string;

const REFUSALS = new Set([400, 409, 413, 422]);

/** Setup has no menu to send feedback from (the app marks the page while it shows), so its general message leaves that out. */
const inSetup = () => typeof document !== "undefined" && document.documentElement.hasAttribute("data-setup");

export function problemText(err: unknown, t: T): string {
  if (err instanceof ApiError) {
    if (err.status === 401) return t("error.signed_out");
    if (err.needs === MAY_STILL_FINISH) return t("error.may_still_finish");
    if (REFUSALS.has(err.status) && err.detail) return err.detail;
    return err.detail ? t("error.failed", { detail: err.detail }).trim() : t(inSetup() ? "error.failed_setup" : "error.failed_plain");
  }
  return t(inSetup() ? "error.failed_setup" : "error.failed_plain");
}

/** The same for a toast or a line about something the person just did: it says that it didn't work, then the reason; one whose answer didn't
 * come in time may still finish, so it is never said to have failed. */
export function failedText(err: unknown, t: T): string {
  if (err instanceof ApiError && (err.status === 401 || err.needs === MAY_STILL_FINISH)) return problemText(err, t);
  return t("error.failed", { detail: err instanceof ApiError ? err.detail : "" }).trim();
}
