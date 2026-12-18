// The hours each side keeps for what the assistant adds to Today on its own (design 6.35): one row for Personal and one
// for each job or business, each a list to pick from (working hours, or any time outside quiet hours). A choice applies at
// once and has Undo, like any setting.
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, ApiError, type S } from "../lib/api";
import { useConnection } from "../lib/connection";
import { problemText } from "../lib/problem";
import { useAfterSave } from "../lib/settings-save";
import { useWords } from "../lib/wording";
import { Select } from "../ui/Select";
import { RowList } from "../ui/RowList";
import styles from "./BusinessSides.module.css";

type Hours = "working" | "any";

export function SideHours(props: { state: S["BusinessState"] }) {
  const { t } = useWords();
  const client = useQueryClient();
  const afterSave = useAfterSave();
  const offline = useConnection().offline;
  const [problem, setProblem] = useState("");
  const { state } = props;
  const rows: Array<{ id: string; name: string; hours: Hours }> = [
    ...(state.personal ? [{ id: state.personal, name: state.personal_name ?? t("sides.filter.personal"), hours: (state.personal_hours ?? "any") as Hours }] : []),
    ...(state.sides ?? []).map((s) => ({ id: s.project, name: s.name, hours: (s.hours ?? "working") as Hours })),
  ];
  if (rows.length === 0) return null;
  const choose = async (id: string, hours: Hours) => {
    setProblem("");
    try {
      const saved = await api.setSideHours(id, { hours });
      await afterSave(saved, { message: t("settings.hours.saved") });
      await client.invalidateQueries({ queryKey: ["business"] });
      await client.invalidateQueries({ queryKey: ["today", "held"] });
    } catch (err) {
      setProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    }
  };
  return (
    <section aria-labelledby="side-hours">
      <h3 id="side-hours" className={styles.sides}>
        {t("settings.hours.title")}
      </h3>
      <p className="hint">{t("settings.hours.intro")}</p>
      <RowList>
        {rows.map((row) => (
          <li key={row.id} className={styles.hoursRow} data-side-hours={row.id}>
            <span id={`side-hours-${row.id}`}>{row.name}</span>
            <Select value={row.hours} disabled={offline} aria-labelledby={`side-hours-${row.id}`} onChange={(e) => void choose(row.id, e.target.value as Hours)}>
              <option value="working">{t("settings.hours.working")}</option>
              <option value="any">{t("settings.hours.any")}</option>
            </Select>
          </li>
        ))}
      </RowList>
      {problem && (
        <p className="problem-note" role="alert">
          {problem}
        </p>
      )}
    </section>
  );
}
