// Prep for a calendar entry (design 6.32, 7.14): for each known person coming, what is open between them and the person (the
// promises both ways, questions, replies owed), when they were last in touch and what the last entry with them left open;
// a prep note the assistant drafts when asked (a draft on the page, held for the person's go); and, once the entry has ended,
// the box for what happened at it. All of it is worked out by rules on the server; nothing here changes a record.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { checkedWhen } from "../lib/briefing-words";
import { day } from "../lib/dates";
import { recordView, viewHref } from "../lib/views";
import { useWords } from "../lib/wording";
import { CaptureForm } from "./CaptureForm";
import { InvitationChanges } from "./InvitationChanges";
import { ITEM_KINDS, PrepItems } from "./PrepItems";
import { dateAndTime } from "./ReminderLine";
import { Button } from "../ui/Button";
import { Pill } from "../ui/Pill";
type Person = S["PersonPrepView"];

/** "Last in touch: mail from them on Oct 18", and the subject when it is mail. */
export function TouchLine(props: { touch: NonNullable<Person["last_in_touch"]> }) {
  const { t } = useWords();
  const { touch } = props;
  return (
    <p className="hint" data-touch={touch.kind}>
      {t(`meeting.touch.${touch.kind}`, { date: day(touch.on) })}
      {touch.subject && (
        <>
          {" · "}
          <span>{touch.subject}</span>
        </>
      )}
    </p>
  );
}

function PersonBlock(props: { person: Person }) {
  const { t, tn } = useWords();
  const { person } = props;
  const nothing = person.promised_to.length + person.promised_by.length + person.asked_by.length + person.asked_of.length === 0;
  return (
    <section className="record-section" data-person={person.person} aria-label={person.name}>
      <div className="heading">
        <h3>
          <a href={viewHref(recordView("person", person.person))}>{person.name}</a>
        </h3>
      </div>
      {person.last_in_touch ? <TouchLine touch={person.last_in_touch} /> : <p className="hint">{t("meeting.touch.none")}</p>}
      {nothing && <p className="hint">{t("meeting.prep.nothing_open", { name: person.name })}</p>}
      {ITEM_KINDS.map((kind) => (
        <PrepItems key={kind} kind={kind} items={person[kind].filter((i) => !i.unsent)} name={person.name} />
      ))}
      {/* A question written for them that hasn't gone out isn't one they were asked. */}
      <PrepItems kind="asked_of" unsent items={person.asked_of.filter((i) => i.unsent)} name={person.name} />
      {person.more > 0 && <p className="hint">{tn("meeting.prep.more", person.more)}</p>}
      {person.left_open && person.left_open.items.length > 0 && (
        <div data-items="left_open">
          <h4>
            {t("meeting.prep.left_open", { title: person.left_open.title, date: day(person.left_open.on) })}
          </h4>
          <PrepItems kind="left_open" items={person.left_open.items} name={person.name} heading={false} />
        </div>
      )}
    </section>
  );
}

function PrepNote(props: { entry: string; occurrence?: string | null; note: S["PrepNoteView"] }) {
  const { t } = useWords();
  const act = useAct();
  const { note } = props;
  if (note.state === "none" || note.state === "kept")
    return (
      <p>
        <Button onClick={() => void act(() => api.askPrepNote(props.entry, props.occurrence), () => ({ message: t("meeting.note.asked") }))}>
          {t(note.state === "kept" ? "meeting.note.again" : "meeting.note.ask")}
        </Button>
      </p>
    );
  return <p className="hint">{t(`meeting.note.${note.state}`)}</p>;
}

/** A source that is behind (waiting, out of date, failed or needing the person) has not been checked now, so the time it gave is only as last checked. */
const BEHIND = new Set(["waiting", "stale", "failed", "needs_action"]);

/** What the entry's prep can state as fact and what it cannot: the time and who is coming as last checked (with that check's
 * time, and said so when the source is behind), the agenda and the others' availability as known or not known. */
function Known(props: { known: NonNullable<S["MeetingPrepView"]["known"]> }) {
  const { t } = useWords();
  const { known } = props;
  const when = known.checked_at ? checkedWhen(known.checked_at, t) : "";
  const time =
    known.time === "yours"
      ? t("meeting.known.time.yours")
      : known.time === "checked" && when
        ? known.source_status && BEHIND.has(known.source_status)
          ? t("meeting.known.time.behind", { when, source: known.source ?? t("meeting.known.source_fallback") })
          : t("meeting.known.time.checked", { when })
        : t("meeting.known.time.unchecked");
  return (
    <ul className="hint" aria-label={t("meeting.known.heading")} data-known={known.time} style={{ listStyle: "none", margin: 0, padding: 0 }}>
      <li data-known-time={known.time}>{time}</li>
      <li data-known-agenda={known.agenda}>{t(known.agenda === "unknown" ? "meeting.known.agenda.unknown" : "meeting.known.agenda.known")}</li>
      {known.availability !== "nobody" && <li data-known-availability={known.availability}>{t(known.availability === "unknown" ? "meeting.known.availability.unknown" : "meeting.known.availability.known")}</li>}
    </ul>
  );
}

/** Whether any words the prep shows came from outside content; the prep says so once, not beside each line. */
const fromOutside = (prep: S["MeetingPrepView"]): boolean => prep.people.some((p) => p.last_in_touch?.untrusted || p.left_open?.untrusted);

/** `occurrence`: the date of a repeating entry the page was opened for; without it, the next one. */
export function MeetingPrep(props: { entry: string; occurrence?: string | null; title: string }) {
  const { t, tn } = useWords();
  const found = useQuery({ queryKey: ["meeting-prep", props.entry, props.occurrence ?? null], queryFn: () => api.meetingPrep(props.entry, props.occurrence) });
  const [capturing, setCapturing] = useState(false);
  const prep = found.data;
  if (!prep) return null;
  const strangers = prep.coming.filter((g) => !g.person);
  // A meeting the person only wants in their brief (a daily stand-up) has no prep page.
  if (prep.role === "brief_only") return null;
  const guide = prep.guide ?? [];
  return (
    <>
    <InvitationChanges changes={prep.changes ?? []} changedAt={prep.changed_at} />
    <section aria-labelledby="meeting-prep" className="record-section" data-meeting-prep={prep.event}>
      <div className="heading">
        <h2 id="meeting-prep">{t("meeting.prep.heading")}</h2>
      </div>
      {prep.occurrence && <p className="hint" data-prep-date="">{t("meeting.prep.date", { date: dateAndTime(prep.start) })}</p>}
      {prep.known && <Known known={prep.known} />}
      {fromOutside(prep) && (
        <p className="hint" data-outside-note="">
          {t("queue.detail.outside.other")}
        </p>
      )}
      {(prep.since_last ?? []).length > 0 && <PrepItems kind="changed" items={prep.since_last ?? []} name="" />}
      {prep.no_agenda && <p className="hint" data-no-agenda="">{t("meeting.prep.no_agenda")}</p>}
      {prep.coming.length === 0 && <p className="hint">{t("meeting.prep.alone")}</p>}
      {guide.length > 0 && (
        <p className="hint" data-suggestion="">
          <Pill tone="neutral">{t("meeting.known.suggestion")}</Pill> {t("meeting.known.suggestion_hint")}
        </p>
      )}
      {prep.role === "run" && guide.length > 0 && (
        <div data-guide="run">
          <p className="hint">{t("meeting.guide.run_intro")}</p>
          <ul>
            {guide.map((g) => (
              <li key={g.key}>{t(`meeting.guide.${g.key}`)}</li>
            ))}
          </ul>
        </div>
      )}
      {prep.role !== "run" &&
        guide
          .filter((g) => (g.items ?? []).length > 0)
          .map((g) => (
            <div key={g.key} data-guide={g.key}>
              <h4>{t(`meeting.guide.${g.key}`)}</h4>
              <PrepItems kind={g.items![0].kind} items={g.items ?? []} name="" heading={false} />
            </div>
          ))}
      {prep.people.map((p) => (
        <PersonBlock key={p.person} person={p} />
      ))}
      {strangers.length > 0 && (
        <p className="hint">{tn("meeting.prep.unknown", strangers.length, { names: strangers.map((g) => g.name || g.address || "").join(", ") })}</p>
      )}
      {prep.coming.length > 0 && <PrepNote entry={prep.event} occurrence={prep.occurrence} note={prep.note} />}
      {prep.over && prep.captured_at && <p className="hint">{t("meeting.capture.done", { date: day(prep.captured_at) })}</p>}
      {prep.over && !prep.captured_at && !capturing && (
        <p>
          <Button onClick={() => setCapturing(true)}>
            {t("meeting.capture.open")}
          </Button>
        </p>
      )}
      {capturing && <CaptureForm event={prep.event} occurrence={prep.occurrence} title={props.title} onClose={() => setCapturing(false)} />}
    </section>
    </>
  );
}
