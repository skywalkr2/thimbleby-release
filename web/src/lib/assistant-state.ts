// Where the assistant stands, for the words that say what connecting mail changes (design 6.32): "active" once an AI account
// works and the go was given, "waiting" when one works but isn't turned on yet, "skipped" when the person left the AI step
// out, and "removed" when no account is left to do the work. Connecting and turning on are separate choices.
import { useQuery } from "@tanstack/react-query";
import { api, type S } from "./api";

export type AssistantState = "active" | "waiting" | "skipped" | "removed";

/** The assistant's state from the setup view; null until it is known. */
export function assistantStateOf(setup: Pick<S["SetupView"], "steps" | "first_go_given"> | undefined): AssistantState | null {
  if (!setup) return null;
  const ai = setup.steps.find((s) => s.id === "ai");
  if (ai?.done) return setup.first_go_given ? "active" : "waiting";
  return ai?.skipped ? "skipped" : "removed";
}

export function useAssistantState(): AssistantState | null {
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  return assistantStateOf(setup.data);
}

/** The wording key of the screening sentence under the mail step's set-aside choice, for each state. */
export function screeningHintKey(state: AssistantState | null): string {
  return state === "skipped" || state === "removed" ? "walkthrough.mail.sorting_hint.off" : state === "waiting" ? "walkthrough.mail.sorting_hint.waiting" : "walkthrough.mail.sorting_hint";
}
