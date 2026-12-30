import "@testing-library/jest-dom/vitest";
import { cleanup, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderApp } from "../test-utils";
import { MoreButton, RailFolds, RailPanel, useOpenPanel } from "./RailPanel";

// A panel of Today's rail that is one line at every width: its name and what is in it, or what is wrong, and the rest in place.

afterEach(() => {
  cleanup();
  document.documentElement.removeAttribute("data-narrow");
});

test("a folded panel is one line at every width, says what is in it, and a press opens and closes it in place", async () => {
  const user = userEvent.setup();
  for (const narrow of [false, true]) {
    document.documentElement.toggleAttribute("data-narrow", narrow);
    renderApp(
      <RailPanel id="notes" title="Notes" folded summary="2 today" footer={<a href="#all">All notes</a>}>
        <p>First note</p>
      </RailPanel>,
    );
    const line = screen.getByRole("button", { name: "Notes 2 today" });
    expect(screen.getByRole("region", { name: "Notes" })).toBeInTheDocument();
    expect(line).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("First note")).toBeNull();
    await user.click(line);
    expect(line).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("First note")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "All notes" })).toBeInTheDocument();
    await user.click(line);
    expect(screen.queryByText("First note")).toBeNull();
    cleanup();
  }
});

test("what is wrong is said on the folded line in place of what is in it", () => {
  renderApp(
    <RailPanel id="notes" title="Notes" folded summary="2 today" problem="Couldn't read the shelf">
      <p>First note</p>
    </RailPanel>,
  );
  expect(screen.getByRole("button", { name: "Notes · Couldn't read the shelf" })).toHaveAttribute("aria-expanded", "false");
});

test("a panel that isn't folded is open, and folds on the phone alone", () => {
  const panel = (
    <RailPanel id="day" title="Today's plan" short="Plan" summary="nothing today">
      <p>First thing</p>
    </RailPanel>
  );
  renderApp(panel);
  expect(screen.getByRole("heading", { name: "Today's plan" })).toBeInTheDocument();
  expect(screen.getByText("First thing")).toBeInTheDocument();
  cleanup();
  document.documentElement.setAttribute("data-narrow", "");
  renderApp(panel);
  expect(screen.getByRole("button", { name: "Plan · nothing today" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText("First thing")).toBeNull();
});

test("something that points to a folded panel opens it, and never closes one that is open", async () => {
  const user = userEvent.setup();
  function Point() {
    const open = useOpenPanel();
    return (
      <button type="button" onClick={() => open("notes")}>
        2 new
      </button>
    );
  }
  renderApp(
    <RailFolds>
      <Point />
      <RailPanel id="notes" title="Notes" folded>
        <p>First note</p>
      </RailPanel>
    </RailFolds>,
  );
  await user.click(screen.getByRole("button", { name: "2 new" }));
  expect(screen.getByText("First note")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "2 new" }));
  expect(screen.getByText("First note")).toBeInTheDocument();
});

test("the words that open the rest of a card's lines say whether they are open", async () => {
  const press = vi.fn();
  renderApp(
    <MoreButton open={false} onPress={press}>
      Show 3 more
    </MoreButton>,
  );
  const more = screen.getByRole("button", { name: "Show 3 more" });
  expect(more).toHaveAttribute("aria-expanded", "false");
  await userEvent.setup().click(more);
  expect(press).toHaveBeenCalledTimes(1);
});
