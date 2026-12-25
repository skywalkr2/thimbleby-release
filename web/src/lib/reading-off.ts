// The add-ons whose connections are switched on but can't be read because the add-on isn't running (design 6.12, 7.9): reading has
// stopped, which is a line of Today, one for each add-on. Told from the compact account standing Today already reads; the list of
// add-ons is asked for only when a connection has none running.
import { useQuery } from "@tanstack/react-query";
import { addonOfConnector } from "../components/MissingAddon";
import { useAccountHealth } from "./account-today";
import { api } from "./api";
import { waitsForRestart } from "./packs";

/** One add-on that isn't running: how many connections need it, and whether it is installed. */
export interface ReadingOff {
  plugin: string;
  count: number;
  installed: boolean;
}

/** The add-ons that aren't running while a connection needs them, with the reads that says so from. Until both have answered
 * there are none to show, and the reads say it isn't known yet. */
export function useReadingOff() {
  const health = useAccountHealth();
  const counts = new Map<string, number>();
  for (const s of health.data ?? []) {
    const plugin = addonOfConnector(s.connector ?? "");
    if (s.enabled && !s.connector_label && plugin) counts.set(plugin, (counts.get(plugin) ?? 0) + 1);
  }
  const packs = useQuery({ queryKey: ["packs"], queryFn: api.packs, enabled: counts.size > 0 });
  const installed = packs.data?.installed ?? [];
  // An add-on that is on but that the app stopped has its own Today line, with Start again; "Turn on" would be wrong.
  const stopped = new Set(installed.filter((i) => i.enabled && i.state === "disabled" && !waitsForRestart(i)).map((i) => i.name));
  const off: ReadingOff[] = packs.data
    ? [...counts].filter(([plugin]) => !stopped.has(plugin)).map(([plugin, count]) => ({ plugin, count, installed: installed.some((i) => i.name === plugin) }))
    : [];
  return { off, reads: counts.size > 0 ? [health, packs] : [health] };
}
