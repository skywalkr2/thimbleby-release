// The notice above Today's lines while a read of older mail is under way: the assistant is still learning from it, so its
// suggestions get better over the next days. It is a notice and not a line (Today's lines are things the person does), it
// goes by itself when the reading ends, and the person can dismiss it for the day. Its closing news ("older mail is read")
// is shown on the visit that first sees it and is gone on the next, with nothing to press.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { todayOn } from "../lib/dates";
import { holdWords } from "../lib/olderRead";
import { useWords } from "../lib/wording";
import { Banner } from "../ui/Banner";
import { Button } from "../ui/Button";
import { HoldAction, useHoldHasLine } from "./HoldAction";

const KEY = "learning-notice-dismissed";

function dismissedToday(): boolean {
  try {
    return window.localStorage.getItem(KEY) === todayOn(new Date());
  } catch {
    return false;
  }
}

const DONE_KEY = "learning-done-seen";

function doneSeen(): boolean {
  try {
    return window.localStorage.getItem(DONE_KEY) === todayOn(new Date());
  } catch {
    return false;
  }
}

export function LearningNotice() {
  const { t, tn } = useWords();
  const found = useQuery({ queryKey: ["today", "learning"], queryFn: api.todayLearning });
  const [hidden, setHidden] = useState(dismissedToday);
  // Whether the closing news was already shown on an earlier visit today: read once, when the screen opens.
  const [seenBefore] = useState(doneSeen);
  const done = found.data?.active && found.data.state === "done";
  // A wait Today already has its own line for (the spending limit, a paused account) is said once, there, with its action.
  const todaySaysWhy = useHoldHasLine(found.data?.state === "held" ? (found.data.why ?? found.data.reason) : null);
  useEffect(() => {
    if (!done) return;
    try {
      window.localStorage.setItem(DONE_KEY, todayOn(new Date()));
    } catch {
      /* the news may show once more */
    }
  }, [done]);
  if (!found.data?.active || hidden || (done && seenBefore)) return null;
  const { read, of, state, reason, until, why, left } = found.data;
  // How far the read has got: what is left, else a fraction once the older mail is all found, else what is read so far.
  const progress =
    state === "held" && reason
      ? left > 0
        ? tn("today.learning.left", left, { n: left })
        : read > 0
          ? tn("today.learning.held.read", read, { n: read })
          : ""
      : left > 0
        ? tn("today.learning.left", left, { n: left })
        : state === "reading" && of > 0
          ? tn("today.learning.reading", of, { read, total: of })
          : tn("today.learning.finding", read, { read });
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
        done ? undefined : (
          <Button size="sm" variant="quiet" onClick={dismiss}>
            {t("today.learning.dismiss")}
          </Button>
        )
      }
    >
      {state === "done" ? (
        <strong>{t("today.learning.done")}</strong>
      ) : (
        <>
          {/* One line: what is under way and how far it has got ("… is still learning from your older mail: 60 messages left.").
              A hold adds why it waits, unless Today's own line says it. */}
          {progress ? (
            <>
              <strong>{t("today.learning.lead", { app: t("app.name") })}</strong> {progress}
            </>
          ) : (
            <strong>{t("today.learning.title", { app: t("app.name") })}</strong>
          )}
          {state === "held" && reason && (
            <>
              {todaySaysWhy ? null : <> {holdWords(why ?? reason, until, t)}</>}
              {/* Today's own line for the wait is the button; the notice draws it only when no such line is there. */}
              <HoldAction why={why ?? reason} onToday />
            </>
          )}
        </>
      )}
    </Banner>
  );
}
