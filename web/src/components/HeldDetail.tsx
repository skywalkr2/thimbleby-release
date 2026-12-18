// What a held line opens (design 7.6, 7.7): the one decision it asks and nothing of the change it came from: the words it
// rests on and who said them, where it came from, why it waits, and the same answers the line has. The question is the
// heading above it (the line's own title, or the inspector's), so it is not said again here. The change's own card, with
// its Looks good, stays on What changed; a held op that isn't shaped as a question is shown as its own row (a project the
// assistant found, with its three choices).
import { useRef } from "react";
import { useOneChange } from "../lib/change-details";
import { useHeldAnswers } from "../lib/held-answers";
import { heldEffect, heldTitle, heldTold, titleWords } from "../lib/queue-words";
import type { QueueLine } from "../lib/today";
import { useWords } from "../lib/wording";
import { Skeleton } from "../ui/Skeleton";
import { HeldDecision, type DecisionAnswer } from "./HeldDecision";
import { ProjectProposalRow } from "./NextSteps";
import { OpRow } from "./WhatChanged";
import { ItemList } from "../ui/ItemList";
import { NoteBox } from "./NoteBox";
import { NarrowRule } from "./NarrowRule";
import { ReadBack } from "./ReadBack";

/** The parts of a line the decision reads: a held line on Today, or a held row inside a batch. */
export type HeldLine = Pick<QueueLine, "changeset" | "op" | "held" | "request" | "title" | "waiting">;

export function HeldDetail(props: { line: HeldLine }) {
  const { line } = props;
  const { t, has } = useWords();
  const one = useOneChange(line.request);
  const noteButton = useRef<HTMLButtonElement>(null);
  const answers = useHeldAnswers(line.changeset ?? "", line.op ?? 0, line.held ?? null, () => noteButton.current?.focus());
  const ask = line.held;
  // The held item is read in full, from its own change alone.
  const item = one.data;
  const op = item?.changeset?.ops.find((o) => o.index === line.op);

  if (!ask || !answers) {
    // A hold that isn't a question with two answers: its own row, with its label and why it waits, and nothing around it.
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
  const buttons: DecisionAnswer[] = [
    ...(answers.other ? [{ id: "other", ...answers.other, primary: false }] : []),
    { id: "primary", ...answers.primary, primary: true },
    ...answers.menu.map((m) => ({ ...m, ref: m.id === "note" ? noteButton : undefined, primary: false })),
    ...(answers.narrow ? [{ id: "narrow", ...answers.narrow, primary: false }] : []),
  ];
  return (
    <HeldDecision
      label={heldTitle(ask, t)}
      effect={heldEffect(ask, t)}
      told={heldTold(ask, t)}
      quote={ask.quote}
      reporter={ask.reporter}
      from={titleWords(line.title, t, has)}
      source={source}
      against={ask.against ?? []}
      why={line.waiting}
      answers={buttons}
    >
      {answers.narrowing && <NarrowRule back={op?.read_back} onSave={answers.saveNarrow} onCancel={answers.closeNarrow} />}
      {op?.read_back && <ReadBack back={op.read_back} />}
      {answers.noting && answers.other && <NoteBox sends={[{ label: answers.other.label, run: answers.declineWithNote }]} onClose={answers.closeNote} />}
    </HeldDecision>
  );
}
