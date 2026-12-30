// A row's type ("Decide", "At risk", "Look over", "Send") as a small label before its title. Today's one list has no section
// heading to say it, so every row in it says it itself. The word comes from the wording sheet; a setup row has none. A kind
// whose own verb is another (an offered area is started, not looked over) has its own word, and a title that starts with the word says it for both, so a row never says two verbs.
import { useWords } from "../lib/wording";
import styles from "./QueueRowType.module.css";

export function RowType(props: { group: string | null | undefined; kind?: string | null; title?: string }) {
  const { t, has } = useWords();
  if (!props.group || props.group === "setup") return null;
  const word = props.kind && has(`queue.type.kind.${props.kind}`) ? t(`queue.type.kind.${props.kind}`) : t(`queue.type.${props.group}`);
  if (props.title?.startsWith(`${word} `)) return null;
  return (
    <span className={styles.type} data-row-type={props.group}>
      {word}
    </span>
  );
}
