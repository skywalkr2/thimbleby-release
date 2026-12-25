import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BackLink } from "./BackLink";

// The way back is a real link (S-1391): a plain press goes back inside the app, a press that asks for another tab is the browser's.

test("with an address it is a link that goes back on a plain press and leaves a new-tab press to the browser", async () => {
  const user = userEvent.setup();
  const back = vi.fn();
  render(<BackLink label="People" name="Back to People" href="#records/people" onClick={back} />);
  const link = screen.getByRole("link", { name: "Back to People" });
  expect(link).toHaveAttribute("href", "#records/people");
  await user.click(link);
  expect(back).toHaveBeenCalledTimes(1);
  await user.keyboard("{Control>}");
  await user.click(link);
  await user.keyboard("{/Control}");
  expect(back).toHaveBeenCalledTimes(1);
});

test("without an address it is the quiet button it always was", async () => {
  const back = vi.fn();
  render(<BackLink label="Today" onClick={back} />);
  await userEvent.setup().click(screen.getByRole("button", { name: "Today" }));
  expect(back).toHaveBeenCalledTimes(1);
});
