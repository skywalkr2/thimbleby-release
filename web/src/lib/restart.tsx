// A change that needs a restart never restarts the app by itself: the person is asked first ("asking"), and only
// "Restart now" sends the request. Then a notice stays up until the app answers as a new start (or, with a server that
// can't say, until the event stream connects again). If no restart came in time, or the app can't restart itself, the
// notice says so and stays until dismissed, so nobody is left thinking it restarted.
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Icon } from "../ui/Icon";
import { api } from "./api";
import { problemText } from "./problem";
import { useToasts } from "./toasts";
import { useWords } from "./wording";
import { Button } from "../ui/Button";
import { Actions } from "../ui/Actions";
type Phase = "idle" | "asking" | "waiting" | "done" | "stuck" | "refused";

export interface AddonUpdate {
  id: string;
  version: string;
}

interface RestartApi {
  waiting: boolean;
  phase: Phase;
  /** How many restarts the app has come back from since this screen opened; a note about one that was still to come
   * compares it with the count it saw. */
  restarts: number;
  /** The words for a restart the app couldn't do, when the phase is "refused". */
  problem: string;
  /** A restart was asked for and the answer has not come yet. */
  busy: boolean;
  /** Starts the notice that waits for the app to come back; the request itself is `now`. `adding` names an add-on the
   * app is swapping in by itself (the server already asked for it): the notice then says "Adding <name>…", and with
   * `update` (the add-on's id and its new version) "Updating <name> to <version>…". */
  begin: (adding?: unknown, update?: AddonUpdate) => void;
  /** The add-on being added by that swap, or "" for an ordinary restart. */
  adding: string;
  /** The add-on being updated by that swap, until the app is back on the new version. */
  updating: AddonUpdate | null;
  /** Asks the person whether to restart now; nothing restarts until they say so. */
  offer: () => void;
  /** Asks the app to restart, then waits for it. A refusal is shown in the notice. */
  now: () => Promise<void>;
  dismiss: () => void;
}

const RestartContext = createContext<RestartApi>({
  waiting: false,
  phase: "idle",
  restarts: 0,
  problem: "",
  busy: false,
  adding: "",
  updating: null,
  begin: () => undefined,
  offer: () => undefined,
  now: () => Promise.resolve(),
  dismiss: () => undefined,
});

export function useRestart(): RestartApi {
  return useContext(RestartContext);
}

export const RESTART_WAIT_SECONDS = 60;
export const RESTART_DONE_SECONDS = 4;
export const RESTART_POLL_SECONDS = 2;

/** `hellos` is how many times the event stream has connected; the next one is a hint that the app is back. */
export function RestartProvider(props: { hellos: number; seconds?: number; doneSeconds?: number; pollSeconds?: number; children: ReactNode }) {
  const { t } = useWords();
  const { push } = useToasts();
  const [phase, setPhase] = useState<Phase>("idle");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [restarts, setRestarts] = useState(0);
  const [adding, setAdding] = useState("");
  const [update, setUpdate] = useState<AddonUpdate | null>(null);
  const [since, setSince] = useState(0);
  // The start the app was on when the wait began: a text, null when the server doesn't say, undefined while it is looked up.
  const [baseline, setBaseline] = useState<string | null | undefined>(undefined);
  const latest = useRef(props.hellos);
  latest.current = props.hellos;
  const known = useRef<string | null | undefined>(undefined);
  const round = useRef(0);
  const seconds = props.seconds ?? RESTART_WAIT_SECONDS;
  const doneSeconds = props.doneSeconds ?? RESTART_DONE_SECONDS;
  const pollSeconds = props.pollSeconds ?? RESTART_POLL_SECONDS;

  const begin = useCallback((addingName?: unknown, updated?: AddonUpdate) => {
    const mine = ++round.current;
    setAdding(typeof addingName === "string" ? addingName : "");
    setUpdate(updated ?? null);
    setPhase("waiting");
    setSince(latest.current);
    setBaseline(known.current);
    if (known.current !== undefined) return;
    api.runtimeConfig().then(
      (config) => {
        known.current = config.instance ?? null;
        if (round.current === mine) setBaseline(known.current);
      },
      () => {
        if (round.current === mine) setBaseline(null);
      },
    );
  }, []);

  const offer = useCallback(() => {
    setPhase((cur) => (cur === "idle" || cur === "stuck" || cur === "refused" ? "asking" : cur));
  }, []);

  const now = useCallback(async () => {
    setBusy(true);
    try {
      await api.restart();
      begin();
    } catch (err) {
      round.current += 1;
      setProblem(problemText(err, t));
      setPhase("refused");
    } finally {
      setBusy(false);
    }
  }, [begin, t]);

  const dismiss = useCallback(() => {
    round.current += 1;
    setPhase("idle");
  }, []);

  // Asks the app which start it is on; a different one than before means it restarted. Failures are expected meanwhile.
  const check = useCallback(
    (mine: number, was: string, finish: () => void) => {
      api.runtimeConfig().then(
        (config) => {
          if (round.current !== mine) return;
          if (config.instance) known.current = config.instance;
          if (config.instance && config.instance !== was) finish();
        },
        () => undefined,
      );
    },
    [],
  );

  useEffect(() => {
    if (phase !== "waiting") return;
    const mine = round.current;
    const finish = () => {
      setPhase("done");
      setRestarts((n) => n + 1);
      // The status popover that carries the notice is usually closed, so the app says it was done where it can be seen.
      push({ message: adding && update ? t("restart.updating_done", { name: adding, version: update.version }) : adding ? t("restart.adding_done", { name: adding }) : t("restart.done") });
    };
    if (baseline === undefined) return;
    if (baseline === null) {
      if (props.hellos > since) finish();
      return;
    }
    if (props.hellos > since) check(mine, baseline, finish);
    const timer = window.setInterval(() => check(mine, baseline, finish), pollSeconds * 1000);
    return () => window.clearInterval(timer);
  }, [phase, baseline, since, props.hellos, pollSeconds, check, push, t, adding, update]);

  useEffect(() => {
    if (phase !== "waiting") return;
    const mine = round.current;
    const timer = window.setTimeout(() => {
      if (round.current === mine) setPhase("stuck");
    }, seconds * 1000);
    return () => window.clearTimeout(timer);
  }, [phase, since, seconds]);

  useEffect(() => {
    if (phase !== "done") return;
    const timer = window.setTimeout(() => setPhase("idle"), doneSeconds * 1000);
    return () => window.clearTimeout(timer);
  }, [phase, doneSeconds]);

  const value = useMemo(
    () => ({ waiting: phase === "waiting", phase, restarts, problem, busy, adding, updating: phase === "waiting" || phase === "done" ? update : null, begin, offer, now, dismiss }),
    [phase, restarts, problem, busy, adding, update, begin, offer, now, dismiss],
  );
  return <RestartContext.Provider value={value}>{props.children}</RestartContext.Provider>;
}

/** The words for where a restart stands, or nothing while there is none. `what` names what waits for it, when known. */
export function useRestartText(what = ""): string {
  const { t } = useWords();
  const { phase, problem, adding, updating } = useRestart();
  if (phase === "idle") return "";
  if (adding && updating && (phase === "waiting" || phase === "done")) return t(phase === "done" ? "restart.updating_done" : "restart.updating", { name: adding, version: updating.version });
  if (adding && phase === "waiting") return t("restart.adding", { name: adding });
  if (adding && phase === "done") return t("restart.adding_done", { name: adding });
  if (phase === "asking") return what ? `${t("restart.ask")} ${what}` : t("restart.ask");
  if (phase === "waiting") return t("restart.restarting");
  if (phase === "done") return t("restart.done");
  if (phase === "refused") return problem;
  return t("restart.stuck");
}

/** A live region that is always on the page, hidden from sight, so a screen reader hears the restart's progress even
 * while the status popover that shows it is closed. */
export function RestartAnnouncer(props: { what?: string }) {
  return (
    <div className="sr" role="status" aria-live="polite">
      {useRestartText(props.what)}
    </div>
  );
}

/** Where a restart stands and what the person can do about it: Restart now and Later while asking, Dismiss when it didn't
 * come back. It is a live region unless `live` is false (inside the status popover, where the announcer speaks).
 * `what` names what waits for the restart, when the caller knows (see `useRestartWhat`). */
export function RestartNotice(props: { what?: string; live?: boolean }) {
  const { t } = useWords();
  const { phase, busy, now, dismiss } = useRestart();
  const text = useRestartText(props.what);
  const live = props.live !== false;
  return (
    <div className="restart-slot" {...(live ? { role: "status", "aria-live": "polite" as const } : {})}>
      {phase !== "idle" && (
        <div className="restart-line">
          <span className="restart-mark" aria-hidden="true">
            <Icon name={phase === "done" ? "check" : "alert"} size={16} />
          </span>
          <span className="notice-text">{text}</span>
          {phase === "asking" && (
            <Actions as="span">
              <Button variant="primary" size="sm" disabled={busy} onClick={() => void now()}>
                {t("restart.now")}
              </Button>
              <Button size="sm" onClick={dismiss}>
                {t("restart.later")}
              </Button>
            </Actions>
          )}
          {(phase === "stuck" || phase === "refused") && (
            <Button size="sm" onClick={dismiss}>
              {t("restart.dismiss")}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
