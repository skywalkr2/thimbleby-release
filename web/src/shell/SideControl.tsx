// The one "Filter by side" control (design 6.32, 7.1): in the header at every width from a tablet up, and in a strip of its own at
// the top of the page on a phone. It names the side picked on one line, with its dot, a name too long for it cut there and whole on hover
// and in the control's own name (a phone's strip wraps it instead), and opens a list
// headed "Choose a side": All, Personal, each side in the person's order with its views under it, and Not assigned when a connection
// serves no side. A choice is a radio, so the pick is told by its mark and not by color alone; it applies at once to every screen
// (the one shared pick, lib/sides), and Done, Escape or a click outside closes the list. A radio says it is checked as it is picked,
// and the button the focus goes back to names the new pick, so nothing else is announced. A screen that counts what waits under a
// choice hands its counts to lib/side-counts, and each choice says its number. A person with nothing beside Personal has no control.
import { useEffect, useState } from "react";
import { Button as AriaButton, DialogTrigger, Radio, RadioGroup } from "react-aria-components";
import { countText } from "../lib/counts";
import { useSideSlot } from "../lib/marks";
import { useShownSideCounts } from "../lib/side-counts";
import { UNASSIGNED, useSideFilter, type SideChoice } from "../lib/sides";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { MarkDot } from "../ui/MarkDot";
import { Popover } from "../ui/Popover";
import styles from "./SideControl.module.css";

export interface SideRow {
  value: SideChoice;
  label: string;
  /** The whole name, for the button and a screen reader: a view's name with its side's ("Shop: Orders"). */
  full: string;
  /** The side's place in the person's order, for its dot; none for All and Not assigned. */
  slot: number | null;
  /** A view, drawn a step in under its side. */
  sub: boolean;
  count: number;
}

/** Every choice of the side filter, in order, with the number the screen showing counts under it. */
export function useSideRows(): SideRow[] {
  const { t } = useWords();
  const filter = useSideFilter();
  const slotOf = useSideSlot();
  const count = useShownSideCounts();
  const row = (value: SideChoice, label: string, side: string | null, full = label): SideRow => ({ value, label, full, slot: side ? slotOf(side) : null, sub: full !== label, count: count(value) });
  return [
    row("all", t("sides.filter.all"), null),
    // A side's views follow it, a step in, each named with its side for the button and a screen reader.
    ...filter.options.flatMap((o) => [row(o.id, o.name, o.id), ...filter.views.filter((v) => v.side === o.id).map((v) => row(v.id, v.name, o.id, t("sides.filter.view", { side: v.sideName, view: v.name })))]),
    ...(filter.unassigned ? [row(UNASSIGNED, t("sides.filter.unassigned"), null)] : []),
  ];
}

/** The list of choices inside the open control: one radio each, the picked one marked, the dot beside the name. */
function SideChoices(props: { rows: SideRow[]; picked: SideChoice; onPick: (choice: SideChoice) => void }) {
  const { t, tn } = useWords();
  const { rows, picked } = props;
  return (
    <RadioGroup className={styles.group} value={picked} onChange={(v) => props.onPick(v as SideChoice)} aria-label={t("sides.control.heading")} data-side-choices="">
      {rows.map((r) => (
        <Radio
          key={r.value}
          value={r.value}
          // The list opens on the choice in force, so arrows move from where the person is.
          autoFocus={r.value === picked}
          className={[styles.option, r.sub ? styles.sub : ""].filter(Boolean).join(" ")}
          aria-label={r.count ? `${r.full}, ${tn("sides.filter.waiting", r.count)}` : r.sub ? r.full : undefined}
          data-side-option={r.value}
          data-sub={r.sub ? "" : undefined}
        >
          {({ isSelected }) => (
            <>
              <span className={styles.radio} data-checked={isSelected ? "" : undefined} aria-hidden="true">
                {isSelected && <Icon name="check" size={14} />}
              </span>
              {r.slot !== null ? <MarkDot kind="side" slot={r.slot} /> : <span className={styles.noDot} aria-hidden="true" />}
              <span className={styles.name} data-side-name="">{r.label}</span>
              {r.count ? (
                <span className={styles.count} aria-hidden="true">
                  {countText(r.count)}
                </span>
              ) : null}
            </>
          )}
        </Radio>
      ))}
    </RadioGroup>
  );
}

// The control on screen, so another part of a screen (the Schedule's "+N more" beside its key to the sides' colors) can open its list.
let opener: (() => void) | null = null;

/** Opens the "Filter by side" list, where the control is drawn. Returns whether there was one to open. */
export function openSideControl(): boolean {
  if (!opener) return false;
  opener();
  return true;
}

/** The control. `strip` draws it as a full-width row (a phone's strip under the header); otherwise it sits in the header's row. */
export function SideControl(props: { strip?: boolean }) {
  const { t } = useWords();
  const filter = useSideFilter();
  const rows = useSideRows();
  const [open, setOpen] = useState(false);
  const drawn = filter.offered && filter.ready;
  useEffect(() => {
    if (!drawn) return;
    const mine = () => setOpen(true);
    opener = mine;
    return () => {
      if (opener === mine) opener = null;
    };
  }, [drawn]);
  if (!filter.offered) return null;
  const className = [styles.control, props.strip ? styles.strip : ""].filter(Boolean).join(" ");
  // The pick names a view or a side the list holds only once both are read: until then a placeholder holds the room, so the name
  // never changes under a click.
  if (!filter.ready) return <span className={className} aria-hidden="true" data-side-control="" data-side-pending="" />;
  const current = rows.find((r) => r.value === filter.picked) ?? rows[0];
  const name = current.full;
  return (
    <div className={className} title={props.strip ? undefined : name} data-side-control="">
      <DialogTrigger isOpen={open} onOpenChange={setOpen}>
        <AriaButton className={styles.trigger} aria-label={t("sides.control.name", { name })} data-side-select="">
          <span className={styles.label}>
            <Icon name="filter" size={14} />
            {t("sides.control.label")}
          </span>
          <span className={styles.value}>
            {current.slot !== null && <MarkDot kind="side" slot={current.slot} />}
            <span className={styles.current} data-side-current="">
              {name}
            </span>
            <Icon name="chevron-down" size={16} className={styles.caret} />
          </span>
        </AriaButton>
        <Popover label={t("sides.control.heading")} size="sm" placement="bottom end" className={styles.panel}>
          {(close) => (
            <>
              <h2 className={styles.heading}>
                {t("sides.control.heading")}
              </h2>
              <SideChoices rows={rows} picked={filter.picked} onPick={filter.set} />
              <p className={styles.hint}>{t("sides.control.hint")}</p>
              <div className={styles.done}>
                <Button variant="secondary" onClick={close} data-side-done="">
                  {t("sides.control.done")}
                </Button>
              </div>
            </>
          )}
        </Popover>
      </DialogTrigger>
    </div>
  );
}
