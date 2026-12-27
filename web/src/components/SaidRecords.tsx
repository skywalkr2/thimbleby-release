// A sentence the assistant wrote that names records of the workspace (design 7.0): each record's title in it opens the record, and
// one on a side the screen isn't showing is said in plain words instead. The server has already put the titles in, so the text alone
// reads right wherever it is copied to.
import { Fragment, type ReactElement } from "react";
import type { S } from "../lib/api";
import { useSideFilter } from "../lib/sides";
import { recordView, viewHref } from "../lib/views";

/** The kinds of record that open at an address of their own. */
const OPENS = new Set(["action", "question", "project", "person", "fact", "event", "note"]);

export function SaidRecords(props: { text: string; named?: S["SaidRecordView"][] }) {
  const { shows } = useSideFilter();
  let parts: (string | ReactElement)[] = [props.text];
  for (const one of props.named ?? []) {
    const said = shows(one.side) ? OPENS.has(one.kind) ? <a href={viewHref(recordView(one.kind, one.id))}>{one.words}</a> : one.words : one.instead;
    parts = parts.flatMap((part) =>
      typeof part === "string" ? part.split(one.words).flatMap((piece, i) => (i ? [<Fragment key={`${one.id}-${i}`}>{said}</Fragment>, piece] : [piece])) : [part],
    );
  }
  return <>{parts}</>;
}
