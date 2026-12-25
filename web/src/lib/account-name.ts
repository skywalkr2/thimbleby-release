// What an account is called where Today names it (design 7.7): with one account of a service, "Your <service> account"; with
// several of one service, the address it signs in with, so the person knows which one it is; with no address, the label the person
// gave the connection (an address taken out of it), and when two share a label, the service with the account's place among them.
import type { AccountSource, AccountState } from "./connections";
import { withoutAddress } from "./calendar";

export { withoutAddress };

/** The words an account is named in. `service` is the service's name as the person sees it ("" when unknown), `same` every account
 * of that service in the order they are listed (this one among them), and `words` the wording sheet's phrases. */
export function accountName(
  account: AccountState<AccountSource>,
  service: string,
  same: AccountState<AccountSource>[],
  words: { single: (service: string) => string; numbered: (service: string, n: number) => string; fallback: string },
): string {
  const named = service || words.fallback;
  if (same.length <= 1) return service ? words.single(service) : words.fallback;
  const addressOf = (a: AccountState<AccountSource>) => (a.sources.find((s) => s.account)?.account ?? "").trim();
  const address = addressOf(account);
  if (address && same.filter((a) => addressOf(a) === address).length === 1) return address;
  const labelOf = (a: AccountState<AccountSource>) => withoutAddress(a.sources[0]?.label ?? "", addressOf(a)).trim();
  const label = labelOf(account);
  if (label && same.filter((a) => labelOf(a) === label).length === 1) return label;
  return words.numbered(named, same.findIndex((a) => a.key === account.key) + 1);
}

/** What a connector's accounts are grouped by when they are named together: the add-on that provides it (every account of one
 * add-on is one service), or, for one the app itself provides, the connector itself, so two core services are never one. */
export const serviceKey = (connector: string): string => {
  const at = connector.indexOf("/");
  return at > 0 ? connector.slice(0, at) : connector;
};

/** The service word for a connector the app itself provides, from the wording sheet ("mailbox", "calendar link"); "" when the sheet has
 * none, and the name then falls back to "Your account". An add-on's connector is named by the add-on, not here. */
export function coreServiceWord(connector: string, words: { has: (key: string) => boolean; t: (key: string) => string }): string {
  if (connector.includes("/")) return "";
  const key = `account_today.core.${connector}`;
  return words.has(key) ? words.t(key) : "";
}
