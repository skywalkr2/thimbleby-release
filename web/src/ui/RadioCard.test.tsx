import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RadioCard } from "./RadioCard";

test("a tag and a title are two words apart, so a card never reads as one run-together word", () => {
  render(<RadioCard name="kind" value="a" title="Service A" tag="Recommended" description="Pay as you go." onChange={() => undefined} />);
  expect(screen.getByRole("radio").closest("label")?.textContent).toBe("Recommended Service A Pay as you go.");
});

test("details sit folded under the card, outside the radio's name, and opening them never chooses the card", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  render(<RadioCard name="kind" value="a" title="Service A" description="Pay as you go." details="Goes to example.com." detailsLabel="Details" onChange={onChange} />);
  const radio = screen.getByRole("radio");
  expect(radio.closest("label")).not.toHaveTextContent("Goes to");
  expect(radio).toHaveAccessibleName("Service A Pay as you go.");
  const folded = document.querySelector("[data-radio-details]") as HTMLDetailsElement;
  expect(folded.open).toBe(false);
  await user.click(screen.getByText("Details"));
  expect(folded.open).toBe(true);
  expect(onChange).not.toHaveBeenCalled();
});
