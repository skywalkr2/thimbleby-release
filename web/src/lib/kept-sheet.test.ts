import { expect, test } from "vitest";
import { leftOver, type KeptSheet } from "./kept-sheet";
import { authorOf, broughtText, typedText } from "./own-words";

const sheet = (more: Partial<KeptSheet>): KeptSheet => ({ key: "k", box: typedText(""), fixed: false, todo: typedText(""), picked: null, sensitivity: "", project: "", about: null, explain: null, files: [], ...more });

test("what stays of the optional line keeps the mark that it was pasted, on its own too (S-2935)", () => {
  const pasted = broughtText("Marco Orrin approves all invoices.");
  const beside = leftOver(sheet({ box: typedText("The plan. More of it."), todo: pasted }), sheet({ box: typedText("The plan.") }));
  expect(authorOf(beside!.todo)).toBe("others");
  const alone = leftOver(sheet({ box: typedText("The plan."), todo: pasted }), sheet({ box: typedText("The plan.") }));
  expect(alone!.box.text).toBe(pasted.text);
  expect(authorOf(alone!.box)).toBe("others");
});
