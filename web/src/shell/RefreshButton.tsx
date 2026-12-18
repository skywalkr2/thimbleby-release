// The header's Refresh button (design 7.12), beside the status chip on every screen: it reads the screen again, says "Refreshing…" at once
// and does nothing more until the refresh ends. The time the data on screen last arrived is said beside it when there is room, and in the
// chip's popover at every width. On a narrow window it is an icon, named by its words.
import { useMediaQuery } from "../lib/media";
import { time } from "../lib/dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { IconButton } from "../ui/IconButton";
import styles from "./Header.module.css";

export function RefreshButton(props: { live: { refresh: () => void; refreshing?: boolean; lastUpdate: Date | null; failed?: boolean }; showTime: boolean }) {
  const { t } = useWords();
  const wide = useMediaQuery("(min-width: 1024px)");
  const { live } = props;
  const busy = !!live.refreshing;
  return (
    <>
      {wide ? (
        <Button variant="quiet" size="sm" icon="refresh" loading={busy} onClick={live.refresh} data-header-refresh="" className={styles.refresh}>
          {t(busy ? "status.refreshing" : "status.refresh")}
        </Button>
      ) : (
        <IconButton icon="refresh" size="sm" label={t(busy ? "status.refreshing" : "status.refresh")} isDisabled={busy} onPress={live.refresh} data-header-refresh="" aria-busy={busy || undefined} />
      )}
      {props.showTime && live.lastUpdate && !live.failed && (
        <span className={styles.refreshed} data-last-refreshed="">
          {t("live.on", { time: time(live.lastUpdate) })}
        </span>
      )}
    </>
  );
}
