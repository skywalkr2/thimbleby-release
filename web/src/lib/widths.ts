// The widths the layout changes at, in one place for the styles and the code. A browser's own width queries differ where a scroll bar
// takes room: one engine counts the bar as part of the window, another doesn't. So the page's own width, without the bar, is
// the measure everywhere: `pageWidth` for the code (lib/media.ts) and `data-below` on the page for the styles, whose width queries the
// build turns into it (client-width.ts).

/** Each width the styles name, as the first width past the change: a rule "up to 1023" is below 1024. */
export const WIDTHS = [360, 481, 601, 640, 641, 720, 801, 860, 1024, 1100, 1101, 1200, 1280, 1360];

/** The least a list needs beside another column, the least that column needs, and the gap between them. */
export const LIST_MIN = 520;
export const COLUMN_MIN = 320;
export const COLUMN_GAP = 24;
/** The room a list and a second column need together: the one rule for Today and for every list with a pane. */
export const BOTH_MIN = LIST_MIN + COLUMN_GAP + COLUMN_MIN;
/** The room Today's three columns need: the list, the line that is open, the right column. */
export const THREE_MIN = 1400;

const MENU = 232;
const MENU_ICONS = 64;
const PAGE_PAD = 24;
/** From this width the page holds two columns beside a side menu of icons, so a list's detail is a pane, not a drawer. */
export const PANE_FROM = MENU_ICONS + 2 * PAGE_PAD + BOTH_MIN;
/** From this width it holds them beside the whole menu too. Below it the menu gives way first. */
export const MENU_FROM = MENU + 2 * PAGE_PAD + BOTH_MIN;

export const PANE_QUERY = `(min-width: ${PANE_FROM}px)`;
export const MENU_QUERY = `(min-width: ${MENU_FROM}px)`;

/** Which of the widths the page is below, as `data-below` says it. */
export const belowOf = (width: number): string => WIDTHS.filter((w) => width < w).join(" ");
