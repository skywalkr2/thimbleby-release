// The words an answer rests on (design 6.25, 7.14): each quoted line, as a control that opens the saved input it came from at that
// quote in the shared read-only reader, and takes the cursor back to the line when the reader closes. A line that rests on the guide
// or the settings has no saved input, so it says so and offers nothing to open.
import { useWords } from "../lib/wording";
import { SourceOpener } from "./SourceReader";

/** Whether a cite's `source` names a saved input (its id) and not another place the words came from. */
const isSavedInput = (source?: string | null): boolean => !!source && /^SRC-\d+$/.test(source);

export function Cites(props: { cites: { quote: string; source?: string | null }[] }) {
  const { t } = useWords();
  return (
    <ul className="plain-list" data-cites="">
      {props.cites.map((cite, i) => (
        <li key={i}>
          {cite.source && isSavedInput(cite.source) ? (
            <SourceOpener source={cite.source} quote={cite.quote}>
              {`“${cite.quote}”`}
            </SourceOpener>
          ) : (
            <>
              <span>{`“${cite.quote}”`}</span> <span className="hint">{t(cite.source === "note" ? "source.cite.note" : "source.cite.no_source")}</span>
            </>
          )}
        </li>
      ))}
    </ul>
  );
}
