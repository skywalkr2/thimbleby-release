import "@testing-library/jest-dom/vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { renderApp } from "../test-utils";
import { AgentBilling } from "./AgentBilling";

it("asks as a list to pick from, says an unanswered agent counts as money, and gives back the choice", async () => {
  const onChange = vi.fn();
  renderApp(<AgentBilling id="b" value={null} onChange={onChange} />);
  const list = screen.getByRole("combobox", { name: /subscription or a pay-per-use key/i });
  expect(list.tagName).toBe("BUTTON");
  expect(screen.getByText(/counts this agent's runs as money/i)).toBeInTheDocument();
  await userEvent.click(list);
  await userEvent.click(screen.getByRole("option", { name: /pay-per-use key: each run is charged/i }));
  expect(onChange).toHaveBeenCalledWith(false);
  await userEvent.click(list);
  await userEvent.click(screen.getByRole("option", { name: /^A subscription/i }));
  expect(onChange).toHaveBeenLastCalledWith(true);
});

it("shows the answer given and says what it means", () => {
  renderApp(<AgentBilling id="b" value={true} onChange={() => {}} />);
  expect(screen.getByRole("combobox")).toHaveTextContent(/A subscription/);
  expect(screen.getByText(/never count toward your spending limits/i)).toBeInTheDocument();
});
