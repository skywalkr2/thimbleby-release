// The messages set aside on Handled for you, under their kind: one row for each place the mail comes from (a shop, however its
// addresses change), biggest first, so a long list fits on a screen. A row opens to its messages, one line each; a message opens
// whole in the side panel, in words a person can read with every link said as the domain it goes to. A row's box chooses all its
// messages, and Bring them in hands all of them in. Nothing here is sent to the assistant: it all reads the copy kept on this computer.
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useMemo, useRef, useState, type ReactNode, type Ref } from "react";
import { ApiError, api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import type { useSelection } from "../lib/act-batch";
import { whenText as when, day } from "../lib/dates";
import { useHandedToast, useWaitsForStart, type Waits } from "../lib/handed-toast";
import { readableMessage } from "../lib/message-text";
import { useSetAside } from "../lib/set-aside";
import { useSides } from "../lib/sides";
import { useFailedSaves, useToasts } from "../lib/toasts";
import { senderShown } from "../lib/queue-words";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Row, RowItem } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { Skeleton } from "../ui/Skeleton";
import { SafeLink } from "./SafeText";
import { RowMenu, type MenuAction } from "./RowMenu";
import styles from "./Handled.module.css";
import { undoInOrder, undone } from "../lib/undo-outcome";

type HandledRow = S["HandledRow"];
type Place = { id: string; name: string };
/** The senders a kind shows before "Show N more senders". */
const SENDERS_SHOWN = 5;

/** The places mail can be brought in as belonging to: Personal and each business side by name, none when there is only Personal. */
export function usePlaces(): Place[] {
  const { t } = useWords();
  const { personal, sides } = useSides();
  return useMemo(() => {
    if (sides.length === 0) return [];
    const named = sides.map((side) => ({ id: side.project, name: side.name }));
    return [...(personal ? [{ id: personal, name: t("sides.filter.personal") }] : []), ...named];
  }, [personal, sides, t]);
}

/** The step of bringing a set-aside message in: an optional line on why it matters, then the side it is brought in as (asked
 * only with more than one) or one button to bring it in. Escape closes it. The note is the person's own words, left out when empty. */
export function BringChooser(props: {
  places: Place[];
  busy: boolean;
  title: string;
  titleOf: (side: Place) => string;
  /** Without a note box the step is only the choice of side (used where a note has no one message to describe). */
  withNote?: boolean;
  firstRef?: Ref<HTMLElement>;
  onPick: (side: Place | null, note: string) => void;
  onCancel: () => void;
}) {
  const { t } = useWords();
  const [note, setNote] = useState("");
  const asks = props.places.length > 1;
  const withNote = props.withNote !== false;
  return (
    <div
      className={styles.bring}
      role="group"
      aria-label={asks ? t("setaside.bring_in_as") : t("setaside.bring_in_step")}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.stopPropagation();
          props.onCancel();
        }
      }}
    >
      {withNote && (
        <label className={styles.bringNote}>
          <span>{t("setaside.note_label")}</span>
          <input
            ref={props.firstRef as Ref<HTMLInputElement>}
            type="text"
            value={note}
            maxLength={500}
            placeholder={t("setaside.note_placeholder")}
            onChange={(event) => setNote(event.target.value)}
          />
        </label>
      )}
      {asks && <span>{t("setaside.bring_in_as")}</span>}
      {asks ? (
        props.places.map((side, index) => (
          <Button
            key={side.id}
            ref={!withNote && index === 0 ? (props.firstRef as Ref<HTMLButtonElement>) : undefined}
            disabled={props.busy}
            aria-label={props.titleOf(side)}
            onClick={() => props.onPick(side, note.trim())}
          >
            {side.name}
          </Button>
        ))
      ) : (
        <Button
          variant="primary"
          ref={!withNote ? (props.firstRef as Ref<HTMLButtonElement>) : undefined}
          disabled={props.busy}
          aria-label={t("setaside.bring_in_send_named", { title: props.title })}
          onClick={() => props.onPick(props.places[0] ?? null, note.trim())}
        >
          {t("setaside.bring_in")}
        </Button>
      )}
      <Button variant="quiet" onClick={props.onCancel}>
        {t("action.cancel")}
      </Button>
    </div>
  );
}

/** What a kind's set-aside mail shows: a row for each sender, the five biggest first and "Show N more senders" for the rest. Under
 * a heading that is already one sender (Group by sender) the messages are listed one line each. */
export function SenderGroup(props: {
  rows: HandledRow[];
  bySender: boolean;
  hint: string;
  picked: ReturnType<typeof useSelection>;
  renderMessage: (row: HandledRow, compact: "single" | "line") => ReactNode;
}) {
  const { t } = useWords();
  const [all, setAll] = useState(false);
  const senders = useMemo(() => {
    const found = new Map<string, HandledRow[]>();
    for (const row of props.rows) {
      const key = row.sender_group || `message:${row.id}`;
      found.set(key, [...(found.get(key) ?? []), row]);
    }
    // Biggest first; senders of one size keep the order of their newest message.
    return [...found.entries()].map(([key, rows], index) => ({ key, rows, index })).sort((a, b) => b.rows.length - a.rows.length || a.index - b.index);
  }, [props.rows]);
  if (props.bySender) return <RowList>{props.rows.map((row) => props.renderMessage(row, "line"))}</RowList>;
  const shown = all ? senders : senders.slice(0, SENDERS_SHOWN);
  return (
    <>
      {props.hint && <p className={`hint ${styles.kindWhy}`}>{props.hint}</p>}
      <RowList data-senders="">
        {shown.map((sender) =>
          sender.rows.length === 1 ? props.renderMessage(sender.rows[0], "single") : <SenderRow key={sender.key} rows={sender.rows} picked={props.picked} renderMessage={props.renderMessage} />,
        )}
        {senders.length > shown.length && (
          <RowItem>
            <Button variant="quiet" onClick={() => setAll(true)}>
              {t("handled.sender.show_more", { n: String(senders.length - shown.length) })}
            </Button>
          </RowItem>
        )}
      </RowList>
    </>
  );
}

/** One sender with several messages: its name and how many, the newest message, Bring them in, and a box that chooses them all. */
function SenderRow(props: { rows: HandledRow[]; picked: ReturnType<typeof useSelection>; renderMessage: (row: HandledRow, compact: "single" | "line") => ReactNode }) {
  const { t, tn } = useWords();
  const act = useAct();
  const toast = useHandedToast();
  const client = useQueryClient();
  const failedSaves = useFailedSaves();
  const { push } = useToasts();
  const waitsForStart = useWaitsForStart();
  const { always } = useSetAside();
  const places = usePlaces();
  const [open, setOpen] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const [busy, setBusy] = useState(false);
  const body = useId();
  const box = useRef<HTMLInputElement>(null);
  const firstPlace = useRef<HTMLButtonElement>(null);
  const bringButton = useRef<HTMLButtonElement>(null);
  const { rows } = props;
  const newest = rows[0];
  const name = senderShown(newest.sender_name, newest.sender_known === false ? newest.address : null, t) || t("handled.sender_unknown");
  const saved = rows.map((r) => r.saved).filter((id): id is string => !!id);
  const chosen = saved.filter((id) => props.picked.selected.has(id));
  const everyone = saved.length > 0 && chosen.length === saved.length;
  useEffect(() => {
    if (box.current) box.current.indeterminate = chosen.length > 0 && !everyone;
  }, [chosen.length, everyone]);
  useEffect(() => {
    if (choosing) firstPlace.current?.focus();
  }, [choosing]);

  /** The messages as the lists hold them now (their versions), read again from the server first. */
  const freshOf = async (ids: string[]): Promise<HandledRow[]> => {
    await client.refetchQueries({ queryKey: ["handled"], type: "active" });
    const now = new Map<string, HandledRow>();
    for (const [, view] of client.getQueriesData<S["HandledView"]>({ queryKey: ["handled"] })) for (const g of view?.groups ?? []) for (const item of g.items) now.set(item.id, item);
    return ids.map((id) => now.get(id)).filter((r): r is HandledRow => !!r);
  };
  // Messages handed in as one act: one toast, and Undo sets exactly the ones handed in aside again. A message the server refuses
  // does not stop the others: the row says how many were left, and Try again reads them afresh before asking again.
  const bringAll = async (side: Place | null, only: string[] | null = null) => {
    setBusy(true);
    let waits: Waits = false;
    let asked = 0;
    let left: string[] = [];
    const total = (only ?? rows.map((r) => r.id)).length;
    const result = await act(
      async () => {
        let targets = only ? rows.filter((r) => only.includes(r.id)) : rows;
        if (asked++ > 0 || only) targets = await freshOf(targets.map((r) => r.id));
        const made: S["HandledDone"][] = [];
        left = [];
        let first: unknown;
        for (const row of targets) {
          try {
            made.push(await (side ? api.handledAs(row.id, row.version, side.id) : api.handledWork(row.id, row.version)));
          } catch (err) {
            if (err instanceof ApiError && err.status === 401) throw err;
            left.push(row.id);
            first ??= err;
          }
        }
        if (made.length === 0 && left.length > 0) throw first;
        waits = await waitsForStart();
        return made;
      },
      (done) => ({
        ...toast(
          waits,
          left.length > 0 ? tn("handled.sender.brought_some", total, { n: String(done.length), total: String(total), name }) : t("handled.sender.brought", { n: String(done.length), name }),
          t("toast.handed_in_waiting"),
        ),
        undo: () => undoInOrder(done.map((one) => () => undone(api.setAsideMail(one.id, one.section, one.was)))),
      }),
      undefined,
      { fail: { id: newest.id, what: name } },
    );
    if (result && left.length > 0) {
      const again = [...left];
      const shown = failedSaves.fail(newest.id, { what: name, reason: tn("handled.sender.left", again.length, { name }), retry: () => bringAll(side, again) });
      if (!shown) push({ message: tn("handled.sender.left", again.length, { name }), tone: "warn" });
    }
    setBusy(false);
  };
  const bring = () => (places.length > 1 ? setChoosing(true) : void bringAll(places[0] ?? null));
  const stopChoosing = () => {
    setChoosing(false);
    bringButton.current?.focus();
  };
  // Mail from this place is never set aside again: a rule for each domain it covers and each address at a public mail service.
  const domains = [...new Set(rows.map((r) => r.domain).filter((d): d is string => !!d))];
  const senders = [...new Set(rows.filter((r) => !r.domain && r.address).map((r) => r.address))];
  const menu: MenuAction[] =
    domains.length + senders.length > 0
      ? [{ id: "keep", label: t("handled.sender.keep"), run: () => void always("never", senders, domains, t("handled.sender.keep_done", { name })) }]
      : [];
  const addresses = [...new Set(rows.map((r) => r.address).filter(Boolean))];
  return (
    <Row
      aria-label={name}
      data-sender={newest.sender_group}
      failedId={newest.id}
      lead={
        saved.length > 0 ? (
          <input
            ref={box}
            type="checkbox"
            checked={everyone}
            aria-label={t("handled.sender.select_named", { name })}
            onChange={() => {
              const next = !everyone;
              for (const id of saved) if (props.picked.selected.has(id) !== next) props.picked.toggle(id);
            }}
          />
        ) : undefined
      }
      title={name}
      oneLine
      expand={{ expanded: open, onToggle: () => setOpen((on) => !on), controls: open ? body : undefined }}
      metaLines={[`${tn("handled.sender.count", rows.length, { n: String(rows.length) })} · ${t("handled.sender.newest", { title: newest.title })}${newest.received ? ` · ${when(newest.received)}` : ""}`]}
      primary={
        <Button variant="primary" data-key="primary" ref={bringButton} disabled={busy} aria-expanded={places.length > 1 ? choosing : undefined} aria-label={t("handled.sender.bring_all_named", { name })} onClick={bring}>
          {t("handled.sender.bring_all")}
        </Button>
      }
      menu={menu.length > 0 ? <RowMenu label={name} actions={menu} /> : undefined}
    >
      {choosing && (
        <BringChooser
          places={places}
          busy={busy}
          title={name}
          withNote={false}
          titleOf={(side) => `${t("setaside.bring_in_as")} ${side.name}: ${name}`}
          firstRef={firstPlace}
          onPick={(side) => {
            setChoosing(false);
            void bringAll(side);
          }}
          onCancel={stopChoosing}
        />
      )}
      {open && (
        <div id={body} data-sender-messages="">
          {addresses.length > 0 && <p className={`hint ${styles.kindWhy}`}>{t("handled.panel.from")}: {addresses.join(", ")}</p>}
          <RowList detail>{rows.map((row) => props.renderMessage(row, "line"))}</RowList>
        </div>
      )}
    </Row>
  );
}

/** A message whole, in the side panel: the link the source gave (so the original can be seen), who it came from and why it was set
 * aside, then its words, each link said as the domain it goes to. Plain text, never markup. */
export function MessagePanel(props: { row: HandledRow }) {
  const { t } = useWords();
  const { row } = props;
  const whole = useQuery({ queryKey: ["handled-message", row.id], queryFn: () => api.handledMessage(row.id), staleTime: Infinity });
  const link = whole.data?.link ?? row.link;
  return (
    <div className={styles.panel} data-handled-panel="" role="region" aria-label={t("handled.message.panel")}>
      {link && (
        <p>
          <SafeLink label={t("handled.message.open_mail")} url={link} />
        </p>
      )}
      <dl className={styles.facts}>
        <dt>{t("handled.panel.from")}</dt>
        <dd>{row.sender ?? row.address}</dd>
        {row.received && (
          <>
            <dt>{t("handled.panel.received")}</dt>
            <dd>{day(row.received)}</dd>
          </>
        )}
        <dt>{t("handled.panel.account")}</dt>
        <dd>{row.source}</dd>
        {row.reason && (
          <>
            <dt>{t("handled.panel.reason")}</dt>
            <dd>{row.reason}</dd>
          </>
        )}
      </dl>
      {whole.isPending && <Skeleton rows={3} />}
      {whole.isError && <p className="hint">{t("handled.message.gone")}</p>}
      {whole.data && (whole.data.text.trim() ? <div className={`source-text ${styles.whole}`} data-handled-whole="">{readableMessage(whole.data.text, t)}</div> : <p className="hint">{t("handled.message.gone")}</p>)}
      {whole.data?.empty && whole.data.text.trim() !== "" && <p className="hint">{t("handled.message.empty")}</p>}
    </div>
  );
}
