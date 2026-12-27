// A parcel or order on the schedule (design 7.7): its date range, who carries it and its tracking number as text, and how
// far it has got in words. Every word comes from the wording sheet; nothing here is told apart by color alone.
import type { S } from "./api";
import { clockDay, monthDays } from "./dates";
import type { useWords } from "./wording";

type T = ReturnType<typeof useWords>["t"];
type Item = Pick<S["AgendaItemView"], "start" | "end" | "delivery">;
/** A delivery as the server sends it, or as an entry's record holds it. */
export type Delivery = NonNullable<S["AgendaItemView"]["delivery"]>;
/** A delivery as the entry's own record holds it: the tracking number is there, never in the schedule's view. */
export type DeliveryFields = Delivery & { tracking?: string | null };

/** Whether the item is a delivery with no date yet and not arrived: it is on no day, so it is listed under "On its way". */
export function isOnItsWay(item: Pick<S["AgendaItemView"], "days" | "delivery">): boolean {
  return !!item.delivery && !item.delivery.dated && item.delivery.status !== "arrived" && item.days.length === 0;
}

/** A dated delivery's window as a date range, "Oct 30 – Nov 5"; nothing for one day (its day is its heading) or a time. */
export function deliveryRange(item: Item, t: T): string | null {
  if (!item.delivery?.dated || !item.end) return null;
  const first = clockDay(item.start);
  const last = clockDay(item.end);
  return first === last ? null : t("today.agenda.range", monthDays(first, last));
}

/** The carrier as it is written, for the line under the title. The tracking number is never shown as text: the carrier's
 * own page for the parcel is the Track link beside it. */
export function deliveryDetails(item: Pick<S["AgendaItemView"], "delivery">): string[] {
  const { delivery } = item;
  if (!delivery) return [];
  return [delivery.carrier].filter((x): x is string => !!x);
}

/** "Arrived" or "Out for delivery" in words, for a delivery that has got that far; nothing while it is on its way. */
export function deliveryStatusWord(item: Pick<S["AgendaItemView"], "delivery">, t: T): string | null {
  const status = item.delivery?.status;
  return status === "arrived" ? t("today.agenda.delivery.arrived") : status === "out_for_delivery" ? t("today.agenda.delivery.out") : null;
}

/** A delivery's title with what is in it first: "Corner shop delivery: a pair of shoes" is "A pair of shoes · Corner shop delivery", so where the
 * room runs out it is the shop's name that is cut. A title with no such part is as it is. */
export function deliveryTitle(title: string): string {
  const at = title.indexOf(": ");
  const what = at > 0 ? title.slice(at + 2).trim() : "";
  if (!what) return title;
  return `${what[0].toLocaleUpperCase()}${what.slice(1)} · ${title.slice(0, at).trim()}`;
}

/** A delivery as the lines of a record page's details: its status, carrier, tracking number and order number in plain
 * words (a delivery with no tracking number says so beside its control to add one, not here), and that its date is not known yet; never the stored object. Its own page is the one place the tracking number is
 * written out: the schedule's rows link to the carrier's page instead. */
export function deliveryLines(delivery: DeliveryFields | null | undefined, t: T): string[] {
  if (!delivery) return [];
  const status = deliveryStatusWord({ delivery }, t) ?? t("today.agenda.on_its_way");
  return [
    status,
    !delivery.dated && delivery.status !== "arrived" ? t("today.agenda.delivery.no_date") : null,
    delivery.carrier ? t("record.delivery.carrier", { carrier: delivery.carrier }) : null,
    delivery.tracking ? t("record.delivery.tracking", { number: delivery.tracking }) : null,
    delivery.order ? t("record.delivery.order", { number: delivery.order }) : null,
  ].filter((x): x is string => !!x);
}

/** What a person pasted as a tracking number: the spaces around and inside it are not part of it. */
export const pastedNumber = (value: string): string => value.replace(/\s+/g, "");
