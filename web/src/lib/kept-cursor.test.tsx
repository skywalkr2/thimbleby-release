// The cursor stays on a list when the row that has it goes (lib/kept-cursor).
import "@testing-library/jest-dom/vitest";
import { act, render, screen, waitFor } from "@testing-library/react";
import { useRef } from "react";
import { useKeptCursor } from "./kept-cursor";

function List(props: { keys: string[] }) {
  const region = useRef<HTMLElement>(null);
  useKeptCursor(region, () => document.getElementById("title"));
  return (
    <>
      <button>Elsewhere</button>
      <section ref={region}>
        <h1 id="title" tabIndex={-1}>The list</h1>
        <ul>
          {props.keys.map((key) => (
            <li key={key} data-cursor-row={key} tabIndex={-1} aria-label={key}>
              <button>Do {key}</button>
            </li>
          ))}
        </ul>
      </section>
    </>
  );
}
const row = (key: string) => screen.getByRole("listitem", { name: key });
const press = (key: string) => act(() => screen.getByRole("button", { name: `Do ${key}` }).focus());

test("the next row takes the cursor of a row that goes, else the one before it, else the heading", async () => {
  const { rerender } = render(<List keys={["a", "b", "c"]} />);
  press("b");
  rerender(<List keys={["a", "c"]} />);
  await waitFor(() => expect(row("c")).toHaveFocus());
  rerender(<List keys={["a"]} />);
  await waitFor(() => expect(row("a")).toHaveFocus());
  rerender(<List keys={[]} />);
  await waitFor(() => expect(screen.getByRole("heading")).toHaveFocus());
});

test("the cursor is never taken from where the person put it, nor brought back once they left the row for nothing", async () => {
  const { rerender } = render(<List keys={["a", "b", "c"]} />);
  press("b");
  act(() => screen.getByRole("button", { name: "Elsewhere" }).focus());
  rerender(<List keys={["a", "c"]} />);
  await act(async () => undefined);
  expect(screen.getByRole("button", { name: "Elsewhere" })).toHaveFocus();
  press("a");
  await act(async () => (document.activeElement as HTMLElement).blur());
  rerender(<List keys={["c"]} />);
  await act(async () => undefined);
  expect(document.body).toHaveFocus();
});
