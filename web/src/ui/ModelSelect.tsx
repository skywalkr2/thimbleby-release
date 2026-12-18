// The one list of a service's models to choose from (design 7.0, 7.8): used by the setup step for a new account and by
// "Change AI models" on a saved one, so both offer the same choices the same way. The caller reads the models through
// the one route (`POST /api/ai/models`) and passes the words; a model the account uses now stays in the list even when
// the service no longer lists it, so choosing never drops the current one.
import type { Ref } from "react";
import { FormField } from "./FormField";
import { Select } from "./Select";

/** The value of the "same as the everyday model" choice a harder-work list may carry. */
export const SAME_MODEL = "";

export interface ModelSelectProps {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** The models to offer, as the service lists them. */
  models: { id: string }[];
  /** Models that stay offered whether or not the list holds them (the ones the account uses now). */
  keep?: string[];
  /** The words of the empty choice shown while nothing is picked yet. */
  pickLabel: string;
  /** With this, the list starts with a choice of this name whose value is empty (harder work "same as everyday"). */
  sameLabel?: string;
  /** A line under the list, such as what the chosen model costs. */
  note?: string;
  disabled?: boolean;
  ref?: Ref<HTMLButtonElement>;
}

export function ModelSelect(props: ModelSelectProps) {
  const listed = new Set(props.models.map((m) => m.id));
  const extra = [...new Set(props.keep ?? [])].filter((id) => id !== "" && !listed.has(id));
  const options = [...props.models.map((m) => m.id), ...extra];
  const noteId = `${props.id}-note`;
  return (
    <FormField id={props.id} label={props.label}>
      <Select
        id={props.id}
        ref={props.ref}
        value={props.value}
        disabled={props.disabled}
        aria-describedby={props.note ? noteId : undefined}
        onChange={(e) => props.onChange(e.target.value)}
      >
        {props.value === "" && props.sameLabel === undefined && (
          <option value="" disabled>
            {props.pickLabel}
          </option>
        )}
        {props.sameLabel !== undefined && <option value={SAME_MODEL}>{props.sameLabel}</option>}
        {options.map((id) => (
          <option key={id} value={id}>
            {id}
          </option>
        ))}
      </Select>
      {props.note && (
        <p className="hint" id={noteId}>
          {props.note}
        </p>
      )}
    </FormField>
  );
}
