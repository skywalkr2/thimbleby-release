// Where a person was in What changed (design 7.3): the view they chose, kept for the browser tab's session so coming back from
// another screen shows the same view. The chosen row is kept by `review-place`, under `CHANGES_ROW`.
export type ChangesView = "all" | "decision" | "unchecked" | "checked";

export const CHANGES_VIEWS: readonly ChangesView[] = ["all", "decision", "unchecked", "checked"];

/** The key `review-place` keeps What changed's chosen row under. */
export const CHANGES_ROW = "changes#row";

const STORE = "thimbleby.changes.view";
let memory: ChangesView | null = null;

function valid(value: unknown): value is ChangesView {
  return typeof value === "string" && (CHANGES_VIEWS as readonly string[]).includes(value);
}

/** The view the person last chose (All outcomes when none). */
export function keptView(): ChangesView {
  if (memory) return memory;
  try {
    const raw = window.sessionStorage.getItem(STORE);
    if (valid(raw)) memory = raw;
  } catch {
    // Storage is blocked: the choice is kept for this page only.
  }
  return memory ?? "all";
}

export function keepView(view: ChangesView): void {
  memory = view;
  try {
    window.sessionStorage.setItem(STORE, view);
  } catch {
    // Not kept past this page.
  }
}

/** Forgets the kept view (the tests start clean). */
export function forgetView(): void {
  memory = null;
  try {
    window.sessionStorage.removeItem(STORE);
  } catch {
    // Nothing kept.
  }
}
