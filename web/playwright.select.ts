// Which web servers a browser-test run needs. A run that names projects (`--project`, or PW_PROJECTS as a comma list)
// starts only the servers those projects reach, with the ones their dependencies reach. One that names only spec files
// starts the servers of the projects that run them. The whole suite starts every server at once, about 13 GB of memory,
// so it runs only when asked for by name (PW_WHOLE=1).
export type Selectable = { name: string; dependencies?: string[]; use?: { baseURL?: string }; testMatch?: unknown };
export type Grouped<T> = { group: number; server: T };

// The projects named on the command line (`--project a`, `--project=a`, `-p a`, wildcards allowed) or in PW_PROJECTS.
export function namedProjects(argv: string[], env: Record<string, string | undefined> = {}): string[] {
  const names: string[] = [];
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--project" || a === "-p") {
      for (let j = i + 1; j < argv.length && !argv[j].startsWith("-"); j++) names.push(argv[j]);
    } else if (a.startsWith("--project=")) names.push(a.slice("--project=".length));
  }
  if (!names.length && env.PW_PROJECTS) names.push(...env.PW_PROJECTS.split(",").map((s) => s.trim()).filter(Boolean));
  return names;
}

// Playwright's options that take a value, so the value is never read as a spec file.
const TAKES_VALUE = new Set(["-c", "--config", "-g", "--grep", "-gv", "--grep-invert", "-j", "--workers", "--reporter", "--retries",
  "--timeout", "--global-timeout", "--max-failures", "--output", "--repeat-each", "--shard", "--trace", "--tsconfig", "-u", "--project", "-p"]);

// The projects that run the spec files named on the command line (`playwright test layout.spec.ts`), empty when none is.
export function projectsOfSpecs(argv: string[], projects: Selectable[], specs: string[]): string[] {
  const start = argv.indexOf("test");
  if (start < 0) return [];
  const named: string[] = [];
  for (let i = start + 1; i < argv.length; i++) {
    if (TAKES_VALUE.has(argv[i])) i++;
    else if (!argv[i].startsWith("-")) named.push(argv[i].replace(/:\d+(:\d+)?$/, ""));
  }
  const files = specs.filter((s) => named.some((n) => `e2e/${s}`.includes(n.replace(/^.*e2e\//, "e2e/"))));
  return projects.filter((p) => p.testMatch instanceof RegExp && files.some((f) => (p.testMatch as RegExp).test(f))).map((p) => p.name);
}

// Whether this process is a run of the tests that will start (a worker of one, or a listing, is not).
export const startsRun = (argv: string[]) => argv[2] === "test" && !argv.includes("--list");

// Why a run that would start every server is refused; null when it may start.
export function wholeRefused(argv: string[], env: Record<string, string | undefined>, named: string[]): string | null {
  if (named.length || env.PW_WHOLE === "1" || !startsRun(argv)) return null;
  return "This would start every demo server at once (about 13 GB of memory). Name what to run: --project=<name>, or a spec file. For the whole suite, set PW_WHOLE=1.";
}

const matches = (pattern: string, name: string) =>
  new RegExp(`^${pattern.split("*").map((s) => s.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*")}$`, "i").test(name);

// The project names a run covers: those named, and (always) every project they depend on.
export function selectedProjects(projects: Selectable[], named: string[]): Selectable[] {
  const chosen = new Map<string, Selectable>();
  const add = (p: Selectable) => {
    if (chosen.has(p.name)) return;
    chosen.set(p.name, p);
    for (const d of p.dependencies ?? []) {
      const dep = projects.find((q) => q.name === d);
      if (dep) add(dep);
    }
  };
  projects.filter((p) => named.some((n) => matches(n, p.name))).forEach(add);
  return [...chosen.values()];
}

// The servers to start: all of them when no project is named, else those whose group is the port of a chosen project.
export function selectServers<T>(servers: Grouped<T>[], projects: Selectable[], named: string[]): T[] {
  if (!named.length) return servers.map((s) => s.server);
  const ports = new Set(
    selectedProjects(projects, named).map((p) => Number(new URL(p.use?.baseURL ?? "http://127.0.0.1:0/").port)),
  );
  return servers.filter((s) => ports.has(s.group)).map((s) => s.server);
}
