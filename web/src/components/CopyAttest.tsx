// What a Copy is bound to, and the two ways out when it no longer holds (design 6.12). A message that was copied is marked
// sent only while the box still holds the words copied and what they were for (the recipient, how to reach them, the sides
// and the channel) is as it was; otherwise the primary goes back to Copy. Shared by a first message and a follow-up.
import { useState } from "react";
import { type S } from "../lib/api";
import { itemKey, type MessageItem } from "../lib/message-items";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";

/** Whether the copy still stands: it was made, what it was bound to (the recipient, how to reach them, the sides) is as it was,
 * and the box has the words copied. A box that only follows the assistant's own redraft (nothing typed, and the copy was of the
 * drafted words) is no change of the person's, so the copy stands: what went out is what was copied. */
export function copyStands(
  copied: boolean,
  held: S["HeldItems"] | null | undefined,
  draft: string | null,
  text: string,
  basis: string | null | undefined,
): boolean {
  if (!copied || !held || (held.copy_basis ?? null) !== (basis ?? null)) return false;
  return held.copied_text === text || (draft === null && held.copied_text === held.message);
}

/** The message was refused as changed since it was copied: the server's sentence, Copy again as the way on, and saying what
 * was actually sent as the other. */
export function VoidedCopy(props: { sentence: string; onCopyAgain: () => void; onReconcile: () => void }) {
  const { t } = useWords();
  return (
    <div className="problem-note" role="alert" data-copy-voided="">
      <p>{props.sentence}</p>
      <Actions>
        <Button variant="primary" onClick={props.onCopyAgain}>
          {t("followups.copy_again")}
        </Button>
        <Button variant="quiet" onClick={props.onReconcile}>
          {t("followups.reconcile.open")}
        </Button>
      </Actions>
    </div>
  );
}

/** The items waiting that the words don't say as they stand, so sending won't mark them: each named, with the person's word that
 * their own words cover them as the way to count them. Nothing when the words say them all. */
export function NotInMessage(props: { items: MessageItem[]; onCover: (items: MessageItem[]) => void }) {
  const { tn } = useWords();
  const n = props.items.length;
  if (n === 0) return null;
  return (
    <div className="problem-note" role="status" data-not-in-message="">
      <p>{tn("followups.not_in_message", n)}</p>
      <ul className="plain-list">
        {props.items.map((i) => (
          <li key={itemKey(i)}>{i.words}</li>
        ))}
      </ul>
      <Actions>
        <Button variant="secondary" onClick={() => props.onCover(props.items)}>
          {tn("followups.not_in_message.cover", n)}
        </Button>
      </Actions>
    </div>
  );
}

/** The person says what they actually sent, starting from the draft. Nothing is marked until they confirm, and exactly the
 * words in the box are recorded; what waits and isn't in them stays to send. The cursor starts in the box. */
export function Reconcile(props: {
  id: string;
  name: string;
  initial: string;
  /** The items the person already said their words cover, and which of the ones waiting (`waiting` of them) a text leaves out. */
  covered: string[];
  left: (text: string, covered: string[]) => MessageItem[];
  waiting: number;
  onConfirm: (text: string, left: MessageItem[]) => void;
  onCancel: () => void;
}) {
  const { t } = useWords();
  const [text, setText] = useState(props.initial);
  const [covered, setCovered] = useState(props.covered);
  const left = props.left(text, covered);
  const none = left.length >= props.waiting;
  return (
    <div className="message" data-reconcile="">
      <label className="hint" htmlFor={props.id}>
        {t("followups.reconcile.label", { name: props.name })}
      </label>
      <textarea id={props.id} className="msg" rows={Math.min(16, Math.max(6, text.split("\n").length + 1))} autoFocus value={text} onChange={(e) => setText(e.target.value)} />
      <NotInMessage items={left} onCover={(items) => setCovered([...covered, ...items.map(itemKey)])} />
      <Actions align="end">
        <Button variant="quiet" onClick={props.onCancel}>
          {t("followups.reconcile.cancel")}
        </Button>
        <Button variant="primary" disabled={!text.trim() || none} reason={text.trim() && none ? t("followups.not_in_message.none") : undefined} onClick={() => props.onConfirm(text, left)}>
          {t("followups.reconcile.confirm")}
        </Button>
      </Actions>
    </div>
  );
}
