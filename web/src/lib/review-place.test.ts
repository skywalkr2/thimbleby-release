import { recallPlace, rememberPlace } from "./review-place";

const order = ["a", "b", "c", "d", "e"];

test("the item last seen is the one a review opens at, kept in the tab's session", () => {
  rememberPlace("review:1", "c", order);
  expect(recallPlace(["review:1"], order)).toBe("c");
  expect(JSON.parse(window.sessionStorage.getItem("thimbleby.review.place") ?? "{}")["review:1"].item).toBe("c");
});

test("an item that is gone falls back to its nearest neighbour, the next one first, and then to the one before", () => {
  rememberPlace("review:1", "c", order);
  expect(recallPlace(["review:1"], ["a", "b", "d", "e"])).toBe("d");
  expect(recallPlace(["review:1"], ["a", "b"])).toBe("b");
  expect(recallPlace(["review:1"], ["x"])).toBeUndefined();
});

test("a review that replaces another opens where the one it replaces was", () => {
  rememberPlace("review:1", "d", order);
  expect(recallPlace(["review:2", "review:1"], order)).toBe("d");
});
