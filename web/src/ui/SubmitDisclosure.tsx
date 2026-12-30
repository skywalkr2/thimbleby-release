// What is shown before something is sent to the assistant (design 6.25, "Before submit"): the side it covers, what goes, the account
// that would answer and where its data goes, whether it may cost money and the amount above which the person is asked first. One
// component for Ask, a record's conversation and Hand in. The server works it out without calling any AI account; an account is
// named as Settings names it, never by its model, and anything that is not known is said as not known.
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, type S } from "../lib/api";
import { useAccountNames } from "../lib/account-names";
import { useReadiness } from "../lib/ai-ready";
import { useTotal } from "../lib/money";
import { useDebounced } from "../lib/use-debounced";
import { levelBecause } from "../lib/level-because";
import { useWords } from "../lib/wording";
import { readWith } from "../lib/read-version";
import { Button } from "./Button";
import { AddAccountButton } from "./AddAccountButton";
import { Definition, DefinitionList } from "./DefinitionList";

export interface DisclosureAbout {
  kind: S["DisclosureView"]["kind"];
  /** For an add-on's kind of work (kind "task"): its namespaced name. */
  task?: string | null;
  /** The side the work is bound to, when the person picked one. */
  side?: string | null;
  /** The record a conversation is about. */
  record?: S["RecordRef"] | null;
  /** For Hand in: the project the person said it belongs to, and the privacy they gave it. */
  project?: string | null;
  level?: string | null;
  /** The files named so far (Hand in), or staged with the message (a conversation). */
  named?: number;
  /** For Ask and a conversation: the words typed so far. The server says how many saved parts they point at, by the rule that reads
   * them when the work runs; asked once the typing pauses, so nothing is called for each key. */
  words?: string;
}

/** Whether the line is on screen: "pending" while it is asked for, "ready" once it is shown, "failed" when it could not be. */
export type DisclosureStatus = "pending" | "ready" | "failed";

/** The one rule every start control shares: nothing is sent until the line saying where it goes is on screen. Spread `bind` onto
 * the control's SubmitDisclosure; `blocked` is true until then, and `reason` is the words for a disabled control. */
export function useDisclosureGate() {
  const { t } = useWords();
  const [status, setStatus] = useState<DisclosureStatus>("pending");
  // True once the line is shown and no AI account would take this work at all (not one that may not see its level).
  const [noAccount, setNoAccount] = useState(false);
  const blocked = status !== "ready";
  return {
    bind: { onStatus: setStatus, onNoAccount: setNoAccount },
    blocked,
    noAccount: !blocked && noAccount,
    reason: blocked ? t(status === "failed" ? "disclosure.reason_failed" : "disclosure.reason_pending") : undefined,
  };
}

/** What a screen shows when no AI account would answer: the plain fact and the way to add one. The question is not accepted. */
export function NoAccountNotice(props: { onAdd?: () => void }) {
  const { t } = useWords();
  return (
    <div className="hint" data-no-account="" role="status">
      <p>{t("disclosure.no_account.text")}</p>
      <AddAccountButton onPress={props.onAdd} />
    </div>
  );
}

export function SubmitDisclosure(props: DisclosureAbout & { onStatus?: (status: DisclosureStatus) => void; onNoAccount?: (none: boolean) => void }) {
  const { t, tn } = useWords();
  const total = useTotal();
  const accountName = useAccountNames();
  // With no AI account of the person's own (a practice assistant counts as none) nothing says an account answers: the work waits.
  const noOwnAccount = useReadiness() === "none";
  const { kind, task, side, record, project, level, named = 0 } = props;
  const words = useDebounced((props.words ?? "").trim(), 400);
  // What decides where the work goes and at what level; the typed words only change a count.
  const decides = [kind, task ?? "", side ?? "", record?.kind ?? "", record?.id ?? "", project ?? "", level ?? ""].join("|");
  const found = useQuery({
    queryKey: ["disclosure", kind, task ?? "", side ?? "", record?.kind ?? "", record?.id ?? "", project ?? "", level ?? "", words],
    queryFn: async () => {
      const view = await api.disclosure(kind, { task, side, record, project, level, words });
      return readWith({ view, decides }, view);
    },
    // The line stays up while the next count is asked for, so it never blinks as the person types.
    placeholderData: (previous) => previous,
  });
  // A line carried over from other choices is not the line for these: it counts as still pending until the right one is shown.
  const stale = found.isPlaceholderData && found.data?.decides !== decides;
  const status: DisclosureStatus = found.isError ? "failed" : found.isPending || stale ? "pending" : "ready";
  const { onStatus } = props;
  useEffect(() => {
    onStatus?.(status);
  }, [status, onStatus]);
  const shown = status === "ready" ? found.data?.view : undefined;
  const none = !!shown && !shown.account && (shown.blocked_accounts ?? []).length === 0;
  const { onNoAccount } = props;
  useEffect(() => {
    onNoAccount?.(none);
  }, [none, onNoAccount]);
  if (found.isPending || stale) {
    return (
      <p className="hint" data-submit-disclosure="" role="status">
        {t("disclosure.loading")}
      </p>
    );
  }
  if (found.isError) {
    return (
      <p className="hint" data-submit-disclosure="">
        {t("disclosure.load_failed")} <Button onClick={() => void found.refetch()}>{t("action.try_again")}</Button>
      </p>
    );
  }
  const d = found.data.view;
  const scope = d.side_name ?? t(d.spans_every_side ? "disclosure.scope.every" : "disclosure.scope.all_work");
  const sends =
    kind === "task"
      ? t(record ? "disclosure.sends.task_record" : "disclosure.sends.task")
      : kind === "conversation"
      ? named > 0
        ? tn("disclosure.sends.conversation_files", named)
        : t("disclosure.sends.conversation")
      : kind === "hand_in"
        ? named > 0
          ? tn("disclosure.sends.hand_in_files", named)
          : t("disclosure.sends.hand_in")
        : d.parts > 0
          ? tn("disclosure.sends.ask_parts", d.parts)
          : t("disclosure.sends.ask");
  const account = d.account ? accountName(d.account) : "";
  const blockedLine = (d.blocked_accounts ?? []).length > 0
    ? [t("disclosure.account.blocked", { account: accountName((d.blocked_accounts ?? [])[0]), level: t(`changes.level.${d.level}`) }), levelBecause(t, d.level, d.level_because, d.level_side_name)].filter(Boolean).join(" ")
    : "";
  // The one line: who answers and what it costs. Everything else is behind "What is sent".
  const practice = noOwnAccount && !!d.account;
  const line = !d.account
    ? blockedLine || t("disclosure.account.none")
    : practice
      ? t("disclosure.account.waits")
      : d.price_state === "flat"
      ? t("disclosure.line.flat", { account })
      : d.price_state === "priced"
        ? t("disclosure.line.priced", { account, amount: total(d.confirm_above_usd) })
        : t(d.go_needed ? "disclosure.line.unknown_go" : "disclosure.line.unknown", { account });
  return (
    <section aria-label={t("disclosure.title")} className="disclosure" data-submit-disclosure="">
      <p className="hint" data-disclosure-line="">
        {line}
      </p>
      <details data-disclosure-details="">
        <summary>{t("disclosure.details")}</summary>
        <DefinitionList>
          <Definition>
            <dt>{t("disclosure.scope")}</dt>
            <dd>{scope}</dd>
          </Definition>
          <Definition>
            <dt>{t("disclosure.sends")}</dt>
            <dd>
              <span>{sends}</span>
              {d.history_results > 0 && <span>{tn("disclosure.sends.history", d.history_results)}</span>}
            </dd>
          </Definition>
          {d.account && !practice && (
            <Definition>
              <dt>{t("disclosure.account")}</dt>
              <dd>{t("disclosure.account_line", { account, path: t(`disclosure.path.${d.data_path ?? "unknown"}`) })}</dd>
            </Definition>
          )}
          {d.price_state && !practice && (
            <Definition>
              <dt>{t("disclosure.cost")}</dt>
              <dd>
                <span>{t(`disclosure.price.${d.price_state}`)}</span>
                <span>{d.price_state === "flat" ? t("disclosure.limit_flat") : t("disclosure.limit", { amount: total(d.confirm_above_usd) })}</span>
                {d.go_needed && <span>{t("disclosure.go_needed")}</span>}
              </dd>
            </Definition>
          )}
        </DefinitionList>
      </details>
    </section>
  );
}
