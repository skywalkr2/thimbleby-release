// The sidebar (design 7.1, 7.13): Today with its count, then Work, then Records, then Sources, Add-ons and Settings at the
// bottom. Every entry is a real link, so it can be bookmarked, opened in a new tab and reached with Back. It is 232px with
// labels while the page has room for two columns beside it (lib/widths.ts), and a 64px icon rail below that, where each icon has a
// tooltip with its whole name (on hover and on keyboard focus). The person can collapse it, remembered on this device; in a narrow
// window it gives way first, also when they had it open, and opens again by itself; there the toggle opens it for as long as the window is narrow. It holds no side: the side the screens show is the header's "Filter by side", and each side's page is reached from Projects.
import { useState } from "react";
import { Link } from "react-aria-components";
import { useMediaQuery } from "../lib/media";
import { MENU_QUERY } from "../lib/widths";
import { viewHref, type View } from "../lib/views";
import { useWords } from "../lib/wording";
import { GroupLabel } from "../ui/GroupLabel";
import { Icon } from "../ui/Icon";
import { IconButton } from "../ui/IconButton";
import { Tooltip } from "../ui/Tooltip";
import { isCurrent, useNav, type NavEntry } from "./nav";
import { NavCount, navName } from "./NavCount";
import styles from "./Sidebar.module.css";

const KEY = "cockpit:sidebar";

function saved(): "collapsed" | "expanded" | null {
  try {
    const v = window.localStorage.getItem(KEY);
    return v === "collapsed" || v === "expanded" ? v : null;
  } catch {
    return null;
  }
}

/** Whether the sidebar shows labels: with room for it, unless the person collapsed it on this device; without, only while they have it open. */
export function useSidebarMode(): { expanded: boolean; toggle: () => void } {
  const wide = useMediaQuery(MENU_QUERY);
  const [pref, setPref] = useState(saved);
  // Opened in a window with no room for it, until the window has room again.
  const [openHere, setOpenHere] = useState(false);
  if (wide && openHere) setOpenHere(false);
  const expanded = wide ? pref !== "collapsed" : openHere;
  const toggle = () => {
    if (!wide) return setOpenHere(!openHere);
    const next = expanded ? "collapsed" : "expanded";
    setPref(next);
    try {
      window.localStorage.setItem(KEY, next);
    } catch {
      // Storage can be blocked; the choice then lasts until the page closes.
    }
  };
  return { expanded, toggle };
}

function Entry(props: { entry: NavEntry; current: View; sub?: boolean }) {
  const { entry } = props;
  const link = (
    <Link
      href={viewHref(entry.view)}
      className={[styles.entry, props.sub ? styles.sub : "", entry.count ? styles.counted : ""].filter(Boolean).join(" ")}
      aria-current={isCurrent(entry, props.current) ? "page" : undefined}
      aria-label={entry.count ? navName(entry) : undefined}
      data-view={entry.view}
    >
      {entry.icon ? <Icon name={entry.icon} size={20} /> : <span className={styles.glyph} aria-hidden="true">{entry.glyph}</span>}
      <span className={styles.label}>
        {entry.label}
      </span>
      <NavCount entry={entry} className={styles.count} />
    </Link>
  );
  // The whole name, and what the count counts, shows in the shared tooltip on hover and on keyboard focus: a long label wraps onto a
  // second line, on the icon rail the name is the only thing that tells the icons apart, and a sighted mouse user sees what a figure counts.
  return (
    <span className={styles.titled}>
      <Tooltip text={navName(entry)} placement="right">{link}</Tooltip>
    </span>
  );
}

export function Sidebar(props: { current: View; expanded: boolean; onToggle: () => void }) {
  const { t } = useWords();
  const nav = useNav();
  const rail = !props.expanded;
  const entry = (e: NavEntry) => <Entry key={e.view} entry={e} current={props.current} sub={!!e.sub && !rail} />;
  return (
    <nav className={[styles.side, rail ? styles.rail : ""].filter(Boolean).join(" ")} aria-label={t("nav.label")}>
      <div className={styles.group}>
        {entry(nav.today)}
        {entry(nav.schedule)}
      </div>
      {/* With no side beside Personal the group has no heading, only a name for screen readers. */}
      <div className={styles.group} role="group" aria-label={nav.justMe ? nav.workTitle : undefined} aria-labelledby={nav.justMe ? undefined : "nav-work"}>
        {!nav.justMe && (
          <GroupLabel as="span" id="nav-work" className={styles.title}>
            {nav.workTitle}
          </GroupLabel>
        )}
        {nav.work.map(entry)}
      </div>
      <div className={styles.group} role="group" aria-labelledby="nav-records">
        <GroupLabel as="span" id="nav-records" className={styles.title}>
          {t("nav.records")}
        </GroupLabel>
        {nav.records.map(entry)}
      </div>
      <div className={styles.bottom}>
        {nav.bottom.map((e) => entry(e))}
        <div className={styles.toggle}>
          {/* The toggle says which way it goes, and whether the menu is open; it never opens on hover. */}
          <IconButton
            icon={props.expanded ? "panel-left-close" : "panel-left-open"}
            label={t(props.expanded ? "nav.collapse" : "nav.expand")}
            aria-expanded={props.expanded}
            iconSize={20}
            onPress={props.onToggle}
            data-sidebar-toggle=""
          />
        </div>
      </div>
    </nav>
  );
}
