// The notice above Today's lines while a read of older mail is under way: the assistant is still learning from it, so its
// suggestions get better over the next days. It is a notice and not a line (Today's lines are things the person does), it
// goes by itself when the reading ends, and the person can dismiss it for the day.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../lib/api";
import { todayOn } from "../lib/dates";
import { holdWords } from "../lib/olderRead";
import { useWords } from "../lib/wording";
import { Banner } from "../ui/Banner";
import { Button } from "../ui/Button";
import { HoldAction } from "./HoldAction";

const KEY = "learning-notice-dismissed";

function dismissedToday(): boolean {
  try {
    return window.localStorage.getItem(KEY) === todayOn(new Date());
  } catch {
    return false;
  }
}

export function LearningNotice() {
  const { t, tn } = useWords();
  const found = useQuery({ queryKey: ["today", "learning"], queryFn: api.todayLearning });
  const [hidden, setHidden] = useState(dismissedToday);
  if (!found.data?.active || hidden) return null;
  const { read, of, state, reason, until, why } = found.data;
  const dismiss = () => {
    try {
      window.localStorage.setItem(KEY, todayOn(new Date()));
    } catch {
      /* the notice just stays hidden for this visit */
    }
    setHidden(true);
  };
  return (
    <Banner
      role="status"
      tone="info"
      data-learning-notice=""
      action={
        <Button size="sm" variant="quiet" onClick={dismiss}>
          {t("today.learning.dismiss")}
        </Button>
      }
    >
      {state === "done" ? (
        <strong>{t("today.learning.done")}</strong>
      ) : (
        <>
          <strong>{t("today.learning.title", { app: t("app.name") })} </strong>
          {t("today.learning.text")}{" "}
          {/* The sentence for the state: a fraction only once the older mail is all found, why it is held while it is. */}
          {state === "held" && reason ? (
            <>
              {holdWords(why ?? reason, until, t)}
              {read > 0 && <> {tn("today.learning.held.read", read, { n: read })}</>}
              {/* Today's own line for the wait is the button; the notice draws it only when no such line is there. */}
              <HoldAction why={why ?? reason} onToday />
            </>
          ) : state === "reading" && of > 0 ? (
            tn("today.learning.reading", of, { read, total: of })
          ) : (
            tn("today.learning.finding", read, { read })
          )}
        </>
      )}
    </Banner>
  );
}
