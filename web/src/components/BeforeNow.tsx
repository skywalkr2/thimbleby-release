// What a value was and what it is now (design 7.3), as readable text: Before and Now side by side where they fit and stacked where
// they don't. A value of several lines shows the lines that changed, marked in words and in a line through or under them (never
// by colour alone), and folds the runs of unchanged lines behind one "Show N unchanged lines" that opens them in both.
import { useMemo, useState } from "react";
import { diffLines, pieces, type Piece } from "../lib/line-diff";
import { useWords } from "../lib/wording";

/** A value as the lines it is read in. */
function linesOf(text: string): string[] {
  return text === "" ? [] : text.split("\n");
}

export function BeforeNow(props: { before: string; now: string }) {
  const { t, tn } = useWords();
  const before = linesOf(props.before);
  const now = linesOf(props.now);
  const plain = before.length <= 1 && now.length <= 1;
  const parts = useMemo(() => (plain ? [] : pieces(diffLines(before, now))), [props.before, props.now]); // eslint-disable-line react-hooks/exhaustive-deps
  const [opened, setOpened] = useState<ReadonlySet<number>>(new Set());
  const open = (at: number, on: boolean) =>
    setOpened((was) => {
      const next = new Set(was);
      if (on) next.add(at);
      else next.delete(at);
      return next;
    });
  const side = (which: "before" | "now") => {
    const own = which === "before" ? "del" : "add";
    return (
      <div className="bn-side" data-side={which}>
        <h4 className="bn-label">{t(`beforenow.${which}`)}</h4>
        <div className="bn-text">
          {plain ? (
            (which === "before" ? props.before : props.now) || <span className="hint">{t("beforenow.nothing")}</span>
          ) : (
            parts.map((piece: Piece, at) => {
              if (piece.kind === "same") {
                if (piece.fold && !opened.has(at)) {
                  return which === "now" ? (
                    <button key={at} type="button" className="bn-fold" data-fold="" aria-expanded="false" onClick={() => open(at, true)}>
                      {tn("beforenow.unchanged", piece.lines.length)}
                    </button>
                  ) : (
                    <span key={at} className="bn-fold hint" aria-hidden="true">
                      {tn("beforenow.folded", piece.lines.length)}
                    </span>
                  );
                }
                return (
                  <div key={at} className="bn-line" data-unchanged="">
                    {piece.lines.join("\n")}
                    {piece.fold && which === "now" && (
                      <button type="button" className="bn-fold" aria-expanded="true" onClick={() => open(at, false)}>
                        {tn("beforenow.hide", piece.lines.length)}
                      </button>
                    )}
                  </div>
                );
              }
              if (piece.kind !== own) return null;
              const Mark = piece.kind === "del" ? "del" : "ins";
              return (
                <div key={at} className="bn-line" data-changed={piece.kind}>
                  <Mark>
                    <span className="sr">{t(`beforenow.${piece.kind === "del" ? "removed" : "added"}`)}: </span>
                    {piece.line}
                  </Mark>
                </div>
              );
            })
          )}
        </div>
      </div>
    );
  };
  return (
    <div className="before-now" data-before-now="">
      {side("before")}
      {side("now")}
    </div>
  );
}
