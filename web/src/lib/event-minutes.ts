// How long a meeting usually lasts (`ui.schedule.event_minutes`), for an entry that gives no end and for a new one: the setting the
// calendar page uses, read from the settings every screen already holds, so no two screens disagree on whether an entry is over.
import { useQuery } from "@tanstack/react-query";
import { api } from "./api";

export const EVENT_MINUTES = "ui.schedule.event_minutes";
/** The setting's own default, until the settings are read. */
export const USUAL_MINUTES = 60;

export function useEventMinutes(): number {
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const value = Number(settings.data?.items.find((i) => i.key === EVENT_MINUTES)?.value);
  return value > 0 ? value : USUAL_MINUTES;
}
