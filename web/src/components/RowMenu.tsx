// The "…" menu on a row: every action other than the row's one primary action.
import { IconButton } from "../ui/IconButton";
import { MenuButton, type MenuEntry, type MenuGroup } from "../ui/MenuButton";
import { useWords } from "../lib/wording";

export type MenuAction = MenuEntry;

/** `groups` are further titled groups of choices after the actions (the snooze choices of a reminder). `onChosen` is told that something
 * was chosen, before it runs: the menu is drawn outside the row, so a click in it is none the row can see. */
export function RowMenu(props: { label: string; /** What the actions act on, over them, where one row stands inside another with a menu of its own. */ title?: string; actions: MenuAction[]; groups?: MenuGroup[]; buttonId?: string; onChosen?: () => void }) {
  const { t } = useWords();
  const groups = (props.groups ?? []).filter((g) => g.entries.length > 0);
  if (!props.actions.length && !groups.length) return null;
  const told = (entry: MenuEntry): MenuEntry => (props.onChosen && entry.run ? { ...entry, run: () => (props.onChosen?.(), entry.run?.()) } : entry);
  return (
    <MenuButton
      groups={[{ id: "actions", title: props.title, entries: props.actions }, ...groups].map((g) => ({ ...g, entries: g.entries.map(told) }))}
      trigger={<IconButton id={props.buttonId} icon="more" size="sm" label={t("menu.more", { what: props.label })} tooltip={false} />}
    />
  );
}
