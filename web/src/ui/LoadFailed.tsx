// A failed load, inline where it happened (design 7.12): what couldn't be loaded, Try again, and the raw detail behind
// "Details". Errors are never toasts.
import { useConnection } from "../lib/connection";
import { useWords } from "../lib/wording";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { TroubleLink } from "./TroubleLink";
import styles from "./LoadFailed.module.css";

/** While the app is offline the message says the app can't reach its server after what failed, on every screen; and the offline bar holds the one Try now, so the failed card draws no button of its own: one cause, one retry. */
export function LoadFailed(props: { message: string; onRetry?: () => void; detail?: string | null; /** False where the screen has no menu to send feedback from (setup): the line about feedback is left out. */ menu?: boolean }) {
  const { t } = useWords();
  const offline = useConnection().offline;
  return (
    <div className={styles.failed} role="alert">
      <div className={styles.line}>
        <p className={styles.message}>
          <Icon name="alert" size={16} />
          {offline ? t("state.load_failed.offline", { what: props.message }) : props.message}
        </p>
        {props.onRetry && !offline && (
          <Button size="sm" variant="secondary" icon="refresh" onClick={props.onRetry}>
            {t("action.try_again")}
          </Button>
        )}
      </div>
      {!offline && (
        <p className={styles.next} data-load-failed-next="">
          {t(props.menu === false ? "state.load_failed.safe" : "state.load_failed.next")} <TroubleLink />
        </p>
      )}
      {props.detail && (
        <details className={styles.details}>
          <summary>{t("action.details")}</summary>
          <p className={styles.detail}>{props.detail}</p>
        </details>
      )}
    </div>
  );
}
