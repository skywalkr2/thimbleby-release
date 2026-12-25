// The one clash panel (design 7.7, 6.32), wherever a clash is opened (Today's row, a Day or Week card, Month's mark, the Timeline): both
// entries with when and where, how far they overlap (or fall short of the travel time) in words, one primary action that offers the
// fix (a note that the person will be late, written into Ask for them to send or change) and, in the menu, opening either entry and
// "It's fine, stop flagging it" (the record Today's clash row makes, so the clash is left out everywhere).
import type { ReactNode } from "react";
import { clockTime } from "../lib/dates";
import { durationWords } from "../lib/duration";
import { requestAsk } from "../lib/ask-request";
import { useNotNow } from "../lib/not-now";
import { useWords } from "../lib/wording";
import { AddressText } from "../ui/AddressText";
import { Button } from "../ui/Button";
import { Definition, DefinitionList } from "../ui/DefinitionList";
import { RowMenu, type MenuAction } from "./RowMenu";
import styles from "./Schedule.module.css";

export interface ClashSide {
  title: string;
  /** Date-times on the person's clock. */
  starts?: string | null;
  ends?: string | null;
  place?: string | null;
  calendar?: ReactNode;
  /** Opens the entry (its details or its page). */
  open?: () => void;
  /** More of the entry itself (what can be done to it), under its facts. */
  extra?: ReactNode;
}

export interface ClashFacts {
  state: "overlap" | "travel";
  /** An overlap's minutes; a travel clash's minutes short. */
  minutes: number;
  /** The minutes the rules ask for between two places. */
  travel: number;
}

/** How the two entries clash, in words: how long they overlap, or how long the way between the places takes. */
export function useClashGap(): (facts: ClashFacts, from?: string | null, to?: string | null) => string {
  const { tn } = useWords();
  return (facts, from, to) => {
    if (facts.state !== "travel") return tn("queue.clash.meta.overlap", facts.minutes);
    const between = Math.max(0, facts.travel - facts.minutes);
    const need = durationWords(facts.travel, tn);
    return from && to ? tn("queue.clash.meta.travel", between, { need, from, to }) : tn("queue.clash.meta.travel_apart", between, { need });
  };
}

/** The words Ask opens with for a clash: a note that the person will be late to the one that starts second. */
export function clashLateRequest(t: (key: string, values?: Record<string, string | number>) => string, state: "overlap" | "travel", sides: { title: string; starts?: string | null }[], dayWord: string): string {
  const later = sides.reduce((best, s) => ((s.starts ?? "") > (best.starts ?? "") ? s : best), sides[0]);
  const other = sides.find((s) => s !== later) ?? sides[1];
  return t(state === "travel" ? "clash.panel.late_request_travel" : "clash.panel.late_request", {
    title: later.title,
    day: dayWord,
    time: later.starts ? clockTime(later.starts) : "",
    other: other.title,
  });
}

export function ClashPanel(props: {
  sides: ClashSide[];
  facts: ClashFacts;
  /** The day the clash is on, as a word ("Tuesday"), for the request's words. */
  dayWord: string;
  /** The clash's line key, when the engine can leave it out as fine (it is a clash line on Today); none hides that choice. */
  fineKey?: string | null;
  /** Called once the clash is marked fine, for a screen that closes the panel. */
  onFine?: () => void;
  /** The primary action is the screen's one filled button by default; a screen that already shows the same action as a filled button beside it passes "secondary". */
  weight?: "primary" | "secondary";
}) {
  const { t } = useWords();
  const notNow = useNotNow();
  const gap = useClashGap();
  const [first, second] = props.sides;
  const request = clashLateRequest(t, props.facts.state, props.sides, props.dayWord);
  const menu: MenuAction[] = [
    ...props.sides.flatMap((s, n): MenuAction[] => (s.open ? [{ id: `open-${n}`, label: t("queue.clash.open_named", { name: s.title }), run: s.open }] : [])),
    ...(props.fineKey ? [{ id: "fine", label: t("queue.clash.fine"), run: () => { notNow(props.fineKey ?? "", t("queue.clash.fine_done")); props.onFine?.(); } }] : []),
  ];
  return (
    <div className={styles.pane} data-clash-panel="">
      <p data-clash-gap="">
        <strong>{gap(props.facts, first?.place, second?.place)}</strong>
      </p>
      {props.sides.map((s, n) => (
        <section key={`${s.title}:${n}`} className={styles.pane} role="group" aria-label={s.title}>
          <h4>{s.title}</h4>
          <DefinitionList>
            <Definition>
              <dt>{t("schedule.pane.when")}</dt>
              <dd>{t("queue.clash.when", { from: s.starts ? clockTime(s.starts) : "", to: s.ends ? clockTime(s.ends) : "" })}</dd>
            </Definition>
            {s.place?.trim() && (
              <Definition>
                <dt>{t("schedule.event.where")}</dt>
                <dd><AddressText text={s.place} /></dd>
              </Definition>
            )}
            {s.calendar && (
              <Definition>
                <dt>{t("schedule.event.calendar")}</dt>
                <dd>{typeof s.calendar === "string" ? <AddressText text={s.calendar} /> : s.calendar}</dd>
              </Definition>
            )}
          </DefinitionList>
          {s.extra}
        </section>
      ))}
      <div className={styles.paneActs}>
        <Button variant={props.weight ?? "primary"} data-clash-late="" onClick={() => requestAsk(request)}>
          {t("clash.panel.late")}
        </Button>
        <RowMenu label={t("clash.panel.label")} actions={menu} />
      </div>
    </div>
  );
}
