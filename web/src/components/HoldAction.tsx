// The one action a held read offers when it waits for the person (design 6.32): the account card, setup's reading step, the header's
// reading section and Today's notice all draw it from here, so a hold says the same thing and offers the same action everywhere.
// Each action does what Today's own line for that wait does, and opens the exact source, account or item: the go shows what it
// would read and what it would cost and starts nothing until it is confirmed; a limit opens the setting that holds it; a paused
// account opens its own row; a restart is the usual Restart now; a blocked read opens the item that blocks it. A wait the app
// resumes by itself has no action and draws nothing.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useState, useSyncExternalStore } from "react";
import { Heading } from "react-aria-components";
import { useAct } from "../lib/act";
import { api, type S } from "../lib/api";
import { aimAt, byId } from "../lib/aim";
import { useFirstGoText } from "../lib/first-go";
import { useGoCost } from "../lib/go-cost";
import { holdActionKind, type HoldActionKind } from "../lib/olderRead";
import { useRestart } from "../lib/restart";
import { settingsView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Button, ButtonLink } from "../ui/Button";
import { DialogFooter, ModalPanel } from "./ModalPanel";

type Line = S["QueueLineView"];

/** A `go` hold's `item` when the read waits for the workspace's first go (the engine's `acquisition.FIRST_GO_ITEM`). */
const FIRST_GO_ITEM = "first_go";

/** The source a hold is on: its id and name, and what the person has to open: with `blocked` the request that blocks it, with
 * `pause` the paused AI account it waits for. */
export type HoldSource = { id: string; label: string; item?: string | null };

// The go's confirmation is kept outside the screen that asked for it: the header's popover closes when a dialog opens over it, and
// that would take the dialog with it. `GoAskHost` (drawn once, by the app) shows it.
type Ask = { line: Line; source?: HoldSource } | null;
let asked: Ask = null;
const listeners = new Set<() => void>();
const ask = (next: Ask) => {
  asked = next;
  listeners.forEach((l) => l());
};
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => void listeners.delete(l);
};

/** Shows the go's confirmation when a hold's Give the go was pressed. */
export function GoAskHost() {
  const now = useSyncExternalStore(subscribe, () => asked);
  // A question left open when the app goes (or a test ends) does not wait for the next one.
  useEffect(() => () => ask(null), []);
  return now ? <GoConfirm line={now.line} source={now.source} onClose={() => ask(null)} /> : null;
}

/** The Today lines that already offer an action for a kind of hold; Today's notice leaves its button out when one of them is there. */
function lineFor(kind: HoldActionKind, lines: Line[], source?: HoldSource): Line | undefined {
  switch (kind) {
    case "go":
      // A source's own go is only ever the line of that source's account. The workspace's first go starts everything waiting, so it is
      // offered only when the hold says it is the first go, and then under its own name; never in place of a source's go.
      if (source?.item === FIRST_GO_ITEM) return lines.find((l) => l.kind === "first_go");
      if (source) return lines.find((l) => l.kind === "intake_go" && (l.source === source.id || l.sources?.includes(source.id)));
      return lines.find((l) => l.kind === "intake_go") ?? lines.find((l) => l.kind === "first_go");
    case "limit":
      return lines.find((l) => l.kind === "limit");
    case "pause":
      // The account this source's read waits for, when the snapshot names it; else the paused account Today shows.
      return lines.find((l) => l.kind === "paused" && (!source?.item || l.account === source.item));
    case "restart":
      return lines.find((l) => l.kind === "restart");
    case "blocked":
      return source?.item ? lines.find((l) => l.request === source.item) : undefined;
  }
}

/** Whether Today already has a line of its own that says why this wait holds the work and until when (a spending limit, a paused
 * account), so a notice never says it twice. A go's line only offers the go, so the notice still says why that read waits. */
export function useHoldHasLine(why?: string | null): boolean {
  const kind = holdActionKind(why);
  const says = kind === "limit" || kind === "pause";
  const queue = useQuery({ queryKey: ["today", "queue", "all"], queryFn: () => api.todayQueue(), enabled: says });
  return says && !!lineFor(kind, queue.data ?? []);
}

/** The action for a hold, or nothing when the wait is the app's to resume or has nothing to open. `onToday` is Today's notice: it
 * says what holds the read, and Today's own line for the wait is the button, so it is not drawn twice. */
/** `onAct` is called when a link or Restart now is used (a popover closes); the go's confirmation is drawn by `GoAskHost`. */
export function HoldAction(props: { why?: string | null; source?: HoldSource; onToday?: boolean; onAct?: () => void }) {
  const kind = holdActionKind(props.why);
  return kind ? <Action kind={kind} source={props.source} onToday={props.onToday} onAct={props.onAct} /> : null;
}

function Action(props: { kind: HoldActionKind; source?: HoldSource; onToday?: boolean; onAct?: () => void }) {
  const { kind, source } = props;
  const { t } = useWords();
  const queue = useQuery({ queryKey: ["today", "queue", "all"], queryFn: () => api.todayQueue(), enabled: kind !== "restart" || !!props.onToday });
  const status = useQuery({ queryKey: ["status"], queryFn: api.status, enabled: kind === "restart" });
  const restart = useRestart();
  const line = lineFor(kind, queue.data ?? [], source);
  if (props.onToday) {
    // Today lists the line that carries this wait's action; the notice only says what holds the read.
    if (line || lineFor(kind, queue.data ?? [])) return null;
  }
  const named = (label: string) => (source ? t("hold.action.named", { action: label, source: source.label }) : label);
  if (kind === "restart") {
    if (!status.data?.can_restart) return null;
    return (
      <Button size="sm" variant="secondary" data-hold-action="restart" disabled={restart.busy || restart.waiting} onClick={() => {
          props.onAct?.();
          void restart.now();
        }}>
        {t("restart.now")}
      </Button>
    );
  }
  if (!line) return null;
  if (kind === "go") {
    const first = line.kind === "first_go";
    const label = t(first ? "hold.action.first_go" : "hold.action.go");
    return (
      <Button size="sm" variant="secondary" data-hold-action="go" aria-label={first ? label : named(label)} onClick={() => ask({ line, source })}>
        {label}
      </Button>
    );
  }
  if (kind === "limit") {
    const month = line.text === "month";
    const label = t(month ? "hold.action.limit_month" : "hold.action.limit_day");
    return (
      <ButtonLink size="sm" data-hold-action="limit" href={viewHref(settingsView("ai"))} onClick={() => {
          props.onAct?.();
          aimAt(byId(`setting-ai.budgets.per_${month ? "month" : "day"}_usd`));
        }}>
        {label}
      </ButtonLink>
    );
  }
  if (kind === "pause") {
    const account = line.account ?? "";
    const row = `ai-account-${account.replace(/[^A-Za-z0-9_-]/g, "-")}-title`;
    return (
      <ButtonLink size="sm" data-hold-action="pause" href={viewHref(settingsView("ai"))} onClick={() => {
          props.onAct?.();
          aimAt(byId(row));
        }}>
        {t("hold.action.pause", { account })}
      </ButtonLink>
    );
  }
  return (
    <ButtonLink size="sm" data-hold-action="blocked" aria-label={named(t("hold.action.blocked"))} href={viewHref("today")} onClick={() => {
        props.onAct?.();
        aimAt(`[data-line-key="${line.key.replace(/"/g, '\\"')}"]`);
      }}>
      {t("hold.action.blocked")}
    </ButtonLink>
  );
}

/** The go for a held read: what it would read (the source, how far back, how many items) and what it would cost, in Today's words
 * for the same go, or that the price is unknown; nothing starts until Start is pressed. It starts exactly the work Today's line
 * holds: that source's, or, for a hold on the workspace's first go, everything waiting for it, said as such. */
function GoConfirm(props: { line: Line; source?: HoldSource; onClose: () => void }) {
  const { t, tn } = useWords();
  const act = useAct();
  const firstGoText = useFirstGoText();
  const goCost = useGoCost();
  const titleId = useId();
  const [busy, setBusy] = useState(false);
  const { line } = props;
  const intake = line.kind === "intake_go";
  const source = line.subject ?? props.source?.label ?? "";
  // What it reads and what it costs, in the words Today's own line for the same go uses (`useGoCost`): a subtotal is for the
  // priced work only, the rest says its price is unknown, and none priced is "Price unknown".
  const scope = intake
    ? line.days != null
      ? tn("queue.intake_go.mail", line.count, { source, since: tn("queue.intake_go.days", line.days) })
      : tn("queue.intake_go.items", line.count, { source })
    : firstGoText({ count: line.count, estimate: line.estimate_usd ?? null, estimate_max: line.estimate_max_usd, unpriced: line.unpriced });
  const price = intake ? t("go_cost.then", { cost: line.more_coming ? t("go_cost.more", { cost: goCost(line) }) : goCost(line) }) : t("first_go.sub");
  const go = async () => {
    setBusy(true);
    const started = await act(
      () => (intake ? api.intakeGo(line.source ?? "") : api.firstGo()),
      () => ({ message: t(intake ? "queue.intake_go.started" : "toast.go", { source }) }),
    );
    setBusy(false);
    if (started !== undefined) props.onClose();
  };
  return (
    <ModalPanel titleId={titleId} onClose={props.onClose}>
      <Heading slot="title" id={titleId}>
        {t(intake ? "hold.go.title" : "hold.go.first_title")}
      </Heading>
      <p data-go-scope="">{scope}</p>
      {intake ? null : <p data-go-first="">{t("hold.go.first_scope", { source: props.source?.label ?? "" })}</p>}
      <p data-go-estimate="">{price}</p>
      <DialogFooter>
        <Button autoFocus onClick={props.onClose}>
          {t("hold.go.cancel")}
        </Button>
        <Button variant="primary" loading={busy} data-go-confirm="" onClick={() => void go()}>
          {t("queue.intake_go.run")}
        </Button>
      </DialogFooter>
    </ModalPanel>
  );
}
