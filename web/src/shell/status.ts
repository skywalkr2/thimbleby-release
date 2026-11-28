// The status chip's one state (design 7.1, 7.12): the worst thing going on, so the header says one word, with a dot that is a
// warning or a danger. In order: offline, work waiting for the network, a restart to finish, a connection that can't be read
// or is trying again (read from the connections themselves, as the Connections screen and Today show them), a backup needed,
// the assistant stopped (so there is never an "all good" beside a stopped assistant), spend near a limit, otherwise live.
import type { S } from "../lib/api";
import type { Coverage } from "../lib/coverage";
import type { LiveState } from "../lib/live";

export type StatusKind =
  | "connecting"
  | "offline"
  | "network"
  | "restart"
  | "restarting"
  | "restart_failed"
  | "assistant_stopped"
  | "assistant_held"
  | "connection_failed"
  | "connection_signed_out"
  | "connection_retrying"
  | "backup"
  | "spend"
  | "live";
export type StatusTone = "ok" | "warn" | "danger";

/** How the connections stand: one that failed to be read is failed; one that found no network, or was not read within the
 * configured hours, is retrying; read ones, and ones not tried yet, are fine. A source whose account the person signed out of
 * is signed out (a warning); one whose sign-in was refused or ran out is failed. Neither is ever fine. */
export function connectionState(found: Coverage | null): "ok" | "retrying" | "failed" | "signed_out" {
  if (!found) return "ok";
  if (found.unread.some((u) => u.kind === "failed")) return "failed";
  // An account the person signed out of is not a failure: it says so, as a warning, until they sign in again.
  if (found.unread.some((u) => u.kind === "signed_out")) return "signed_out";
  if (found.unread.length > 0 || found.stale.length > 0) return "retrying";
  return "ok";
}

export function worstState(input: {
  live: LiveState;
  status: S["Status"] | undefined;
  /** The restart notice's phase (lib/restart): asking, waiting, stuck, refused, done or idle. */
  restartPhase: string;
  /** How the connections stand (`connectionState`); unknown counts as fine. */
  connections?: "ok" | "retrying" | "failed" | "signed_out";
  /** A problem the assistant's own state names that no other state here already says (a failing account, a failed or stuck run, a paused account): "bad" when it can't do its work, "warn" when work is held. */
  assistant?: "warn" | "bad";
}): StatusKind {
  // A restart the person chose drops the connection on purpose: it is a restart, never "offline" and then "online".
  const restarting = input.restartPhase === "waiting" || (input.restartPhase === "done" && input.live !== "live");
  if (input.live === "offline" && !restarting) return "offline";
  if (input.status?.network_wait) return "network";
  if (restarting) return "restarting";
  // A restart waiting for the person's go is a warning; one that failed is the only restart state that is a danger.
  if (["stuck", "refused"].includes(input.restartPhase)) return "restart_failed";
  if (input.restartPhase === "asking" || input.status?.restart_needed) return "restart";
  if (input.assistant === "bad") return "assistant_stopped";
  if (input.connections === "failed") return "connection_failed";
  if (input.connections === "signed_out") return "connection_signed_out";
  if (input.connections === "retrying") return "connection_retrying";
  // A backup state outranks an assistant that only needs a look (a practice assistant, a paused account), as the chip names the most urgent state its popover lists.
  if (input.status?.backup.needs_attention) return "backup";
  if (input.assistant === "warn") return "assistant_held";
  if (input.status?.spend.warn) return "spend";
  if (input.live === "connecting") return "connecting";
  return "live";
}

/** The assistant's states the chip says itself (network and restarts are the chip's own kinds already). */
export const ASSISTANT_OWN: AliveKind[] = ["failing", "run_failed", "stuck", "loop_restarted", "paused", "not_set_up", "stand_in", "untested"];

/** What the assistant's own line says, worst first: a failing account or run (bad), then the states the chip knows that
 * hold work up (warn), otherwise fine. */
export type AliveKind = "fine" | "failing" | "run_failed" | "network" | "restarting" | "restart" | "restart_failed" | "carrying" | "paused" | "not_set_up" | "stand_in" | "untested" | "stuck" | "loop_restarted";
export type AliveTone = "ok" | "warn" | "bad";

/** The account answering a chain whose first account is paused, when that later account has answered or work is running. */
function carryingThrough(assistant: S["AssistantStatus"]): string | null {
  const paused = new Set(assistant.paused.map((item) => item.account));
  for (const chain of assistant.chains) {
    const [first, ...rest] = chain.accounts;
    if (!first || !paused.has(first)) continue;
    for (const name of rest) {
      if (paused.has(name)) continue;
      const runs = assistant.runs_today.find((row) => row.account === name);
      if ((runs && runs.count > runs.failed) || assistant.working_count > 0) return name;
    }
  }
  return null;
}

export function aliveState(input: { status: S["Status"]; restartPhase: string }): { kind: AliveKind; tone: AliveTone; account?: string } {
  const { status } = input;
  if (status.ai.state === "failing") return { kind: "failing", tone: "bad" };
  if (status.assistant.last_run_failed) return { kind: "run_failed", tone: "bad" };
  if (status.assistant.loop_stuck_since) return { kind: "stuck", tone: "bad" };
  if (["stuck", "refused"].includes(input.restartPhase)) return { kind: "restart_failed", tone: "bad" };
  if (status.network_wait) return { kind: "network", tone: "warn" };
  if (input.restartPhase === "waiting") return { kind: "restarting", tone: "warn" };
  if (input.restartPhase === "asking" || status.restart_needed) return { kind: "restart", tone: "warn" };
  if (status.assistant.loop_restarted_at) return { kind: "loop_restarted", tone: "warn" };
  const through = carryingThrough(status.assistant);
  if (through) return { kind: "carrying", tone: "ok", account: through };
  const names = new Set(status.assistant.chains.flatMap((chain) => chain.accounts));
  const held = names.size === 0 ? status.assistant.paused : status.assistant.paused.filter((item) => names.has(item.account));
  if (held.length) return { kind: "paused", tone: "warn" };
  if (status.ai.state === "not_set_up") return { kind: "not_set_up", tone: "warn" };
  // A practice assistant, or settings changed since the last test: the popover says it needs a look, so the dot does too.
  if (status.ai.state === "stand_in") return { kind: "stand_in", tone: "warn" };
  if (status.ai.state === "untested") return { kind: "untested", tone: "warn" };
  return { kind: "fine", tone: "ok" };
}

/** Everything but "live"and "connecting" is something the person may want to act on. */
export const isWarn = (kind: StatusKind): boolean => kind !== "live" && kind !== "connecting";

/** The dot's state: a danger when nothing is being read or done (offline, a connection that failed, a restart that failed, the assistant stopped), a warning for the rest. */
export function toneOf(kind: StatusKind): StatusTone {
  if (kind === "offline" || kind === "connection_failed" || kind === "restart_failed" || kind === "assistant_stopped") return "danger";
  return isWarn(kind) ? "warn" : "ok";
}

/** Up to two capital letters from a name, for a monogram or an avatar. */
export function initials(name: string): string {
  const words = name
    .trim()
    .split(/[\s·,-]+/)
    .filter((w) => /\p{L}/u.test(w));
  const letters = words.length > 1 ? [words[0], words[words.length - 1]] : words;
  return letters
    .map((w) => ([...w].find((c) => /\p{L}/u.test(c)) ?? "").toUpperCase())
    .join("")
    .slice(0, 2);
}
