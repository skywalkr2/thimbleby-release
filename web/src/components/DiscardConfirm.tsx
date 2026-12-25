// Leaving a screen with something typed in a form on it (design 7.8): the drawer's question, for a form that is no drawer. The safe
// answer is the one the cursor starts on.
import { useId } from "react";
import { Heading } from "react-aria-components";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { DialogFooter, ModalPanel } from "./ModalPanel";

export function DiscardConfirm(props: { onKeep: () => void; onDiscard: () => void }) {
  const { t } = useWords();
  const titleId = useId();
  return (
    <ModalPanel titleId={titleId} onClose={props.onKeep}>
      <Heading slot="title" id={titleId}>
        {t("drawer.discard_ask")}
      </Heading>
      <DialogFooter>
        <Button autoFocus onClick={props.onKeep}>
          {t("drawer.keep_editing")}
        </Button>
        <Button variant="danger" onClick={props.onDiscard}>
          {t("drawer.discard")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  );
}
