// What a held line opens (design 7.6, 7.7): what was already recorded from the same mail, then the one decision it asks: the words it
// rests on and where they came from, what a yes does, why it waits, and the same answers the line has. The question is the
// heading above it (the line's own title, or the inspector's), so it is not said again here; one of several in a batch
// has nothing above it that asks, so it draws its question itself (`inBatch`). The change's own card
// stays on What changed; a held op that isn't shaped as a question is shown as its own row (a project the
// assistant found, with its three choices).
import { useRef } from "react";
import { useOneChange } from "../lib/change-details";
import { useHeldAnswers } from "../lib/held-answers";
import { heldItem, heldTitle, heldTold, heldYes, titleWords } from "../lib/queue-words";
import { recordView, viewHref } from "../lib/views";
import type { QueueLine } from "../lib/today";
import { day } from "../lib/dates";
import { useWords } from "../lib/wording";
import { Skeleton } from "../ui/Skeleton";
import { HeldDecision, RewordRule, ruleWords, type DecisionAnswer } from "./HeldDecision";
import { ProjectProposalRow } from "./NextSteps";
import { OpRow } from "./WhatChanged";
import { ItemList } from "../ui/ItemList";
import { NoteBox } from "./NoteBox";
import { NarrowRule } from "./NarrowRule";
import { ReadBack } from "./ReadBack";
import { RecordedFrom } from "./RecordedFrom";

/** The parts of a line the decision reads: a held line on Today, or a held row inside a batch. */
export type HeldLine = Pick<QueueLine, "changeset" | "op" | "held" | "request" | "title" | "waiting" | "copies">;

export function HeldDetail(props: { line: HeldLine; /** One row of a batch: the question's heading, and what the batch says once for all of its rows (which mail they came from, why they wait). What a no and no answer do is always said there. */ inBatch?: { heading: "h4" | "h5" | "h6"; fromSaid: boolean; whySaid: boolean } }) {
  const { line } = props;
  const { t, tn, has } = useWords();
  const one = useOneChange(line.request);
  const noteButton = useRef<HTMLButtonElement>(null);
  const answers = useHeldAnswers(line.changeset ?? "", line.op ?? 0, line.held ?? null, () => noteButton.current?.focus());
  const ask = line.held;
  // The held item is read in full, from its own change alone.
  const item = one.data;
  const op = item?.changeset?.ops.find((o) => o.index === line.op);

  if (!ask || !answers || (op?.op === "project.add" && op.status === "held")) {
    // A project has three answers of its own; a hold with no question left to it is its own row, with nothing around it.
    if (one.isPending && one.fetchStatus !== "idle") return <Skeleton />;
    if (!item?.changeset || !op) return <p className="hint">{t("queue.detail.gone")}</p>;
    // A project the assistant found is answered here, with its three choices; What changed only links to this line.
    return (
      <ItemList>
        {op.op === "project.add" && op.status === "held" ? (
          <ProjectProposalRow op={op} changeset={item.changeset.id} />
        ) : (
          <OpRow op={op} cs={item.changeset} source={item.source} />
        )}
      </ItemList>
    );
  }
  const source = item?.source ?? null;
  const about = heldItem(ask);
  const named = titleWords(line.title, t, has);
  const from = named && item?.created_at ? t("queue.held.from_on", { from: named, date: day(item.created_at) }) : named;
  const buttons: DecisionAnswer[] = [
    ...(answers.other ? [{ id: "other", ...answers.other, primary: false }] : []),
    { id: "primary", ...answers.primary, primary: true },
    ...answers.menu.map((m) => ({ ...m, ref: m.id === "note" ? noteButton : undefined, primary: false, aside: m.id === "note" })),
    ...(answers.narrow ? [{ id: "narrow", ...answers.narrow, primary: false }] : []),
    ...(answers.reword ? [{ id: "reword", ...answers.reword, ref: noteButton, primary: false }] : []),
    ...(about ? [{ id: "open", label: t("queue.held.a.open"), run: () => window.location.assign(viewHref(recordView(about.kind, about.id))), primary: false, aside: true }] : []),
  ];
  return (
    <>
      {!props.inBatch && line.request && <RecordedFrom requests={[line.request]} title={line.title} />}
      <HeldDecision
        label={heldTitle(ask, t)}
        asks={props.inBatch?.heading}
        effect={heldYes(ask, t, tn)}
        told={heldTold(ask, t)}
        quote={ask.quote}
        quotes={ask.quotes ?? undefined}
        copies={line.copies ?? undefined}
        reporter={ask.reporter}
        from={props.inBatch?.fromSaid ? undefined : from}
        source={source}
        against={ask.against ?? []}
        why={props.inBatch?.whySaid ? undefined : line.waiting}
        unanswered={props.inBatch ? undefined : t("queue.held.stays")}
        rule={ruleWords(ask)}
        answers={buttons}
      >
        {answers.rewording && <RewordRule words={ask.item} answers={answers} />}
        {answers.narrowing && <NarrowRule back={op?.read_back} onSave={answers.saveNarrow} onCancel={answers.closeNarrow} />}
        {op?.read_back && <ReadBack back={op.read_back} asked={ask.ask === "typed_rule"} />}
        {answers.noting && answers.other && <NoteBox sends={[{ label: answers.other.label, run: answers.declineWithNote }]} onClose={answers.closeNote} />}
      </HeldDecision>
    </>
  );
}
