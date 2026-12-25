// Saving which sides a connection serves: the one write both the setup question and the tick boxes make, the `sides` of each
// source in the `watch.sources` setting, read fresh so a change made meanwhile is noticed rather than overwritten.
import type { QueryClient } from "@tanstack/react-query";
import { saveOnFresh, valueIn } from "./settings-save";
import type { S } from "./api";

export const SOURCES = "watch.sources";

/** Sets the sides of the given sources, in the order of `order`. A save refused because the settings moved on is made again from
 * what is there now (twice at most), so an answer is never lost to a race. */
export async function setSourceSides(client: QueryClient, ids: string[], sides: string[], order: string[]): Promise<S["SettingsSaved"]> {
  const ordered = [...order.filter((id) => sides.includes(id)), ...sides.filter((id) => !order.includes(id))];
  return saveOnFresh(client, (now) => {
    const list = (valueIn(now, SOURCES) ?? []) as Array<Record<string, unknown> & { id: string }>;
    return { changes: { [SOURCES]: list.map((s) => (ids.includes(s.id) ? { ...s, sides: ordered } : s)) } };
  });
}
