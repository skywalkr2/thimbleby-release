// Why the assistant filed an item under a project when words or the sender's mail domain did it (design 6.32), said in
// words, and the one step that moves it to the other side as the person: an edit of the item's own project with Undo,
// which the server records as a correction like any other change of a field the assistant set.
import { useId } from "react";
import { api, type S } from "../lib/api";
import { useAct } from "../lib/act";
import type { useOpenedVersion } from "../lib/opened-version";
import { useSideOf, useSides } from "../lib/sides";
import { useWords } from "../lib/wording";
import { Button } from "../ui/Button";
import { Select } from "../ui/Select";
type T = (key: string, vars?: Record<string, string | number>) => string;
type Filed = S["FiledView"];
type Opened = ReturnType<typeof useOpenedVersion>;

/** "Filed under <project>: it names <word>", or "it's from <domain>" when the sender's domain, or the source it was read
 * from, placed it. A side is a group, not a project, so an item filed on one reads "Filed in <side>, not in a project". */
export function filedWords(filed: Filed, t: T): string {
  if (filed.by === "judgment") return t("filed.by_judgment", { side: filed.side_name ?? filed.project_name });
  if (filed.by === "message") return t("filed.by_message", { project: filed.project_name, word: filed.word ?? "" });
  if (filed.by === "thread") return t("filed.thread", { side: filed.side_name ?? filed.project_name });
  const from = filed.by === "sender" || filed.by === "domain" || filed.by === "source";
  if (filed.side_name) {
    const vars = { side: filed.side_name, word: filed.word ?? "" };
    return from ? t("filed.from_side", vars) : t("filed.names_side", vars);
  }
  const vars = { project: filed.project_name, word: filed.word ?? "" };
  return from ? t("filed.from", vars) : t("filed.names", vars);
}

/** The sides an item can move to: a side to pick when there are several, none to pick from when there is one (it moves in a
 * single step, to `move_to`) or none. */
export function movesToPick(filed: Filed): S["FiledMove"][] {
  if (filed.by === "judgment" || filed.by === "message") return [];
  return (filed.move_options ?? []).length > 1 ? (filed.move_options ?? []) : [];
}

/** Moves an item to the top project of another side (the one it can move to, or the one named); the toast says so and has Undo. */
export function useMoveFiled() {
  const act = useAct();
  const { t, tn } = useWords();
  const { personal } = useSides();
  return (kind: string, id: string, filed: Filed, side?: S["FiledMove"]) => {
    const to = side?.project ?? filed.move_to;
    if (!to) return Promise.resolve(undefined);
    const name = side?.name ?? filed.move_to_name ?? "";
    return act(
      () => api.editRecord({ kind, id, fields: { [filed.field]: filed.field === "projects" ? [to] : to }, read_version: filed.version }),
      (done) => ({
        // Moving to a side of work says what that changes, as every other way of moving something does.
        message: to === personal ? t("filed.moved", { project: name }) : tn("filing.moved", 1, { side: name }),
        undo: () => api.undo(done.changeset),
      }),
    );
  };
}

/** One way out of "Wrong side?": the side to move to, and whether the item's message or thread goes with it. */
export type WrongChoice = { key: string; label: string; side: S["FiledMove"]; all: boolean };

/** What "Wrong side?" offers on an item the assistant filed by its own judgment: a choice for each other side, and one
 * for moving the rest of its message or thread there with it. None for an item filed by a rule. */
export function wrongSideChoices(filed: Filed, tn: (key: string, n: number, vars?: Record<string, string | number>) => string, t: T): WrongChoice[] {
  if (filed.by !== "judgment" && filed.by !== "message") return [];
  const together = filed.same_message ?? 0;
  return (filed.move_options ?? []).flatMap((side) => [
    { key: side.project, label: t("filed.wrong_to", { side: side.name }), side, all: false },
    ...(together > 0 ? [{ key: `${side.project}:all`, label: tn("filed.wrong_all", together + 1, { side: side.name }), side, all: true }] : []),
  ]);
}

/** Says an item is on the wrong side: it moves (with its message or thread when chosen), the toast says so and has Undo,
 * and says what was learned. */
export function useWrongSide() {
  const act = useAct();
  const { t, tn } = useWords();
  const { personal } = useSides();
  return (kind: string, id: string, filed: { version: number }, choice: WrongChoice) =>
    act(
      () => api.filingWrongSide({ kind: kind as S["FilingWrongSide"]["kind"], id, side: choice.side.project, read_version: filed.version, with_message: choice.all }),
      (done) => ({
        message: [
          choice.side.project === personal && done.count === 1 ? t("filed.moved", { project: choice.side.name }) : tn("filing.moved", done.count, { side: choice.side.name }),
          done.lesson ? t("filed.wrong_learned", { side: choice.side.name }) : "",
        ]
          .filter(Boolean)
          .join(" "),
        undo: () => api.undo(done.changeset),
      }),
    );
}

/** Takes the project an item's message seems to be about: it moves there, the toast says so and has Undo, and the sender's next
 * message about it is filed there without asking. */
export function useTakeSuggested() {
  const act = useAct();
  const { t } = useWords();
  return (kind: string, id: string, filed: Filed) => {
    const to = filed.suggested;
    if (!to) return Promise.resolve(undefined);
    return act(
      () => api.filingWrongSide({ kind: kind as S["FilingWrongSide"]["kind"], id, side: to.side, project: to.project, read_version: filed.version, with_message: false }),
      (done) => ({ message: t("filed.moved", { project: to.name }), undo: () => api.undo(done.changeset) }),
    );
  };
}

/** Puts an item on another side or project as the person picked it from the list of all places (a to-do's "Side or project"). One the
 * assistant filed by its own judgment that goes to another side is the same correction "Wrong side?" makes, with what it teaches;
 * anything else is the person's own edit of the item's place. The toast says where it went and has Undo. */
export function usePlaceItem() {
  const act = useAct();
  const { t, tn } = useWords();
  const { personal } = useSides();
  const sideOf = useSideOf();
  const wrongSide = useWrongSide();
  return (item: { kind: string; id: string; project: string | null }, opened: Opened, filed: Filed | null, to: { id: string; name: string }) => {
    const side = sideOf(to.id);
    const wrong = filed && side && side !== sideOf(item.project) ? wrongSideChoices(filed, tn, t).find((c) => c.side.project === side && !c.all) : undefined;
    if (wrong && side === to.id) return wrongSide(item.kind, item.id, { version: opened.version }, wrong);
    const onto = sideOf(to.id) === to.id && to.id !== personal;
    return act(
      () =>
        wrong
          ? api.filingWrongSide({ kind: item.kind as S["FilingWrongSide"]["kind"], id: item.id, side: wrong.side.project, project: to.id, read_version: opened.version, with_message: false })
          : api.editRecord({ kind: item.kind, id: item.id, fields: { project: to.id }, read_version: opened.version }),
      (done) => ({ message: onto ? tn("filing.moved", 1, { side: to.name }) : t("filed.moved", { project: to.name }), undo: () => api.undo(done.changeset) }),
      undefined,
      { once: `place:${item.id}:${to.id}`, changed: opened.changed },
    );
  };
}

/** The line on an item's page: why it is where it is, and the button that moves it to the other side. `placed` is for an item whose
 * own "Side or project" row changes its place: the lists of the other sides are there, and only the one-step moves stay here. */
export function FiledLine(props: { kind: string; id: string; filed: Filed; placed?: boolean }) {
  const { t, tn } = useWords();
  const { personal } = useSides();
  const move = useMoveFiled();
  const { filed } = props;
  const options = props.placed ? [] : movesToPick(filed);
  const wrongSide = useWrongSide();
  const takeSuggested = useTakeSuggested();
  const wrong = props.placed ? [] : wrongSideChoices(filed, tn, t);
  const pick = useId();
  const wrongPick = useId();
  return (
    <p className="filed-line" data-filed-by={filed.by}>
      <span>{filedWords(filed, t)}</span>
      {filed.move_to && (
        <>
          {" "}
          <Button size="sm" onClick={() => void move(props.kind, props.id, filed)}>
            {t("filed.move", { project: filed.move_to_name ?? "" })}
          </Button>
          {filed.move_to !== personal && <span className="hint"> {tn("filing.visible", 1, { side: filed.move_to_name ?? "" })}</span>}
        </>
      )}
      {wrong.length > 0 && (
        <>
          {" "}
          {/* Filed by the assistant's own judgment: a list of the other sides, which moves the item (and its message) as soon as one is chosen. */}
          <label className="sr" htmlFor={wrongPick}>
            {t("filed.wrong_side")}
          </label>
          <Select
            id={wrongPick}
            className="small"
            value=""
            onChange={(e) => {
              const choice = wrong.find((c) => c.key === e.target.value);
              if (choice) void wrongSide(props.kind, props.id, filed, choice);
            }}
          >
            <option value="">{t("filed.wrong_side")}</option>
            {wrong.map((c) => (
              <option key={c.key} value={c.key}>
                {c.label}
              </option>
            ))}
          </Select>
        </>
      )}
      {options.length > 0 && (
        <>
          {" "}
          {/* Several other sides: a list to pick one from, which moves the item as soon as one is chosen. */}
          <label className="sr" htmlFor={pick}>
            {t("filed.move_choose")}
          </label>
          <Select
            id={pick}
            className="small"
            value=""
            onChange={(e) => {
              const side = options.find((o) => o.project === e.target.value);
              if (side) void move(props.kind, props.id, filed, side);
            }}
          >
            <option value="">{t("filed.move_choose")}</option>
            {options.map((o) => (
              <option key={o.project} value={o.project}>
                {o.name}
              </option>
            ))}
          </Select>
          <span className="hint"> {t("filed.move_hint")}</span>
        </>
      )}
      {filed.suggested && (
        <>
          {" "}
          {/* Its message seems to be about a project on another side: said, and taken there in one step. */}
          <span>{t("filed.seems_about", { project: filed.suggested.name })}</span>{" "}
          <Button size="sm" onClick={() => void takeSuggested(props.kind, props.id, filed)}>
            {t("filed.move", { project: filed.suggested.name })}
          </Button>
        </>
      )}
    </p>
  );
}
