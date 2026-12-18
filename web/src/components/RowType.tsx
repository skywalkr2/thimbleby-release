// A row's type ("Decide", "At risk", "Look over", "Send") as a small label before its title. Today's one list has no section
// heading to say it, so every row in it says it itself. The word comes from the wording sheet; a setup row has none.
import { useWords } from "../lib/wording";
import styles from "./QueueRowType.module.css";

export function RowType(props: { group: string | null | undefined }) {
  const { t } = useWords();
  if (!props.group || props.group === "setup") return null;
  return (
    <span className={styles.type} data-row-type={props.group}>
      {t(`queue.type.${props.group}`)}
    </span>
  );
}
