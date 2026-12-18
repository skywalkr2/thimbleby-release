// The one question a command-line agent is asked once (design 6.16): is it on a subscription or on a pay-per-use key? A list to
// pick from. The answer is the account's `flat_rate`; until it is given the agent's runs count as money toward the spending limits.
import { useWords } from "../lib/wording";
import { FormField } from "./FormField";
import { Select } from "./Select";

/** The answer as the setting keeps it: true for a subscription, false for a pay-per-use key, null while unanswered. */
export type AgentBillingAnswer = boolean | null;

const toValue = (answer: AgentBillingAnswer) => (answer === null ? "" : answer ? "subscription" : "key");

export function AgentBilling(props: { id: string; value: AgentBillingAnswer; onChange: (answer: AgentBillingAnswer) => void; disabled?: boolean }) {
  const { t } = useWords();
  return (
    <FormField id={props.id} label={t("agent_billing.question")} hint={t(props.value === null ? "agent_billing.hint_unanswered" : "agent_billing.hint", { app: t("app.name") })}>
      <Select
        id={props.id}
        value={toValue(props.value)}
        disabled={props.disabled}
        aria-describedby={`${props.id}-hint`}
        onChange={(e) => props.onChange(e.target.value === "" ? null : e.target.value === "subscription")}
      >
        <option value="">{t("agent_billing.choose")}</option>
        <option value="subscription">{t("agent_billing.subscription")}</option>
        <option value="key">{t("agent_billing.key")}</option>
      </Select>
    </FormField>
  );
}
