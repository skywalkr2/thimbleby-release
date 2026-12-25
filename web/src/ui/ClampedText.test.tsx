import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { ClampedText } from "./ClampedText";

const WHOLE = "Reconcile the supplier invoices against the delivery notes and the purchase orders for the autumn range";

afterEach(() => vi.restoreAllMocks());

/** A title drawn as the browser draws a cut one, `left` pixels from the window's left edge, in a window 1024 wide. */
function cutAt(left: number) {
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(100);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(50);
  vi.spyOn(document.documentElement, "clientWidth", "get").mockReturnValue(1024);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(left, 100, 200, 50));
}

test("a cut title's tip is given the room there is to the window's edge when the pointer or the cursor arrives, so it stays inside it (S-1985)", () => {
  cutAt(600);
  render(<ClampedText text={WHOLE} />);
  const tip = screen.getByRole("tooltip", { hidden: true });
  expect(tip.style.getPropertyValue("--tip-room")).toBe("");
  fireEvent.pointerEnter(tip.parentElement!);
  expect(tip.style.getPropertyValue("--tip-room")).toBe("408px");
  cutAt(100);
  fireEvent.focusIn(tip.parentElement!);
  expect(tip.style.getPropertyValue("--tip-room")).toBe("908px");
});

test("in a row, the row's own focus places the tip: the row is the keyboard's stop (S-1985)", () => {
  cutAt(600);
  render(
    <div data-row="" tabIndex={0} data-testid="row">
      <ClampedText text={WHOLE} />
    </div>,
  );
  fireEvent.focusIn(screen.getByTestId("row"));
  expect(screen.getByRole("tooltip", { hidden: true }).style.getPropertyValue("--tip-room")).toBe("408px");
});
