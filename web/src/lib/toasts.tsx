// Undo toasts: reversible actions happen at once and offer Undo here instead of asking first. One toast shows at a time:
// the newest replaces the one before it (the older one's Undo stays reachable from the keyboard, which undoes the last
// action), with an icon, at the bottom centre of the window whatever the navigation does. The last undo is also
// reachable from the keyboard (also after the toast has gone with a move to another screen), and F6 moves the cursor to the toast, where Escape puts it away. A toast stays until
// dismissed when its configured time is 0 (a toast with Undo has a time of its own), and waits while the pointer or the cursor is on it. The same message pushed
// again is one toast with a count.
import { OPEN_EDITED, OPEN_UNMARKED, onFileShown, onOpenFailed } from "./external-links";
import { settled, type UndoOutcome, type Undone } from "./undo-outcome";
import { undoEnded, undoStarted } from "./queue-hold";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AddressText } from "../ui/AddressText";
import { Icon } from "../ui/Icon";
import { useWords } from "./wording";
import styles from "./toasts.module.css";

/** What an Undo is given: call it the moment the change is undone, before the screens read again, so "Undone." is said then
 * and not after every open screen's reads (which a slow machine makes long). An undo that never calls it is said when it ends. */
export type Confirmed = () => void;
/** Undoes the change and answers with what it came to (`undo-outcome.ts`): the type refuses one that says nothing. */
type UndoRun = (confirmed: Confirmed) => Promise<Undone>;

export interface ToastInput {
  message: string;
  undo?: UndoRun;
  action?: { label: string; run: () => Promise<unknown> | void };
  /** More choices beside `action`, each a button of its own. */
  more?: Array<{ label: string; run: () => Promise<unknown> | void }>;
  /** What the message says when the same one has been pushed `n` times in a row; without it the count follows the message. */
  many?: (n: number) => string;
  /** One thing's toasts share a key: a newer one replaces the one showing, and that one's Undo goes with it. */
  key?: string;
  /** What the message is: done (the default, a check) or a warning (a sign that something did not work). */
  tone?: "done" | "warn";
  /** The row that was changed holds the Undo beside its own words, so the toast says what was done and draws no second Undo
   * for the same act; the keyboard's undo still reaches it. */
  undoInRow?: boolean;
  /** A notice of the app's own that the status chip and Today also carry: shown only while no other message is, so it
   * never takes the place of the message about what the person just did (and that message's Undo). */
  yields?: boolean;
  /** The act itself then opens another page (two entries of one person become one): the message stays through that move, however
   * long the page takes to open on a busy machine. */
  opens?: boolean;
}

interface Toast extends ToastInput {
  id: number;
  /** When it was pushed, in milliseconds. */
  at: number;
  /** How many times this message was pushed while it showed. */
  count: number;
  /** The undo of each of those pushes that had one, the newest last. */
  undoTokens: number[];
}

interface ToastApi {
  push: (toast: ToastInput) => void;
  undoLast: () => void;
  /** Takes every toast off the screen, for a screen that replaces the one they were about. */
  dismissAll: () => void;
}

/** A save that failed, held beside the thing it was for until it is tried again or saves (design 7.12, "States"). */
export interface FailedSave {
  /** The thing's name in the person's words ("Pay the deposit"). */
  what: string;
  /** The plain reason, when the server gave one. */
  reason: string;
  /** Runs the same save again. */
  retry: () => Promise<unknown> | void;
}

interface FailureApi {
  /** Keeps a failed save under the key of the thing it was for; false when no line drawing that key is on screen (the caller then toasts). */
  fail: (key: string, failure: FailedSave) => boolean;
  /** Forgets it, once the thing saves. */
  clear: (key: string) => void;
  /** A line that draws failures for a key says it is on screen; the returned function says it left. */
  register: (key: string) => () => void;
}

const FailureContext = createContext<FailureApi>({ fail: () => false, clear: () => undefined, register: () => () => undefined });
const FailuresContext = createContext<Record<string, FailedSave>>({});

/** The failed save held for one thing, if any: a row draws it under itself. */
export function useFailureOf(key: string | undefined): FailedSave | undefined {
  const all = useContext(FailuresContext);
  return key === undefined ? undefined : all[key];
}

/** Every failed save held now, by the key of the thing it was for, for the page's banner slot. */
export function useAllFailures(): Record<string, FailedSave> {
  return useContext(FailuresContext);
}

export function useFailedSaves(): FailureApi {
  return useContext(FailureContext);
}

const ToastContext = createContext<ToastApi>({ push: () => undefined, undoLast: () => undefined, dismissAll: () => undefined });

export function useToasts(): ToastApi {
  return useContext(ToastContext);
}

const CountContext = createContext(0);

/** How many toasts show now, for a screen that keeps its own buttons clear of them. */
export function useToastCount(): number {
  return useContext(CountContext);
}

const MAX_SHOWN = 1;
/** A toast pushed within this many milliseconds of a move to another screen is about that move, and stays. */
const NEW_TOAST_MS = 400;

export function ToastProvider(props: { seconds: number; undoSeconds?: number; children: ReactNode }) {
  const { t, tn } = useWords();
  const [toasts, setToasts] = useState<Toast[]>([]);
  const next = useRef(1);
  const undos = useRef<Array<{ token: number; run: UndoRun }>>([]);
  const nextToken = useRef(1);
  // How many toasts have been pushed: an Undo that said what happened itself is not followed by a general word that replaces it.
  // A notice of the app's own that yields doesn't count: it says nothing about the Undo.
  const pushed = useRef(0);
  const stack = useRef<HTMLDivElement>(null);

  const dismiss = useCallback((id: number) => setToasts((all) => all.filter((x) => x.id !== id)), []);

  const dismissAll = useCallback(() => {
    setToasts([]);
  }, []);

  // A note about what was done on one screen does not follow the person to another: when the view changes, a toast that
  // offers nothing but Undo is cleared (its Undo stays reachable from the keyboard, which undoes the last action). One that
  // carries another action stays, so it can still be used. A toast shown in the moment of the move is the one about the move
  // itself, and stays.
  useEffect(() => {
    const onNavigate = () => {
      const now = Date.now();
      setToasts((all) => {
        const kept = all.filter((x) => !!x.action || (x.more ?? []).length > 0 || x.opens || now - x.at < NEW_TOAST_MS);
        if (kept.length === all.length && !all.some((x) => x.opens)) return all;
        return kept.map((x) => (x.opens ? { ...x, opens: false } : x)); // through that one move only
      });
    };
    window.addEventListener("hashchange", onNavigate);
    return () => window.removeEventListener("hashchange", onNavigate);
  }, []);

  // How many toasts show is told to the page, so a full-window screen can keep its own buttons clear of them.
  useEffect(() => {
    const root = document.documentElement;
    if (toasts.length === 0) return;
    root.style.setProperty("--toasts", String(toasts.length));
    root.setAttribute("data-toasts", "");
    return () => {
      root.style.removeProperty("--toasts");
      root.removeAttribute("data-toasts");
    };
  }, [toasts.length]);

  const push = useCallback((toast: ToastInput) => {
    if (!toast.yields) pushed.current += 1;
    const token = toast.undo ? nextToken.current++ : 0;
    if (toast.undo) undos.current.push({ token, run: toast.undo });
    setToasts((shown) => {
      if (toast.yields && shown.length) return shown;
      const replaced = toast.key ? shown.filter((x) => x.key === toast.key) : [];
      const gone = new Set(replaced.flatMap((x) => x.undoTokens));
      if (gone.size) undos.current = undos.current.filter((u) => !gone.has(u.token));
      const all = replaced.length ? shown.filter((x) => !replaced.includes(x)) : shown;
      const last = all[all.length - 1];
      if (last && last.message === toast.message && !toast.action && !last.action) {
        const merged: Toast = { ...last, many: toast.many ?? last.many, count: last.count + 1, undoTokens: token ? [...last.undoTokens, token] : last.undoTokens };
        return [...all.slice(0, -1), merged];
      }
      return [...all, { ...toast, id: next.current++, at: Date.now(), count: 1, undoTokens: token ? [token] : [] }].slice(-MAX_SHOWN);
    });
  }, []);
  // The installed app's window says when a file was only shown in its folder instead of opened (a kind never started).
  useEffect(
    () => onFileShown(() => push({ message: t("files.shown_in_folder"), tone: "warn" })),
    [push, t],
  );
  useEffect(() => {
    const told = () => push({ message: t("files.open_unmarked"), tone: "warn" });
    window.addEventListener(OPEN_UNMARKED, told);
    return () => window.removeEventListener(OPEN_UNMARKED, told);
  }, [push, t]);
  useEffect(() => {
    const told = () => push({ message: t("files.open_edited") });
    window.addEventListener(OPEN_EDITED, told);
    return () => window.removeEventListener(OPEN_EDITED, told);
  }, [push, t]);
  useEffect(
    () => onOpenFailed(() => push({ message: t("files.open_failed"), tone: "warn" })),
    [push, t],
  );

  // Takes one undo out of the toast that holds it: the toast shows a count one lower, or goes when it was the last.
  const spend = useCallback((token: number) => {
    undos.current = undos.current.filter((u) => u.token !== token);
    setToasts((all) =>
      all.flatMap((x) => {
        if (!x.undoTokens.includes(token)) return [x];
        if (x.count <= 1) return [];
        return [{ ...x, count: x.count - 1, undoTokens: x.undoTokens.filter((k) => k !== token) }];
      }),
    );
  }, []);

  /** What a toast says of an Undo that didn't do all of it, and the Undo it still offers: whatever is left, unless it has changed since. */
  const fellShort = useCallback(
    (came: Exclude<UndoOutcome, { undo: "done" }>, run: UndoRun): ToastInput => {
      const words = (key: string) => [t(key), came.reason].filter(Boolean).join(" ");
      if (came.undo === "partly") {
        const again = came.again;
        const said = [
          came.back > 0 ? tn("toast.undo_partly", came.back) : "",
          ...(came.left > 0 ? [tn("toast.undo_partly_left", came.left), came.reason] : []),
          ...(came.unclear ? [tn("toast.undo_partly_unclear", came.unclear.n), came.unclear.reason] : []),
        ];
        return { message: said.filter(Boolean).join(" "), tone: "warn", undo: again ? () => again() : run };
      }
      if (came.unclear) return { message: words("toast.undo_unclear"), tone: "warn", undo: run };
      if (came.changed) return { message: t("toast.undo_failed"), tone: "warn" };
      return { message: words(came.unsure ? "toast.undo_unsure" : came.reason ? "toast.undo_refused" : "toast.undo_no_reason"), tone: "warn", undo: run };
    },
    [t, tn],
  );

  const runUndo = useCallback(
    async (token: number, run: UndoRun) => {
      spend(token);
      undoStarted();
      const before = pushed.current;
      const said = () => pushed.current !== before;
      // "Undone." is said once, as soon as the undo says it is done, unless the undo (or another action since) said something itself.
      let spoke = false;
      const confirmed = () => {
        if (spoke || said()) return;
        spoke = true;
        push({ message: t("toast.undone") });
      };
      try {
        const came = await settled(() => run(confirmed));
        if (came.undo === "done") confirmed();
        // One that fell short is always said, and what is left can be undone again, from the toast and the key.
        else if (!spoke) push({ ...fellShort(came, run), key: came.key });
      } finally {
        undoEnded();
      }
    },
    [spend, push, t, fellShort],
  );

  const undoLast = useCallback(() => {
    const last = undos.current.pop();
    if (!last) {
      push({ message: t("toast.nothing_to_undo") });
      return;
    }
    void runUndo(last.token, last.run);
  }, [push, runUndo, t]);

  // The stack's height is told to the page, so the content keeps room under its last row and a row the cursor reaches
  // scrolls clear of the toasts (design 7.6).
  useEffect(() => {
    const root = document.documentElement;
    const el = stack.current;
    if (toasts.length === 0 || !el) return;
    const measure = () => root.style.setProperty("--toast-h", `${Math.ceil(el.getBoundingClientRect().height)}px`);
    measure();
    if (typeof ResizeObserver === "undefined") return () => root.style.removeProperty("--toast-h");
    const watch = new ResizeObserver(measure);
    watch.observe(el);
    return () => {
      watch.disconnect();
      root.style.removeProperty("--toast-h");
    };
  }, [toasts.length]);

  // F6 reaches the toasts, and Escape on one puts it away and gives the cursor back to where it was.
  const came = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "F6" || event.defaultPrevented) return;
      const region = stack.current;
      const target = region?.querySelector<HTMLElement>("[data-toast]:last-child button");
      if (!region || !target) return;
      event.preventDefault();
      if (region.contains(document.activeElement)) {
        came.current?.focus();
        return;
      }
      came.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      target.focus();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  const away = useCallback(
    (id: number) => {
      const inside = stack.current?.contains(document.activeElement);
      dismiss(id);
      if (inside) {
        const back = came.current;
        came.current = null;
        if (back && document.contains(back)) back.focus();
        else (document.querySelector<HTMLElement>("main") ?? document.body).focus();
      }
    },
    [dismiss],
  );

  const value = useMemo(() => ({ push, undoLast, dismissAll }), [push, undoLast, dismissAll]);
  const [failures, setFailures] = useState<Record<string, FailedSave>>({});
  const drawn = useRef(new Map<string, number>());
  const failureApi = useMemo<FailureApi>(
    () => ({
      register: (key) => {
        drawn.current.set(key, (drawn.current.get(key) ?? 0) + 1);
        return () => {
          const n = (drawn.current.get(key) ?? 1) - 1;
          if (n <= 0) drawn.current.delete(key);
          else drawn.current.set(key, n);
        };
      },
      fail: (key, failure) => {
        if (!drawn.current.has(key)) return false;
        setFailures((all) => ({ ...all, [key]: failure }));
        return true;
      },
      clear: (key) =>
        setFailures((all) => {
          if (!(key in all)) return all;
          const { [key]: _gone, ...rest } = all;
          return rest;
        }),
    }),
    [],
  );

  return (
    <ToastContext.Provider value={value}>
      <FailureContext.Provider value={failureApi}>
        <FailuresContext.Provider value={failures}>
          <CountContext.Provider value={toasts.length}>{props.children}</CountContext.Provider>
        </FailuresContext.Provider>
      </FailureContext.Provider>
      {/* Marked as a top layer so a dialog that is open keeps these messages in the page's reading order for screen readers. */}
      <section className={styles.region} aria-label={t("toast.region")} data-react-aria-top-layer="" data-toast-region="">
        <div ref={stack} aria-live="polite" className={styles.stack}>
          {toasts.map((toast) => (
            <ToastView
              key={toast.id}
              toast={toast}
              seconds={props.seconds}
              undoSeconds={props.undoSeconds ?? 0}
              onDismiss={() => dismiss(toast.id)}
              onEscape={() => away(toast.id)}
              onUndo={toast.undoTokens.length > 0 ? () => { const token = toast.undoTokens[toast.undoTokens.length - 1]; const run = undos.current.find((u) => u.token === token)?.run; if (run) void runUndo(token, run); } : undefined}
            />
          ))}
        </div>
      </section>
    </ToastContext.Provider>
  );
}

function ToastView(props: { toast: Toast; seconds: number; undoSeconds: number; onDismiss: () => void; onEscape: () => void; onUndo?: () => void }) {
  const { t } = useWords();
  const [over, setOver] = useState(false);
  const [within, setWithin] = useState(false);
  const { onDismiss } = props;
  const { count } = props.toast;
  const held = over || within;
  // A message with another button stays until it is dismissed or replaced, so it can be reached by keyboard or after a pause.
  // A message whose only offer is Undo goes after its own, longer time (0 keeps it); a plain note goes after the setting's
  // time. Neither goes while the pointer or the cursor is on it. Reduced motion means no animation, not longer messages,
  // and the time starts again when the message is pushed once more.
  const hasButton = !!props.toast.action || (props.toast.more ?? []).length > 0;
  const undoOffer = props.toast.undoTokens.length > 0 && !props.toast.undoInRow;
  const seconds = hasButton ? 0 : undoOffer ? props.undoSeconds : props.seconds;
  useEffect(() => {
    if (held || seconds <= 0) return;
    const timer = window.setTimeout(onDismiss, seconds * 1000);
    return () => window.clearTimeout(timer);
  }, [held, seconds, onDismiss, count]);
  const actions = [props.toast.action, ...(props.toast.more ?? [])].filter((a): a is NonNullable<typeof a> => !!a);
  const message =
    count > 1 ? (props.toast.many ? props.toast.many(count) : t("toast.repeated", { message: props.toast.message, n: count })) : props.toast.message;
  return (
    <div
      className={styles.toast}
      data-toast=""
      onMouseEnter={() => setOver(true)}
      onMouseLeave={() => setOver(false)}
      onFocus={() => setWithin(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setWithin(false);
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          props.onEscape();
        }
      }}
    >
      <span className={styles.icon} data-tone={props.toast.tone ?? "done"} aria-hidden="true">
        <Icon name={props.toast.tone === "warn" ? "alert" : "check"} size={16} />
      </span>
      <span className={styles.message}>
        <AddressText text={message} />
      </span>
      {actions.map((action) => (
        <button
          key={action.label}
          type="button"
          className={styles.action}
          onClick={() => {
            props.onDismiss();
            void action.run();
          }}
        >
          {action.label}
        </button>
      ))}
      {props.onUndo && !props.toast.undoInRow && (
        <button type="button" className={styles.action} onClick={props.onUndo}>
          {count > 1 ? t("toast.undo_last") : t("toast.undo")}
        </button>
      )}
      <button type="button" className={styles.dismiss} aria-label={t("toast.dismiss")} onClick={props.onDismiss}>
        <Icon name="close" size={16} />
      </button>
    </div>
  );
}
