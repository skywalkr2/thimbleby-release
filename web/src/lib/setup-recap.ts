// What each finished step of setup set up, in the person's own names: who they are, their sides, their AI accounts, their mail
// accounts, how many people, and the folders that hold the copies. Read from the lists the steps themselves read.
import { useQuery } from "@tanstack/react-query";
import { accountName } from "./ai-accounts";
import { api } from "./api";
import { folderName } from "./backup";
import type { Screen } from "./walkthrough";
import { useWords } from "./wording";

const names = (all: Array<string | null | undefined>): string[] => [...new Set(all.filter((n): n is string => !!n))];

/** For a step's screen, the lines that say what was set up there; none when nothing is known to say (a list not loaded yet). */
export function useSetupRecap(): (screen: Screen) => string[] {
  const { t, tn } = useWords();
  const people = useQuery({ queryKey: ["people"], queryFn: api.people }).data ?? [];
  const business = useQuery({ queryKey: ["business"], queryFn: api.business }).data;
  const accounts = useQuery({ queryKey: ["ai-accounts"], queryFn: api.aiAccounts }).data ?? [];
  const kinds = useQuery({ queryKey: ["ai-endpoints"], queryFn: api.endpoints }).data;
  const sources = useQuery({ queryKey: ["watch"], queryFn: api.watchSources }).data ?? [];
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings }).data;
  return (screen) => {
    if (screen === "you") return names(people.filter((p) => p.is_pm).map((p) => p.name));
    if (screen === "work") return business ? names(business.sides?.length ? business.sides.map((s) => s.name) : [t("nav.personal")]) : [];
    // An account goes by the name the person gave it, or the service's; the name needs the list of services.
    if (screen === "ai") return kinds ? names(accounts.map((a) => accountName(a, kinds.find((k) => k.id === a.kind), t))) : [];
    // One line for each account: its address, or a mailbox's or a folder's own name. What reads a mailbox's sent mail is that mailbox.
    if (screen === "mail")
      return names(sources.filter((s) => s.enabled && !s.mailbox && s.account_state !== "signed_out" && s.account_state !== "expired").map((s) => s.account || s.label));
    if (screen === "people") {
      const count = people.filter((p) => !p.is_pm && !p.unlisted && p.status === "active").length;
      return count > 0 ? [tn("people.count", count)] : [];
    }
    if (screen === "backup") {
      const targets = (settings?.items.find((i) => i.key === "storage.backups.targets")?.value ?? []) as Array<{ path: string; label?: string }>;
      return names(targets.map((x) => x.label || folderName(x.path)));
    }
    return [];
  };
}
