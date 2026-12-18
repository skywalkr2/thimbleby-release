// Where a person was in a review (design 7.7): the item at the top of the list when they last looked, with the order the list
// had, so reopening the review (in the rail or the sheet, or after a reload) starts there, and an item that is gone from the list
// falls back to its nearest neighbour that is still in it. Kept for the browser tab's session only.

const STORE = "thimbleby.review.place";
const MAX_KEPT = 40;

interface Place {
  item: string;
  order: string[];
}

let memory: Map<string, Place> | null = null;

function load(): Map<string, Place> {
  if (memory) return memory;
  memory = new Map();
  try {
    const raw = window.sessionStorage.getItem(STORE);
    if (raw) for (const [key, place] of Object.entries(JSON.parse(raw) as Record<string, Place>)) memory.set(key, place);
  } catch {
    // Storage is blocked or empty: the place is kept for this page only.
  }
  return memory;
}

function save(): void {
  try {
    window.sessionStorage.setItem(STORE, JSON.stringify(Object.fromEntries(load())));
  } catch {
    // Not kept past this page.
  }
}

/** Notes the item at the top of a review's list now, and the order of the list it is in. */
export function rememberPlace(batch: string, item: string, order: readonly string[]): void {
  const kept = load();
  const was = kept.get(batch);
  if (was && was.item === item && was.order.length === order.length && was.order.every((key, i) => key === order[i])) return;
  kept.delete(batch);
  kept.set(batch, { item, order: [...order] });
  while (kept.size > MAX_KEPT) kept.delete(kept.keys().next().value as string);
  save();
}

/** The item a review should open at: the one last seen under any of these batch keys (the review's own, then the lines it replaces)
 * when it is still in `rows`, else the nearest item to it in the order it had that is still there (the next one first), else none. */
export function recallPlace(batches: readonly string[], rows: readonly string[]): string | undefined {
  const here = new Set(rows);
  for (const batch of batches) {
    const place = load().get(batch);
    if (!place) continue;
    if (here.has(place.item)) return place.item;
    const at = place.order.indexOf(place.item);
    if (at < 0) continue;
    for (let step = 1; step < place.order.length; step++) {
      const after = place.order[at + step];
      if (after !== undefined && here.has(after)) return after;
      const before = place.order[at - step];
      if (before !== undefined && here.has(before)) return before;
    }
  }
  return undefined;
}

/** Forgets what is kept (the tests start clean). */
export function forgetPlaces(): void {
  load().clear();
  save();
}
