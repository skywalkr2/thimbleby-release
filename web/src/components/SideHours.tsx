// When the assistant may add things to Today by itself for one side (design 6.35): a list to pick from, working hours or any
// time outside quiet hours, shown in that side's own row on the Your business page. A choice applies at once and has Undo,
// like any setting.
import { useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type S } from "../lib/api";
import { useConnection } from "../lib/connection";
import { problemText } from "../lib/problem";
import { useAfterSave } from "../lib/settings-save";
import { useWords } from "../lib/wording";
import { Select } from "../ui/Select";

export type Hours = "working" | "any";

/** The hours a side keeps: its own when it has chosen, else working hours for a job or business and any time for Personal. */
export const sideHours = (state: S["BusinessState"], id: string): Hours =>
  id === state.personal ? ((state.personal_hours ?? "any") as Hours) : (((state.sides ?? []).find((s) => s.project === id)?.hours ?? "working") as Hours);

export function SideHoursPicker(props: { id: string; name: string; hours: Hours; onProblem: (text: string) => void }) {
  const { t } = useWords();
  const client = useQueryClient();
  const afterSave = useAfterSave();
  const offline = useConnection().offline;
  const choose = async (hours: Hours) => {
    props.onProblem("");
    try {
      const saved = await api.setSideHours(props.id, { hours });
      await afterSave(saved, { message: t("settings.hours.saved") });
      await client.invalidateQueries({ queryKey: ["business"] });
      await client.invalidateQueries({ queryKey: ["today", "held"] });
    } catch (err) {
      props.onProblem(err instanceof ApiError && err.detail ? err.detail : problemText(err, t));
    }
  };
  return (
    <span data-side-hours={props.id}>
      <Select value={props.hours} disabled={offline} aria-label={t("settings.hours.named", { name: props.name })} onChange={(e) => void choose(e.target.value as Hours)}>
        <option value="working">{t("settings.hours.working")}</option>
        <option value="any">{t("settings.hours.any")}</option>
      </Select>
    </span>
  );
}
