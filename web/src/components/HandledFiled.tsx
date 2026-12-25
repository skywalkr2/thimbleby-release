// Handled for you, Where things were filed (design 7.20, 6.32): what was filed with no question because of whose it is, and
// the items that once waited in a question and left it, each with where it is now and why (or who put it there). One line
// says how many; opened, each is one row with "That's wrong". On something filed from the person's own answer that takes the
// answer back and asks again; on the rest it asks where it belongs and moves it there. Both have Undo and are learned from.
import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { whenText } from "../lib/dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Row } from "../ui/Row";
import { RowList } from "../ui/RowList";
import { useWrongSide } from "./Filed";

export function HandledFiled(props: { sideId: string | null }) {
  const { t, tn } = useWords();
  const found = useQuery({ queryKey: ["handled", "filed", props.sideId], queryFn: () => api.handledFiled(props.sideId) });
  const [all, setAll] = useState(false);
  const items = found.data?.items ?? [];
  if (!found.data || items.length === 0) return null;
  const first = found.data.page_rows;
  return (
    <details className="more-options" data-handled-filed="">
      <summary>{tn("handled.filed.count", items.length)}</summary>
      <p className="hint">{t("handled.filed.hint")}</p>
      <RowList aria-label={t("handled.filed.list")}>
        {items.slice(0, all ? undefined : first).map((item) => (
          <FiledRow key={`${item.kind}:${item.id}`} item={item} />
        ))}
      </RowList>
      {!all && items.length > first && (
        <Button variant="quiet" onClick={() => setAll(true)}>
          {t("handled.show_more", { n: items.length - first })}
        </Button>
      )}
    </details>
  );
}

function FiledRow(props: { item: S["HandledFiledRow"] }) {
  const { t } = useWords();
  const { item } = props;
  const [asking, setAsking] = useState(false);
  const wrongSide = useWrongSide();
  const act = useAct();
  const choices = useId();
  const again = () =>
    void act(
      () => api.whoseWrong({ kind: item.kind, id: item.id }),
      (done) => ({
        message: t("handled.filed.asked_again"),
        undo: () => api.undo(done.changeset),
      }),
    );
  return (
    <Row
      data-filed-row={item.id}
      title={item.title}
      metaLines={[[item.how === "known" ? t(`handled.filed.known.${item.by}`, { where: item.where, word: item.word ?? "" }) : t(`handled.filed.${item.how}`, { where: item.where }), whenText(item.at)].filter(Boolean).join(" · ")]}
      primary={
        item.again || item.others.length > 0 ? (
          <Button size="sm" data-key="primary" aria-expanded={item.again ? undefined : asking} aria-controls={asking ? choices : undefined} aria-label={t("knowledge.wrong_named", { text: item.title })} onClick={() => (item.again ? again() : setAsking((on) => !on))}>
            {t("knowledge.wrong")}
          </Button>
        ) : undefined
      }
    >
      {asking && (
        <div id={choices} role="group" aria-label={t("handled.filed.where", { title: item.title })}>
          {item.others.map((side) => (
            <Button key={side.project} size="sm" onClick={() => void wrongSide(item.kind, item.id, item, { key: side.project, label: side.name, side, all: false }).then((done) => done && setAsking(false))}>
              {t("filed.wrong_to", { side: side.name })}
            </Button>
          ))}
        </div>
      )}
    </Row>
  );
}
