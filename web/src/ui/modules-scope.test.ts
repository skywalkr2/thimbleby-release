import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

// A CSS module scopes its class names, but not an element selector: `th:first-child { width: 30% }` in one module reaches
// every table cell of that kind in the app. So every selector in a module names a class (or is marked `:global` on purpose).
function modules(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return modules(path);
    return name.endsWith(".module.css") ? [path] : [];
  });
}

/** The selectors of a rule, split at the commas that are not inside brackets or parentheses. */
function splitSelectors(head: string): string[] {
  const out: string[] = [];
  let depth = 0;
  let current = "";
  for (const ch of head) {
    if (ch === "(" || ch === "[") depth += 1;
    if (ch === ")" || ch === "]") depth -= 1;
    if (ch === "," && depth === 0) {
      out.push(current.trim());
      current = "";
    } else current += ch;
  }
  out.push(current.trim());
  return out;
}

test("no selector in a CSS module reaches an element of another part of the app", () => {
  const unscoped: string[] = [];
  for (const file of modules("src")) {
    const css = readFileSync(file, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    for (const match of css.matchAll(/([^{}]+)\{/g)) {
      const head = match[1].trim();
      if (head.startsWith("@") || /^(from|to|\d+%)(\s*,\s*(from|to|\d+%))*$/.test(head)) continue;
      for (const selector of splitSelectors(head)) {
        if (selector && !/[.#]|:global/.test(selector)) unscoped.push(`${file}: ${selector}`);
      }
    }
  }
  expect(unscoped).toEqual([]);
});

/** Every source file that imports a CSS module, tests left out. */
function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
  });
}

// A class a module doesn't define is `undefined` at run time and says nothing: the element is drawn with no look at all.
test("every class a component takes from a CSS module is defined there (S-1460)", () => {
  const missing: string[] = [];
  let checked = 0;
  for (const file of sources("src")) {
    const text = readFileSync(file, "utf8").replace(/\/\*[\s\S]*?\*\/|^\s*\/\/.*$/gm, "");
    for (const [, name, from] of text.matchAll(/import (\w+) from "(\.[^"]+\.module\.css)"/g)) {
      const css = readFileSync(join(file, "..", from), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
      const defined = new Set([...css.matchAll(/\.(-?[A-Za-z_][\w-]*)/g)].map((m) => m[1]));
      for (const [, dotted, quoted] of text.matchAll(new RegExp(`\\b${name}(?:\\.(\\w+)|\\["([\\w-]+)"\\])`, "g"))) {
        checked += 1;
        if (!defined.has(dotted ?? quoted)) missing.push(`${file}: ${name}.${dotted ?? quoted}`);
      }
    }
  }
  expect(checked).toBeGreaterThan(500);
  expect([...new Set(missing)]).toEqual([]);
});

test("every focus ring drawn as a shadow has an outline a contrast theme draws in its place (S-1432)", () => {
  const missing: string[] = [];
  for (const file of [...modules("src"), "src/styles.css", "src/theme/tokens.css"]) {
    const css = readFileSync(file, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    for (const [, head, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      // A bar that marks the chosen row is no focus ring: the row's own rule draws that.
      if (!/focus/.test(head) || !/box-shadow:(?!\s*(none|var\(--row-selected-bar\);))/.test(body)) continue;
      if (!/outline:(?!\s*none)/.test(body)) missing.push(`${file}: ${head.trim()}`);
    }
  }
  expect(missing).toEqual([]);
});
