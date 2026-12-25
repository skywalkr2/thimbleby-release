import { describe, expect, it } from "vitest";
import { pieces, pressed, runText, type Run } from "./pick-words";

describe("picking words out of a text", () => {
  it("offers each word without what stands around it, and keeps the marks inside one", () => {
    const words = pieces('The code: "Blue-Kettle", then (guest/hunter2!) or a@example.com.').map((p) => p.text);
    expect(words).toEqual(["The", "code", "Blue-Kettle", "then", "guest", "hunter2!", "or", "a@example.com"]);
  });

  it("gives several words as one, exactly as they stand in the text", () => {
    const text = "The wifi password is blue river  stone.";
    let run: Run | null = null;
    for (const word of [4, 6]) run = pressed(run, 0, word);
    expect(runText(text, run!)).toBe("blue river  stone");
    expect(runText("user/pass word", { at: 0, from: 0, to: 1 })).toBe("user/pass");
  });

  it("lets a word at either end go, and starts again from one in the middle or in another text", () => {
    const run = { at: 0, from: 2, to: 5 };
    expect(pressed(run, 0, 2)).toEqual({ at: 0, from: 3, to: 5 });
    expect(pressed(run, 0, 5)).toEqual({ at: 0, from: 2, to: 4 });
    expect(pressed(run, 0, 3)).toEqual({ at: 0, from: 3, to: 3 });
    expect(pressed(run, 1, 0)).toEqual({ at: 1, from: 0, to: 0 });
    expect(pressed({ at: 0, from: 2, to: 2 }, 0, 2)).toBeNull();
  });
});
