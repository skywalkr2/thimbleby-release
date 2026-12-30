// Today's all-clear (design 7.7): setup is done, the assistant has run, every source was read and nothing waits. A short, calm card: that
// nothing needs the person, when things were last read and when their next to-do is due, so an empty Today is never mistaken for "couldn't check", and one way on, to
// their to-dos. What was taken care of is in the line under the greeting, so it is not said here.
import type { Coverage } from "../lib/coverage";
import { day, todayOn } from "../lib/dates";
import { useSideFilter } from "../lib/sides";
import { viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { ButtonLink } from "../ui/Button";
import { Parts } from "./Coverage";
import { weekOn, useThisWeek } from "./ThisWeek";
import { MissedOneLine } from "./MissedOne";
import styles from "./TodayAllClear.module.css";

/** When the person's own next to-do is due, within the week; nothing when none is. */
function NextDue() {
  const { t } = useWords();
  const { picked } = useSideFilter();
  const week = useThisWeek();
  const today = todayOn(new Date());
  const next = week.data && weekOn(week.data, picked).due.filter((d) => d.mine && d.kind === "due" && d.due >= today).map((d) => d.due).sort()[0];
  if (!next) return null;
  return (
    <p className={styles.text} data-next-due="">
      {next === today ? t("queue.allclear.next_today") : t("queue.allclear.next", { date: day(next) })}
    </p>
  );
}

export function AllClear(props: { className?: string; found: Coverage }) {
  const { t } = useWords();
  return (
    <div className={[styles.card, props.className ?? ""].filter(Boolean).join(" ")} data-queue-empty="" data-all-clear="">
      <h3 className={styles.title}>{t("queue.allclear.title")}</h3>
      <p className={styles.text} data-coverage-line="">
        <Parts found={props.found} />
      </p>
      <NextDue />
      <MissedOneLine className={styles.text} />
      <ButtonLink size="sm" href={viewHref("work/open")} data-see-todos="">
        {t("queue.allclear.todos")}
      </ButtonLink>
    </div>
  );
}
