// Words that may hold an email address, written so the address is read as one thing: it stays whole and goes to the next line when it
// doesn't fit where it is. Only one that is wider than the whole line is cut, first after its "@", then after a dot, never in the
// middle of a word. The text itself stays as given, so copying it copies the address. Everything else is as given; a web address may
// break after a dot.
import { Fragment, type ReactNode } from "react";
import styles from "./AddressText.module.css";

const DOTS = /(?<=[.])(?=[^\s.])/;

const atDots = (text: string): ReactNode =>
  text.split(DOTS).map((part, i) => (
    <Fragment key={i}>
      {i > 0 && <wbr />}
      {part}
    </Fragment>
  ));

export function AddressText(props: { text: string }): ReactNode {
  return (
    <>
      {props.text.split(/(\s+)/).map((piece, i) => {
        // What touches the address (a bracket, a comma) goes with it.
        const at = /\S@\S/.test(piece) ? piece.indexOf("@") + 1 : 0;
        if (at > 0)
          return (
            <span key={i} className={styles.whole} data-address="">
              <span className={styles.whole}>{atDots(piece.slice(0, at))}</span>
              <span className={styles.whole}>{atDots(piece.slice(at))}</span>
            </span>
          );
        return <Fragment key={i}>{/\S\.\S/.test(piece) ? atDots(piece) : piece}</Fragment>;
      })}
    </>
  );
}
