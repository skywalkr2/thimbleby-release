// The free-space check a long run makes before it starts: the same one the gate makes (`tests/free_space.py`, `GATE_MIN_FREE_GB`).
import { spawnSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const NO_SPACE = 4;

/** Why a run can't start for want of free space, with how much to free, or null when there is room. A check that couldn't be made
 * holds nothing up: the run's own servers need the same command, and say what is wrong with it. */
export function lowSpace(what: string): string | null {
  const asked = spawnSync("uv", ["run", "python", "-m", "tests.free_space", what], { cwd: root, encoding: "utf8" });
  if (asked.status !== NO_SPACE) return null;
  const said = asked.stderr.split("\n");
  return said.slice(said.findIndex((line) => line.startsWith(what))).join("\n").trim();
}
