// What the assistant wrote, read as words (design 7.0): the id of a record in its text is that record's name, and a piece of a data
// dump is left out. One place, used wherever the assistant's own text (a note it filed, a lesson it proposed, the words of a change)
// is shown on a screen; never for what a person or a message wrote.
import { useQueries, useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { idsIn, plainText } from "./read";
import { shortTitle } from "./title-dates";

/** The kind of record each id names, for the ones looked up when a text holds one. An id shaped like a message's, a request's or a
 * run's is not here: other trackers' codes share those letters, so it is left as written. */
const KIND_OF: Record<string, string> = {
  ACT: "action",
  Q: "question",
  EVT: "event",
  SER: "series",
  NOTE: "note",
  FACT: "fact",
  RULE: "rule",
  LES: "lesson",
  ORG: "organization",
  TEAM: "team",
};
const kindOf = (id: string): string | undefined => KIND_OF[id.slice(0, id.lastIndexOf("-"))];

/** The reader of the assistant's text: `readable(text)` is the text as words. A person and a project are known already; another
 * record named by its id is looked up, and until it is found (or when there is none) the words stay as they were written. */
export function useReadable(): (text: string | null | undefined) => string {
  const people = useQuery({ queryKey: ["people"], queryFn: api.people });
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const [asked, setAsked] = useState<string[]>([]);
  const met = useRef(new Set<string>());
  const found = useQueries({
    queries: asked.map((id) => ({ queryKey: ["record-page", kindOf(id), id], queryFn: () => api.recordPage(kindOf(id)!, id), retry: false })),
    combine: (results) => results.map((r) => r.data?.name ?? "").join("\u0000"),
  });
  // The ids met while the screen was drawn are looked up once it is: after every draw on purpose, and it asks only for new ones, so it ends.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => {
    if ([...met.current].some((id) => !asked.includes(id))) setAsked([...met.current]);
  });
  return useCallback(
    (text) => {
      const names = new Map<string, string>([...(people.data ?? []).map((p) => [p.id, p.name] as const), ...(projects.data ?? []).map((p) => [p.id, p.name] as const)]);
      const titles = found.split("\u0000");
      asked.forEach((id, i) => titles[i] && names.set(id, shortTitle(titles[i])));
      for (const id of idsIn(text ?? "")) if (kindOf(id) && !names.has(id)) met.current.add(id);
      return plainText(text, (id) => names.get(id));
    },
    [people.data, projects.data, asked, found],
  );
}
