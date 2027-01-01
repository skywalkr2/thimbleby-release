// A table of records (design 7.13, 7.14): one row each, grouped when it helps, with the name as the link to the record's
// page and the row's menu at the end. A row opens its detail pane by a click, by Enter on the row or by its name; there is
// no button of its own for that. Columns drop out as the table's own room narrows (their `rank`: 1 always, 2 from 960px, 3 from
// 800px) and stack on a phone, so the table is never wider than the window. While a pane stands beside the table only the
// columns marked `core` stay; the column picker shows or hides any column. A column empty for every row is not drawn. No word is ever broken: a value too long for its
// column ends in an ellipsis, with the whole value as its title. A long table comes in pages (lib/pages): the columns and the counts are
// those of the whole table, so turning a page never changes its shape.
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useRowKeys } from "../lib/keys";
import { useIsNarrow } from "../lib/media";
import { cutGroups, usePages } from "../lib/pages";
import { useWords } from "../lib/wording";
import { Button } from "./Button";
import { IconButton } from "./IconButton";
import { MenuButton } from "./MenuButton";
import { Paged } from "./Pager";
import { usePane } from "./paneContext";
import { Icon } from "./Icon";
import styles from "./RecordsTable.module.css";

export interface TableColumn<T> {
  id: string;
  header: string;
  cell: (row: T) => ReactNode;
  /** 1: always shown. 2: hidden in a table under 960px wide. 3: hidden under 800px (then in the detail pane). */
  rank?: 1 | 2 | 3;
  numeric?: boolean;
  /** How many shares of the table's width a value in this column may take before it ends in an ellipsis (default 1; a column of
   * words, such as a role or a status with its reasons, takes 2, so it is not cut while a narrow numeric column has room to spare). */
  weight?: number;
  /** A short value that is read whole or not at all, a date or a name: it keeps its own width up to that of a short name, whatever its share,
   * and the record's name gives way for it. */
  whole?: boolean;
  /** Stays while a detail pane stands beside the table. When no column is marked, every column stays. */
  core?: boolean;
}

export interface TableGroup<T> {
  id: string;
  title: string;
  rows: T[];
}

/** A heading's words, one with a hyphen in it ("To-dos") kept on one line where the heading takes two. */
const wholeWords = (words: string): ReactNode => words.split(/(\S+-\S+)/).map((part, i) => (i % 2 ? <span key={i} className={styles.word}>{part}</span> : part));

export function RecordsTable<T>(props: {
  label: string;
  /** The first column: the record's name, usually a link to its page, which the browser follows as it does any link. */
  name: {
    header: string;
    cell: (row: T) => ReactNode;
    /** The whole name, as the cell's title, for when a name too long for its column ends in an ellipsis. */
    title?: (row: T) => string;
  };
  columns: TableColumn<T>[];
  groups: TableGroup<T>[];
  rowKey: (row: T) => string;
  selected?: string | null;
  onSelect?: (row: T) => void;
  /** The row's menu, at the end (beside the row's Preview button when rows open a pane). */
  actions?: (row: T) => ReactNode;
  /** A row's one primary button, when it has one: drawn first, before Preview and the menu, so when the column is
   * narrow it keeps a line of its own and Preview and the menu share the next. */
  lead?: (row: T) => ReactNode;
  actionsHeader?: string;
  /** The name of the table's page in the address, where a screen has more than one table (lib/pages). */
  page?: string;
  /** What narrows or orders the rows (a filter, a search): another choice starts at the first page. */
  reset?: string;
  /** What a group's heading shows in place of its plain title (a link, say), and what follows its count; a group that has one is headed even alone. */
  groupHead?: (group: TableGroup<T>) => { title: ReactNode; after?: ReactNode } | undefined;
}) {
  const { t } = useWords();
  const narrow = useIsNarrow();
  const { squeezed } = usePane();
  // What the person chose in the column picker beats what the pane leaves room for.
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const hasCore = props.columns.some((c) => c.core);
  const standard = (c: TableColumn<T>) => !squeezed || !hasCore || !!c.core;
  const shown = (c: TableColumn<T>) => picked[c.id] ?? standard(c);
  // A column that is empty for every row has nothing to say, so it is not drawn (at rest, beside a pane and on a phone alike) unless
  // the person asked for it in the picker; the table shows what its rows hold.
  const allRows = props.groups.flatMap((g) => g.rows);
  const keys = allRows.map(props.rowKey);
  const pages = usePages({ keys, name: props.page, reset: props.reset });
  // The row whose detail opens (a link to it, one just added) is on the page shown; turning the page afterwards leaves the detail open.
  const opened = useRef<string | null>(null);
  useEffect(() => {
    const row = props.selected ?? null;
    if (row === opened.current || (row !== null && !keys.includes(row))) return;
    opened.current = row;
    if (row !== null) pages.show(row);
  });
  const emptyForAll = (c: TableColumn<T>) => allRows.every((row) => !hasContent(c.cell(row)));
  const visible = props.columns.filter((c) => (narrow || shown(c)) && (picked[c.id] || !emptyForAll(c)));
  // The last cell holds the row's Preview button when rows open a pane, and its menu when it has one.
  const endCell = !!props.actions || !!props.onSelect || !!props.lead;
  const span = visible.length + 1 + (endCell ? 1 : 0);
  // A column the person asked for stays whatever the width; the others drop out by rank.
  const rank = (c: TableColumn<T>) => (picked[c.id] ? "" : c.rank === 2 ? styles.rank2 : c.rank === 3 ? styles.rank3 : "");
  const optional = hasCore && !narrow;
  // How many column-widths the table shares at each of its widths (the name counts twice), so that a cell's cap leaves room for the
  // others: the columns that drop out by rank are not counted where they are hidden.
  const weight = (c: TableColumn<T>) => c.weight ?? 1;
  const hidden = (rank: 2 | 3) => visible.filter((c) => !picked[c.id] && c.rank === rank).reduce((n, c) => n + weight(c), 0);
  const shares = (endCell ? 3 : 2) + visible.reduce((n, c) => n + weight(c), 0);
  const widths = {
    "--cols-all": shares,
    "--cols-mid": shares - hidden(2),
    "--cols-small": shares - hidden(2) - hidden(3),
  } as CSSProperties;
  // The column picker sits in the head row's last cell (never a band of its own above the table), and is offered only when the table
  // has more than one column to choose between and shows one now (a table whose columns are all empty has nothing to pick).
  const picker = optional && props.columns.length > 1 && visible.length > 0 && (
    <MenuButton
      trigger={<IconButton icon="grid" size="sm" label={t("table.choose_columns")} />}
      groups={[
        {
          id: "columns",
          title: t("table.columns"),
          checked: props.columns.filter(shown).map((c) => c.id),
          entries: props.columns.map((c) => ({ id: c.id, label: c.header, run: () => setPicked((was) => ({ ...was, [c.id]: !shown(c) })) })),
        },
      ]}
    />
  );
  // A table of one column (the names alone) needs no head to say what its rows are: the head stays for a screen reader only.
  const headHidden = visible.length === 0;
  return (
    <Paged by={pages} label={props.label}>
    <div className={styles.wrap}>
      {picker && !endCell && <div className={styles.tools}>{picker}</div>}
      <table className={styles.table} style={widths} data-many={visible.length >= 7 ? "" : undefined}>
        <caption className="sr">{props.label}</caption>
        <thead className={headHidden ? styles.headHidden : undefined}>
          <tr>
            <th scope="col">{props.name.header}</th>
            {visible.map((c) => (
              <th key={c.id} scope="col" className={rank(c)}>
                {wholeWords(c.header)}
              </th>
            ))}
            {endCell && (
              <th scope="col" className={styles.acts}>
                <span className="sr">{props.actionsHeader}</span>
                {picker && <span className={styles.actsInner}>{picker}</span>}
              </th>
            )}
          </tr>
        </thead>
        {cutGroups(props.groups, pages).map(({ rows, whole: group }) => {
          const head = props.groupHead?.(group);
          return (
          <tbody key={group.id} aria-label={group.title}>
            {(props.groups.length > 1 || head) && (
              <tr className={styles.group}>
                <th colSpan={span} scope="colgroup">
                  <div className={styles.groupHead}>
                    <span className={styles.groupTitle}>
                      {head?.title ?? group.title}
                      {/* A heading with nothing under it says no number: "0" beside a name reads as a fault. */}
                      {group.rows.length > 0 && <span className={styles.groupCount} data-group-count=""> {group.rows.length}</span>}
                    </span>
                    {head?.after}
                  </div>
                </th>
              </tr>
            )}
            {rows.map((row) => (
              <TableRow key={props.rowKey(row)} row={row} table={props} columns={visible} rank={rank} />
            ))}
          </tbody>
          );
        })}
      </table>
    </div>
    </Paged>
  );
}

/** A cell with nothing in it has no box, so a phone's list leaves it out. */
const hasContent = (content: ReactNode) => content !== null && content !== undefined && content !== false && content !== "";

function TableRow<T>(props: { row: T; table: Parameters<typeof RecordsTable<T>>[0]; columns: TableColumn<T>[]; rank: (c: TableColumn<T>) => string }) {
  const { row, table, rank } = props;
  const { t } = useWords();
  const ref = useRef<HTMLTableRowElement>(null);
  const key = table.rowKey(row);
  // Enter on the row chooses it, as it does in every list.
  const choose = table.onSelect ? () => table.onSelect!(row) : undefined;
  useRowKeys(ref, { toggle: choose, primary: choose });
  const whole = table.name.title?.(row);
  return (
    <tr
      ref={ref}
      className={styles.row}
      data-row=""
      data-row-key={key}
      data-selected={table.selected === key ? "" : undefined}
      aria-selected={table.onSelect ? table.selected === key : undefined}
      tabIndex={-1}
      onClick={(event) => {
        if (!table.onSelect || (event.target as HTMLElement).closest("a, button, input, select, textarea, [role='menuitem']")) return;
        table.onSelect(row);
      }}
    >
      <td className={styles.name} title={table.name.title?.(row) || undefined}>
        <div className={styles.nameBox}>{table.name.cell(row)}</div>
      </td>
      {props.columns.map((c) => {
        const content = c.cell(row);
        return (
          <td key={c.id} data-label={c.header} title={typeof content === "string" && content ? content : undefined} className={[rank(c), c.numeric ? styles.num : ""].filter(Boolean).join(" ")}>
            {hasContent(content) ? (
              <div className={styles.cellBox} data-whole={c.whole ? "" : undefined} style={c.weight && c.weight > 1 ? ({ "--w": c.weight } as CSSProperties) : undefined}>
                {content}
              </div>
            ) : null}
          </td>
        );
      })}
      {(table.actions || table.onSelect || table.lead) && (
        <td className={styles.acts}>
          <div className={styles.actsInner}>
            {table.lead?.(row)}
            {/* Preview and the menu never part: a row is one line of buttons, and only what leads them may take a line above. */}
            <span className={styles.pair}>
              {table.onSelect && (
                <Button size="sm" variant="quiet" data-preview="" aria-label={whole ? t("table.preview_named", { name: whole }) : undefined} title={whole ? t("table.preview_named", { name: whole }) : t("table.preview")} onClick={() => table.onSelect!(row)}>
                  <span className={styles.previewText}>{t("table.preview")}</span>
                  <Icon name="chevron" size={16} className={styles.previewIcon} />
                </Button>
              )}
              {table.actions?.(row)}
            </span>
          </div>
        </td>
      )}
    </tr>
  );
}
