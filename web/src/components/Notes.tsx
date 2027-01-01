// Notes (design 5.3, 7.15): every note that was filed, newest first, one row each: its first line as the title, which opens the
// note's own page, and under it whose it is (the person's own words, or kept by the assistant from what came in), the day it was filed and where (a side, or a project). With a side beside Personal the list can be
// narrowed to one side; a note on no side shows under every choice. A note from outside content is marked as such, as elsewhere.
import { useQuery } from "@tanstack/react-query";
import { api, type S } from "../lib/api";
import { day } from "../lib/dates";
import { fromSomebodyElse } from "../lib/outside-mark";
import { usePlaceText } from "../lib/place";
import { firstLine } from "../lib/title-lines";
import { useReadable } from "../lib/readable";
import { onSide, useSideFilter, useSideOf } from "../lib/sides";
import { recordView, viewHref } from "../lib/views";
import { cut, usePages } from "../lib/pages";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { PageHeader } from "../ui/PageHeader";
import { Pill } from "../ui/Pill";
import { Row } from "../ui/Row";
import { Paged } from "../ui/Pager";
import { RowList } from "../ui/RowList";
import { FilteredEmpty } from "../ui/FilteredEmpty";
import { ListState } from "../ui/ListState";


/** `onHandIn` opens the box a note is handed in through: an empty page offers it, since it is how a note is made. */
export function Notes(props: { onHandIn?: () => void }) {
  const { t, tn } = useWords();
  const notes = useQuery({ queryKey: ["notes"], queryFn: api.notes });
  const place = usePlaceText();
  const side = useSideFilter();
  const sideOf = useSideOf();
  const everything = notes.data ?? [];
  const shown = everything.filter((n) => onSide(sideOf(n.project), side.choice));
  const pages = usePages({ total: shown.length, waiting: !notes.data });
  return (
    <section className="panel-section" aria-labelledby="notes-title">
      <PageHeader id="notes-title" title={t("notes.title")} subtitle={everything.length > 0 ? t("notes.sub") : undefined} reserveSubtitle={notes.isPending} primary={props.onHandIn ? <Button variant="primary" onClick={props.onHandIn}>{t("notes.write")}</Button> : undefined} />
      <ListState query={notes} failed={t("notes.load_failed")} row={{ lead: false, action: "none", framed: true }}>
        {() =>
          everything.length === 0 ? (
            <EmptyState card text={t("notes.empty")} action={props.onHandIn ? { label: t("notes.write"), onClick: props.onHandIn } : null} />
          ) : shown.length === 0 ? (
            <FilteredEmpty text={t("sides.empty.notes", { side: side.named })} label={t("sides.empty.show_all")} onClear={() => side.set("all")} />
          ) : (
            <>
              <Paged by={pages} label={t("notes.title")}>
                <RowList aria-label={t("notes.title")}>
                  {cut(shown, pages).map((n) => (
                    <NoteRow key={n.id} note={n} where={place({ name: n.project_name, side: n.side_name })} />
                  ))}
                </RowList>
              </Paged>
              <p className="hint">{tn("notes.count", shown.length)}</p>
            </>
          )
        }
      </ListState>
    </section>
  );
}

function NoteRow(props: { note: S["NoteView"]; where: string }) {
  const { t } = useWords();
  const readable = useReadable();
  const { note } = props;
  // Its first line is the title, kept to two lines with the whole line on hover and focus; the rest of the note is its page's body.
  // The person's own note is shown as they wrote it; one the assistant wrote reads as the assistant's words do.
  const first = note.trust === "untrusted" ? firstLine(note.text, readable) : firstLine(note.text);
  return (
    <Row
      clamp={first || undefined}
      pill={fromSomebodyElse(note) ? <Pill tone="neutral">{t(note.words === "pasted" ? "notes.pasted" : "notes.from_outside")}</Pill> : undefined}
      title={<a href={viewHref(recordView("note", note.id))}>{first || t("notes.untitled")}</a>}
      meta={[t(note.trust === "untrusted" ? "notes.by_assistant" : "notes.by_you"), note.created_at ? t("notes.filed_on", { when: day(note.created_at) }) : "", props.where].filter(Boolean).join(" · ") || undefined}
    />
  );
}
