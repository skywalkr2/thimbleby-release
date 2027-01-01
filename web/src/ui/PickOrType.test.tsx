import "@testing-library/jest-dom/vitest";
import { useState } from "react";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderApp } from "../test-utils";
import { FormField } from "./FormField";
import { PickOrType } from "./PickOrType";

// A box that offers what is already used and still takes something new: one control for every form that asks for such a thing.

function Form(props: { choices: string[]; onSend?: () => void; onEscape?: () => void }) {
  const [value, setValue] = useState("");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        props.onSend?.();
      }}
      onKeyDown={(e) => e.key === "Escape" && props.onEscape?.()}
    >
      <FormField id="role" label="Role">
        <PickOrType id="role" value={value} onChange={setValue} choices={props.choices} />
      </FormField>
      <output aria-label="kept">{value}</output>
      <button type="submit">Send</button>
    </form>
  );
}

const names = () => screen.getAllByRole("option").map((o) => o.textContent);

test("its arrow opens what is already used, picking one fills the box, and the cursor is back in it", async () => {
  const user = userEvent.setup();
  renderApp(<Form choices={["Binder", "Printer"]} />);
  const box = screen.getByRole("combobox", { name: "Role" });
  expect(box).toHaveAttribute("aria-expanded", "false");
  await user.click(box.parentElement!.querySelector("button")!);
  expect(names()).toEqual(["Binder", "Printer"]);
  expect(screen.getByRole("listbox", { name: "Role" })).toBeInTheDocument();
  expect(screen.getByText(/^2 to pick from/)).toHaveAttribute("role", "status");
  await user.click(screen.getByRole("option", { name: "Printer" }));
  expect(screen.getByLabelText("kept")).toHaveTextContent("Printer");
  expect(box).toHaveFocus();
  await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
});

test("the keyboard alone opens it, goes through it, picks and closes, and Escape closes the list before it reaches the form", async () => {
  const user = userEvent.setup();
  const onSend = vi.fn();
  const onEscape = vi.fn();
  renderApp(<Form choices={["Binder", "Printer"]} onSend={onSend} onEscape={onEscape} />);
  await user.tab();
  const box = screen.getByRole("combobox", { name: "Role" });
  expect(box).toHaveFocus();
  await user.keyboard("{ArrowDown}");
  const pointed = () => document.getElementById(box.getAttribute("aria-activedescendant")!)?.textContent;
  expect(pointed()).toBe("Binder");
  await user.keyboard("{ArrowDown}");
  expect(pointed()).toBe("Printer");
  await user.keyboard("{Escape}");
  expect(box).toHaveAttribute("aria-expanded", "false");
  expect(onEscape).not.toHaveBeenCalled();
  await user.keyboard("{ArrowDown}{ArrowDown}{Enter}");
  expect(screen.getByLabelText("kept")).toHaveTextContent("Printer");
  expect(onSend).not.toHaveBeenCalled();
  // The next stop is the form's own button, not the arrow.
  await user.tab();
  expect(screen.getByRole("button", { name: "Send" })).toHaveFocus();
});

test("typing keeps the choices that hold what is typed, and a new one stands as typed with Enter going to the form", async () => {
  const user = userEvent.setup();
  const onSend = vi.fn();
  renderApp(<Form choices={["Binder", "Café manager", "Printer"]} onSend={onSend} />);
  const box = screen.getByRole("combobox", { name: "Role" });
  await user.type(box, "cafe");
  expect(names()).toEqual(["Café manager"]);
  await user.type(box, " hand");
  expect(box).toHaveAttribute("aria-expanded", "false");
  await user.keyboard("{Enter}");
  expect(screen.getByLabelText("kept")).toHaveTextContent("cafe hand");
  expect(onSend).toHaveBeenCalledTimes(1);
});

test("with nothing used yet it is a plain box with no arrow, and keeps the cursor when choices come", async () => {
  const user = userEvent.setup();
  function Later() {
    const [come, setCome] = useState(false);
    return (
      <>
        <Form choices={come ? ["Binder"] : []} />
        <i data-testid="come" onMouseEnter={() => setCome(true)} />
      </>
    );
  }
  renderApp(<Later />);
  const box = screen.getByRole("textbox", { name: "Role" });
  expect(box.parentElement!.querySelector("button")).toBeNull();
  await user.type(box, "Bin");
  await user.hover(screen.getByTestId("come"));
  expect(await screen.findByRole("combobox", { name: "Role" })).toHaveFocus();
});

test("a scroll that ended before the press leaves the list open, and one that moves the box away closes it", async () => {
  const user = userEvent.setup();
  renderApp(<Form choices={["Binder", "Printer"]} />);
  const box = screen.getByRole("combobox", { name: "Role" });
  await user.click(box);
  fireEvent.scroll(box.closest("form")!);
  expect(names()).toEqual(["Binder", "Printer"]);
  vi.spyOn(box, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 120, 200, 40));
  fireEvent.scroll(box.closest("form")!);
  await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
});
