// What the assistant couldn't place (design 7.14, open promise P14): the to-dos, questions, notes and facts it filed under no
// project. They stand at the top of Projects, above the table, shown at once: each says what it is, with the person's sides as
// buttons (one press files it, with Undo) and a list of every project beside them. Several can be ticked and filed together.
// Every filing is a correction the assistant learns from (the server records it). With nothing to place there is no group and no zero.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import { whenText } from "../lib/dates";
import { useSides } from "../lib/sides";
import { shortTitle } from "../lib/title-dates";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Panel } from "../ui/Panel";
import { Row } from "../ui/Row";
import { ProjectPicker } from "./ProjectPicker";
import { MoreButton } from "./RailPanel";
import { SafeText } from "./SafeText";
import { RowList } from "../ui/RowList";

type Item = S["UnfiledItem"];
const key = (item: Item) => `${item.kind}:${item.id}`;

/** Files items under a project at once, with one Undo; the toast says how many and where. */
export function useFile() {
  const { tn } = useWords();
  const act = useAct();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const { personal } = useSides();
  return async (items: Item[], project: string) => {
    // A project just added is not in the list the picker saw yet, so it is looked for again.
    const found = projects.data?.find((p) => p.id === project) ?? (await api.projects()).find((p) => p.id === project);
    const where = found?.name ?? "";
    return act(
      () => api.fileUnfiled({ project, items: items.map((i) => ({ kind: i.kind, id: i.id, read_version: i.version })) }),
      (done) => ({
        // Filing on a side of work says it is now visible with that side's work; on Personal it just says where.
        message: found?.side ? (found.id === personal ? tn("unfiled.filed_in", items.length, { project: where }) : tn("unfiled.filed_side", items.length, { project: where })) : tn("unfiled.filed", items.length, { project: where }),
        undo: () => api.undo(done.changeset),
      }),
      undefined,
      // A second press while the first is still out, or just after it, files nothing twice. One that Undo brought back is another
      // version of itself, so a press right after the Undo files it.
      { once: `file:${items.map((i) => `${key(i)}@${i.version}`).join(",")}`, settle: true },
    );
  };
}

/** Where something can go at one press: Personal and each side of the person's work. */
export function useSideChoices(): { id: string; name: string }[] {
  const { t } = useWords();
  const { personal, sides } = useSides();
  return [...(personal ? [{ id: personal, name: t("nav.personal") }] : []), ...sides.map((s) => ({ id: s.project, name: s.name }))];
}

/** How many are shown before the rest are asked for, so the projects are never far below. */
const SHOWN = 5;
/** With more sides than this a row has the list of places alone, so its buttons never fill it. */
const MOST_BUTTONS = 4;

/** The places one item can go, as buttons (one press files it, with Undo), and one that opens the list of every project
 * (`FilePicker`). The one control for it wherever an item with no place is shown. */
export function FileButtons(props: { item: Item; open: boolean; onOpen: (open: boolean) => void }) {
  const { t } = useWords();
  const file = useFile();
  const places = useSideChoices();
  const { item } = props;
  return (
    <>
      {(places.length <= MOST_BUTTONS ? places : []).map((place) => (
        <Button key={place.id} size="sm" aria-label={t("unfiled.put_in", { place: place.name, text: item.text })} onClick={() => void file([item], place.id)}>
          {place.name}
        </Button>
      ))}
      <Button size="sm" variant="quiet" aria-expanded={props.open} aria-label={t("unfiled.project_for", { text: item.text })} onClick={() => props.onOpen(!props.open)}>
        {t("unfiled.file_under")}
      </Button>
    </>
  );
}

/** Every project one item can go under, as a list to choose from. */
export function FilePicker(props: { item: Item; onFiled: () => void }) {
  const { t } = useWords();
  const file = useFile();
  return (
    <ProjectPicker
      label={t("unfiled.project_for", { text: props.item.text })}
      value=""
      autoFocus
      onChange={(project) => {
        void file([props.item], project).then(props.onFiled);
      }}
    />
  );
}

export function Unfiled() {
  const { t, tn } = useWords();
  const unfiled = useQuery({ queryKey: ["unfiled"], queryFn: api.unfiled });
  const file = useFile();
  const places = useSideChoices();
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [filing, setFiling] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  const items = unfiled.data?.items ?? [];
  if (items.length === 0) return null;
  const chosen = items.filter((i) => picked.has(key(i)));
  const toggle = (item: Item) =>
    setPicked((now) => {
      const next = new Set(now);
      if (!next.delete(key(item))) next.add(key(item));
      return next;
    });
  return (
    <Panel title={t(places.length > 1 ? "unfiled.title.side" : "unfiled.title")} count={items.length} className="unfiled" flush>
      <div data-unfiled="">
        <p className="hint unfiled-why">{t("unfiled.why")}</p>
        {chosen.length > 0 && (
          <div className="bar" role="group" aria-label={t("unfiled.selected_label")}>
            <ProjectPicker
              id="unfiled-selected"
              label={tn("unfiled.file_selected", chosen.length)}
              value=""
              onChange={(project) => {
                void file(chosen, project).then(() => setPicked(new Set()));
              }}
            />
          </div>
        )}
        <RowList detail aria-label={t("unfiled.title")}>
          {(all ? items : items.slice(0, SHOWN)).map((item) => (
            <Row
              key={key(item)}
              lead={items.length > 1 ? <input type="checkbox" checked={picked.has(key(item))} onChange={() => toggle(item)} aria-label={t("unfiled.select", { text: item.text })} /> : undefined}
              title={<SafeText text={shortTitle(item.text)} />}
              meta={[t(`unfiled.kind.${item.kind}`), item.created_at ? t("unfiled.added_on", { when: whenText(item.created_at) }) : ""].filter(Boolean).join(" · ")}
              actions={<FileButtons item={item} open={filing === key(item)} onOpen={(open) => setFiling(open ? key(item) : null)} />}
            >
              {filing === key(item) && <FilePicker item={item} onFiled={() => setFiling(null)} />}
            </Row>
          ))}
        </RowList>
        {items.length > SHOWN && (
          <div className="unfiled-more"><MoreButton open={all} onPress={() => setAll(!all)}>
            {all ? t("unfiled.fewer") : t("unfiled.see_all", { n: items.length })}
          </MoreButton></div>
        )}
      </div>
    </Panel>
  );
}
