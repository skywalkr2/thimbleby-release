import { vi } from "vitest";
import { screen } from "@testing-library/react";
import type { S } from "../lib/api";
import { besidePane, fakeApi, renderApp } from "../test-utils";
import { WhatChanged } from "./WhatChanged";

// The window is wide, so the newest change is chosen and its detail stands beside the list (design 7.13).
beforeEach(() => besidePane({ room: true }));
afterEach(() => vi.unstubAllGlobals());

function change(id: string, partial: boolean): S["ChangeItem"] {
  return {
    id,
    version: 4,
    dismissed: false,
    stage_task: false,
    first_go: false,
    refused: false,
    state: "done",
    views: ["unchecked"],
    waiting: null,
    created_at: "2026-10-09T14:00:00Z",
    note: null,
    source: "SRC-1",
    source_title: `Email ${id}`,
    changeset: {
      id: `CS-${id}`,
      summary: "",
      status: "applied",
      reviewed: false,
      trust: "untrusted",
      partial,
      ops: [
        {
          index: 0,
          op: "fact",
          status: "applied",
          reason: null,
          group: "op0",
          title: `Proof copies ship Nov 5 (${id})`,
          meta: { owners: [] },
          evidence: partial ? null : { quote: "proof copies will ship on November 5" },
          record: { kind: "fact", id: "FACT-1" },
          ask: null,
        },
      ],
    },
  } as S["ChangeItem"];
}

test("the list alone draws each row, and only the chosen change's details are asked for", async () => {
  const calls = fakeApi({
    "GET changes": () => [change("REQ-2", true), change("REQ-1", true)],
    "GET changes/REQ-2": () => change("REQ-2", false),
    "GET changes/REQ-1": () => change("REQ-1", false),
  });
  renderApp(<WhatChanged />);
  expect(await screen.findByRole("button", { name: "Show source" })).toBeInTheDocument();
  const asked = calls.filter((c) => /^GET changes\/REQ/.test(c.route)).map((c) => c.route);
  expect(asked).toEqual(["GET changes/REQ-2"]);
});

test("while the details are on their way the pane does not draw the items as if they had been read", async () => {
  let answer: (item: S["ChangeItem"]) => void = () => undefined;
  const later = new Promise<S["ChangeItem"]>((resolve) => (answer = resolve));
  fakeApi({ "GET changes": () => [change("REQ-1", true)], "GET changes/REQ-1": () => later });
  renderApp(<WhatChanged />);
  expect((await screen.findAllByText(/Proof copies ship Nov 5/)).length).toBeGreaterThan(0);
  expect(screen.queryByRole("button", { name: "Show source" })).toBeNull();
  answer(change("REQ-1", false));
  expect(await screen.findByRole("button", { name: "Show source" })).toBeInTheDocument();
});

test("a change that comes whole in the list is not asked for again", async () => {
  const calls = fakeApi({ "GET changes": () => [change("REQ-1", false)] });
  renderApp(<WhatChanged />);
  expect(await screen.findByRole("button", { name: "Show source" })).toBeInTheDocument();
  expect(calls.some((c) => c.route.startsWith("GET changes/"))).toBe(false);
});
