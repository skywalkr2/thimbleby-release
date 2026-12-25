// A time zone picked from one list (design 7.8, 7.12): a button that shows the city and opens a list of cities, never a box to
// type in. Typing a city on the button or on the open list, two words too, jumps to it, or to a zone with a word that starts
// so; a large city the list has no zone for, or an old name, jumps to the zone it keeps (`lib/time-zone-cities.json`), and a name
// that is neither changes nothing and says so. The setting holds the zone's id; the person only ever sees cities, with the zone's general name and its offset.
import { useMemo } from "react";
import { zoneChoices, zoneOffset, zoneSearch } from "../lib/time-zones";
import { useWords } from "../lib/wording";
import { Select } from "../ui/Select";

export function TimeZoneSelect(props: {
  id: string;
  value: string;
  /** The ids of the zones to offer. */
  options: string[];
  onChange: (id: string) => void;
  disabled?: boolean;
  describedBy?: string;
}) {
  const { t } = useWords();
  const all = useMemo(() => zoneChoices(props.options.includes(props.value) || !props.value ? props.options : [props.value, ...props.options]), [props.options, props.value]);
  return (
    <Select
      id={props.id}
      value={props.value}
      disabled={props.disabled}
      aria-describedby={props.describedBy}
      filter={false}
      noMatch={(typed) => t("time_zone.no_city", { typed })}
      onChange={(e) => props.onChange(e.target.value)}
    >
      {all.map((c) => (
        <option key={c.id} value={c.id} data-search={zoneSearch(c.id)}>
          {c.id.includes("/") ? `${c.label} ${zoneOffset(c.id)}`.trim() : c.label}
        </option>
      ))}
    </Select>
  );
}
