import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test } from "vitest";
import { api } from "./api";
import { useAct } from "./act";
import { fakeApi, Refuse, renderApp } from "../test-utils";

afterEach(cleanup);

// A stand-in for any press that can leave a note behind: it acts, and its toast offers an Undo that takes the change back.
function Press() {
  const act = useAct();
  return (
    <button onClick={() => void act(() => Promise.resolve({ changeset: "CS-1" }), (done) => ({ message: "Dropped.", undo: () => api.undo(done.changeset) }))}>Press</button>
  );
}

async function undone(report: unknown, routes: Record<string, () => unknown> = {}) {
  const user = userEvent.setup();
  const calls = fakeApi({ "POST changesets/CS-1/undo": () => report, ...routes });
  renderApp(<Press />);
  await user.click(screen.getByRole("button", { name: "Press" }));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
  return { user, calls };
}

test("an Undo that left a note already sent says so and offers nothing to withdraw", async () => {
  await undone({ restored: [0], skipped: [], kept: [{ act: "ACT-1", state: "sent" }] });
  expect(await screen.findByText("Undone. The note about it was already sent, so it stays sent.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Withdraw it" })).toBeNull();
});

test("an Undo that left details changed since, or a sorting rule it couldn't put back, says so", async () => {
  await undone({ restored: [0], skipped: [], kept: [], left: [{ kind: "action", id: "ACT-1", field: "owners" }], rules_left: true });
  expect(await screen.findByText("Undone. 1 thing was changed or used since, so it stays as it is now. A sorting rule couldn't be put back. Look at your sorting rules in Settings.")).toBeInTheDocument();
});

test("an Undo that left a note that may have gone out says it may have gone out", async () => {
  await undone({ restored: [0], skipped: [], kept: [{ act: "ACT-1", state: "unsure" }] });
  expect(await screen.findByText("Undone. The note about it may already have gone out.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Withdraw it" })).toBeNull();
});

test("an Undo that left an approved note that can still go says so and offers Withdraw it, which says Withdrawn only when the server withdrew it", async () => {
  const { user, calls } = await undone(
    { restored: [0], skipped: [], kept: [{ act: "ACT-1", state: "can_go" }] },
    { "POST acts/ACT-1/withdraw": () => ({ id: "ACT-1", status: "withdrawn", changeset: "CS-2" }) },
  );
  expect(await screen.findByText("Undone. The note about it is approved and not sent yet, so it can still go out.")).toBeInTheDocument();
  expect(screen.queryByText("Withdrawn. The note will not go out.")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Withdraw it" }));
  expect(await screen.findByText("Withdrawn. The note will not go out.")).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST acts/ACT-1/withdraw")).toHaveLength(1);
});

test("an Undo that kept nothing says only Undone", async () => {
  await undone({ restored: [0], skipped: [], kept: [] });
  expect(await screen.findByText("Undone.")).toBeInTheDocument();
});

test("Withdraw it refused because the note went reads the note again and says it was already sent, never the server's words", async () => {
  const { user, calls } = await undone(
    { restored: [0], skipped: [], kept: [{ act: "ACT-1", state: "can_go" }] },
    { "POST acts/ACT-1/withdraw": () => new Refuse(409, "act.withdraw: status is sent"), "GET acts/ACT-1": () => ({ id: "ACT-1", status: "sent" }) },
  );
  await user.click(await screen.findByRole("button", { name: "Withdraw it" }));
  expect(await screen.findByText("It was already sent, so it can't be withdrawn.")).toBeInTheDocument();
  expect(screen.queryByText(/Withdrawn/)).toBeNull();
  expect(screen.queryByText(/act\.withdraw/)).toBeNull();
  expect(calls.some((c) => c.route === "GET acts/ACT-1")).toBe(true);
});

test("Withdraw it refused while the note is being sent or its delivery is unsure says it may already have gone out", async () => {
  const { user } = await undone(
    { restored: [0], skipped: [], kept: [{ act: "ACT-1", state: "can_go" }] },
    { "POST acts/ACT-1/withdraw": () => new Refuse(409, "status is uncertain"), "GET acts/ACT-1": () => ({ id: "ACT-1", status: "uncertain" }) },
  );
  await user.click(await screen.findByRole("button", { name: "Withdraw it" }));
  expect(await screen.findByText("It may already have gone out, so it can't be withdrawn.")).toBeInTheDocument();
  expect(screen.queryByText(/Withdrawn/)).toBeNull();
});
