// The read-back of a rule the person stated (design 6.7): four short lines beside Undo, so a misreading shows before it
// matters. What it applies to, what it doesn't change, which rules it overlaps (each linked) and what it would change
// right now, with the items behind the count a click away. A count of none is said in words, never only by a colour.
import { useState } from "react";
import type { S } from "../lib/api";
import { readableTail, useFieldLabel } from "../lib/records";
import { appliesWords } from "../lib/rule-reach";
import { recordView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { Definition, DefinitionList } from "../ui/DefinitionList";
import styles from "./ReadBack.module.css";

/** `asked` is for a question that already says where the rule applies, what it pauses and what it checks (`reachSentences`): only
 * the lines after those are shown. */
export function ReadBack(props: { back: S["ReadBackView"]; asked?: boolean }) {
  const { t, tn, has } = useWords();
  const labelOf = useFieldLabel();
  const [open, setOpen] = useState(false);
  const { back } = props;
  const kindWords = (kind: string, label: string) => (has(`record.kind.${kind}`) ? t(`record.kind.${kind}`) : label).toLowerCase();
  const task = (name: string) => (has(`task.${name}`) ? t(`task.${name}`) : readableTail(name).toLowerCase());
  const applies = appliesWords(back.applies, t, has, labelOf);
  const unchanged = (back.unchanged ?? []).map((n) =>
    n.why === "field"
      ? t("readback.unchanged.field", { kind: kindWords(n.kind ?? "", n.kind_label ?? ""), field: labelOf(n.field ?? "").toLowerCase() })
      : n.why === "project"
        ? t("readback.unchanged.project", { name: n.name ?? "" })
        : t("readback.unchanged.task_kind", { name: task(n.name ?? "") }),
  );
  const items = back.items ?? [];
  const overlaps = back.overlaps ?? [];
  const replaces = back.replaces ?? [];
  const shown = items.length;
  const count = back.count;
  return (
    <section className={styles.back} aria-label={t("readback.label")}>
      <DefinitionList>
        {!props.asked && (
          <Definition>
            <dt>{t("readback.applies")}</dt>
            <dd>{applies}</dd>
          </Definition>
        )}
        {back.pauses && !props.asked && (
          <Definition>
            <dt>{t("readback.pauses")}</dt>
            <dd data-pauses="">{t("readback.pauses.until", { title: back.pauses.title, until: back.pauses.until })}</dd>
          </Definition>
        )}
        {back.check && !props.asked && (
          <Definition>
            <dt>{t("readback.check")}</dt>
            <dd data-check="">{t("readback.check.holds", { name: readableTail(back.check) })}</dd>
          </Definition>
        )}
        <Definition>
          <dt>{t("readback.unchanged")}</dt>
          <dd>{unchanged.length > 0 ? unchanged.join("; ") : t("readback.unchanged.none")}</dd>
        </Definition>
        {replaces.length > 0 && (
          <Definition>
            <dt>{t("readback.replaces")}</dt>
            <dd data-replaces="">
              <ul className={styles.list}>
                {replaces.map((o) => (
                  <li key={o.id}>
                    <a href={viewHref(recordView("rule", o.id))}>{o.text || o.name}</a>
                  </li>
                ))}
              </ul>
            </dd>
          </Definition>
        )}
        <Definition>
          <dt>{t("readback.overlaps")}</dt>
          <dd>
            {overlaps.length === 0 ? (
              t("readback.overlaps.none")
            ) : (
              <ul className={styles.list}>
                {overlaps.map((o) => (
                  <li key={o.id}>
                    <a href={viewHref(recordView("rule", o.id))}>{o.text || o.name}</a>
                  </li>
                ))}
              </ul>
            )}
          </dd>
        </Definition>
        <Definition>
          <dt>{t("readback.would")}</dt>
          <dd>
            {count === null || count === undefined ? (
              t("readback.would.not_counted")
            ) : count === 0 ? (
              <span className={styles.flag}>{t("readback.would.none")}</span>
            ) : (
              <>
                {tn("readback.would.count", count)}
                {shown > 0 && (
                  <>
                    {" "}
                    <button type="button" className="link-button" aria-expanded={open} onClick={() => setOpen(!open)}>
                      {t(open ? "readback.would.hide" : "readback.would.show")}
                    </button>
                  </>
                )}
                {open && (
                  <ul className={styles.items}>
                    {items.map((i) => (
                      <li key={`${i.kind}:${i.id}`}>
                        <a href={viewHref(recordView(i.kind, i.id))}>{i.title}</a>
                      </li>
                    ))}
                    {count > shown && <li>{t("readback.would.more", { n: count - shown })}</li>}
                  </ul>
                )}
              </>
            )}
          </dd>
        </Definition>
      </DefinitionList>
    </section>
  );
}
