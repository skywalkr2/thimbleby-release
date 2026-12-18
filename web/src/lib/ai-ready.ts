// Whether the assistant can work, in one place (design 6.16): every screen that says "no AI account" (Today's heading and empty
// state, its lines, the setup summary and guide, the hand-in form) reads the status's one answer through this, so none says
// "not set up" while another says "in use".
import { useQuery } from "@tanstack/react-query";
import { api, type S } from "./api";

/** `ready` an account is in use (a stale test, `needs_check`, still means it is set up); `failing` it is in use and its last check
 * failed; `none` no account of the person's is set up (a practice assistant counts as none). */
export type Readiness = "ready" | "needs_check" | "failing" | "none";

export function readinessOf(ai: Pick<S["AiState"], "state"> | undefined | null): Readiness | null {
  if (!ai) return null;
  switch (ai.state) {
    case "ok":
      return "ready";
    case "untested":
      return "needs_check";
    case "failing":
      return "failing";
    default:
      return "none";
  }
}

/** An account is set up, tested or not, working or not: the assistant has somewhere to send its work. */
export const hasAccount = (r: Readiness | null): boolean => r === "ready" || r === "needs_check" || r === "failing";

/** The status's answer, or null until it has loaded. */
export function useReadiness(): Readiness | null {
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  return readinessOf(status.data?.ai);
}
