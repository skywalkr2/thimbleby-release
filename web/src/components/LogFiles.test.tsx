import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { fakeApi, Refuse, renderApp } from "../test-utils";
import { LogFiles } from "./LogFiles";

const FOLDER = "/home/me/.local/state/thimbleby/logs";

test("the log files are a closed topic whose button asks the app to open the folder, and no path is shown (S-1262, S-1350)", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET desktop/logs": () => ({ available: true, folder: FOLDER }),
    "POST desktop/logs/open-folder": () => undefined,
  });
  renderApp(<LogFiles />);
  await user.click(await screen.findByText("Log files"));
  expect(screen.queryByText(new RegExp(FOLDER))).toBeNull();
  await user.click(screen.getByRole("button", { name: "Show the log files" }));
  await waitFor(() => expect(calls.map((c) => c.route)).toEqual(["GET desktop/logs", "POST desktop/logs/open-folder"]));
  await waitFor(() => expect(screen.getByRole("status")).toBeEmptyDOMElement()); // it opened, so nothing says it didn't (S-2880)
});

test("on a hosted install nothing is drawn", async () => {
  const calls = fakeApi({ "GET desktop/logs": () => ({ available: false, folder: "" }) });
  const { container } = renderApp(<LogFiles />);
  await waitFor(() => expect(calls.some((c) => c.route === "GET desktop/logs")).toBe(true));
  expect(container.querySelector("[data-log-files]")).toBeNull();
});

test("a computer that cannot open it says where to look by hand", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET desktop/logs": () => ({ available: true, folder: FOLDER }), "POST desktop/logs/open-folder": () => new Refuse(409, "no") });
  renderApp(<LogFiles />);
  await user.click(await screen.findByText("Log files"));
  await user.click(await screen.findByRole("button", { name: "Show the log files" }));
  expect(await screen.findByText(/Look for the folder/)).toBeInTheDocument();
});
