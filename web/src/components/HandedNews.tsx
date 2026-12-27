// Says what came of each thing the person handed in, once the assistant has read it: by name, with the button that opens that very
// item, or that nothing needed doing. Until then the message only says it is being read, as there is nothing to go to yet.
import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { showInOutgoing } from "../lib/acts";
import { api, type S } from "../lib/api";
import { doneFollowing, handedKey, useHandedFollowed } from "../lib/handed-news";
import { revealOrKeep } from "../lib/reveal";
import { rowOf } from "../lib/toast-place";
import { useToasts, type ToastInput } from "../lib/toasts";
import { recordView, toHash, type View } from "../lib/views";
import { useWords } from "../lib/wording";
import { QUIET_OPS } from "./RecordedFrom";

type T = (key: string, vars?: Record<string, string | number>) => string;
type Item = { title: string; open: () => void; about: () => Element | null };

const READING = new Set<S["ChangeItem"]["state"]>(["queued", "running"]);
const LOOK_EVERY_MS = 4000;
const go = (view: View) => {
  window.location.hash = toHash(view);
};

/** What the change made, the reply the person owes first, then what there is to do, then the rest; each thing once. */
function madeBy(change: S["ChangeItem"]): Item[] {
  const found = new Map<string, Item>();
  const add = (kind: string, id: string, title: string) => {
    if (found.has(`${kind}:${id}`)) return;
    found.set(`${kind}:${id}`, {
      title,
      // A message waits where it goes out from; everything else has a page of its own.
      open: () => (kind === "act" ? showInOutgoing(id) : go(recordView(kind, id))),
      about: () => rowOf(`[data-reply-draft="${id}"], [data-line-key$=":${id}"], main [data-row-key="${id}"], main a[href$="${toHash(recordView(kind, id))}"]`),
    });
  };
  const cs = change.changeset;
  for (const made of cs?.made ?? []) if (made.kind === "reply" || made.kind === "message") add(made.record.kind, made.record.id, made.label);
  const ops = (cs?.ops ?? []).filter((op) => op.status === "applied" && op.record && op.title && !QUIET_OPS.has(op.op));
  for (const first of [true, false]) for (const op of ops) if ((op.record!.kind === "action") === first) add(op.record!.kind, op.record!.id, op.title);
  return [...found.values()];
}

/** The message for a hand-in that has been read. */
export function newsOf(change: S["ChangeItem"], t: T, tn: (key: string, n: number, vars?: Record<string, string | number>) => string): ToastInput {
  const see = () => {
    if (!revealOrKeep("request", change.id)) go("work/changed");
  };
  const items = madeBy(change);
  const news = { key: handedKey(change.id), waitsItsTurn: true };
  if (items.length > 0) {
    const [first, ...rest] = items;
    return {
      ...news,
      message: rest.length ? tn("toast.read_made_more", rest.length, { title: first.title }) : t("toast.read_made", { title: first.title }),
      action: { label: t("toast.read_open"), run: first.open },
      more: rest.length ? [{ label: t("toast.read_all"), run: see }] : undefined,
      about: first.about,
    };
  }
  if (change.state === "failed") return { ...news, message: t("toast.read_failed"), tone: "warn", action: { label: t("toast.read_why"), run: see } };
  if (change.state === "needs_you" || change.changeset?.ops.some((op) => op.status === "held" || op.ask?.status === "open"))
    return { ...news, message: t("toast.read_asks"), action: { label: t("toast.go_today"), run: () => go("today") } };
  // Work with no item to open by name (a date moved on a record that has gone since, a rule used) was still done.
  if (change.changeset?.ops.some((op) => op.status === "applied" && !QUIET_OPS.has(op.op))) return { ...news, message: t("toast.read_done"), action: { label: t("toast.read_all"), run: see } };
  return { ...news, message: t("toast.read_nothing") };
}

function Follow(props: { request: string }) {
  const { request } = props;
  const { t, tn } = useWords();
  const { push } = useToasts();
  const { data } = useQuery({
    queryKey: ["changes", "one", request],
    queryFn: () => api.change(request),
    retry: false,
    // The page is told when it changes; looking again as well covers a connection that was away just then.
    refetchInterval: (q) => (!q.state.data || READING.has(q.state.data.state) ? LOOK_EVERY_MS : false),
  });
  const read = data && !READING.has(data.state) ? data : null;
  useEffect(() => {
    if (!read) return;
    push(newsOf(read, t, tn));
    doneFollowing(request);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [read, request]);
  return null;
}

export function HandedNews() {
  return useHandedFollowed().map((request) => <Follow key={request} request={request} />);
}
