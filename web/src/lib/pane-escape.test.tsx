import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { usePaneEscape } from "./pane-escape";

function Screen(props: { close: () => void; children?: React.ReactNode; open?: boolean }) {
  usePaneEscape(props.open ?? true, "[data-pane]", props.close);
  return (
    <div>
      <h1 tabIndex={-1}>Screen</h1>
      <input aria-label="Outside field" />
      <form>
        <button type="button">In a form</button>
      </form>
      {props.children}
      <aside data-pane="">
        <textarea aria-label="Inside field" />
      </aside>
    </div>
  );
}

afterEach(cleanup);

test("Escape with the cursor on the screen closes the pane and leaves the cursor where it was", async () => {
  const user = userEvent.setup();
  const close = vi.fn();
  render(<Screen close={close} />);
  screen.getByRole("heading").focus();
  await user.keyboard("{Escape}");
  expect(close).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("heading")).toHaveFocus();
});

test("Escape in a field outside the pane, in a form, or inside the pane is left to them", async () => {
  const user = userEvent.setup();
  const close = vi.fn();
  render(<Screen close={close} />);
  await user.click(screen.getByLabelText("Outside field"));
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: "In a form" }));
  await user.keyboard("{Escape}");
  await user.click(screen.getByLabelText("Inside field"));
  await user.keyboard("{Escape}");
  expect(close).not.toHaveBeenCalled();
});

test("an open menu, dialog, tooltip or list, or a control that took the key, gets the press first", async () => {
  const user = userEvent.setup();
  for (const role of ["menu", "dialog", "tooltip", "listbox"]) {
    const close = vi.fn();
    const { unmount } = render(
      <Screen close={close}>
        <div role={role}>open</div>
      </Screen>,
    );
    screen.getByRole("heading").focus();
    await user.keyboard("{Escape}");
    expect(close, role).not.toHaveBeenCalled();
    unmount();
  }
  const close = vi.fn();
  render(
    <Screen close={close}>
      <button type="button" onKeyDown={(e) => e.preventDefault()}>
        Takes it
      </button>
    </Screen>,
  );
  screen.getByRole("button", { name: "Takes it" }).focus();
  await user.keyboard("{Escape}");
  expect(close).not.toHaveBeenCalled();
});

test("an open disclosure, a fold or a show-more toggle, has no use for the key: Escape still closes the pane", async () => {
  const user = userEvent.setup();
  const close = vi.fn();
  render(
    <Screen close={close}>
      <button type="button" aria-expanded="true" aria-controls="more">
        Show less
      </button>
      <div id="more">More</div>
    </Screen>,
  );
  screen.getByRole("heading").focus();
  await user.keyboard("{Escape}");
  expect(close).toHaveBeenCalledTimes(1);
});

test("a control holding a popup open, an open combobox and a tip that shows get the press first; a tip that is hidden does not", async () => {
  const user = userEvent.setup();
  const held = [
    <button key="a" type="button" aria-haspopup="menu" aria-expanded="true">
      Menu
    </button>,
    <input key="b" role="combobox" aria-expanded="true" aria-label="Pick" />,
    <span key="c" role="tooltip">
      Tip
    </span>,
  ];
  for (const layer of held) {
    const close = vi.fn();
    const { unmount } = render(<Screen close={close}>{layer}</Screen>);
    screen.getByRole("heading").focus();
    await user.keyboard("{Escape}");
    expect(close, layer.key as string).not.toHaveBeenCalled();
    unmount();
  }
  const close = vi.fn();
  render(
    <Screen close={close}>
      <span role="tooltip" style={{ display: "none" }}>
        Tip
      </span>
      <button type="button" aria-haspopup="menu" aria-expanded="false">
        Closed menu
      </button>
    </Screen>,
  );
  screen.getByRole("heading").focus();
  await user.keyboard("{Escape}");
  expect(close).toHaveBeenCalledTimes(1);
});

test("with no pane open the key is not listened to", async () => {
  const user = userEvent.setup();
  const close = vi.fn();
  render(<Screen close={close} open={false} />);
  screen.getByRole("heading").focus();
  await user.keyboard("{Escape}");
  expect(close).not.toHaveBeenCalled();
});
