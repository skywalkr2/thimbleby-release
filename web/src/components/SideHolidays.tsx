// The Holidays section of a work side's page (design 5.1): each holiday on the workspace's calendar as this side keeps it, taken off
// or worked, marked as the person's own choice or as following the calendar. Each row is a pick of three; a change acts at once
// with Undo. The Personal side keeps the calendar as it is and has no section.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useAct } from "../lib/act";
import { api, type S } from "../lib/api";
import { useSides } from "../lib/sides";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Row } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { Select } from "../ui/Select";
import styles from "./SideHolidays.module.css";

type Pick = "off" | "work" | "calendar";

export function SideHolidays(props: { side: string }) {
  const { t, tn } = useWords();
  // The list is one line ("12 holidays on your calendar · Change") until the person opens it.
  const [open, setOpen] = useState(false);
  const act = useAct();
  const { sides } = useSides();
  const isSide = sides.some((s) => s.project === props.side);
  const list = useQuery({ queryKey: ["side-holidays", props.side], queryFn: () => api.sideHolidays(props.side), enabled: isSide });
  if (!isSide || !list.data || list.data.personal) return null;
  const { holidays, read_version } = list.data;

  const choose = (h: S["SideHolidayView"], pick: Pick) => {
    const observed = pick === "calendar" ? null : pick === "off";
    const message = t(pick === "off" ? "side.holidays.set_off" : pick === "work" ? "side.holidays.set_work" : "side.holidays.set_calendar", { name: h.label });
    void act(
      () => api.setSideHoliday(props.side, h.name, { observed, read_version }),
      (result) => ({ message, undo: () => api.undo(result.changeset) }),
      undefined,
      { key: `side-holiday:${props.side}:${h.name}`, kinds: ["project"] },
    );
  };

  return (
    <section aria-labelledby="side-holidays" className="record-section" data-side-holidays="">
      <div className="heading">
        <h2 id="side-holidays">{t("side.holidays.title")}</h2>
      </div>
      {holidays.length === 0 && <p className="hint">{t("side.holidays.empty")}</p>}
      {holidays.length > 0 && (
        <p className="hint" data-holidays-summary="">
          {tn("side.holidays.summary", holidays.length)}{" "}
          <Button size="sm" variant="quiet" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
            {open ? t("side.holidays.hide") : t("side.holidays.change")}
          </Button>
        </p>
      )}
      {holidays.length > 0 && open && <p className="hint">{t("side.holidays.intro")}</p>}
      {holidays.length > 0 && open && (
        <RowList>
          {holidays.map((h) => (
            <Row
              key={h.name}
              title={h.label}
              metaLines={[h.chosen ? t("side.holidays.chosen") : t("side.holidays.from_calendar")]}
              primary={
                <div className={styles.pick}>
                  <Select
                    aria-label={t("side.holidays.pick", { name: h.label })}
                    value={h.observed ? "off" : "work"}
                    onChange={(e) => choose(h, e.target.value as Pick)}
                  >
                    <option value="off">{t("side.holidays.off")}</option>
                    <option value="work">{t("side.holidays.work")}</option>
                    {h.chosen && <option value="calendar">{t("side.holidays.calendar")}</option>}
                  </Select>
                </div>
              }
            />
          ))}
        </RowList>
      )}
    </section>
  );
}
