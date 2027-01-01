// The first days of Today (design 7.7): with nothing in the list and setup not finished, the steps still to do are the list, once, the
// first with the screen's one filled button. A few at a time; the setup guide holds them all.
import type { ReactNode } from "react";
import { useSetupFinished, type SetupStep } from "../lib/setup-next";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { FilledPrimary } from "../ui/rowContext";
import { Row } from "../ui/Row";
import styles from "./Today.module.css";

const STEPS_SHOWN = 3;

export function SetupSteps(props: { steps: SetupStep[]; onOpenGuide?: (step: string) => void; /** The other gaps in setup, as rows of their own. */ children?: ReactNode }) {
  const { t, tn } = useWords();
  const finished = useSetupFinished();
  const left = props.steps.length - STEPS_SHOWN;
  return (
    <div data-queue-empty="setup">
      <ul className={styles.list} data-setup-steps="">
        {props.steps.slice(0, STEPS_SHOWN).map((step, i) => (
          <li key={step.id} className={styles.item}>
            <FilledPrimary.Provider value={i === 0}>
              <Row
                as="div"
                data-setup-step={step.id}
                title={<span id={`setup-step-${step.id}`}>{step.label}</span>}
                meta={step.why || undefined}
                primary={
                  props.onOpenGuide ? (
                    <Button size="sm" variant={i === 0 ? "primary" : undefined} aria-describedby={`setup-step-${step.id}`} onClick={() => props.onOpenGuide?.(step.id)}>
                      {t("today.setup.open")}
                    </Button>
                  ) : undefined
                }
              />
            </FilledPrimary.Provider>
          </li>
        ))}
        {props.children}
      </ul>
      <p className={styles.setupAfter}>
        {left > 0 && <>{tn("today.setup.more", left)} </>}
        {t(finished ? "today.setup.after_finished" : "today.setup.after")}
      </p>
    </div>
  );
}
