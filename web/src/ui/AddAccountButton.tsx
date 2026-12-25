// The one button that takes the person to adding an AI account, wherever a screen says there is none: it opens the AI accounts
// section of Settings, where adding one starts.
import { useWords } from "../lib/wording";
import { settingsView, toHash } from "../lib/views";
import { Button } from "./Button";

export function AddAccountButton(props: { /** The words when the line beside it already says "AI account" ("Add one"). */ label?: string; size?: "sm"; /** Runs first (a dialog closing). */ onPress?: () => void }) {
  const { t } = useWords();
  return (
    <Button
      size={props.size}
      data-add-account=""
      onClick={() => {
        props.onPress?.();
        window.location.hash = toHash(settingsView("ai"));
      }}
    >
      {props.label ?? t("queue.act.add_account")}
    </Button>
  );
}
