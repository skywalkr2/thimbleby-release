// The two answers to a draft the assistant offered for a to-do (design 6.12, 7.6): Create draft starts the one run that writes
// it, Not now puts it off and keeps the to-do. Each says what it did in a toast with Undo, the same in Today's line and in the
// inspector. The server refuses a go whose offer changed since it was shown, and the line then says so and reads again.
import { api, ApiError } from "./api";
import { useAct } from "./act";
import type { QueueLine } from "./today";
import { useToasts } from "./toasts";
import { useWords } from "./wording";

export interface DraftOfferAnswers {
  create: () => void;
  notNow: () => void;
}

const FAMILIES = ["action", "request", "changeset", "act"];

export function useDraftOffer(line: QueueLine): DraftOfferAnswers {
  const { t } = useWords();
  const act = useAct();
  const { push } = useToasts();
  const id = line.actions?.[0] ?? "";
  const vars = { name: line.person_name ?? "", about: line.text ?? "" };
  const once = { once: `draft-offer:${id}`, kinds: FAMILIES };
  // A refusal says why in the server's own words (the offer is stale, the recipient changed); the line is read again.
  const refused = (err: unknown) =>
    push({ message: err instanceof ApiError ? err.detail : t("queue.offer.gone"), tone: "warn" });
  const create = () =>
    void act(
      () => api.createDraft(id, line.offer_seen ?? ""),
      (done) => ({
        message: t("queue.offer.started", vars),
        undo: () => api.undo(done.changeset),
      }),
      refused,
      once,
    );
  const notNow = () =>
    void act(
      () => api.declineDraft(id),
      (done) => ({
        message: t("queue.offer.declined", vars),
        undo: () => api.undo(done.changeset),
      }),
      refused,
      once,
    );
  return { create, notNow };
}
