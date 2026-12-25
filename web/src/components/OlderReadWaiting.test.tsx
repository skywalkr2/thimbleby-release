import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import type { S } from "../lib/api";
import { fakeApi, renderApp } from "../test-utils";
import { OlderReadWaiting } from "./OlderReadWaiting";

const held = (id: string, why: string): S["WatchSourceView"] =>
  ({
    id,
    label: "Inbox",
    connector: "kind-a",
    connector_label: "A kind",
    enabled: true,
    every_minutes: 10,
    items: 1,
    last: null,
    failures: 0,
    problem: null,
    account: `${id}@example.com`,
    reading: { phase: "held", why, taken: 0 },
  }) as S["WatchSourceView"];

test("a card says why older mail waits and offers the restart; a page that says the restart once leaves it out of each card (S-1335)", () => {
  fakeApi({});
  const sources = [held("m1", "restart")];
  const { unmount } = renderApp(<OlderReadWaiting sources={sources} />);
  expect(screen.getByText(/Older mail is waiting for you to restart the app/)).toBeInTheDocument();
  unmount();
  renderApp(<OlderReadWaiting sources={sources} leaveRestart />);
  expect(screen.queryByText(/restart the app/)).toBeNull();
  expect(screen.queryByRole("button", { name: /Restart/ })).toBeNull();
});

test("leaving the restart out never hides another hold", () => {
  fakeApi({});
  renderApp(<OlderReadWaiting sources={[held("m1", "restart"), held("m2", "limit")]} leaveRestart />);
  expect(screen.getByText(/waiting because an AI spending limit is reached/)).toBeInTheDocument();
  expect(screen.queryByText(/restart the app/)).toBeNull();
});

const reading = (id: string): S["WatchSourceView"] =>
  ({
    ...held(id, "go"),
    reading: { phase: "reading", taken: 40, about: 400 },
    older_read: { kind: "reading", at: null, gave_up: false, taken: 40, tries: 0, about: 400 },
  }) as S["WatchSourceView"];

test("a source whose older mail is being read offers to stop it, which acts at once and has Undo (S-1545)", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "POST watch/m1/older-read/stop": () => ({ stopped: true, requests: 3 }),
    "POST watch/m1/older-read/stop/undo": () => ({ stopped: false, requests: 3 }),
  });
  renderApp(<OlderReadWaiting sources={[reading("m1")]} />);
  await user.click(screen.getByRole("button", { name: "Stop reading older mail from Inbox" }));
  expect(await screen.findByText(/Stopped reading older mail from Inbox/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.map((c) => c.route)).toContain("POST watch/m1/older-read/stop/undo"));
});

test("a source with no read of older mail going offers no stop", () => {
  fakeApi({});
  renderApp(<OlderReadWaiting sources={[held("m1", "limit")]} />);
  expect(screen.queryByRole("button", { name: /Stop reading older mail/ })).toBeNull();
});
