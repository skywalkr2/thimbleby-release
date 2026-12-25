// Why the assistant's last task failed, what to do about it, and the one link to do it with (design 7.1): the header line's popover and
// the status popover both show this under "Last task failed", from the accounts' one readiness, so neither says only that it failed.
import { useAccountNames } from "../lib/account-names";
import type { S } from "../lib/api";
import { settingsView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { ButtonLink } from "../ui/Button";

/** The account whose work failed last: the failing one with the newest failure. */
function failedAccount(readiness: S["AccountReadinessView"][]): S["AccountReadinessView"] | undefined {
  return readiness.filter((r) => r.state === "failing").sort((a, b) => (b.failure_at ?? "").localeCompare(a.failure_at ?? ""))[0];
}

export function RunFailed(props: { assistant: S["AssistantStatus"]; className?: string; /** Closes the popover the link is in. */ onGo: () => void }) {
  const { t, has } = useWords();
  const nameOf = useAccountNames();
  const failed = failedAccount(props.assistant.readiness ?? []);
  const kind = failed?.failure_kind ?? "";
  const why = t(has(`feedback.summary.kind.${kind}`) ? `feedback.summary.kind.${kind}` : "feedback.summary.kind.other");
  return (
    <>
      {failed && (
        <p className={props.className} data-run-failed-why="">
          {t("alive.failed_why", { account: nameOf(failed.account), why })}
        </p>
      )}
      <p className={props.className}>{t("alive.failed_next")}</p>
      <ButtonLink size="sm" href={viewHref(settingsView("ai"))} onClick={props.onGo}>
        {t("alive.failed_open")}
      </ButtonLink>
    </>
  );
}
