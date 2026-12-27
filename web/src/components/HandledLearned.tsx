// Handled for you, Learned today (design 6.22, 7.20): what the assistant started using on its own today, with no OK asked
// for. One line says how many; opened, each thing is one row with what it means and where it was seen, and "That's wrong"
// as its one action, which stops it at once and records a correction. Nothing is drawn when nothing was learned today.
import { useQuery } from "@tanstack/react-query";
import { useId, useRef } from "react";
import { api, type S } from "../lib/api";
import { useAfterWrong } from "../lib/after-wrong";
import { learnedLine } from "../lib/knowledge";
import { fromSomebodyElse, outsideMark } from "../lib/outside-mark";
import { useReadable } from "../lib/readable";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Row, RowItem } from "../ui/Row";
import { RightInstead } from "./RightInstead";
import styles from "./Knowledge.module.css";

const NONE: S["KnowledgeView"][] = [];

export function HandledLearned() {
  const words = useWords();
  const { t, tn } = words;
  const found = useQuery({
    queryKey: ["learned-today"],
    queryFn: api.learnedToday,
  });
  const readable = useReadable();
  const id = useId();
  const page = useRef<HTMLDetailsElement>(null);
  const items: S["KnowledgeView"][] = found.data?.items ?? NONE;
  const after = useAfterWrong(items);
  if (after.places.length === 0) return null;
  const mark = outsideMark(items.map(fromSomebodyElse));
  return (
    <details ref={page} className="more-options" data-learned-today="">
      <summary id={`${id}-title`}>
        {tn("handled.learned.count", items.length)}
      </summary>
      <p className="hint">{t("handled.learned.hint")}</p>
      {mark === "list" && <p className={styles.quiet}>{t("knowledge.outside")}</p>}
      <ul className={styles.list} aria-label={t("handled.learned.list")}>
        {after.places.map(({ item, shows, said }) => {
          if (shows !== "item")
            return (
              <RowItem key={item.id}>
                <RightInstead entry={item} text={readable(item.term || item.text)} said={said} onSaid={(entry) => after.said(item, entry)} />
              </RowItem>
            );
          const line = learnedLine(
            {
              term: item.term ?? "",
              meaning: item.meaning ?? "",
              text: item.text,
              activated: item.activated ?? null,
              messages: item.messages ?? 0,
            },
            words,
          );
          return (
            <Row
              key={item.id}
              data-learned-today-row={item.id}
              title={readable(line)}
              meta={mark === "rows" && fromSomebodyElse(item) ? t("knowledge.outside.row") : undefined}
              primary={
                <Button
                  size="sm"
                  data-key="primary"
                  aria-label={t("knowledge.wrong_named", {
                    text: item.term || item.text,
                  })}
                  onClick={() => void after.wrong(item)}
                >
                  {t("knowledge.wrong")}
                </Button>
              }
            />
          );
        })}
      </ul>
    </details>
  );
}
