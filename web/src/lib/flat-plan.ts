// Whether the work the app starts is paid for by a flat plan, so words about work with no price can say the plan's allowance and
// otherwise say the price isn't known. Only when every account is a subscription (a command-line agent, or one marked flat-rate):
// with a pay-per-use account among them, or none known, an unknown price stays unknown, never free or covered.
import { useQuery } from "@tanstack/react-query";
import { api, type S } from "./api";

export function allFlat(accounts: Pick<S["AiAccountView"], "subscription">[] | undefined): boolean {
  return !!accounts && accounts.length > 0 && accounts.every((a) => a.subscription === true);
}

export function useFlatPlan(): boolean {
  const accounts = useQuery({ queryKey: ["ai-accounts"], queryFn: api.aiAccounts });
  return allFlat(accounts.data);
}
