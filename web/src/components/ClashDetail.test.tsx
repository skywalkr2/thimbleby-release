import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { QueueLine } from "../lib/today";
import { dayValue, fakeApi, renderApp } from "../test-utils";
import { ClashDetail } from "./ClashDetail";

// A clash is about one date of each entry: one that repeats is moved on that date alone or on all of them, and the panel says which.

afterEach(() => vi.unstubAllGlobals());

const WAS = "2026-12-29T10:00:00+00:00";
const line = {
  key: "clash:a:b:2026-12-29",
  group: "risk",
  kind: "clash",
  state: "overlap",
  minutes: 15,
  due: "2026-12-29",
  text: "Stand-up",
  entry: "EVT-1",
  occurrence: WAS,
  starts: WAS,
  ends: "2026-12-29T10:30:00+00:00",
  other: "Review",
  other_event_page: "SNAP-1@x",
  other_starts: "2026-12-29T10:15:00+00:00",
  other_ends: "2026-12-29T11:00:00+00:00",
} as unknown as QueueLine;

test("an entry that repeats is moved from the clash on that date alone, or on every date from that one", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET record?kind=event&id=EVT-1": () => ({ kind: "event", id: "EVT-1", version: 5, fields: { id: "EVT-1", title: "Stand-up", start: "2026-12-20T10:00:00+00:00", end: "2026-12-20T10:30:00+00:00", repeat: { every: "day" } }, long_text: [] }),
    "GET acts/options?record=EVT-1": () => ({ record: "EVT-1", kind: "event", acting: false, can_act: false, actions: [], answers: [], event_actions: [], event_own: true }),
    "POST events/EVT-1/move": () => ({ changeset: "CS-2", refused: null }),
  });
  renderApp(<ClashDetail line={line} />);
  await user.click(await screen.findByRole("button", { name: "Move this date…" }));
  expect(screen.getByRole("button", { name: "Move every date…" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Move to another time…" })).toBeNull();
  const form = (await screen.findByLabelText("Starts")).closest("form")!;
  expect(dayValue(within(form).getByLabelText("Starts"))).toBe("2026-12-29");
  await user.click(within(form).getByRole("button", { name: "Move it" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST events/EVT-1/move")).toHaveLength(1));
  expect(calls.find((c) => c.route === "POST events/EVT-1/move")!.body).toMatchObject({ read_version: 5, occurrence: WAS });
});
