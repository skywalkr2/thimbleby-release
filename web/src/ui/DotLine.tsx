// A line of short facts about a thing with a "·" between them, and the side it is on at its end. A separator never ends a line: it goes
// to the next line with the words it stands before. The side has its own dot, which already sets it off, so no "·" stands before it.
import { Fragment, type ReactNode } from "react";
import { AddressText } from "./AddressText";
import { SideMark } from "./SideMark";
import styles from "./DotLine.module.css";

/** The separator: the line may break before it and never after it. */
const DOT = " ·\u00a0";

export function DotLine(props: { parts: ReactNode[]; side?: string | null }) {
  const parts = props.parts.filter((p) => p !== null && p !== undefined && p !== false && p !== "");
  return (
    <>
      {parts.map((part, i) => (
        <Fragment key={i}>
          {i > 0 && DOT}
          {typeof part === "string" ? <AddressText text={part} /> : part}
        </Fragment>
      ))}
      {props.side && parts.length > 0 && <span className={styles.room}> </span>}
      {props.side && <SideMark side={props.side} />}
    </>
  );
}
