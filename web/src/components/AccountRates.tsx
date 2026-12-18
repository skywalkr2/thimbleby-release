// Where an account's price differs by kind of work: a fold that lists the rate of each kind of work in place (the button says
// what is inside, and its state is on it for the keyboard). Nothing is named but the kind of work; it never leaves the screen.
import type { S } from "../lib/api";
import { workWords } from "../lib/ai-accounts";
import { useMoney } from "../lib/money";
import { useWords } from "../lib/wording";
import { Fold } from "../ui/Fold";

export function AccountRates(props: { price: S["AiAccountView"]["price"] }) {
  const { t } = useWords();
  const money = useMoney();
  const uses = props.price?.uses ?? [];
  if (props.price?.kind !== "priced" || !props.price.varies) return null;
  return (
    <Fold label={t("ai_price.rates")}>
      <ul data-account-rates="">
        {uses.map((u) => (
          <li key={u.tiers.join(",")}>
            {t("ai_price.use", { work: workWords(u.tiers, t), read: money(u.input_per_million), write: money(u.output_per_million) })}
          </li>
        ))}
      </ul>
    </Fold>
  );
}
