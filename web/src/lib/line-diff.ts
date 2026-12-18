// A line-by-line comparison of two texts, for showing what a value was and what it is: the lines both share, and the lines only
// the old or only the new text has. Plain longest-common-subsequence; the texts are a value's words, a few dozen lines at most.

export type LineStep = { kind: "same" | "del" | "add"; line: string };

/** The steps from `before` to `after`, in reading order. */
export function diffLines(before: readonly string[], after: readonly string[]): LineStep[] {
  const n = before.length;
  const m = after.length;
  // lcs[i][j]: how many lines the tails before[i..] and after[j..] share.
  const lcs: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      lcs[i][j] = before[i] === after[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
    }
  }
  const out: LineStep[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (before[i] === after[j]) {
      out.push({ kind: "same", line: before[i] });
      i++;
      j++;
    } else if (lcs[i + 1][j] >= lcs[i][j + 1]) {
      out.push({ kind: "del", line: before[i++] });
    } else {
      out.push({ kind: "add", line: after[j++] });
    }
  }
  while (i < n) out.push({ kind: "del", line: before[i++] });
  while (j < m) out.push({ kind: "add", line: after[j++] });
  return out;
}

/** A changed line, or a run of unchanged lines (folded when it is at least `fold` lines long). */
export type Piece = { kind: "del" | "add"; line: string } | { kind: "same"; lines: string[]; fold: boolean };

/** Groups the steps: a run of unchanged lines folds when it is long, so a value changed in one place reads as its change and
 * not as the whole text. */
export function pieces(steps: readonly LineStep[], fold = 3): Piece[] {
  const out: Piece[] = [];
  let run: string[] = [];
  const flush = () => {
    if (run.length) out.push({ kind: "same", lines: run, fold: run.length >= fold });
    run = [];
  };
  for (const step of steps) {
    if (step.kind === "same") run.push(step.line);
    else {
      flush();
      out.push({ kind: step.kind, line: step.line });
    }
  }
  flush();
  return out;
}
