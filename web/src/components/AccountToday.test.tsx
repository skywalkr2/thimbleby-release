import "@testing-library/jest-dom/vitest";
import { screen } from "@testing-library/react";
import type { S } from "../lib/api";
import * as connections from "../lib/connections";
import { fakeApi, renderApp } from "../test-utils";
import { AccountTodayRows } from "./AccountToday";

vi.mock("../lib/connections", async (original) => {
  const real = await original<typeof connections>();
  return { ...real, accountStates: vi.fn(real.accountStates) };
});

test("many connections not being read are worked out once for the page, not once for each line", async () => {
  const sources = Array.from(
    { length: 60 },
    (_, n) => ({ id: `folder-${n}`, label: `Folder ${n}`, connector: "folder", account: "", reads: ["mail"], enabled: true, account_state: null, last: { outcome: "failed", error_kind: "not_found" }, read_at: "2026-07-01T08:00:00Z" }) as unknown as S["WatchSourceView"],
  );
  const accounts = connections.accountStates(sources);
  vi.mocked(connections.accountStates).mockClear();
  fakeApi({ "GET sign-ins": () => [], "GET watch/account-health": () => sources });
  renderApp(
    <ul>
      <AccountTodayRows accounts={accounts} everySide={false} onOpenConnections={() => undefined} />
    </ul>,
  );
  expect(await screen.findByText(/^Folder 59's mail isn't being read/)).toBeInTheDocument();
  expect(document.querySelectorAll("[data-account-line]")).toHaveLength(60);
  // Before the read answers and after it: twice for the page, never once for each of its lines.
  expect(vi.mocked(connections.accountStates).mock.calls.length).toBeLessThanOrEqual(4);
});
