// Whose part of a to-do several people own is changing (design 7.5): the list of its owners, and, once a new person is picked with no
// part chosen, the question beside it. Reassign, the to-do's editor and a promise's all ask it here, so a pick is never left out, and
// nobody is taken off, without a word.
import type { S } from "../lib/api";
import { useWords } from "../lib/wording";
import { FormField } from "../ui/FormField";
import { Select } from "../ui/Select";

export function WhosePart(props: {
  id: string;
  owners: S["OpenActionView"]["owners"];
  value: string;
  onChange: (person: string) => void;
  /** What the list is called, when it is not someone's part of a to-do (who a promise was made to). */
  label?: string;
  /** The list takes the cursor when it appears: it is the first field of what the person opened. */
  autoFocus?: boolean;
  /** The question, while a person is picked and nobody's part is. */
  ask: string | null;
}) {
  const { t } = useWords();
  return (
    <FormField id={props.id} label={props.label ?? t("open.reassign.from")}>
      <Select id={props.id} autoFocus={props.autoFocus} aria-describedby={props.ask ? `${props.id}-ask` : undefined} value={props.value} onChange={(e) => props.onChange(e.target.value)}>
        <option value="">{t("person.choose")}</option>
        {props.owners.map((o) => (
          <option key={o.person} value={o.person}>
            {o.name}
          </option>
        ))}
      </Select>
      <div role="status">
        {props.ask && (
          <p id={`${props.id}-ask`} className="problem-note" data-whose-part="">
            {props.ask}
          </p>
        )}
      </div>
    </FormField>
  );
}
