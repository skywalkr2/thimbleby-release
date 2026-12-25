// The cursor goes back to a list's row a frame after its detail closes. On a busy computer the person's next press is handled before that
// frame, so the frame is held here until after the press.
import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act } from "react";
import { afterEach, expect, test, vi } from "vitest";
import { RowMenu } from "../components/RowMenu";
import { useListChoice } from "./list-choice";

function List() {
  const choice = useListChoice({ keys: ["a"], beside: false });
  return (
    <>
      <input aria-label="Search" />
      <ul>
        <li {...choice.rowProps("a")} aria-label="The row">
          <RowMenu label="the row" actions={[{ id: "skip", label: "Skip it" }]} />
        </li>
      </ul>
      {choice.chosen && <button onClick={choice.close}>Close the detail</button>}
    </>
  );
}

afterEach(() => vi.restoreAllMocks());

/** Opens the row's detail and closes it, with the frame that follows held back; answers with what draws that frame. */
async function closedOnABusyPage(user: ReturnType<typeof userEvent.setup>): Promise<() => void> {
  render(<List />);
  await user.click(screen.getByRole("listitem", { name: "The row" }));
  const held: FrameRequestCallback[] = [];
  const frames = vi.spyOn(window, "requestAnimationFrame").mockImplementation((run) => held.push(run));
  await user.click(screen.getByRole("button", { name: "Close the detail" }));
  frames.mockRestore();
  return () => act(() => held.forEach((run) => run(performance.now())));
}

test("a menu opened before the frame after a detail closes stays open (S-2058)", async () => {
  const user = userEvent.setup();
  const draw = await closedOnABusyPage(user);
  await user.click(screen.getByRole("button", { name: /More actions for/ }));
  draw();
  expect(screen.getByRole("menuitem", { name: "Skip it" })).toBeInTheDocument();
});

test("a field the person went to before that frame keeps the cursor (S-2058)", async () => {
  const user = userEvent.setup();
  const draw = await closedOnABusyPage(user);
  await user.click(screen.getByRole("textbox", { name: "Search" }));
  draw();
  expect(screen.getByRole("textbox", { name: "Search" })).toHaveFocus();
});

test("with no press since, the row has the last word over what the closing drawer gave the cursor to", async () => {
  const user = userEvent.setup();
  const draw = await closedOnABusyPage(user);
  act(() => screen.getByRole("button", { name: /More actions for/ }).focus());
  draw();
  expect(screen.getByRole("listitem", { name: "The row" })).toHaveFocus();
});
