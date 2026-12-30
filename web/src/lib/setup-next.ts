// Where first-run setup stands, for every place on Today that says it: the step to do next, and how many of the counted
// steps are done. One answer (`GET /api/setup`), so the setup line, Today's heading and its empty state never disagree.
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";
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
