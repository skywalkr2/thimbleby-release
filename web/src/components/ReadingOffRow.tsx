// Today's line for a connection that can't be read because the add-on it needs isn't running (design 6.12, 7.9): reading has
// stopped, and nothing else on the screen says so. It starts with the verb, names the add-on the way Add-ons does, and opens
// Add-ons, where it is turned on or found. One line for each add-on, however many connections need it.
import { useAddonName } from "../lib/addon-names";
import type { ReadingOff } from "../lib/reading-off";
import { settingsView, type View } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Row } from "../ui/Row";

export function ReadingOffRows(props: { off: readonly ReadingOff[]; onView?: (view: View) => void }) {
  return (
    <>
      {props.off.map((off) => (
        <ReadingOffRow key={off.plugin} off={off} onView={props.onView} />
      ))}
    </>
  );
}

function ReadingOffRow(props: { off: ReadingOff; onView?: (view: View) => void }) {
  const { t, tn } = useWords();
  const { off } = props;
  const name = useAddonName()(off.plugin);
  return (
    <Row
      aria-label={name}
      data-reading-off={off.plugin}
      title={tn(off.installed ? "today.reading_off.turn_on" : "today.reading_off.install", off.count, { name })}
      oneLine
      primary={
        <Button size="sm" variant="primary" data-key="primary" onClick={() => props.onView?.(settingsView("addons"))}>
          {t("today.reading_off.open")}
        </Button>
      }
    />
  );
}
