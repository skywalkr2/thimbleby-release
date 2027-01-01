// The fields a to-do is added with beyond its words, shared by the Add form and the add row's "More options" (one set of fields,
// one place the rules live): the day in one date box (typed words or a calendar), where it belongs (a side or project, or "Not sure"),
// how long it takes, who does it and how it repeats. The person is the owner until another is picked. Words in the day box that are
// not a day are said by the box itself, and nothing is kept without them.
import { useQuery } from "@tanstack/react-query";
import { useId, useRef, useState, type ReactNode } from "react";
import { api } from "../lib/api";
import { day } from "../lib/dates";
import { saidRepeat, useRepeatCheck } from "../lib/repeat";
import { useSideFilter, useSides } from "../lib/sides";
import { RememberPasswordButton } from "./RememberPassword";
import { useWords } from "../lib/wording";
import { DateField } from "../ui/DateField";
import { FormField } from "../ui/FormField";
import { EffortField } from "./EffortField";
import { PersonPicker } from "./PersonPicker";
import { ProjectPicker } from "./ProjectPicker";
import { RepeatField } from "./RepeatField";

export interface TodoFields {
  /** The day as ISO text, or "". */
  when: string;
  owner: string;
  project: string;
  repeat: string;
  effort: number | null;
  /** Whether the repeat, when one is typed, is understood. */
  repeatOk: boolean;
  /** Whether anything differs from its start (for a form that asks before it is closed). */
  dirty: boolean;
  /** The day box holds words that are not a day: the box says so, and the to-do waits. */
  dayUnclear: () => boolean;
  /** What is sent with the words. */
  extra: () => { when?: string; project?: string; repeat?: string; effort_minutes?: number };
  reset: () => void;
  /** The day and where it belongs, the first things asked. */
  main: ReactNode;
  /** The rest: how long, who, and how it repeats. */
  more: ReactNode;
}

export function useTodoFields(start: { owner?: string; project?: string; when?: string } = {}): TodoFields {
  const { t } = useWords();
  const id = useId();
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const { justMe } = useSides();
  // With several sides it asks where the to-do belongs (starting on the side the screen is narrowed to); with only the person's own
  // life it belongs to that, and is not asked.
  const filter = useSideFilter();
  const asks = filter.offered;
  const [when, setWhen] = useState(start.when ?? "");
  const [owner, setOwner] = useState<string | null>(start.owner ?? null);
  const [picked, setPicked] = useState<string | null>(start.project ?? null);
  const [repeat, setRepeat] = useState("");
  const [effort, setEffort] = useState<number | null>(null);
  const dayBox = useRef<HTMLInputElement>(null);
  const active = (people.data ?? []).filter((p) => p.status !== "left" && !p.unlisted);
  const who = owner ?? active.find((p) => p.is_pm)?.id ?? "";
  const project = picked ?? (asks && filter.choice !== "all" ? filter.choice : "");
  const dayIso = /^\d{4}-\d{2}-\d{2}$/.test(when) ? when : null;
  const typedRepeat = repeat.trim();
  const readRepeat = useRepeatCheck(typedRepeat, dayIso);
  const repeatOk = !typedRepeat || readRepeat?.status === "ok";
  const readWords = (typed: string) =>
    api
      .checkTodoDay({ words: typed })
      .then((view) => (view.status === "ok" && view.day ? view.day : null))
      .catch(() => null);
  const dayUnclear = () => {
    const box = dayBox.current;
    // Words that couldn't be read count also over a day chosen before them: that day is no longer what the box says.
    const unread = box?.getAttribute("aria-invalid") === "true";
    if (!box || !(unread || (!when && box.value.trim()))) return false;
    box.focus();
    return true;
  };
  return {
    when,
    owner: who,
    project,
    repeat: typedRepeat,
    effort,
    repeatOk,
    dirty: !!when.trim() || !!typedRepeat,
    dayUnclear,
    extra: () => ({ ...(when.trim() ? { when: when.trim() } : {}), ...(project ? { project } : {}), ...(typedRepeat ? { repeat: typedRepeat } : {}), ...(effort ? { effort_minutes: effort } : {}) }),
    reset: () => {
      setWhen("");
      setRepeat("");
      setEffort(null);
    },
    main: (
      <>
        <FormField id={`${id}-when`} label={t("addtodo.when")}>
          <DateField id={`${id}-when`} ref={dayBox} placeholder={t("addtodo.when_placeholder")} value={when} readWords={readWords} onChange={(e) => setWhen(e.target.value)} />
        </FormField>
        {asks && <ProjectPicker label={t("addtodo.place")} value={project} empty={t("addtodo.choose_place")} onChange={setPicked} />}
      </>
    ),
    more: (
      <>
        <EffortField id={id} value={effort} onChange={setEffort} />
        <PersonPicker label={t("addtodo.owner")} value={who} suggested={[]} people={active} onChange={setOwner} />
        {!justMe && !asks && <ProjectPicker label={t("addtodo.project")} value={project} empty={t("addtodo.no_project")} onChange={setPicked} />}
        <RepeatField id={id} value={repeat} onChange={setRepeat}>
          {readRepeat?.status === "ok" && readRepeat.shape && readRepeat.start && saidRepeat(t, readRepeat.shape, readRepeat.start)}
          {readRepeat?.status === "unclear" && t("repeat.unclear")}
          {readRepeat?.status === "off_start" && readRepeat.start && t("repeat.off_start", { date: day(dayIso), first: day(readRepeat.start) })}
        </RepeatField>
        <RememberPasswordButton />
      </>
    ),
  };
}
