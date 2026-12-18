// Removing something the person set up asks first (UI rules): a dialog that names what goes, says what stays, and has one
// way to go on and one to cancel. The cursor starts on its heading (ModalPanel), and Escape cancels.
import { useRef, useState, useId, type ReactNode } from "react";
import { Heading } from "react-aria-components";
import { Button } from "../ui/Button";
import { DialogFooter, ModalPanel } from "./ModalPanel";
import { useWords } from "../lib/wording";

export function ConfirmRemove(props: {
  title: string;
  /** What goes, and what stays. */
  children: ReactNode;
  /** The words on the button that goes on. */
  go: string;
  busy?: boolean;
  onGo: () => void;
  onCancel: () => void;
}) {
  const { t } = useWords();
  const titleId = useId();
  return (
    <ModalPanel titleId={titleId} onClose={props.onCancel}>
      <Heading slot="title" id={titleId} level={2}>
        {props.title}
      </Heading>
      {props.children}
      <DialogFooter>
        <Button autoFocus onClick={props.onCancel}>
          {t("action.cancel")}
        </Button>
        <Button variant="danger" loading={props.busy} onClick={props.onGo}>
          {props.go}
        </Button>
      </DialogFooter>
    </ModalPanel>
  );
}

/** What a removal that deletes a saved sign-in says before it goes on. */
export type SignInWords = { title: string; text: string; go: string };

/** How a removal reports back to the guard: done, failed, or refused because the server found it would delete a saved
 * sign-in at once and had no yes (HTTP 428). */
export type RemovalResult = boolean | "refused";

/**
 * The one place a removal asks before it deletes a saved sign-in. It asks first when the row says so
 * (`removal_deletes_sign_in`); otherwise it removes at once, and if the server finds, at the moment of removal, that it
 * would delete a sign-in anyway (a screen that was out of date) it asks then. Its button sends the person's yes.
 */
export function useSignInGuard() {
  const [asking, setAsking] = useState<SignInWords | null>(null);
  const run = useRef<((yes: boolean) => Promise<RemovalResult>) | null>(null);
  const remove = (attempt: (yes: boolean) => Promise<RemovalResult>, words: SignInWords, ask: boolean, yes = false) => {
    run.current = attempt;
    if (ask) {
      setAsking(words);
      return;
    }
    void attempt(yes).then((result) => {
      if (result === "refused") setAsking(words);
    });
  };
  const dialog = asking ? (
    <ConfirmRemove
      title={asking.title}
      go={asking.go}
      onGo={() => {
        setAsking(null);
        void run.current?.(true);
      }}
      onCancel={() => setAsking(null)}
    >
      <p>{asking.text}</p>
    </ConfirmRemove>
  ) : null;
  return { remove, dialog };
}
