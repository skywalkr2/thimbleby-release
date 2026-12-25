import "@testing-library/jest-dom/vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { IconButton } from "./IconButton";

// The shared tooltip can be hovered onto (WCAG 2.2, 1.4.13; S-1668): the pointer moving from the control onto the tooltip keeps it,
// Escape closes it without moving the pointer or the cursor, and a key or the cursor leaving closes it at once.
function draw() {
  render(
    <>
      <IconButton icon="help" label="Projects" />
      <button type="button">Next</button>
    </>,
  );
  return screen.getByRole("button", { name: "Projects" });
}

// The icon-only button is the shared tooltip's main use: its label, shown on hover and on focus.
const tip = () => screen.queryByRole("tooltip");

test("the pointer moving from the control onto the tooltip keeps it, and leaving the tooltip lets it go", async () => {
  const user = userEvent.setup();
  const control = draw();
  // The pointer is moving on the page before it reaches the control, as a person's is.
  await user.hover(screen.getByRole("button", { name: "Next" }));
  await user.hover(control);
  await waitFor(() => expect(tip()).toBeInTheDocument());
  await user.unhover(control);
  // Crossing the gap: the tooltip is still there when the pointer arrives on it, and stays while it is there.
  expect(tip()).toBeInTheDocument();
  await user.hover(tip()!);
  await new Promise((done) => setTimeout(done, 450));
  expect(tip()).toBeInTheDocument();
  await user.unhover(tip()!);
  await waitFor(() => expect(tip()).toBeNull());
});

test("Escape closes the tooltip the pointer is on, without moving the cursor", async () => {
  const user = userEvent.setup();
  const control = draw();
  // The pointer is moving on the page before it reaches the control, as a person's is.
  await user.hover(screen.getByRole("button", { name: "Next" }));
  await user.hover(control);
  await waitFor(() => expect(tip()).toBeInTheDocument());
  await user.unhover(control);
  await user.hover(tip()!);
  const focused = document.activeElement;
  await user.keyboard("{Escape}");
  expect(tip()).toBeNull();
  expect(document.activeElement).toBe(focused);
});

test("a tooltip opened by the keyboard closes at once when the cursor moves on; nothing lingers", async () => {
  const user = userEvent.setup();
  draw();
  await user.tab();
  await waitFor(() => expect(tip()).toBeInTheDocument());
  await user.tab();
  expect(screen.getByRole("button", { name: "Next" })).toHaveFocus();
  expect(tip()).toBeNull();
});
