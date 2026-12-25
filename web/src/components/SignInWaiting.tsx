// While a sign-in waits for the service's page, in a window or in the person's own browser: one line that says so, with Cancel, so an
// abandoned sign-in never leaves its button waiting. Every place that starts a sign-in shows it under its button.
import type { useSignInWindow } from "../lib/sign-in-window";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import styles from "./SignInWaiting.module.css";

type Flow = Pick<ReturnType<typeof useSignInWindow>, "phase" | "away" | "cancel" | "problem">;

export function SignInWaiting(props: {
  flow: Flow;
  /** What Cancel is named for: the account, or the service. */
  account?: string;
  label?: string;
  /** Says why the last try didn't work too, for a place that says it nowhere else. */
  problem?: boolean;
  className?: string;
}) {
  const { t } = useWords();
  const { phase, away, cancel, problem } = props.flow;
  if (phase === "waiting" || phase === "starting") {
    return (
      <p className={props.className ?? styles.waiting} role="status" data-sign-in-waiting="">
        <span>{phase === "starting" ? t("sign_in.working") : t(away ? "sign_in.window.away" : "sign_in.window.waiting")}</span>
        <Button size="sm" onClick={cancel} aria-label={props.account ? t("connection.cancel_named", { account: props.account }) : t("sign_in.cancel_named", { label: props.label ?? "" })}>
          {t("action.cancel")}
        </Button>
      </p>
    );
  }
  return props.problem && problem ? (
    <p className="problem-note" role="alert">
      {problem}
    </p>
  ) : null;
}
