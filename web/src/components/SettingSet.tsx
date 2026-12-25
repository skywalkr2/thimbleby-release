// Settings that answer one question, drawn as one control (design 7.9): the working hours, the hold on what arrives outside
// them and the quiet hours are framed together under one name, with one sentence that says how they work together, so a
// person never has to guess which of three rows wins. Where each job or business keeps hours of its own, the frame links to
// that page, and that page links back here.
import type { MouseEvent, ReactNode } from "react";
import { settingsView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";

export function SettingSet(props: {
  /** The set's name, which its wording is under (`settings.set.<id>`). */
  id: string;
  /** Opens the page where each side keeps its own choice; none when there are no sides to set. */
  toBusiness?: (e: MouseEvent) => void;
  children: ReactNode;
}) {
  const { t, has } = useWords();
  const titleId = `setting-set-${props.id}`;
  const linkKey = `settings.set.${props.id}.business`;
  return (
    <section className="setting-set" aria-labelledby={titleId} data-setting-set={props.id}>
      <h3 className="setting-set-title" id={titleId}>
        {t(`settings.set.${props.id}`)}
      </h3>
      <p className="hint setting-set-hint">
        {t(`settings.set.${props.id}.hint`)}
        {props.toBusiness && has(linkKey) && (
          <>
            {" "}
            {t(linkKey)}{" "}
            <a href={viewHref(settingsView("business"))} onClick={props.toBusiness} data-set-link="business">
              {t(`${linkKey}_link`)}
            </a>
          </>
        )}
      </p>
      <div className="setting-set-rows">{props.children}</div>
    </section>
  );
}
