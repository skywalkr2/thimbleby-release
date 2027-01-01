// Handled for you (design 7.20): what the app dealt with so the person didn't have to, on three tabs: the work taken care of
// (HandledWork), and, by whether the assistant read it, what was sorted away before it read it (mail set aside and changes a
// rule closed, of any kind of item) and mail it read with nothing to do. Rows are grouped by kind, by the reason they were handled or by sender,
// collapsed, with a count; they come in pages, where a folded group is one line; a kind-of-item filter and a search narrow them. Every row says what kind of item it is and why, and offers Take a
// closer look (or, for set-aside mail, Bring it in) in one click with Undo, each recording a correction. Bring it in asks
// which side the mail belongs to, Personal or a business, only when there is more than one; with one it goes there at once.
// Leaving an item where it is is the confirmation, so there is no choice that keeps it.
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { hold, useHeld } from "../lib/address";
import { api, type S } from "../lib/api";
import { useReviewTime } from "../lib/review-time";
import { whenText as when } from "../lib/dates";
import { cutGroups, placesOf, useListRows, usePages } from "../lib/pages";
import { useReveal } from "../lib/reveal";
import { useSetAside } from "../lib/set-aside";
import { useSideFilter, useSides } from "../lib/sides";
import { useLookedAt, useTabCounts, useWaiting, waitingTabsUnder, waitingTabUnder } from "../lib/waiting";
import { recordView, toHash } from "../lib/views";
import { useHandedToast, useWaitsForStart, type Waits } from "../lib/handed-toast";
import { filterBarShown } from "../lib/filterbar";
import { senderShown } from "../lib/queue-words";
import { useWords } from "../lib/wording";
import { SearchField } from "../ui/SearchField";
import { Icon } from "../ui/Icon";
import { SegmentedControl } from "../ui/SegmentedControl";
import styles from "./Handled.module.css";
import { AssistantCloses } from "./HandledClosed";
import { HandledWork, resultsIn } from "./HandledWork";
import { HandledFiled } from "./HandledFiled";
import { HandledLearned } from "./HandledLearned";
import { BringChooser, MessagePanel, SenderGroup, sendersOf, type Sender } from "./HandledSenders";
import { ListDetail } from "../ui/ListDetail";
import { useSideCounts } from "../lib/side-counts";
import { inYourMail } from "./mail-link";
import { RowMenu, type MenuAction } from "./RowMenu";
import { useVersionActs } from "./SameDocument";
import { useAct } from "../lib/act";
import { useSelection } from "../lib/act-batch";
import { MailSelectionBar } from "./MailSelection";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { FilteredEmpty } from "../ui/FilteredEmpty";
import { ListState } from "../ui/ListState";
import { PageHeader } from "../ui/PageHeader";
import { Paged } from "../ui/Pager";
import { TabStrip } from "../ui/TabStrip";
import { Row } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { Item } from "../ui/ItemList";
import { requestHandIn } from "../lib/open-hand-in";
import { undone } from "../lib/undo-outcome";
type Tab = "work" | S["HandledView"]["tab"];
type Group = S["HandledView"]["group"];
type Row = S["HandledRow"];
type Item = S["HandledRow"]["item"];
const TABS: Tab[] = ["work", "set_aside", "read"];
const GROUPS: Group[] = ["kind", "reason", "sender", "account"];

/** A sender as a person reads it: the name when there is one, else the address. "Name <address>" is shown as the name. */
export function senderName(sender: string | null | undefined): string {
  const text = (sender ?? "").trim();
  const name = text.replace(/\s*<[^>]*>\s*$/, "").replace(/^"(.*)"$/, "$1").trim();
  return name || text.replace(/^<|>$/g, "");
}
/** The sender of a handled message, with the address beside the name when nobody known has it. */
export function handledSender(item: Row, t: (key: string, vars?: Record<string, string | number>) => string): string {
  // Mail the person sent is named by who it went to: its sender is them.
  if (item.sent_to != null) return !item.sent_to ? t("handled.sent") : item.sent_to_others ? t("handled.sent_to_more", { who: item.sent_to, n: item.sent_to_others }) : t("handled.sent_to", { who: item.sent_to });
  return senderShown(item.sender_name || senderName(item.sender), item.sender_known === false ? item.address : null, t);
}
/** A message set aside, which the list shows under its sender: one row per sender, its messages inside. */
const isAsideMail = (row: Row) => row.item === "mail" && row.tab === "set_aside";
const asideMail = (rows: Row[]) => rows.filter(isAsideMail);

/** Why a kind's mail was set aside, said once under its heading: as what, and that its words were never sent to the AI. Mail set
 * aside under more than one section is "mail that needs nothing from you". */
function kindWhy(rows: Row[], t: (key: string, vars?: Record<string, string>) => string, has: (key: string) => boolean): string {
  const sections = new Set(rows.map((r) => r.section));
  const only = sections.size === 1 ? [...sections][0] : "mixed";
  return t("handled.kind_why", { what: t(has(`setaside.what.${only}`) ? `setaside.what.${only}` : "setaside.what.mixed") });
}
/** One line of an open group: a sender's set-aside mail together, or one other row. */
type Line = Sender & { aside: boolean };
/** The lines a group opens to, in order. A row that was not sent yet, past the pages asked for, still has its place (null). */
function linesOf(g: S["HandledGroup"], bySender: boolean): Array<Line | null> {
  const aside = asideMail(g.items);
  const one = (row: Row, asideMail: boolean): Line => ({ key: row.id, rows: [row], aside: asideMail });
  const plain: Array<Line | null> = g.items.filter((row) => !isAsideMail(row)).map((row) => one(row, false));
  const missing = Math.max(0, g.count - g.items.length);
  const senders = bySender ? aside.map((row) => one(row, true)) : sendersOf(aside).map((sender) => ({ ...sender, aside: true }));
  return [...senders, ...plain, ...Array.from({ length: missing }, () => null)];
}
/** The most groups one request asks for, whatever page an address names. */
const MOST_ASKED = 10_000;
/** What stands between the keys of the groups opened, in the address. */
const BETWEEN = "\n";
/** How many groups a search opens by itself; the rest are listed closed, each a press away. */
const OPENED_BY_SEARCH = 20;
/** How long typing waits before the list is asked for again. */
const TYPING_MS = 250;

/** `start` is the view it opens on (what the assistant did unless a caller asks for another, as a link to one list does). */
export function Handled(props: { start?: Tab } = {}) {
  const { t, tn, has } = useWords();
  const ids = useId();
  const waiting = useWaiting();
  const side = useSideFilter();
  // The header's "Filter by side" says how many wait here under each choice.
  useSideCounts(useTabCounts("handled"));
  // Followed from its count, the screen opens on the list that holds the rows counted; with nothing counted, or opened before the
  // count is known (a page loaded straight onto this screen), on what the assistant did. Chosen once, on the first render, so the
  // list never changes under the person when the count arrives later.
  const landing = useRef<Tab | null>(null);
  if (landing.current === null) landing.current = (waiting ? waitingTabUnder(waiting.handled, side.choice) : null) ?? "work";
  // How many of the new rows each list holds: the whole count (every side and view) is kept from its first read, because the visit
  // marks everything seen, and the share shown is the one for the side chosen now, so switching sides shows that side's own.
  const arrived = useRef<S["WaitingCount"] | null>(null);
  if (arrived.current === null && waiting) arrived.current = waiting.handled;
  const newRows = { current: arrived.current ? waitingTabsUnder(arrived.current, side.choice) : null };
  // The tab, the search, the grouping, the kind, the groups opened and the page are kept in the address, so coming back from a row, or a
  // reload, opens the same rows.
  const [chosen, setChosen] = useHeld<Tab | "">("tab", "");
  const tab: Tab = chosen || props.start || landing.current || "work";
  useEffect(() => {
    if (!chosen && tab !== "work") setChosen(tab);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the tab it opened on, once: the count that chose it is gone on coming back
  }, []);
  // A link that names the list it means (Since yesterday's set-aside row) opens that one.
  useReveal("handled_tab", (id) => {
    if (!(TABS as string[]).includes(id)) return false;
    setChosen(id as Tab);
    return true;
  });
  const setTab = setChosen;
  const [groupHeld, setGroup] = useHeld<Group | "">("group", "");
  const group = groupHeld || null;
  const [itemHeld, setItemHeld] = useHeld<NonNullable<Item> | "">("kind", "");
  const item = itemHeld || null;
  const setItem = (next: Item | null) => setItemHeld(next ?? "");
  // The message open in the side panel, which keeps the list's place.
  const [viewing, setViewing] = useState<Row | null>(null);
  const [query, setQuery] = useHeld("q", "");
  const [typed, setTyped] = useState(query);
  const [openedHeld, setOpenedHeld] = useHeld("open", "");
  const opened = useMemo(() => new Set(openedHeld.split(BETWEEN).filter(Boolean)), [openedHeld]);
  // Saved mail ticked in either list, to archive, move, label or mark as read together.
  const picked = useSelection();
  const heading = useRef<HTMLHeadingElement>(null);
  // What is new here counts from when the person last left this screen.
  useLookedAt("handled");
  useReviewTime("handled");

  // A screen opens with the cursor on its heading, never in a field.
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
  }, []);
  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(typed.trim()), TYPING_MS);
    return () => window.clearTimeout(timer);
  }, [typed, setQuery]);

  // With a side beside Personal the lists can be narrowed to one side: what came from a source serving it, or no one side.
  const sideId = side.choice === "all" ? null : side.choice;
  const onWork = tab === "work";
  // The server sends as many groups and rows as the page shown can need, and a page more, so Next has its rows at once.
  const size = useListRows();
  const [pageHeld] = useHeld("page", "1");
  const reach = Math.min((Math.max(1, Math.floor(Number(pageHeld)) || 1) + 1) * size, MOST_ASKED);
  const list = useQuery({
    queryKey: ["handled", tab, group, query, item, sideId, reach],
    queryFn: () => api.handled(tab === "work" ? "set_aside" : tab, group, query, item, sideId, { groups: reach, rows: reach }),
    placeholderData: keepPreviousData,
    enabled: !onWork,
  });
  const work = useQuery({
    queryKey: ["handled", "work", query, sideId],
    queryFn: () => api.handledWorkList(query, sideId),
    placeholderData: keepPreviousData,
    enabled: onWork,
  });
  const shownGroup: Group = group ?? list.data?.group ?? "kind";
  // A kind that the list no longer holds stops narrowing it.
  const kinds = onWork ? [] : (list.data?.kinds ?? []);
  const counts = onWork ? work.data?.counts : list.data?.counts;
  // Each group with the lines it opens to: a line for each sender of its set-aside mail, then its other rows. A folded group is one line,
  // its heading, whatever it holds.
  const groups = (onWork ? [] : (list.data?.groups ?? [])).map((g, index, all) => {
    const key = `${tab}|${shownGroup}|${item ?? ""}|${g.key}`;
    const only = all.length === 1 && !list.data?.more_groups;
    // A search shows the mail it found, so its first groups are open; so is the only group there is (opening it is a press, not a need).
    const found = !!query && index < OPENED_BY_SEARCH;
    const open = found || only ? found || !opened.has(key) : opened.has(key);
    return { key, index, open, group: g, rows: open ? linesOf(g, shownGroup === "sender") : [] };
  });
  const folded = (g: { open: boolean }) => !g.open;
  const places = groups.reduce((n, g) => n + placesOf(g, folded), 0) + (list.data?.more_groups ?? 0);
  const pages = usePages({
    total: onWork ? resultsIn(work.data) : places,
    reset: [tab, group, query, item].join("|"),
    waiting: onWork ? work.data === undefined : list.data === undefined || list.isPlaceholderData,
  });
  const toggle = (key: string) => {
    const next = new Set(opened);
    if (!next.delete(key)) next.add(key);
    setOpenedHeld([...next].join(BETWEEN));
    // A group folded on a page it went on to is back on the page its heading is on, under the cursor.
    const at = groups.findIndex((g) => g.key === key);
    if (groups[at]?.open) pages.at(groups.slice(0, at).reduce((n, g) => n + placesOf(g, folded), 0));
  };
  const shown = cutGroups(groups, pages, folded);
  // Mail ticked on another page is still chosen, and the bar says how much of it there is.
  const here = new Set(shown.flatMap((g) => g.rows.flatMap((line) => (line ? line.rows.map((row) => row.saved) : []))));
  const elsewhere = [...picked.selected].filter((id) => !here.has(id)).length;

  return (
    <section className="panel-section" aria-labelledby={`${ids}-title`} data-handled="">
      <PageHeader
        id={`${ids}-title`}
        headingRef={heading}
        focusable
        title={t("handled.title")}
        subtitle={(onWork ? work.data : list.data) ? t(`handled.explain.${tab}`, { days: (onWork ? work.data : list.data)?.kept_days ?? 0 }) : undefined}
        tabs={
          <TabStrip
            label={t("handled.tabs")}
            options={TABS.map((name) => ({ value: name, label: t(`handled.tab.${name}`), count: counts ? counts[name] : undefined, note: name !== "work" && newRows.current?.[name] ? tn("handled.tab.new", newRows.current[name]) : undefined }))}
            value={tab}
            onChange={(name) => {
              hold({ closes: null });
              setTab(name);
              setItem(null);
              setViewing(null);
              picked.clear();
            }}
          />
        }
      />
      <HandledLearned />
      <HandledFiled sideId={sideId} />
      {/* With nothing in the list (and nothing typed to narrow it) there is nothing to search or group, so the controls wait. */}
      {/* A short list (fewer than the filter bar's minimum) has nothing worth searching or grouping either, unless something is typed or a
          grouping other than the first is on, so the person can always take it off. */}
      {onWork && work.data !== undefined && (work.data.days.length > 0 || !!query || !!typed) && (
        <div className={styles.bar}>
          <SearchField id={`${ids}-search`} label={t("handled.search.work")} className={styles.search} value={typed} onChange={setTyped} />
        </div>
      )}
      {!onWork && list.data !== undefined && !(list.isSuccess && list.data.groups.length === 0 && !query && !typed && !item) && !(list.isSuccess && !filterBarShown(list.data.groups.reduce((n, g) => n + g.count, 0), !!query || !!typed || !!item || shownGroup !== GROUPS[0])) && (
        <div className={styles.bar}>
          <SearchField id={`${ids}-search`} label={t("handled.search")} className={styles.search} value={typed} onChange={setTyped} />
          <SegmentedControl label={t("handled.group")} options={GROUPS.map((name) => ({ value: name, label: t(`handled.group.${name}`) }))} value={shownGroup} onChange={setGroup} />
        </div>
      )}
      {!onWork && (kinds.length > 1 || item) ? (
        <TabStrip
          label={t("handled.filter")}
          value={item ?? ""}
          onChange={(value) => setItem(value === "" ? null : value)}
          options={[{ value: "", label: t("handled.filter.all") }, ...kinds.map((k) => ({ value: k.item, label: t("handled.filter.kind", { kind: t(`handled.item.${k.item}`), n: k.count }) }))]}
        />
      ) : null}
      {picked.selected.size > 0 && <MailSelectionBar records={[...picked.selected]} elsewhere={elsewhere} onClear={picked.clear} />}
      {onWork && (
        <ListState query={work} failed={t("handled.load_failed")}>
          {(data) => (
            <HandledWork
              data={data}
              pages={pages}
              query={query}
              onClear={() => {
                setTyped("");
                setQuery("");
              }}
              sideNamed={side.choice !== "all" ? side.named : null}
              showAll={() => side.set("all")}
            />
          )}
        </ListState>
      )}
      {!onWork && (
      <ListDetail title={viewing?.title ?? ""} detailKey={viewing?.id} onClose={() => setViewing(null)} detail={viewing ? <MessagePanel row={viewing} /> : null}>
      <ListState query={list} failed={t("handled.load_failed")}>
        {(data) =>
          data.groups.length === 0 ? (
            query ? (
              <FilteredEmpty role="status" text={t("handled.none_match")} onClear={() => { setTyped(""); setQuery(""); }} />
            ) : side.choice !== "all" ? (
              <FilteredEmpty role="status" text={t("sides.empty.handled", { side: side.named })} label={t("sides.empty.show_all")} onClear={() => side.set("all")} />
            ) : (
              <EmptyState card role="status" text={t(`handled.empty.${tab}`)} action={{ label: t("handin.open"), onClick: requestHandIn }} />
            )
          ) : (
          <Paged by={pages} label={t(`handled.tab.${tab}`)}>
          <div className={styles.groups} data-wide-rows="">
            {shown.map(({ key, index, open, group: g, rows: lines }) => {
              const name =
                g.label ??
                (g.key.startsWith("kind:")
                  ? t(`handled.kind.${g.key.slice(5) as Row["kind"]}`)
                  : g.key.startsWith("item:")
                    ? t(`handled.item_group.${g.key.slice(5) as Item}`)
                    : t(shownGroup === "sender" ? "handled.sender_unknown" : shownGroup === "account" ? "handled.account_unknown" : "handled.reason_unknown"));
              const senders = lines.filter((line): line is Line => !!line?.aside);
              const plain = lines.flatMap((line) => (line && !line.aside ? line.rows : []));
              return (
                <section key={key} className={styles.group} data-group={g.key}>
                  <h2>
                    <button type="button" className={styles.toggle} aria-expanded={open} aria-controls={open ? `${ids}-group-${index}` : undefined} onClick={() => toggle(key)}>
                      <span className={styles.head}>
                        <span className={styles.chevron} data-open={open ? "" : undefined}>
                          <Icon name="chevron" size={16} />
                        </span>
                        <strong>{t("handled.group_name", { name, n: g.count })}</strong>
                      </span>
                    </button>
                  </h2>
                  {open && (
                    <div id={`${ids}-group-${index}`}>
                      {senders.length > 0 && (
                        <SenderGroup
                          senders={senders}
                          bySender={shownGroup === "sender"}
                          hint={shownGroup === "kind" ? kindWhy(asideMail(g.items), t, has) : ""}
                          picked={picked}
                          renderMessage={(row, compact) => (
                            <HandledRow
                              key={row.id}
                              item={row}
                              compact={compact}
                              onOpen={(found) => setViewing((now) => (now?.id === found.id ? null : found))}
                              opened={viewing?.id === row.id}
                              picked={row.saved ? { on: picked.selected.has(row.saved), toggle: () => picked.toggle(row.saved ?? "") } : undefined}
                            />
                          )}
                        />
                      )}
                      {plain.length > 0 && (
                        <RowList>
                          {plain.map((row) => (
                            <HandledRow key={row.id} item={row} onOpen={(found) => setViewing((now) => (now?.id === found.id ? null : found))} opened={viewing?.id === row.id} picked={row.saved && row.item === "mail" && row.tab !== "closed" ? { on: picked.selected.has(row.saved), toggle: () => picked.toggle(row.saved ?? "") } : undefined} />
                          ))}
                        </RowList>
                      )}
                    </div>
                  )}
                </section>
              );
            })}
          </div>
          </Paged>
          )
        }
      </ListState>
      </ListDetail>
      )}
      {tab === "read" && <AssistantCloses />}
    </section>
  );
}

/** `compact` is a message of a set-aside list under its sender: `single` is a sender's only message (the sender and the day on its
 * line), `line` one of several (its subject and day); neither says why it was set aside (the group's heading does) or shows a preview.
 * The title opens the message in the side panel (`onOpen`). */
export function HandledRow(props: { item: Row; picked?: { on: boolean; toggle: () => void }; compact?: "single" | "line"; onOpen?: (row: Row) => void; opened?: boolean }) {
  const { t } = useWords();
  const waitsForStart = useWaitsForStart();
  const toast = useHandedToast();
  const act = useAct();
  const { isWork, isPersonal, isSide, alwaysLikeThis } = useSetAside();
  const { justMe, personal, sides } = useSides();
  const [busy, setBusy] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const bringButton = useRef<HTMLButtonElement>(null);
  const firstPlace = useRef<HTMLElement>(null);
  const { item } = props;
  const titleId = `handled-row-${item.id}`;
  useEffect(() => {
    if (choosing) firstPlace.current?.focus();
  }, [choosing]);
  const mail = { id: item.id, title: item.title, version: item.version, tab: item.tab };
  const choose = async (treat: typeof isWork, note = "") => {
    setBusy(true);
    await treat(note ? { ...mail, note } : mail);
    setBusy(false);
  };
  // Take a closer look on a change a rule closed: handed in after all, one click, Undo closes it again.
  const lookCloser = async () => {
    setBusy(true);
    let waits: Waits = false;
    await act(
      async () => {
        const made = await api.closerLook(item.id, item.version);
        waits = await waitsForStart();
        return made;
      },
      () => ({ ...toast(waits, t("handled.look_toast", { title: item.title }), t("toast.handed_in_waiting")), undo: () => undone(api.closerLookUndo(item.id)) }),
    );
    setBusy(false);
  };
  const seen = async () => {
    await act(
      () => api.closeSeen(`request:${item.id}`),
      () => ({ message: t("sources.silent.toast", { title: item.title }) }),
    );
  };
  const closed = item.tab === "closed";
  // Open the message shows the copy kept here, whole, in the side panel. Beside it, Open in your mail follows the link the source gave,
  // as given, so a link that names its account opens that account; a message with no link has no such action. A change a rule closed
  // (any kind of item) opens at its source, else its saved record.
  const open = !closed
    ? props.onOpen && item.item === "mail" && { run: () => props.onOpen?.(item) }
    : item.link
      ? { run: () => void window.open(item.link ?? "", "_blank", "noopener,noreferrer") }
      : item.saved
        ? {
            run: () => {
              window.location.hash = toHash(recordView("source", item.saved ?? ""));
            },
          }
        : null;
  // A file a rule closed: which files are one document, where a wrong grouping is noticed (design 6.2).
  const versions = useVersionActs(
    closed && item.item === "file" ? item.saved : null,
    item.older_version && item.request ? { request: item.request, readVersion: item.version } : undefined,
  );
  // The places a message can be brought in as belonging to: with a side beside Personal, Personal and each side by name.
  // With only Personal, or before the sides are known, there is nothing to choose.
  const named = sides.length > 0 ? sides.map((side) => ({ id: side.project, name: side.name })) : [];
  const personalSide = personal ? { id: personal, name: t("sides.filter.personal") } : null;
  const places = sides.length > 0 ? [...(personalSide ? [personalSide] : []), ...named] : [];
  const aside = !closed && item.tab === "set_aside";
  // On the read list the menu offers the other sides by name; on the set-aside list Bring it in asks.
  const asSides = [...(personalSide ? [personalSide] : []), ...named];
  const menu: MenuAction[] = closed
    ? [{ id: "seen", label: t("sources.silent.seen"), run: () => void seen() }]
    : aside || justMe
      ? []
      : named.length > 0
        ? asSides.map((side) => ({
            id: `side-${side.id}`,
            label: t("setaside.treat_as", { side: side.name }),
            run: () => void choose(isSide(side)),
          }))
        : [{ id: "personal", label: t("setaside.personal"), run: () => void choose(isPersonal) }];
  if (!closed && item.address) {
    menu.push({
      id: "always",
      label: t("setaside.always_like_this"),
      run: () => void alwaysLikeThis({ id: item.id, title: item.title, section: item.section, address: item.address }),
    });
  }
  menu.push(...versions.entries);
  if (open) menu.push({ id: "open", label: t(closed ? "handled.open_item" : "setaside.open"), run: open.run });
  if (!closed) menu.push(...inYourMail(item.link, t));
  // What kind of item it is is said only when it is not the ordinary one (mail), after the sender and the rest.
  const facts =
    props.compact === "line"
      ? [item.received ? when(item.received) : ""].filter(Boolean)
      : props.compact === "single"
        ? [handledSender(item, t), item.received ? when(item.received) : ""].filter(Boolean)
        : [item.item === "mail" ? "" : t(`handled.item.${item.item}`), handledSender(item, t), item.received ? when(item.received) : "", item.source, item.change ? t(`sources.closed.change.${item.change}`) : ""].filter(Boolean);
  // The reason is the part of the line that matters, so it is in bold; the rest says where it came from.
  const why: ReactNode = closed ? (
    t("handled.closed_why", { rule: item.rule ?? "", reason: item.reason ?? "" })
  ) : item.reason ? (
    <>
      {t("handled.set_aside_why.lead")} <strong>{item.reason.replace(/[.\s]+$/, "")}</strong>. {t("handled.set_aside_why.tail")}
    </>
  ) : item.read_part ? (
    <>
      {t("handled.read_why")} <span data-read-part="">{item.read_part}</span>
    </>
  ) : (
    t("handled.read_why")
  );
  // Bring it in on set-aside mail: handed in as the side it belongs to, asked only with more than one side. A mail read with
  // nothing to do, and a change a rule closed, get a closer look.
  const bring = () => setChoosing((open) => !open);
  const stopChoosing = () => {
    setChoosing(false);
    bringButton.current?.focus();
  };
  return (
    <Row
      aria-labelledby={titleId}
      lead={
        props.picked && (
          <input type="checkbox" checked={props.picked.on} aria-label={t("batch.select_named", { title: item.title })} onChange={props.picked.toggle} />
        )
      }
      title={item.title}
      titleId={titleId}
      oneLine={props.compact ? true : undefined}
      expand={props.compact && props.onOpen ? { expanded: !!props.opened, onToggle: () => props.onOpen?.(item) } : undefined}
      metaLines={props.compact ? [facts.join(" · ")] : [facts.join(" · "), why]}
      primary={
        <Button
          variant="primary"
          data-key="primary"
          ref={bringButton}
          disabled={busy}
          aria-expanded={aside && !closed ? choosing : undefined}
          aria-label={aside ? t("setaside.bring_in_named", { title: item.title }) : t("handled.look_named", { title: item.title })}
          onClick={() => void (closed ? lookCloser() : aside ? bring() : choose(isWork))}
        >
          {aside ? t("setaside.bring_in") : t("handled.look")}
        </Button>
      }
      menu={<RowMenu label={item.title} actions={menu} />}
    >
      {choosing && (
        <BringChooser
          places={places}
          busy={busy}
          title={item.title}
          titleOf={(side) => t("setaside.bring_in_side_named", { side: side.name, title: item.title })}
          firstRef={firstPlace}
          onPick={(side, note) => {
            setChoosing(false);
            void choose(side ? isSide(side) : isWork, note);
          }}
          onCancel={stopChoosing}
        />
      )}
      {versions.form}
      {item.item === "mail" && !closed && !props.compact && <MessagePreview item={item} onOpen={props.onOpen} opened={props.opened} />}
    </Row>
  );
}

/** The start of a read message from the copy kept on this computer (plain text, untrusted), and Show the message, which opens it
 * whole in the side panel. Nothing was sent to the assistant for this: it is read from the file kept. */
function MessagePreview(props: { item: Row; onOpen?: (row: Row) => void; opened?: boolean }) {
  const { t } = useWords();
  return (
    <div className={styles.message} data-handled-message="">
      {(props.item.preview ?? []).length > 0 && (
        <div className={styles.preview} data-handled-preview="" role="group" aria-label={t("handled.message.preview_label")}>
          {(props.item.preview ?? []).map((line, i) => (
            <p key={i}>{line}</p>
          ))}
        </div>
      )}
      {props.onOpen && (
        <Button variant="quiet" size="sm" aria-expanded={!!props.opened} aria-label={`${t("handled.message.show")}: ${props.item.title}`} onClick={() => props.onOpen?.(props.item)}>
          {t("handled.message.show")}
        </Button>
      )}
    </div>
  );
}
