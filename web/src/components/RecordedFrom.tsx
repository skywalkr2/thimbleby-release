// What came of a mail (or anything else read) before the person is asked about what is left of it (design 7.7): a line for each thing
// recorded from it, by what was done and the words of the record, which open it, or one line saying that nothing was. It is read from
// the change itself, the same read as the question's own details, so nothing more is asked of the server.
import { useQueries } from "@tanstack/react-query";
import { api, type S } from "../lib/api";
import { opLabel } from "../lib/change-words";
import { titleWords } from "../lib/queue-words";
import { useFactLine } from "../lib/fact-line";
import { useReadable } from "../lib/readable";
import { useSides } from "../lib/sides";
import { fullTitle } from "../lib/title-dates";
import { recordView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Skeleton } from "../ui/Skeleton";
import styles from "./RecordedFrom.module.css";

type Op = S["OpView"];

/** What came in from outside, which the person hasn't read yet: only of these is it said that nothing was recorded. */
const CAME_IN = new Set(["email", "email_sent", "calendar", "change", "pasted"]);

/** Steps that record nothing the person would look for: the original kept beside what was made of it, an answer read where it was asked. */
export const QUIET_OPS = new Set(["answer", "source", "source.limit", "source.widen", "request.needs_side"]);

/** Reads each change by its request, under the key a single change is always read by. */
export function useRecorded(requests: string[]) {
  return useQueries({
    queries: requests.map((request) => ({ queryKey: ["changes", "one", request], queryFn: () => api.change(request) })),
    combine: (all) => ({ pending: all.some((one) => one.isPending && one.fetchStatus !== "idle"), changes: all.map((one) => one.data).filter((one): one is S["ChangeItem"] => !!one?.changeset) }),
  });
}

/** `skip` is what the list under it already shows as rows of its own: each step (`<changeset>:<op>`) and each record (`<kind>:<id>`), so a
 * to-do made and then told more about in one mail stands once. With `named`, a single mail is named first. */
export function RecordedFrom(props: { requests: string[]; title?: S["ItemTitle"] | null; named?: boolean; skip?: ReadonlySet<string> }) {
  const { t, has } = useWords();
  const { justMe } = useSides();
  const factLine = useFactLine();
  const readable = useReadable();
  const { pending, changes } = useRecorded(props.requests);
  const one = props.requests.length === 1;
  const name = props.named && one ? titleWords(props.title, t, has) : "";
  const words = (op: Op) => {
    if (op.op === "fact") return readable(factLine(op.title, op.meta.said_by, op.meta.said_by_you));
    return op.record?.kind === "action" ? fullTitle(op.title, op.meta.due) : readable(op.title);
  };
  const found = new Map<string, { op: Op; from: string }>();
  const made = new Set<string>();
  let listed = false;
  for (const change of changes) {
    for (const op of change.changeset!.ops) {
      if (op.status !== "applied" || QUIET_OPS.has(op.op) || !has(`op.${op.op}`)) continue;
      const record = op.record && `${op.record.kind}:${op.record.id}`;
      if (props.skip?.has(`${change.changeset!.id}:${op.index}`) || (record && props.skip?.has(record))) {
        listed = true;
        continue;
      }
      // What was made here is said once: what else the same mail says of it is on the record itself.
      if (record && made.has(record)) continue;
      if (record && op.op.endsWith(".add")) made.add(record);
      found.set(`${op.op}:${op.record ? `${op.record.kind}:${op.record.id}` : op.title}`, { op, from: one ? "" : titleWords(change.title, t, has) });
    }
  }
  // A second try after a send-back records only what was wrong: what the first one left standing is still recorded.
  const again = changes.some((change) => change.redoes);
  const nothing = !listed && !again && changes.length > 0 && changes.every((change) => change.title && CAME_IN.has(change.title.kind));
  if (!name && !pending && found.size === 0 && !nothing) return null;
  return (
    <div className={styles.recorded} data-recorded="">
      {name && <p className={styles.from}>{name}</p>}
      {pending ? (
        <Skeleton rows={1} row={{ lead: false, action: "none" }} />
      ) : found.size > 0 ? (
        <>
          <p className={styles.head}>{t("queue.recorded.head")}</p>
          <ul className={styles.list} aria-label={t("queue.recorded.head")}>
            {[...found].map(([key, { op, from }]) => (
              <li key={key}>
                {opLabel(op, t, has, justMe)}: {op.record ? <a href={viewHref(recordView(op.record.kind, op.record.id))}>{words(op)}</a> : words(op)}
                {from && <span className={styles.which}> · {from}</span>}
              </li>
            ))}
          </ul>
        </>
      ) : nothing ? (
        <p className="hint" data-recorded-none="">
          {t(one ? "queue.recorded.none" : "queue.recorded.none_many")}
        </p>
      ) : null}
    </div>
  );
}
