// The words an answer rests on (design 6.25, 7.14): each quoted line, as a control that opens the saved input it came from at that
// quote in the shared read-only reader, and takes the cursor back to the line when the reader closes. A line that stands in another
// record (a to-do, a question, a person, a project) names that record, which opens it. One that rests on the guide or the settings
// says which of the two, and one whose place isn't known says only that.
import { SaidRecords } from "../components/SaidRecords";
import type { S } from "../lib/api";
import { useWords } from "../lib/wording";
import { SourceOpener } from "./SourceReader";

const NAMED = new Set(["action", "question", "person", "project"]);

/** Whether a cite's `source` names a saved input (its id) and not another place the words came from. */
const isSavedInput = (source?: string | null): boolean => !!source && /^SRC-\d+$/.test(source);

export function Cites(props: { cites: S["CiteView"][] }) {
  const { t } = useWords();
  const place = (cite: S["CiteView"]) => {
    if (cite.record) return <SaidRecords text={t(`source.cite.record.${NAMED.has(cite.record.kind) ? cite.record.kind : "other"}`, { title: cite.record.words })} named={[cite.record]} />;
    return t(`source.cite.${cite.source === "note" ? "note" : (cite.place ?? "no_source")}`);
  };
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
              <span>{`“${cite.quote}”`}</span> <span className="hint">{place(cite)}</span>
            </>
          )}
        </li>
      ))}
    </ul>
  );
}
