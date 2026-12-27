// Turns the styles' width queries into the page's own mark of its width (`data-below`, src/lib/widths.ts), so a layout changes at the same
// width in every browser, whether or not its scroll bar takes room. The mark adds nothing to a rule's weight, so rules win and lose
// as they are written. A width that is not in the shared list stops the build.
import type { AtRule, Container, Plugin } from "postcss";
import { WIDTHS } from "./src/lib/widths";

/** The room kept for the scroll bar itself is decided before the page's width is known: that one rule stays the browser's. */
const BROWSERS_OWN = "(min-width: 768px)";
const PART = /^\((min|max)-width:\s*([\d.]+)px\)$/;

function marksOf(params: string): string[] | null {
  if (!/width/.test(params) || params === BROWSERS_OWN) return null;
  return params.split(/\s+and\s+/).map((part) => {
    const found = PART.exec(part.trim());
    const width = found ? (found[1] === "min" ? Math.ceil(Number(found[2])) : Math.floor(Number(found[2])) + 1) : NaN;
    if (!found || !WIDTHS.includes(width)) throw new Error(`"@media ${params}" names a width that src/lib/widths.ts does not list`);
    const root = found[1] === "max" ? `:root[data-below~="${width}"]` : `:root:not([data-below~="${width}"])`;
    return `:where(${root}, ${root} *)`;
  });
}

/** The mark goes on the thing the rule styles, before a pseudo-element, which must stay last. */
export function marked(selector: string, marks: string[]): string {
  const at = selector.search(/::[\w-]+(\([^()]*\))?(:[\w-]+)*$/);
  return at < 0 ? selector + marks.join("") : selector.slice(0, at) + marks.join("") + selector.slice(at);
}

export function clientWidth(): Plugin {
  return {
    postcssPlugin: "client-width",
    AtRule: {
      media(rule: AtRule) {
        const marks = marksOf(rule.params);
        if (!marks) return;
        rule.walkRules((inner) => {
          const around = inner.parent as Container & { name?: string };
          if (around.type === "atrule" && /keyframes$/.test(around.name ?? "")) return;
          inner.selectors = inner.selectors.map((s) => marked(s, marks));
        });
        if (rule.nodes) rule.replaceWith(rule.nodes);
      },
    },
  };
}
