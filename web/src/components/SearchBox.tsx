// The search field (design 7.12), in the header and in the phone's bar. What is typed is looked up in the records as it is
// typed (people, projects, to-dos, files and what was learned), which costs nothing; the last row asks the assistant about
// the same words. Enter opens the first result; on a question, or on words nothing was found for, it asks the assistant and sends it,
// and the line under that row says so. The results drop down from the field.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { api, type S } from "../lib/api";
import { plain } from "../lib/read";
import { labelOf, matches } from "../lib/settings";
import { isListed, sectionOfItem } from "../lib/settings-sections";
import { useStableJustMe } from "../lib/sides";
import { useWords } from "../lib/wording";
import { Icon, type IconName } from "../ui/Icon";
import { GroupLabel } from "../ui/GroupLabel";
import { RowList } from "../ui/RowList";
import { SearchField } from "../ui/SearchField";
import styles from "./SearchBox.module.css";

/** Marks the field, so the search key and the bar can find the one that is showing. */
export const SEARCH_FIELD = "data-search-field";

/** The glyph of a kind of result, so a row says what it is before it is read. */
const KIND_ICON: Record<string, IconName> = { guide: "note", setting: "gear", person: "users", project: "grid", action: "circle", file: "folder", lesson: "book", glossary_entry: "book", routing_entry: "chat", style_note: "book" };

/** Words that end in a question mark, in any script that has one, are a question to the assistant and not a search. */
const isQuestion = (words: string): boolean => /[?\uFF1F\u061F\u037E]["'\u2019\u201D)]*$/u.test(words);

export function SearchBox(props: {
  onOpenRecord: (kind: string, id: string) => void;
  /** Opens Ask on the words, with the record the person was looking at, if any, so Ask can say where it came from. With `send` (Enter
   * was pressed on them) Ask sends them as it opens; without it they wait in its field. */
  onAsk: (question: string, from?: S["RecordRef"] | null, send?: boolean) => void;
  /** The record page the field is on, which an Ask started here names as where it was opened from. */
  from?: S["RecordRef"] | null;
  /** Where the results open: below the field (the header) or above it (the bar at the bottom). */
  opens?: "down" | "up";
  autoFocus?: boolean;
  /** What Escape does where the field itself can be put away (the phone's strip); elsewhere it closes the results and stays. */
  onEscape?: () => void;
  className?: string;
  /** Marks the header's own field, which the header measures to keep it wide enough. */
  headerAsk?: boolean;
  /** The key that reaches the field, drawn in it while it is empty. */
  keyHint?: string;
}) {
  const { t, tn, has } = useWords();
  const justMe = useStableJustMe();
  const base = useId();
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  // The kinds whose every match is listed, and whether the line saying what is searched is open.
  const [expanded, setExpanded] = useState<string[]>([]);
  const [coversOpen, setCoversOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const words = text.trim();
  const found = useQuery({
    queryKey: ["search", words, expanded],
    queryFn: () => api.search(words, expanded),
    enabled: words !== "",
    placeholderData: (previous) => previous,
  });
  // The person's settings are looked up the same way, in the list the Settings screen already holds: a row opens the page that has it.
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings, enabled: words.length >= 2 });
  const settingRows = !words || !settings.data
    ? []
    : settings.data.items
        .filter((item) => isListed(item) && !item.plugin && matches(item, words, t, has, settings.data.search_words ?? {}))
        .slice(0, 5)
        .map((item) => ({ kind: "setting", id: sectionOfItem(item), key: item.key, title: labelOf(item, t, has), detail: t(`settings.section.${sectionOfItem(item)}`) }));
  // The user guide's sections are found by their titles, in the guide the app ships with: a row opens the guide at that section.
  const guide = useQuery({ queryKey: ["guide"], queryFn: api.guide, enabled: words.length >= 2, staleTime: Infinity });
  const typed = words.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const guideRows = !words || !guide.data
    ? []
    : guide.data.sections
        .map((s) => ({ kind: "guide", id: s.id, title: s.title.replaceAll("{assistant}", t("guide.assistant")), detail: undefined }))
        .filter((s) => typed.every((w) => s.title.toLocaleLowerCase().includes(w)))
        .slice(0, 5);
  const rows = words ? [...(found.data?.results ?? []), ...settingRows, ...guideRows] : [];
  const totals = found.data?.totals ?? {};
  // The count is every match there is, and each group that shows fewer offers the rest, so the count and the rows agree.
  const counted = Object.values(totals).reduce((sum, n) => sum + n, 0);
  const total = Math.max(counted + settingRows.length + guideRows.length, rows.length);
  // For a person with only their own life, a project is an area of their life, and their Personal page is named for what it is.
  const groupLabel = (kind: string) => (justMe && kind === "project" ? t("search.group.project.just_me") : t(`search.group.${kind}`));
  // The results are grouped by what they are, in the order the first of each kind came; the heading says the kind, so a row does not.
  const groups: Array<{ kind: string; rows: typeof rows }> = [];
  for (const r of rows) {
    const group = groups.find((g) => g.kind === r.kind);
    if (group) group.rows.push(r);
    else groups.push({ kind: r.kind, rows: [r] });
  }
  const done = () => {
    setOpen(false);
    setText("");
  };
  const pick = (kind: string, id: string) => {
    done();
    props.onOpenRecord(kind, id);
  };
  const ask = (send = false) => {
    done();
    if (send) props.onAsk(words, props.from ?? null, true);
    else if (props.from) props.onAsk(words, props.from);
    else props.onAsk(words);
  };
  // Enter in the field: a question is asked; other words open the first result, and are asked when nothing was found. Pressed before the
  // search has answered, it waits for the answer to these words. A search that failed found nothing out, so its words wait in Ask unsent.
  const [entered, setEntered] = useState<string | null>(null);
  const settled = !found.isFetching;
  const enter = () => {
    if (isQuestion(words)) ask(true);
    else if (!settled) setEntered(words);
    else if (rows[0]) pick(rows[0].kind, rows[0].id);
    else ask(!found.isError);
  };
  useEffect(() => {
    if (entered === null || !settled) return;
    setEntered(null);
    if (entered === words) enter();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [entered, settled]);
  // Whether Enter asks, for the line that says so.
  const enterAsks = words !== "" && (isQuestion(words) || (settled && !found.isError && rows.length === 0));
  // Arrow keys move between the rows from the field and from row to row.
  const move = (from: Element | null, step: 1 | -1) => {
    const all = Array.from(list.current?.querySelectorAll<HTMLButtonElement>("button") ?? []);
    const at = from ? all.indexOf(from as HTMLButtonElement) : -1;
    all[Math.min(all.length - 1, Math.max(0, at + step))]?.focus();
  };
  const field = root.current?.querySelector<HTMLInputElement>("input");
  // Words that are a question are asked, so the way to ask comes first; for other words the results do.
  const askFirst = isQuestion(words);
  const askRow = (
    <li key="ask" className={styles.askItem} data-first={askFirst || undefined}>
      <button type="button" className={styles.row} aria-describedby={words ? `${base}-hint` : undefined} onClick={() => ask()}>
        <span className={styles.lead} aria-hidden="true">
          <Icon name="chat" size={16} />
        </span>
        <span className={styles.main}>{words ? t("search.ask", { query: words }) : t("search.ask_empty")}</span>
      </button>
      {words && (
        <span id={`${base}-hint`} className={styles.note}>
          {t(enterAsks ? "search.ask.enter" : "search.ask.hint")}
        </span>
      )}
    </li>
  );
  const nothing = words !== "" && !found.isError && !found.isFetching && rows.length === 0;
  return (
    <div
      ref={root}
      className={[styles.box, props.className ?? ""].filter(Boolean).join(" ")}
      data-opens={props.opens ?? "down"}
      data-header-ask={props.headerAsk ? "" : undefined}
      onFocus={() => setOpen(true)}
      onBlur={(e) => {
        if (!root.current?.contains(e.relatedTarget as Node | null)) setOpen(false);
      }}
      onKeyDown={(e) => {
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault();
          move(e.target instanceof HTMLButtonElement ? e.target : null, e.key === "ArrowDown" ? 1 : -1);
        } else if (e.key === "Escape" && (open || props.onEscape)) {
          e.stopPropagation();
          setOpen(false);
          if (props.onEscape) props.onEscape();
          else field?.focus();
        }
      }}
    >
      <SearchField
        id={`${base}-q`}
        label={t("search.label")}
        placeholder={justMe ? t("search.placeholder.just_me") : t("search.placeholder")}
        value={text}
        onChange={(v) => {
          setText(v);
          setEntered(null);
          setExpanded([]);
          setOpen(true);
        }}
        autoFocus={props.autoFocus}
        keyHint={props.keyHint}
        {...{ [SEARCH_FIELD]: "" }}
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.nativeEvent.isComposing || !words) return;
          e.preventDefault();
          enter();
        }}
      />
      {open && words && <div className={styles.scrim} aria-hidden="true" />}
      {open && (
        // Pressing a row keeps the cursor in the field: where a pressed button takes no focus (WebKit), the field would lose it to nothing, and
        // the list would be gone before the press ended.
        <div className={styles.drop} ref={list} onMouseDown={(e) => e.preventDefault()}>
          {askFirst && (
            <RowList aria-label={t("search.ask_group")} detail className={styles.results}>
              {askRow}
            </RowList>
          )}
          {words && found.isError && <p className="hint">{t("search.load_failed")}</p>}
          {nothing && <p className={styles.none}>{t("search.none", { query: words })}</p>}
          {words && rows.length > 0 && (
            <p className={styles.count} data-search-count="">
              {tn("search.count", total)}
            </p>
          )}
          {nothing && <p className="hint">{t("search.covers")}</p>}
          {/* One list: the results, and, for words that are no question, the way to ask them last. It stays at the foot of the panel while
              the results scroll, so the one paid choice is always in reach. */}
          {(!askFirst || rows.length > 0) && (
            <RowList aria-label={t("search.results")} detail className={styles.results}>
              {groups.flatMap((g) => [
                <li key={`head-${g.kind}`} className={styles.groupItem}>
                  <GroupLabel as="p" count={g.rows.length}>
                    {groupLabel(g.kind)}
                  </GroupLabel>
                </li>,
                ...g.rows.map((r) => (
                  <li key={`${r.kind}/${r.id}/${r.title}`}>
                    <button type="button" className={styles.row} onClick={() => pick(r.kind, r.id)}>
                      <span className={styles.lead} aria-hidden="true">
                        <Icon name={KIND_ICON[r.kind] ?? "search"} size={16} />
                      </span>
                      <span className={styles.main}>{plain(r.title)}</span>
                      {r.detail && <span className={styles.detail}>{plain(r.detail)}</span>}
                    </button>
                  </li>
                )),
                ...((totals[g.kind] ?? 0) > g.rows.length
                  ? [
                      <li key={`more-${g.kind}`}>
                        <button
                          type="button"
                          className={styles.more}
                          aria-label={t("search.show_all.label", { n: String(totals[g.kind]), group: groupLabel(g.kind).toLowerCase() })}
                          onClick={() => setExpanded((was) => [...was, g.kind])}
                        >
                          {t("search.show_all", { n: String(totals[g.kind]) })}
                        </button>
                      </li>,
                    ]
                  : []),
              ])}
              {words && !found.isError && !found.isFetching && rows.length > 0 && (
                <li className={styles.covers}>
                  <button type="button" className={styles.coversLink} aria-expanded={coversOpen} onClick={() => setCoversOpen((o) => !o)}>
                    {t("search.covers_link")}
                  </button>
                  {coversOpen && <p className="hint">{t("search.covers")}</p>}
                </li>
              )}
              {!askFirst && askRow}
            </RowList>
          )}
        </div>
      )}
    </div>
  );
}
