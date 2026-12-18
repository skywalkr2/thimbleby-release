import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BeforeNow } from "./BeforeNow";
import { renderApp } from "../test-utils";

test("a short value reads as Before and Now, each in full, with no marks", () => {
  renderApp(<BeforeNow before="Designer" now="Editor" />);
  const before = screen.getByRole("heading", { name: "Before" }).parentElement as HTMLElement;
  const now = screen.getByRole("heading", { name: "Now" }).parentElement as HTMLElement;
  expect(before).toHaveTextContent("Designer");
  expect(now).toHaveTextContent("Editor");
  expect(document.querySelector("del, ins")).toBeNull();
});

test("a value of several lines marks what changed in words and folds the lines that did not, opened by one control", async () => {
  const user = userEvent.setup();
  const before = ["Intro", "Keep one", "Keep two", "Keep three", "Price: 40", "Outro"].join("\n");
  const now = ["Intro", "Keep one", "Keep two", "Keep three", "Price: 45", "Outro"].join("\n");
  renderApp(<BeforeNow before={before} now={now} />);
  const sideNow = screen.getByRole("heading", { name: "Now" }).parentElement as HTMLElement;
  const sideBefore = screen.getByRole("heading", { name: "Before" }).parentElement as HTMLElement;
  expect(within(sideBefore).getByText(/removed:/).closest("del")).toHaveTextContent("Price: 40");
  expect(within(sideNow).getByText(/added:/).closest("ins")).toHaveTextContent("Price: 45");
  // Four unchanged lines come first, so they are one fold; the two sides have one control between them.
  expect(screen.getAllByRole("button", { name: "Show 4 unchanged lines" })).toHaveLength(1);
  expect(within(sideNow).queryByText(/Keep two/)).toBeNull();
  expect(sideBefore).toHaveTextContent("4 unchanged lines");
  await user.click(screen.getByRole("button", { name: "Show 4 unchanged lines" }));
  expect(within(sideNow).getByText(/Keep two/)).toBeInTheDocument();
  expect(within(sideBefore).getByText(/Keep two/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Hide 4 unchanged lines" }));
  expect(within(sideNow).queryByText(/Keep two/)).toBeNull();
});

test("a value that held nothing before says Nothing", () => {
  renderApp(<BeforeNow before="" now="Editor" />);
  expect(screen.getByText("Nothing")).toBeInTheDocument();
});
