// The user guide (design 7.1, Help): the guide shipped with the app, read from the install, so it opens offline, costs nothing
// and needs no AI account. Its contents first, then every section; a section named in the address (#guide/<id>) is scrolled to
// and takes the cursor. The words are drawn by the safe renderer: text nodes only, and every link shows its real domain.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api } from "../lib/api";
import { guideView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { LoadFailed } from "../ui/LoadFailed";
import { PageHeader } from "../ui/PageHeader";
import { Skeleton } from "../ui/Skeleton";
import { SafeText } from "./SafeText";
import styles from "./Guide.module.css";

/** The id a section's heading has on the page. */
export const sectionAnchor = (id: string) => `guide-${id}`;

export function Guide(props: { section?: string; onBack: () => void }) {
  const { t } = useWords();
  const guide = useQuery({ queryKey: ["guide"], queryFn: api.guide, staleTime: Infinity });
  const heading = useRef<HTMLHeadingElement>(null);
  const sections = guide.data?.sections ?? [];
  // The guide's source names the assistant as {assistant}: the screen says its name, or "the assistant" while it has none.
  const named = (text: string) => text.replaceAll("{assistant}", t("guide.assistant"));
  const loaded = sections.length > 0;
  // The screen opens with the cursor on its heading, or on the section the address names once the guide has loaded.
  useEffect(() => {
    const target = props.section && loaded ? document.getElementById(sectionAnchor(props.section)) : null;
    if (target) {
      target.scrollIntoView?.({ block: "start" });
      target.focus({ preventScroll: true });
    } else if (!props.section || loaded) {
      heading.current?.focus({ preventScroll: true });
    }
  }, [props.section, loaded]);

  return (
    <section className="panel-section" aria-labelledby="guide-title" data-guide="">
      <PageHeader
        id="guide-title"
        headingRef={heading}
        focusable
        title={t("guide.title")}
        subtitle={t("guide.subtitle")}
        back={{ label: t("nav.home"), name: t("record.back_named", { where: t("nav.home") }), href: viewHref("today"), onClick: props.onBack }}
      />
      {guide.isPending ? (
        <Skeleton />
      ) : guide.isError || !loaded ? (
        <LoadFailed message={t("guide.load_failed")} onRetry={() => void guide.refetch()} />
      ) : (
        <div className={styles.page}>
          <nav className={styles.contents} aria-labelledby="guide-contents">
            <h2 id="guide-contents">{t("guide.contents")}</h2>
            <ol>
              {sections.map((s) => (
                <li key={s.id}>
                  <a href={viewHref(guideView(s.id))}>{named(s.title)}</a>
                </li>
              ))}
            </ol>
          </nav>
          {sections.map((s) => (
            <section key={s.id} className={styles.section} aria-labelledby={sectionAnchor(s.id)} data-guide-section={s.id}>
              <h2 id={sectionAnchor(s.id)} tabIndex={-1}>
                {named(s.title)}
              </h2>
              <SafeText className={styles.text} text={named(s.text)} />
            </section>
          ))}
        </div>
      )}
    </section>
  );
}
