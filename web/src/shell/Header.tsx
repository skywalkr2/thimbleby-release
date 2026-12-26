// The header (design 7.1): one row, 56px, at every width. Left to right: the brand (a link to Today), a Demo chip, the search
// field (its last row asks the assistant), "Filter by side" (for a person with a side beside Personal; it gives way only after the
// search field has, and a side's long name makes the row taller rather than being cut), the status chip (with the assistant's alive line beside it from 1440px up), Missed one with its words,
// Hand something in, Help and the person's initials, which open the user menu: their name and Settings, their own pages, how the assistant is
// doing, then theme and density.
// The brand shows the workspace's own logo when it has one, else the product's mark (day or night by the theme), then the product's name
// from the wording sheet in the display face; the workspace's own name is in the user menu's heading and in the browser tab's title.
// Below 1440px the assistant's state is in the status chip's popover instead of beside it; below 1024px the search field shrinks; on a phone one row remains, with the logo, the status chip and the user menu. The workspace's name keeps its room
// before the Ask field gives any up.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { Button as AriaButton } from "react-aria-components";
import { api, type S } from "../lib/api";
import { useBuildLabel } from "../lib/build-label";
import type { LiveState } from "../lib/live";
import { setDensity, setTheme, useAppearance, type Density, type Theme } from "../lib/theme";
import { LIMITS_SECTION, openUserGuide, viewHref } from "../lib/views";
import { useMediaQuery } from "../lib/media";
import { useWords } from "../lib/wording";
import { SearchBox } from "../components/SearchBox";
import markDay from "../assets/brand/mark-day.svg?inline";
import markNight from "../assets/brand/mark-night.svg?inline";
import { afterClose } from "../ui/afterClose";
import { AuthImage } from "../ui/AuthImage";
import { Button } from "../ui/Button";
import { IconButton } from "../ui/IconButton";
import { MenuButton, type MenuGroup } from "../ui/MenuButton";
import { Pill } from "../ui/Pill";
import { AssistantLine, useAlive } from "./AssistantLine";
import { usePagesGroup } from "./HeaderLinks";
import { SideControl } from "./SideControl";
import { StatusMenu } from "./StatusMenu";
import { usePageStatus } from "../lib/page-status";
import { initials } from "./status";
import styles from "./Header.module.css";

/** This device's appearance in the person's menu: theme and spacing, each a compact segmented control that acts at once. */
export function useAppearanceGroups(): MenuGroup[] {
  const { t } = useWords();
  const { theme, density } = useAppearance();
  return [
    {
      id: "theme",
      title: t("settings.key.ui.theme"),
      entries: [],
      segments: {
        value: theme,
        options: (["light", "dark", "system"] as Theme[]).map((id) => ({ value: id, label: t(`settings.option.ui.theme.${id}`) })),
        onChange: (id) => setTheme(id as Theme),
      },
    },
    {
      id: "density",
      title: t("settings.key.ui.density"),
      entries: [],
      segments: {
        value: density,
        options: (["comfortable", "compact"] as Density[]).map((id) => ({ value: id, label: t(`settings.option.ui.density.${id}`) })),
        onChange: (id) => setDensity(id as Density),
      },
    },
  ];
}

/** The groups of the Help menu: the user guide, the shortcuts, the setup guide, feedback, and the version as a line that does
 * nothing. */
export function useHelpGroups(handlers: { onHelp: () => void; onOpenGuide: () => void; onFeedback: () => void; onAlpha?: () => void }, version: string): MenuGroup[] {
  const { t } = useWords();
  // A touch screen has no keyboard to use the shortcuts with, so the list of them is not offered there.
  const touch = useMediaQuery("(pointer: coarse)");
  return [
    {
      id: "help",
      entries: [
        { id: "user_guide", label: t("help.user_guide"), icon: "note" as const, run: () => afterClose(() => openUserGuide()) },
        { id: "limits", label: t("help.limits"), icon: "flag" as const, run: () => afterClose(() => openUserGuide(LIMITS_SECTION)) },
        ...(touch ? [] : [{ id: "shortcuts", label: t("help.open"), icon: "keyboard" as const, run: handlers.onHelp }]),
        { id: "guide", label: t("header.help_guide"), icon: "book", run: () => afterClose(handlers.onOpenGuide) },
        { id: "feedback", label: t("feedback.open"), icon: "chat", run: handlers.onFeedback },
        ...(handlers.onAlpha ? [{ id: "alpha", label: t("alpha.open"), icon: "grid" as const, run: handlers.onAlpha }] : []),
      ],
    },
    { id: "version", entries: [{ id: "version", label: version, disabled: true }] },
  ];
}

/** The person's menu: under their name, Settings; then their quick links when they have any, how the assistant is doing, and
 * this device's appearance. */
export function useUserMenuGroups(person: string, handlers: { onOpenSettings: () => void; onOpenQuality: () => void }, workspace?: string): MenuGroup[] {
  const { t } = useWords();
  const pages = usePagesGroup();
  const appearance = useAppearanceGroups();
  // The heading names the person and the workspace they are in; a person with no name of their own is shown the workspace's.
  // The name a workspace has until it is given one is not a name, so it is never shown beside the person's.
  const heading = workspace && workspace !== person && workspace !== t("user.workspace_placeholder") ? t("user.heading", { person, workspace }) : person;
  // No row of this menu has an icon, so every label starts on one edge (the theme's sun and moon are said by their words).
  const me: MenuGroup = { id: "me", title: heading, entries: [{ id: "settings", label: t("nav.settings"), run: handlers.onOpenSettings }] };
  const doing: MenuGroup = { id: "doing", label: t("quality.open"), entries: [{ id: "quality", label: t("quality.open"), run: handlers.onOpenQuality }] };
  return [me, ...(pages ? [pages] : []), doing, ...appearance];
}

export function usePersonName(workspace: string): string {
  const me = useQuery({ queryKey: ["me"], queryFn: api.me });
  return me.data?.full_name?.trim() || workspace;
}

/** The least width the search field keeps when the assistant's line is drawn beside the status chip. */
export const ASK_MIN_PX = 320;

/** The next answer to "does the line fit", made so it can never go back and forth. Drawing the line changes other parts' widths
 * (the chip's word, the name that gives way), so a row near the limit can measure "fits" without the line and "doesn't" with it.
 * Taking the line away always wins, and once it has gone at a row width it is not drawn again until that width changes: the
 * answer settles within two draws, on the side that keeps the search field wide. `hiddenAt` is the row width it last went at. */
export function nextLineFits(prev: boolean, want: boolean, inner: number, hiddenAt: { current: number | null }): boolean {
  if (prev && !want) {
    hiddenAt.current = inner;
    return false;
  }
  if (!prev && want && hiddenAt.current !== null && Math.abs(hiddenAt.current - inner) < 1) return false;
  return want;
}

/** Whether the assistant's line fits in the header's row with the search field at least `ASK_MIN_PX` wide, and whether the time of
 * the last refresh fits beside it. It measures the row, not the window: the other parts' widths (the brand's name, the buttons, the
 * chip's word) and the line's own, so a long name or a wide font hides the line where it would squeeze the search field, and a 1280 or
 * 1366 window shows it where it fits. The line comes before the time: where the line fits only without the time, the time is left to
 * the status chip's popover; where the line does not fit at all, the time stays. Without a layout to measure (no width), the line
 * falls back to `fallback` and the time shows. */
export function useLineFits(row: RefObject<HTMLElement | null>, enabled: boolean, fallback: boolean): { line: boolean; time: boolean } {
  const [fits, setFits] = useState(fallback);
  const [timeFits, setTimeFits] = useState(true);
  // The line's and the time's widths the last time they were drawn, for the moments they are not.
  const lineWidth = useRef(0);
  const timeWidth = useRef(0);
  const hiddenAt = useRef<number | null>(null);
  useLayoutEffect(() => {
    const el = row.current;
    if (!enabled || !el) return;
    const measure = () => {
      const style = getComputedStyle(el);
      const inner = el.clientWidth - parseFloat(style.paddingLeft || "0") - parseFloat(style.paddingRight || "0");
      if (!(inner > 0)) {
        setTimeFits(true);
        return setFits(fallback);
      }
      const gap = parseFloat(style.columnGap || style.gap || "0") || 0;
      const kids = Array.from(el.children) as HTMLElement[];
      const status = el.querySelector<HTMLElement>("[data-header-status]");
      const line = status?.querySelector<HTMLElement>("[data-line-slot]") ?? null;
      const stamp = status?.querySelector<HTMLElement>("[data-last-refreshed]") ?? null;
      if (line) lineWidth.current = line.offsetWidth + gap / 4;
      if (stamp) timeWidth.current = stamp.offsetWidth + gap / 4;
      let used = 0;
      for (const kid of kids) {
        if (kid.hasAttribute("data-header-ask") || kid.hasAttribute("data-header-spacer")) continue;
        let width = kid.offsetWidth;
        if (kid === status && line) width -= line.offsetWidth + gap / 4;
        if (kid === status && stamp) width -= stamp.offsetWidth + gap / 4;
        used += width;
      }
      // Every part but the search field and the spring is a flex item with a gap on each side of it; the time is counted apart.
      const free = inner - used - gap * (kids.length - 1) - lineWidth.current;
      const want = free >= ASK_MIN_PX;
      setTimeFits(!want || free - timeWidth.current >= ASK_MIN_PX);
      setFits((prev) => nextLineFits(prev, want, inner, hiddenAt));
    };
    measure();
    const watch = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    watch?.observe(el);
    for (const kid of Array.from(el.children)) watch?.observe(kid);
    return () => watch?.disconnect();
  });
  return { line: fits, time: timeFits };
}

/** Keeps the page's `--header-h` (what the side menu, the panes and the sticky parts stand under) at the header's own height. The
 * header is its one row high, and only grows when a part needs more (a side's long name in "Filter by side" wraps rather than
 * being cut); the token then follows, and goes back to the row's height when the header does. */
export function useHeaderHeight(header: RefObject<HTMLElement | null>): void {
  useLayoutEffect(() => {
    const el = header.current;
    if (!el) return;
    const root = document.documentElement;
    // The header sits in a grid row of --header-h, so its own box never grows past it: the height it needs is its tallest
    // part's plus its padding and border, which do not depend on the row.
    const measure = () => {
      const style = getComputedStyle(el);
      const edges = ["paddingTop", "paddingBottom", "borderTopWidth", "borderBottomWidth"].reduce((n, k) => n + (parseFloat(style[k as "paddingTop"]) || 0), 0);
      const tallest = Math.max(0, ...Array.from(el.children).map((kid) => (kid as HTMLElement).offsetHeight || 0));
      const row = parseFloat(getComputedStyle(root).getPropertyValue("--header-row-h")) || 0;
      const need = Math.ceil(tallest + edges);
      if (row > 0 && need > row) root.style.setProperty("--header-h", `${need}px`);
      else root.style.removeProperty("--header-h");
    };
    measure();
    const watch = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    watch?.observe(el);
    for (const kid of Array.from(el.children)) watch?.observe(kid);
    return () => {
      watch?.disconnect();
      root.style.removeProperty("--header-h");
    };
  });
}

export function Header(props: {
  rc: Pick<S["RuntimeConfig"], "workspace_name" | "assistant_name" | "demo" | "logo" | "api_base" | "version" | "build_number" | "build_commit">;
  live: { state: LiveState; lastUpdate: Date | null; refresh: () => void; refreshing?: boolean; failed?: boolean };
  /** The screen showing (the current view), so its opening says "Opening…" afresh. */
  screen?: string;
  narrow: boolean;
  shortcuts: Record<string, string>;
  onHandIn: () => void;
  onOpenRecord: (kind: string, id: string) => void;
  /** Opens Ask, with the words typed in the search field when there are any. */
  onAsk: (question: string, from?: S["RecordRef"] | null) => void;
  /** The record page showing, which an Ask started from the search field names as where it was opened from. */
  askFrom?: S["RecordRef"] | null;
  onHelp: () => void;
  onFeedback: () => void;
  /** Opens the person's alpha numbers. */
  onAlpha?: () => void;
  onOpenGuide: (step?: string) => void;
  /** Opens the figures for how the assistant is doing. */
  onOpenQuality: () => void;
  /** Opens Settings. */
  onOpenSettings: () => void;
}) {
  const { t } = useWords();
  const { rc } = props;
  const buildLabel = useBuildLabel();
  const person = usePersonName(rc.workspace_name);
  const userMenu = useUserMenuGroups(person, { onOpenSettings: props.onOpenSettings, onOpenQuality: props.onOpenQuality }, rc.workspace_name);
  const helpGroups = useHelpGroups({ onHelp: props.onHelp, onOpenGuide: () => props.onOpenGuide(), onFeedback: props.onFeedback, onAlpha: props.onAlpha }, buildLabel(rc));
  // Below 1440px the assistant's state is in the status chip's popover, as on a phone.
  const tight = useMediaQuery("(max-width: 1439px)");
  // One status on screen: when the assistant is not fine the status chip says it (its own states, a restart to finish, the network), so
  // the assistant's own line shows only while it is fine, and never as a second chip beside one that says what to do.
  const alive = useAlive();
  const row = useRef<HTMLElement>(null);
  const page = usePageStatus(props.screen ?? "");
  const room = useLineFits(row, !props.narrow, !tight);
  useHeaderHeight(row);
  const lineShown = !props.narrow && room.line && !(alive && alive.tone !== "ok");
  // On a phone the search field is behind an icon in the header; it opens in a strip under it.
  const [searching, setSearching] = useState(false);
  // It covers the top of the screen, so it closes with Escape (the cursor goes back to its icon), when the cursor leaves it, and when
  // another screen opens.
  useEffect(() => setSearching(false), [props.screen, props.narrow]);
  const askIcon = () => row.current?.querySelector<HTMLElement>("[data-ask-button]") ?? null;
  const leftStrip = (to: EventTarget | null) => {
    if (to instanceof Element && !to.closest("[data-search-strip]") && to !== askIcon()) setSearching(false);
  };
  return (
    <>
    <header ref={row} className={styles.header}>
      <a className={styles.brand} href={viewHref("today")} aria-label={t("nav.brand_named", { name: rc.workspace_name })} title={rc.workspace_name}>
        {rc.logo ? (
          <AuthImage className={styles.logo} src={`${rc.api_base}/brand/logo`} alt="" />
        ) : (
          <>
            {/* The product's mark, in its day and night versions: one is drawn, by the theme in force (tokens.css). The name beside it says what it is. */}
            <img className={`${styles.logo} ${styles.markDay}`} src={markDay} alt="" data-brand-mark="day" />
            <img className={`${styles.logo} ${styles.markNight}`} src={markNight} alt="" data-brand-mark="night" />
          </>
        )}
        {!props.narrow && <span className={styles.name}>{t("app.name")}</span>}
      </a>
      {rc.demo && (
        <span className={styles.chip}>
          <Pill tone="warn">{t("madeup.label")}</Pill>
        </span>
      )}
      {!props.narrow && <SearchBox className={styles.ask} headerAsk keyHint={props.shortcuts.ask} onOpenRecord={props.onOpenRecord} onAsk={props.onAsk} from={props.askFrom} />}
      {/* The side picked, by name, beside the search field (on a phone it is a strip at the top of the page instead). */}
      {!props.narrow && <SideControl />}
      <span className={styles.spacer} data-header-spacer="" />
      <div className={styles.status} data-header-status="">
        <StatusMenu live={props.live} page={page} demo={rc.demo} onOpenGuide={props.onOpenGuide} narrow={!lineShown} />
        {/* One polite note, spoken when the screen starts opening and never again for a background refresh. */}
        <span className={styles.srOnly} role="status" aria-live="polite" data-status-note="">
          {page.phase === "opening" ? t(page.today ? "status.chip_opening_today" : "status.chip_opening") : ""}
        </span>
        {lineShown && <AssistantLine onOpenGuide={props.onOpenGuide} />}
      </div>
      {props.narrow && (
        <IconButton icon="search" label={t("search.open")} aria-expanded={searching} data-ask-button="" onPress={() => setSearching((on) => !on)} />
      )}
      {!props.narrow && (
        <div className={styles.end}>
          <Button variant="secondary" icon="plus" title={t("handin.open")} onClick={props.onHandIn}>
            <span className={styles.handInText}>{t("handin.open")}</span>
          </Button>
          <MenuButton groups={helpGroups} trigger={<IconButton icon="help" label={t("header.help")} data-feedback-button="" />} />
        </div>
      )}
      <MenuButton
        groups={userMenu}
        trigger={
          <AriaButton className={styles.avatar} aria-label={t("user.open", { name: person })}>
            {initials(person)}
          </AriaButton>
        }
      />
    </header>
    {props.narrow && searching && (
      <div className={styles.searchStrip} data-search-strip="" onBlur={(e) => leftStrip(e.relatedTarget)}>
        <SearchBox
          autoFocus
          onEscape={() => {
            setSearching(false);
            askIcon()?.focus();
          }}
          onOpenRecord={(kind, id) => {
            setSearching(false);
            props.onOpenRecord(kind, id);
          }}
          from={props.askFrom}
          onAsk={(question, from) => {
            setSearching(false);
            if (from) props.onAsk(question, from);
            else props.onAsk(question);
          }}
        />
      </div>
    )}
    </>
  );
}
