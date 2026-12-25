// The one page for an address with nothing behind it (a record removed, a link that is old, a page the app doesn't have): one
// sentence under the one way back, which names where it goes. The cursor starts on the sentence, the page's heading (design 7.1).
import { useEffect, useRef } from "react";
import { useWords } from "../lib/wording";
import { PageHeader } from "./PageHeader";

export function NotFound(props: { back: { label: string; onClick: () => void; href?: string; name?: string } }) {
  const { t } = useWords();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), []);
  // The heading here is the page's whole message, not a title: it is given as content, so it is never cut to two lines.
  return (
    <section className="panel-section" aria-labelledby="not-found-title" data-not-found="">
      <PageHeader id="not-found-title" headingRef={heading} focusable title={<>{t("not_found.sentence")}</>} back={props.back} />
    </section>
  );
}
