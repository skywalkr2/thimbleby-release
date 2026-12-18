// The inspector's card for a draft the assistant offered: the shared held-decision presentation, with the exact words the
// offer rests on, the original request opened beside them, and the two answers. Once the run has started it says the draft is
// being written, and the line itself holds the way to the pending message once the draft exists.
import { useDraftOffer } from "../lib/draft-offer";
import type { QueueLine } from "../lib/today";
import { useWords } from "../lib/wording";
import { HeldDecision } from "./HeldDecision";

export function DraftOfferDetail(props: { line: QueueLine }) {
  const { t } = useWords();
  const { line } = props;
  const answers = useDraftOffer(line);
  const name = line.person_name ?? "";
  const about = line.text ?? "";
  const state = line.state;
  if (state === "drafting" || state === "drafted") {
    return (
      <p className="hint">
        {t(state === "drafted" ? "queue.offer.drafted.meta" : "queue.offer.drafting.meta")}
      </p>
    );
  }
  return (
    <HeldDecision
      label={t("queue.offer.title", { about })}
      effect={t("queue.offer.will", { name })}
      quote={line.quote}
      source={line.evidence_source}
      viewLabel={t("queue.offer.view")}
      hideLabel={t("queue.offer.hide")}
      answers={[
        { id: "create", label: t("queue.offer.create"), run: answers.create, primary: true },
        { id: "not-now", label: t("queue.offer.not_now"), run: answers.notNow },
      ]}
    />
  );
}
