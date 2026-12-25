// What the line "Are … and … the same person?" opens (design 6.11, 7.7): why it is asked, what one entry would hold, and two
// answers. Yes makes one entry (for a sender, puts their address on the entry there is); no is kept, and the two are never
// asked about again. One press answers, with Undo.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import type { QueueLine } from "../lib/today";
import { recordView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { Skeleton } from "../ui/Skeleton";
import { SamePersonPreviewLines, undoJoin, useSamePreview } from "./SamePerson";

function Ask(props: { ask: S["SamePersonAsk"]; line: QueueLine }) {
  const { t } = useWords();
  const act = useAct();
  const { ask } = props;
  const [swapped, setSwapped] = useState(false);
  const [kept, goes] = swapped && ask.other ? [ask.other, ask.person] : [ask.person, ask.other ?? ""];
  const [keptName, goesName] = swapped ? [ask.name, ask.person_name] : [ask.person_name, ask.name];
  const preview = useSamePreview(kept, goes);
  const answer = (same: boolean) =>
    void act(
      () => api.samePersonAnswer({ key: ask.key, same, ...(same && ask.other ? { keep: kept } : {}) }),
      (done) => ({
        message: same ? t(ask.other ? "person.same.done" : "person.same.done_address", { name: done.person_name, address: ask.address ?? "" }) : t(ask.other ? "person.same.apart" : "person.same.apart_sender", { name: ask.person_name, other: ask.name }),
        undo: undoJoin(done.changeset),
      }),
      undefined,
      { key: props.line.key },
    );
  return (
    <div data-same-person={ask.why}>
      <p>{t(`person.same.why.${ask.other ? ask.why : "sender"}`, { shared: ask.shared, name: ask.name, address: ask.address ?? "" })}</p>
      <p>
        <a href={viewHref(recordView("person", ask.person))}>{t("records.open_page", { name: ask.person_name })}</a>
        {ask.other && (
          <>
            {" · "}
            <a href={viewHref(recordView("person", ask.other))}>{t("records.open_page", { name: ask.name })}</a>
          </>
        )}
      </p>
      {ask.other ? preview.data && !preview.data.problem ? <SamePersonPreviewLines seen={preview.data} /> : null : <p>{t("person.same.sender_hint", { name: ask.person_name, address: ask.address ?? "" })}</p>}
      {preview.data?.problem && <p className="problem-note">{preview.data.problem}</p>}
      <Actions>
        <Button variant="primary" onClick={() => answer(true)}>
          {t("person.same.yes")}
        </Button>
        <Button onClick={() => answer(false)}>{t("person.same.no")}</Button>
        {ask.other && keptName !== goesName && (
          <Button variant="quiet" onClick={() => setSwapped((was) => !was)}>
            {t("person.same.keep", { name: goesName })}
          </Button>
        )}
      </Actions>
    </div>
  );
}

export function SamePersonChoose(props: { line: QueueLine }) {
  const { t } = useWords();
  const asked = useQuery({ queryKey: ["same-person"], queryFn: api.samePerson });
  if (asked.isPending) return <Skeleton />;
  const ask = asked.data?.questions.find((q) => `same:${q.key}` === props.line.key);
  if (!ask) return <p className="hint">{t("queue.detail.gone")}</p>;
  return <Ask key={ask.key} ask={ask} line={props.line} />;
}
