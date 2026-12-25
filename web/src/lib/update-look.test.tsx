import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { fakeApi, renderApp } from "../test-utils";
import type { S } from "./api";
import { UPDATE_LOOKED, useUpdateLooked } from "./update-look";

// Check for a new version, in the app's menu, always answers in the window: the version found, the newest already, or why
// the look failed.

const openToday = vi.fn();
function Page() {
  useUpdateLooked(openToday);
  return null;
}

const looked = async (detail: "ended" | "failed") => {
  await act(async () => {
    window.dispatchEvent(new CustomEvent(UPDATE_LOOKED, { detail }));
  });
};

const cases: [Partial<S["UpdateLook"]>, string][] = [
  [{ state: "found", version: "0.2.0" }, "Thimbleby 0.2.0 is ready. Update and restart is on Today."],
  [{ state: "newest" }, "You have the newest version, 0.1.0. Looked just now."],
  [{ state: "no_installer", version: "0.2.0" }, "0.2.0 is out, but there is no installer for this computer yet."],
  [{ state: "unsigned", version: "0.2.0" }, "0.2.0 is listed, but it couldn't be confirmed as genuine, so it isn't offered."],
  [{ state: "no_feed" }, "This copy of Thimbleby doesn't know where to look for new versions."],
  [{ state: "failed", reason: "offline" }, "Couldn't look for a new version: this computer isn't connected to the internet."],
  [{ state: "failed", reason: "certificate" }, "Couldn't look for a new version: this computer doesn't trust the release site's security certificate."],
  [{ state: "failed", reason: "other" }, "Couldn't look for a new version: the release site didn't answer as expected. Try again later."],
];

test.each(cases)("a look that ended is answered in words: %o", async (look, said) => {
  openToday.mockClear();
  fakeApi({ "GET update/look": () => ({ running: "0.1.0", at: "2026-12-20T09:00:00Z", version: null, reason: null, ...look }) });
  renderApp(<Page />);
  await looked("ended");
  expect(await screen.findByText(said)).toBeInTheDocument();
  await waitFor(() => expect(openToday).toHaveBeenCalledTimes(look.state === "found" ? 1 : 0));
});

test("a look that couldn't be made, or whose answer doesn't come, says so too", async () => {
  fakeApi({ "GET update/look": () => ({ running: "0.1.0", at: null, state: null, version: null, reason: null }) });
  renderApp(<Page />);
  await looked("failed");
  expect(await screen.findByText(/^Couldn't look for a new version: the release site didn't answer/)).toBeInTheDocument();
});
