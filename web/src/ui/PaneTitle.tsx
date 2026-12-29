// The title of a pane or a drawer that is about one thing (design 7.13), three lines at most. With `href` it opens that thing's own page and is a whole
// sentence as often as a name (a to-do), so it is drawn as heading text of three lines at most, with its whole text on hover and focus,
// and is underlined only then: four underlined lines of heading are read as a block of links. Its whole text is always there for a
// screen reader.
import { ClampedText } from "./ClampedText";
import styles from "./PaneTitle.module.css";

export function PaneTitle(props: { title: string; href?: string }) {
  // A title that is a whole message would otherwise fill the pane, which is no taller than the window, and push the rest out of reach.
  if (!props.href) return <ClampedText text={props.title} lines={3} />;
  return (
    <ClampedText text={props.title} lines={3} focusable={false} className={styles.title}>
      <a href={props.href}>{props.title}</a>
    </ClampedText>
  );
}
