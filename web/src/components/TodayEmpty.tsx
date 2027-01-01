// What Today says when nothing needs the person (design 7.7), by where the setup stands: with steps still to do they
// are the list (TodaySetup), with no AI service it says to connect one, with one but nothing yet worked on it says what to hand in, and only once the assistant has worked on something does
// it say that nothing needs them: as the all-clear card when every source was read, otherwise in one line with what was read.
import type { ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { readinessOf } from "../lib/ai-ready";
import { useNextSetupStep, useSetupFinished, type SetupStep } from "../lib/setup-next";
import { useWords } from "../lib/wording";
import { EmptyState } from "../ui/EmptyState";
import { useCoverage } from "../lib/coverage";
import { NothingNeedsYou } from "./Coverage";
import { Failed } from "./RailPanel";
import { AllClear } from "./TodayAllClear";
import { MissedOneLine } from "./MissedOne";
import { SetupSteps } from "./TodaySetup";

export function TodayEmpty(props: { className?: string; /** The setup steps still to do, where they or the gaps in setup are the list (not once the person hid setup). */ steps?: SetupStep[]; gaps?: ReactNode; onContinueSetup?: (step: string) => void; onHandIn?: () => void }) {
  const { t } = useWords();
  const status = useQuery({ queryKey: ["status"], queryFn: api.status });
  const setupNext = useNextSetupStep();
  const finished = useSetupFinished();
  const found = useCoverage();
  // Nothing waits, but how the assistant stands couldn't be read: said, never a blank card, and never that nothing needs them.
  if (!status.data) return status.isError ? <Failed text={t("queue.empty.no_status")} retry={() => void status.refetch()} /> : null;
  if (props.steps)
    return (
      <SetupSteps steps={props.steps} onOpenGuide={props.onContinueSetup}>
        {props.gaps}
      </SetupSteps>
    );
  // Setup is not finished: "nothing needs you" would be untrue, so the empty state says which step is next.
  if (setupNext) {
    return (
      <EmptyState
        className={props.className}
        data-queue-empty="setup"
        text={t("queue.empty.setup_next", { step: setupNext.label })}
        action={props.onContinueSetup ? { label: t("queue.empty.continue_setup"), onClick: () => props.onContinueSetup?.(setupNext.id) } : null}
      />
    );
  }
  const noAi = readinessOf(status.data.ai) === "none";
  if (noAi) {
    return (
      <EmptyState
        className={props.className}
        data-queue-empty="connect"
        text={t("queue.empty.connect")}
        action={props.onContinueSetup ? { label: t(finished ? "queue.empty.add_account" : "queue.empty.continue_setup"), onClick: () => props.onContinueSetup?.("ai") } : null}
      />
    );
  }
  if (status.data.assistant.last_run_at === null) {
    return (
      <EmptyState
        className={props.className}
        data-queue-empty="first"
        text={t("queue.empty.hand_in")}
        action={props.onHandIn ? { label: t("handin.open"), onClick: props.onHandIn } : null}
      />
    );
  }
  // Setup done, a run has happened and every source was read: the brand moment, with the coverage as a quiet line under it.
  if (found?.complete) return <AllClear className={props.className} found={found} />;
  return (
    <NothingNeedsYou className={props.className}>
      <MissedOneLine className="hint" />
    </NothingNeedsYou>
  );
}
