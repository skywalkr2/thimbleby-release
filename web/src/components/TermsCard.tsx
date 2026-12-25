// The questions about new words, one at a time (design 7.7): the word, its answer box, Skip (the next word), "Not a term"
// (drops the question, with Undo, so the word is never raised again) and where the person is in the list.
import { useRef, useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { newPress, useAskedFocus } from "../lib/asked-focus";
import { answerBody, saidIn, useOwnWords } from "../lib/own-words";
import { useWords } from "../lib/wording";
import { Actions } from "../ui/Actions";
import { Button } from "../ui/Button";
import { Item, ItemList } from "../ui/ItemList";
import { useAnswered } from "./NoteBox";
import { OwnWordsArea } from "./OwnWordsArea";
import { SafeText } from "./SafeText";

export function TermsCard(props: { questions: S["FollowupQuestion"][]; /** The press that opened the card, when it was one: its box then takes the cursor. */ asked?: number }) {
  const { t } = useWords();
  const [at, setAt] = useState(0);
  // Done with a word (answered, skipped, not a term), the person goes on in the next word's box: never in one that is merely shown.
  const [done, setDone] = useState<{ word: string; press: number } | null>(null);
  const rows = props.questions;
  if (rows.length === 0) return null;
  const index = at % rows.length;
  const q = rows[index];
  return (
    <ItemList>
      <Item data-terms-card="">
        <div>
          <div className="what">{t("queue.terms.progress", { n: index + 1, total: rows.length })}</div>
          <div className="title">{q.title}</div>
          {q.text && q.text.trim() !== q.title.trim() && <SafeText text={q.text} />}
        </div>
        <div className="full">
          <TermForm
            key={q.id}
            question={q}
            more={rows.length > 1}
            asked={done && done.word !== q.id ? done.press : props.asked}
            onDone={() => setDone({ word: q.id, press: newPress() })}
            onSkip={() => {
              setDone({ word: q.id, press: newPress() });
              setAt(index + 1);
            }}
          />
        </div>
      </Item>
    </ItemList>
  );
}

function TermForm(props: { question: S["FollowupQuestion"]; more: boolean; asked?: number; onDone: () => void; onSkip: () => void }) {
  const { t } = useWords();
  const act = useAct();
  const answered = useAnswered();
  const q = props.question;
  const answer = useOwnWords();
  const box = useRef<HTMLFormElement>(null);
  useAskedFocus(box, "textarea", props.asked, true);
  return (
    <form
      ref={box}
      className="answer-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (!answer.box.text.trim()) return;
        void act(
          () => api.answer(q.id, answerBody(saidIn(answer.box))),
          (done) => answered(q.id, done, t("toast.answered")),
          undefined,
          { once: `answer:${q.id}`, settle: true },
        ).then((done) => done && props.onDone());
      }}
    >
      <label className="hint" htmlFor={`ans-${q.id}`}>
        {t("followups.answer_label")}
      </label>
      <OwnWordsArea id={`ans-${q.id}`} className="short" words={answer} />
      <Actions align="end">
        {props.more && (
          <Button variant="quiet" type="button" onClick={props.onSkip}>
            {t("queue.terms.skip")}
          </Button>
        )}
        <Button
          variant="quiet"
          type="button"
          onClick={() =>
            void act(
              () => api.dropQuestion(q.id, t("queue.terms.not_a_term_reason")),
              (done) => ({ message: t("toast.question_dropped"), undo: () => api.undo(done.changeset) }),
            ).then((done) => done && props.onDone())
          }
        >
          {t("queue.terms.not_a_term")}
        </Button>
        <Button variant="primary" type="submit" data-key="primary" disabled={!answer.box.text.trim()}>
          {t("followups.answer")}
        </Button>
      </Actions>
    </form>
  );
}
