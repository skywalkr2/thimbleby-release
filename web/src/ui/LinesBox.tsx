// A box for a list typed or pasted one thing to a line: it grows with its lines up to a dozen, so the whole of an ordinary list is in
// sight, and scrolls only past that.
import { useRef, type ComponentPropsWithoutRef } from "react";
import { useFitHeight } from "../lib/fit-height";
import styles from "./LinesBox.module.css";

export function LinesBox(props: Omit<ComponentPropsWithoutRef<"textarea">, "value" | "className"> & { value: string }) {
  const box = useRef<HTMLTextAreaElement>(null);
  useFitHeight(box, props.value);
  return <textarea {...props} ref={box} className={styles.box} data-lines-box="" />;
}
