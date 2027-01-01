// The assistant's own closes on Handled for you (design 7.20, 6.32): actions and questions it closed, dropped or
// answered without the person making or seeing the change, each with what it was, when, why and what kind of item it is,
// and the share of all closes nobody saw. Looks right marks one as seen. A change a rule closed is a row of the list above.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { whenText as when } from "../lib/dates";
import { cut, usePages } from "../lib/pages";
import { useWords } from "../lib/wording";
import { Skeleton } from "../ui/Skeleton";
import { Button } from "../ui/Button";
import { Paged } from "../ui/Pager";
import { RowList } from "../ui/RowList";
import { Row } from "../ui/Row";
import { Pill } from "../ui/Pill";
import { LoadFailed } from "../ui/LoadFailed";
import { useLoadFailure } from "../lib/load-failure";
import { useSideFilter } from "../lib/sides";
import { OriginLink } from "./Origin";
type SilentClose = S["SilentCloseView"];

export function AssistantCloses() {
  const { t, tn } = useWords();
  const found = useQuery({ queryKey: ["silent-closes"], queryFn: api.silentCloses });
  const failure = useLoadFailure(found);
  const side = useSideFilter();
  const mine = found.data?.closes.filter((c) => c.kind === "assistant" && side.shows(c.side)) ?? [];
  const pages = usePages({ total: mine.length, name: "closes", waiting: !found.data });
  // The count is of the assistant's own closes, the ones listed here: a rule's closes and set-aside mail are on the other
  // tabs. Under a side, only that side's are counted, so the line always agrees with the rows below it.
  const own = found.data?.measure.kinds.find((k) => k.kind === "assistant");
  const allSides = side.choice === "all";
  const total = own?.total ?? 0;
  // With nothing of the assistant's own to list there is no section: the tab's own empty state is the one that says so, and a
  // heading that tells the person to choose something that is not on the screen would only contradict it.
  // The one thing worth saying then is that everything that was closed was seen.
  if (found.isSuccess && mine.length === 0 && !(allSides && total > 0)) return null;
  return (
    <section className="panel-section" aria-labelledby="silent-closes-title">
      <div className="heading">
        <h2 id="silent-closes-title">{t("sources.silent.title")}</h2>
      </div>
      <p className="hint">{t("sources.silent.intro")}</p>
      {failure.failed ? (
        <LoadFailed message={t("sources.silent.load_failed")} onRetry={() => void found.refetch()} />
      ) : found.isPending || !found.data ? (
        <Skeleton />
      ) : (
        <>
          {mine.length > 0 || (allSides && total > 0) ? (
            <p className="hint" data-testid="silent-measure">
              {mine.length === 0
                ? t("sources.silent.measure_none", { days: found.data.measure.days })
                : allSides
                  ? tn("sources.silent.measure", mine.length, { silent: mine.length, total: Math.max(total, mine.length) })
                  : tn("sources.silent.measure_side", mine.length, { silent: mine.length, side: side.named })}
            </p>
          ) : null}
          <Paged by={pages} label={t("sources.silent.title")}>
            <RowList>
              {cut(mine, pages).map((item) => (
                <AssistantCloseRow key={item.ref} item={item} />
              ))}
            </RowList>
          </Paged>
        </>
      )}
    </section>
  );
}

function AssistantCloseRow(props: { item: SilentClose }) {
  const { t } = useWords();
  const act = useAct();
  const [busy, setBusy] = useState(false);
  const { item } = props;
  const titleId = `silent-${item.ref}`;
  const seen = async () => {
    setBusy(true);
    await act(
      () => api.closeSeen(item.ref),
      () => ({ message: t("sources.silent.toast", { title: item.title }) }),
    );
    setBusy(false);
  };
  // "That's wrong": the close is undone as the person's correction, so the item is open again and it is learned from.
  const wrong = async () => {
    const [changeset, op] = item.ref.split(":").slice(1);
    setBusy(true);
    await act(
      async () => {
        const report = await api.undo(changeset, [Number(op)]);
        if (!report.restored.length) throw new Error("not undone");
        return report;
      },
      () => ({ message: t("sources.silent.reopened", { title: item.title }) }),
    );
    setBusy(false);
  };
  const facts = [t("sources.silent.by_assistant"), when(item.when)].filter(Boolean);
  return (
    <Row
      aria-labelledby={titleId}
      pill={<Pill>{t(`handled.item.${item.item}`)}</Pill>}
      title={item.title}
      titleId={titleId}
      metaLines={[
        [t(`sources.silent.how.${item.how}`), ...facts].join(" · "),
        item.why ? t("sources.silent.why", { reason: item.why }) : null,
        item.source ? (
          <span key="from">
            {t("sources.silent.from", { title: item.source_title || t("sources.silent.from_untitled") })}{" "}
            <OriginLink inline origin={{ kind: "source", source: item.source }} label={t("sources.silent.open_from")} />
          </span>
        ) : null,
      ]}
      primary={
        <Button
          variant="primary"
          data-key="primary"
          disabled={busy}
          aria-label={t("sources.silent.seen_named", { title: item.title })}
          onClick={() => void seen()}
        >
          {t("sources.silent.seen")}
        </Button>
      }
      actions={
        <Button disabled={busy} aria-label={t("knowledge.wrong_named", { text: item.title })} onClick={() => void wrong()}>
          {t("knowledge.wrong")}
        </Button>
      }
    />
  );
}
