// The verb a line of Today starts with when its title has none of its own ("Decide", "Check", "Look over"), as a small label before
// the title. Which lines have one is settled in one place, by kind (`lib/line-verb.ts`), so no line says two verbs or none.
import type { LineVerb } from "../lib/line-verb";
import { useWords } from "../lib/wording";
import styles from "./QueueRowType.module.css";

export function RowType(props: { verb: LineVerb | null }) {
  const { t } = useWords();
  if (!props.verb) return null;
  return (
    <span className={styles.type} data-row-type={props.verb}>
      {t(`queue.type.${props.verb}`)}
    </span>
  );
}
