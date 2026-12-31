// The row every held line of Today is drawn with: the shared list row, with the icon of the line's kind in its leading slot and the
// kind's mark as the status at the start of its meta. The lines about work that stopped and the ones about an account's models use it.
import { createContext, isValidElement, useContext, type ReactNode } from "react";
import { RowType } from "../components/RowType";
import type { LineVerb } from "../lib/line-verb";
import { Icon, type IconName } from "../ui/Icon";
import { Pill, type PillTone } from "../ui/Pill";
import { Row, type RowProps } from "../ui/Row";
import { withStatus } from "../ui/StateMark";

/** The icon in each held line's 24px slot: what kind of thing holds the assistant's work (a restart, a failure, a paused account, a
 * folder, a message to send), so no held line has an empty slot while the others in its list have a mark. */
const HELD_ICON: Record<string, IconName> = {
  restart: "refresh",
  stuck: "alert",
  paused: "alert",
  limit: "alert",
  borrow: "users",
  credential: "alert",
  offline: "alert",
  handover: "archive",
  account_check: "alert",
  switch_failed: "alert",
  account_move: "gear",
  model_watch: "gear",
  model_moved: "gear",
  identity: "users",
  work_access: "alert",
  sent_folder: "folder",
  folder_rename: "folder",
  update: "refresh",
  updated: "check",
  extractor: "alert",
  slow_work: "alert",
  failing_step: "alert",
  ended: "alert",
  addon_off: "puzzle",
  addon_update: "puzzle",
  forget_unfinished: "alert",
  source_unread: "inbox",
  catch_up_go: "inbox",
  intake_go: "inbox",
  older_read: "refresh",
  source_older_copy: "refresh",
  source_gone: "folder",
  side_needed: "flag",
  person_side: "flag",
  rule_review: "book",
  pack_tier: "puzzle",
  no_account: "alert",
};

/** The verb before the title of the line being drawn (`lib/line-verb.ts`), set once where the line is drawn by its kind. */
export const HeldVerb = createContext<LineVerb | null>(null);

/** A held line's row: the shared row with the icon of its kind in the leading slot. */
export function HeldRow(props: RowProps & { "data-queue-line": string }) {
  const icon = HELD_ICON[props["data-queue-line"]] ?? "alert";
  // The kind's mark is the line's status: a dot and a word at the start of its meta, never a chip after the title.
  const verb = useContext(HeldVerb);
  const { pill, meta, title, ...rest } = props;
  const status = isValidElement<{ tone?: PillTone; children: ReactNode }>(pill) && pill.type === Pill ? { tone: pill.props.tone, word: pill.props.children } : null;
  const said = verb ? (
    <>
      <RowType verb={verb} />
      <span>{title}</span>
    </>
  ) : (
    title
  );
  return <Row lead={<Icon name={icon} />} {...rest} title={said} pill={status ? undefined : pill} meta={withStatus(status, meta)} />;
}
