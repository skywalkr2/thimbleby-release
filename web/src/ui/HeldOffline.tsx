// A part of a screen whose every control asks the app's server for something: while the app can't be reached all of it is held, as a
// setting's own box is, and what was read stays readable. It has no look of its own; what folds and unfolds keeps working.
import type { ReactNode } from "react";
import { useConnection } from "../lib/connection";
import styles from "./HeldOffline.module.css";

export function HeldOffline(props: { children: ReactNode }) {
  const offline = useConnection().offline;
  return (
    <fieldset role="presentation" className={styles.held} disabled={offline} data-held-offline={offline ? "" : undefined}>
      {props.children}
    </fieldset>
  );
}
