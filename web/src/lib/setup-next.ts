// Where first-run setup stands, for every place on Today that says it: the step to do next, and how many of the counted
// steps are done. One answer (`GET /api/setup`), so the setup line, Today's heading and its empty state never disagree.
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
import { settingsView, type View } from "./views";
import { useWords } from "./wording";

export interface NextSetupStep {
  /** The step's id, which opens the setup guide at it. */
  id: string;
  /** The step in the person's words. */
  label: string;
  done: number;
  total: number;
}

export interface SetupStep {
  id: string;
  label: string;
  /** What the step gives, in a sentence. */
  why: string;
}

/** The counted steps still to do, in setup's own order: neither done nor left out. Empty once setup is finished and until the answer has loaded. */
export function useSetupSteps(): SetupStep[] {
  const { t, has } = useWords();
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  return (setup.data?.steps ?? [])
    .filter((s) => s.counted && !s.done && !s.skipped)
    .map((s) => ({
      id: s.id,
      label: s.label || (has(`setup_step.${s.id}`) ? t(`setup_step.${s.id}`) : s.id),
      why: s.explanation || (has(`setup_step.${s.id}.explanation`) ? t(`setup_step.${s.id}.explanation`) : ""),
    }));
}

/** Whether setup is known to have a counted step left. Every way back to setup (the Help menu, Settings, You, the button on a page setup
 * opened) is offered only then: once setup is finished each thing it does has its own place (`placeAfterSetup`). */
export function useSetupLeft(): boolean {
  return useSetupSteps().length > 0;
}

/** Whether setup is known to be finished: every counted step is done or left out. False until the answer has loaded, so words that say "setup"
 * change only on an answer. */
export function useSetupFinished(): boolean {
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  const counted = (setup.data?.steps ?? []).filter((s) => s.counted);
  return counted.length > 0 && counted.every((s) => s.done || s.skipped);
}

/** Where what a step of setup does is done on its own, whether or not setup is finished. */
const PLACES: Record<string, View> = {
  workspace: settingsView("you"),
  work: settingsView("business"),
  ai: settingsView("ai"),
  mail: settingsView("connections"),
  backup: settingsView("backups"),
  people: "records/people",
};

/** The place for a step; an add-on's own step, a template and a first note are under Optional extras on You. */
export function placeAfterSetup(step: string): View {
  return PLACES[step] ?? settingsView("you");
}

/** The step setup asks for next while any counted step is neither done nor left out, or nothing once they all are, and
 * until the answer has loaded. A step the person left out (after the confirmation that says what that gives up) is
 * settled: it is never counted as unfinished, so no line says "3 of 6" over it. */
export function useNextSetupStep(): NextSetupStep | null {
  const { t, has } = useWords();
  const setup = useQuery({ queryKey: ["setup"], queryFn: api.setup });
  if (!setup.data) return null;
  const steps = setup.data.steps.filter((s) => s.counted);
  const next = steps.find((s) => !s.done && !s.skipped);
  if (!next) return null;
  const label = next.label || (has(`setup_step.${next.id}`) ? t(`setup_step.${next.id}`) : next.id);
  return { id: next.id, label, done: steps.filter((s) => s.done).length, total: steps.length };
}
