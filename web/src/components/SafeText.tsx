// Rendering text that may come from outside content. Never raw HTML: everything is a text node. "- " lines become a
// list, "Label: url" lines become a named link, and every link shows its real domain so a label can't disguise it.
import { useEffect, useRef, type ReactNode } from "react";
import { plainDates } from "../lib/read";
import { useWords } from "../lib/wording";

const LABELLED_LINK = /^(.{1,120}?):\s+(https?:\/\/\S+)$/;
const BARE_LINK = /^(https?:\/\/\S+)$/;

export function domainOf(url: string): string | null {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.host : null;
  } catch {
    return null;
  }
}

/** `place` names where the link goes when the app itself made it and knows the place by a name (the person's own mailbox): it then
 * stands where the domain would, and the domain is the link's tooltip. Never given for a link that stood in somebody's words. */
export function SafeLink(props: { label: string; url: string; place?: string }) {
  const { t } = useWords();
  const host = domainOf(props.url);
  if (!host) return <>{props.label}</>;
  return (
    <span className="link" title={props.place ? host : undefined}>
      <a href={props.url} target="_blank" rel="noopener noreferrer">
        {props.label}
      </a>{" "}
      <span className="domain">{t("link.domain", { domain: props.place || host })}</span>
    </span>
  );
}

function line(text: string, asWritten: boolean): ReactNode {
  const labelled = LABELLED_LINK.exec(text);
  if (labelled) return <SafeLink label={labelled[1]} url={labelled[2]} />;
  const bare = BARE_LINK.exec(text);
  if (bare) return <SafeLink label={domainOf(bare[1]) ?? bare[1]} url={bare[1]} />;
  return asWritten ? text : plainDates(text);
}

/** A text of several lines as paragraphs and lists, its links showing where they go. `asWritten` is for what a person or a message
 * wrote (a note, a long text, a file's words): not a word or a date of it is changed. */
export function SafeText(props: { text: string; className?: string; asWritten?: boolean }) {
  const blocks: ReactNode[] = [];
  let items: string[] = [];
  const flush = () => {
    if (items.length) {
      blocks.push(
        <ul key={`l${blocks.length}`}>
          {items.map((item, i) => (
            <li key={i}>{line(item, !!props.asWritten)}</li>
          ))}
        </ul>,
      );
      items = [];
    }
  };
  for (const raw of props.text.split("\n")) {
    const text = raw.trimEnd();
    if (/^\s*-\s+/.test(text)) {
      items.push(text.replace(/^\s*-\s+/, ""));
      continue;
    }
    flush();
    if (text.trim()) blocks.push(<p key={`p${blocks.length}`}>{line(text, !!props.asWritten)}</p>);
  }
  flush();
  return <div className={props.className ?? "safe-text"}>{blocks}</div>;
}

/** Find a quote in a text the way the server checks evidence: ignoring case, spacing and quote styles. */
export function findQuote(text: string, quote: string): [number, number] | null {
  const fold = (c: string) => c.replace(/[‘’]/g, "'").replace(/[“”]/g, '"').toLowerCase();
  const chars: string[] = [];
  const at: number[] = [];
  let space = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (/\s/.test(c)) {
      if (!space && chars.length) {
        chars.push(" ");
        at.push(i);
      }
      space = true;
      continue;
    }
    space = false;
    chars.push(fold(c));
    at.push(i);
  }
  const needle = fold(quote).replace(/\s+/g, " ").trim();
  if (!needle) return null;
  const start = chars.join("").indexOf(needle);
  if (start < 0) return null;
  return [at[start], at[start + needle.length - 1] + 1];
}

const ADDRESS = /https?:\/\/[^\s<>"')\]]+/g;

/** A source's words for reading: each address becomes "link: <its real domain>", never the long address (a tracking
 * address many lines long hides where it goes). Everything else, its dates among them, is shown as it was written. */
export function readableSource(text: string, t: (key: string, vars?: Record<string, string>) => string): string {
  return text.replace(ADDRESS, (found) => {
    const trailing = /[.,;:!?]+$/.exec(found)?.[0] ?? "";
    const host = domainOf(trailing ? found.slice(0, -trailing.length) : found);
    return host ? t("source.link", { domain: host.replace(/^www\./, "") }) + trailing : found;
  });
}

/** The saved words of an input, as plain text with links shown as their domain. */
export function SourceText(props: { text: string }) {
  const { t } = useWords();
  return <div className="source-text">{readableSource(props.text, t)}</div>;
}

/** The words of a source with the quoted passage marked. Opened for reading at the quote: the box scrolls to it (a long message
 * does not open at its top), and a line says which line of how many it is on. Nothing in it can be edited. */
export function Highlighted(props: { text: string; quote: string }) {
  const { t } = useWords();
  const plain = (text: string) => readableSource(text, t);
  const found = findQuote(props.text, props.quote);
  const box = useRef<HTMLDivElement>(null);
  const start = found?.[0];
  useEffect(() => {
    const area = box.current;
    const mark = area?.querySelector<HTMLElement>("mark");
    if (!area || !mark) return;
    // The quote sits a third of the way down the box, with the lines before it still in view.
    const top = mark.getBoundingClientRect().top - area.getBoundingClientRect().top + area.scrollTop;
    area.scrollTop = Math.max(0, top - area.clientHeight / 3);
  }, [start, props.text]);
  if (!found) return <div className="source-text">{plain(props.text)}</div>;
  const [from, end] = found;
  const line = props.text.slice(0, from).split("\n").length;
  const total = props.text.split("\n").length;
  return (
    <>
      <p className="src" data-quote-line="">
        {t("source.at_line", { n: String(line), total: String(total) })}
      </p>
      <div className="source-text" ref={box} tabIndex={0} role="region" aria-label={t("source.at_line", { n: String(line), total: String(total) })}>
        {plain(props.text.slice(0, from))}
        <mark>
          <span className="sr">{t("source.quote_start")}</span>
          {plain(props.text.slice(from, end))}
          <span className="sr">{t("source.quote_end")}</span>
        </mark>
        {plain(props.text.slice(end))}
      </div>
    </>
  );
}
