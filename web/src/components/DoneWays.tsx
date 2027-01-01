// The two ways a to-do leaves the list, in one pair of words used wherever a to-do is shown (design 7.6): marking it done says it is finished
// and counts as done; Drop says it is no longer needed and doesn't count. The circle and a Done button say theirs in a hint beside
// them, when the pointer rests on them or the keyboard reaches them (read out by a screen reader as their description); a menu
// says both under their names; and the message after the press says which of the two it was, which is what tells on a touch screen.
import { Focusable } from "react-aria-components";
import { useWords } from "../lib/wording";
import { Button, type ButtonProps } from "../ui/Button";
import { RoundCheck, type RoundCheckProps } from "../ui/RoundCheck";
import { Tooltip } from "../ui/Tooltip";
import type { MenuAction } from "./RowMenu";

/** The circle before a to-do. `text` is the to-do's own words, which name the button. */
export function DoneCheck(props: Omit<RoundCheckProps, "label" | "tip"> & { text: string }) {
  const { t } = useWords();
  const { text, ...rest } = props;
  return <RoundCheck {...rest} label={t("today.todo.done_named", { text })} tip={t("todo.done_tip")} />;
}

/** A button that marks a to-do done, where there is no circle. Its hint is under it: in a narrow window the to-do's words are right above. */
export function DoneButton(props: ButtonProps) {
  const { t } = useWords();
  const { "aria-describedby": also, ...rest } = props;
  return (
    <Tooltip text={t("todo.done_tip")} placement="bottom">
      <Focusable>
        <Described {...rest} also={also} />
      </Focusable>
    </Tooltip>
  );
}

/** The button with the description it has of its own and the hint's, which comes from around it. */
function Described({ also, ...rest }: ButtonProps & { also?: string }) {
  return <Button {...rest} aria-describedby={[also, rest["aria-describedby"]].filter(Boolean).join(" ") || undefined} />;
}

/** The menu's entry that marks a to-do done, with what it means under it, beside the one for Drop (`useDropAction`). */
export function useDoneEntry(): (run: () => void, label?: string) => MenuAction {
  const { t } = useWords();
  return (run, label) => ({ id: "done", label: label ?? t("open.mark_done"), note: t("todo.done_note"), run });
}
