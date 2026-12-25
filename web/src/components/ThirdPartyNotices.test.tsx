import "@testing-library/jest-dom/vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { fakeApi, Refuse, renderApp } from "../test-utils";
import { ThirdPartyNotices } from "./ThirdPartyNotices";

describe("third-party notices", () => {
  it("opens from Settings and shows the notices as plain text, read only when asked for", async () => {
    const text = "Third-party notices for Thimbleby\n\n--- fastapi (MIT) ---\n<b>not markup</b>";
    const calls = fakeApi({ "GET notices": () => ({ text }) });
    renderApp(<ThirdPartyNotices />);
    expect(calls.filter((c) => c.route === "GET notices")).toHaveLength(0);
    await userEvent.click(screen.getByRole("button", { name: "Third-party notices" }));
    const shown = await screen.findByText(/--- fastapi \(MIT\) ---/);
    expect(shown.textContent).toContain("<b>not markup</b>");
    expect(screen.getByRole("dialog", { name: "Third-party notices" })).toBeInTheDocument();
  });

  it("says so when the notices can't be read", async () => {
    fakeApi({ "GET notices": () => new Refuse(500, "no") });
    renderApp(<ThirdPartyNotices />);
    await userEvent.click(screen.getByRole("button", { name: "Third-party notices" }));
    expect(await screen.findByText("The notices couldn't be shown. Try again in a moment.")).toBeInTheDocument();
  });
});
