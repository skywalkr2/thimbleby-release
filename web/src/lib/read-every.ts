// How often a source or an account is read: the one list to pick from and the one way to say it, for the connection's form and the
// account's card, so both offer the same choices and both show what is set.

/** The choices offered, in minutes. */
const EVERY_CHOICES = [5, 10, 15, 30, 60, 240];

type Count = (key: string, n: number) => string;

/** The list to pick from, always holding the value that is set now, whatever it is. */
export function everyChoices(...set: number[]): number[] {
  return [...new Set([...EVERY_CHOICES, ...set])].filter((n) => Number.isFinite(n) && n > 0).sort((a, b) => a - b);
}

const inHours = (minutes: number): boolean => minutes >= 60 && minutes % 60 === 0;

/** How often, in the person's words: whole hours as hours ("every 4 hours"), anything else as minutes. */
export function everyText(minutes: number, tn: Count): string {
  return inHours(minutes) ? tn("sources.every_hours", minutes / 60) : tn("sources.every", minutes);
}

/** The same as a line of its own: "Read every 4 hours". */
export function readEveryText(minutes: number, tn: Count): string {
  return inHours(minutes) ? tn("sources.read_every_hours", minutes / 60) : tn("sources.read_every", minutes);
}
