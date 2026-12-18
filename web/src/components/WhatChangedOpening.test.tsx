// What changed reads its list every time it opens, however fresh the cached one is, and chooses the newest change from that
// answer; a change that arrives after it waits behind "Show 1 new item" (design 7.13).
import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { ToastProvider } from "../lib/toasts";
import { WordingProvider } from "../lib/wording";
import { besidePane, fakeApi } from "../test-utils";
import { OwnRequestsProvider } from "./HandIn";
import { WhatChanged } from "./WhatChanged";

afterEach(() => vi.unstubAllGlobals());
beforeEach(() => besidePane({ room: true }));

function change(id: string, title: string): S["ChangeItem"] {
  return {
    id,
    version: 4,
    dismissed: false,
    stage_task: false,
    first_go: false,
    refused: false,
    state: "review",
    waiting: null,
    created_at: "2026-10-09T14:00:00Z",
    note: null,
    source: null,
    source_title: title,
    changeset: { id: `CS-${id}`, summary: "", status: "applied", reviewed: false, trust: "trusted", ops: [] },
  };
}

/** The app's own query defaults for a list: fresh for 30 seconds, so a second opening would not read it again without being asked to. */
function show(rows: () => S["ChangeItem"][]) {
  const calls = fakeApi({ "GET changes": rows, "GET stages/requests": () => [], "GET stages/records": () => [], "GET people": () => [] });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 30_000 } } });
  const view = () => (
    <WordingProvider overrides={{}} base={{ assistant: "Helper" }}>
      <QueryClientProvider client={client}>
        <ToastProvider seconds={0}>
          <OwnRequestsProvider>
            <WhatChanged />
          </OwnRequestsProvider>
        </ToastProvider>
      </QueryClientProvider>
    </WordingProvider>
  );
  return { calls, client, view };
}

const chosenId = () => document.querySelector("[aria-current]")?.getAttribute("data-choice");
const reads = (calls: { route: string }[]) => calls.filter((c) => c.route === "GET changes").length;

test("a cached list that was invalidated is not the opening's answer: the newest change in the response is chosen", async () => {
  let rows = [change("OLD", "Older note")];
  const { calls, client, view } = show(() => rows);
  client.setQueryData(["changes"], rows);
  await client.invalidateQueries({ queryKey: ["changes"], refetchType: "none" });
  rows = [change("NEW", "Newest note"), change("OLD", "Older note")];
  render(view());
  expect(await screen.findByRole("complementary", { name: "Newest note" })).toBeInTheDocument();
  expect(chosenId()).toBe("NEW");
  expect(screen.queryByRole("button", { name: "Show 1 new item" })).toBeNull();
  expect(reads(calls)).toBe(1);
});

test("a cached list still within its freshness window is read again on opening, and the newest change in the response is chosen", async () => {
  let rows = [change("OLD", "Older note")];
  const { calls, client, view } = show(() => rows);
  client.setQueryData(["changes"], rows);
  rows = [change("NEW", "Newest note"), change("OLD", "Older note")];
  render(view());
  expect(await screen.findByRole("complementary", { name: "Newest note" })).toBeInTheDocument();
  expect(chosenId()).toBe("NEW");
  expect(screen.queryByRole("button", { name: "Show 1 new item" })).toBeNull();
  expect(reads(calls)).toBe(1);
});

test("a change that arrives after the opening answer waits behind 'Show 1 new item' and the choice stays", async () => {
  let rows = [change("OLD", "Older note")];
  const { client, view } = show(() => rows);
  render(view());
  await screen.findByRole("complementary", { name: "Older note" });
  rows = [change("LATE", "Late note"), ...rows];
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["changes"] });
  });
  expect(await screen.findByRole("button", { name: "Show 1 new item" })).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("listitem", { name: "Late note" })).toBeNull());
  expect(chosenId()).toBe("OLD");
});
