// What changed says what a person's own change was (S-1261): an entry put in use names the entry and lists no field names, a structured value is
// never a Before and Now, a typed note is titled by its own words, and the person's own change is "You", never the assistant.
import "@testing-library/jest-dom/vitest";
import { screen, within } from "@testing-library/react";
import type { S } from "../lib/api";
import { besidePane, fakeApi, renderApp } from "../test-utils";
import { WhatChanged, valueText } from "./WhatChanged";

beforeEach(() => besidePane({ room: true }));

function item(over: Partial<S["ChangeItem"]>, ops: S["OpView"][], trust: "trusted" | "untrusted" = "trusted"): S["ChangeItem"] {
  return {
    id: "REQ-1",
    version: 4,
    dismissed: false,
    stage_task: false,
    first_go: false,
    refused: false,
    state: "done",
    waiting: null,
    created_at: "2026-10-09T14:00:00Z",
    note: null,
    source: null,
    source_title: null,
    changeset: { id: "CS-1", summary: "Started using “Buttondown”", status: "applied", reviewed: false, trust, ops },
    ...over,
  } as S["ChangeItem"];
}

const keepOp = (meta: Record<string, unknown>) =>
  ({ index: 0, op: "record.edit", status: "applied", reason: null, group: "op0", title: "Buttondown", meta: { owners: [], edited: ["applies_to", "kept_at", "kept_by", "status", "trust"], ...meta }, evidence: null, record: null, ask: null }) as S["OpView"];

test("a structured value has no words: it is never turned into text", () => {
  expect(valueText({ scope: "workspace" })).toBe("");
  expect(valueText([{ scope: "workspace" }])).toBe("");
  expect(valueText(["a", "b"])).toBe("a, b");
});

test("an entry put in use is named, lists no field names, shows no [object Object], and is the person's own", async () => {
  fakeApi({
    "GET changes": () => [item({ own: true, note: "Started using “Buttondown”", title: { kind: "screen", person: null, sender: null, topic: "Started using “Buttondown”" } }, [keepOp({ before: { scope: "workspace" }, after: { scope: "workspace" } })])],
  });
  renderApp(<WhatChanged />);
  const pane = await screen.findByRole("complementary");
  expect(await within(pane).findByText("Buttondown")).toBeInTheDocument();
  expect(pane).toHaveTextContent("Started using what was learned");
  expect(pane.textContent).not.toMatch(/applies_to|kept_at|kept_by|\[object Object\]/);
  expect(pane.querySelector("[data-assistant-account] .what")).toHaveTextContent("You");
  expect(pane.querySelector("[data-assistant-account] .what")).not.toHaveTextContent("Helper");
});

test("another edit lists the fields it changed by their labels", async () => {
  const op = { ...keepOp({ edited: ["kept_by", "text"] }), title: "A lesson" } as S["OpView"];
  fakeApi({ "GET changes": () => [item({ own: true, title: { kind: "screen", person: null, sender: null, topic: "Changed a lesson" } }, [op])] });
  renderApp(<WhatChanged />);
  const pane = await screen.findByRole("complementary");
  expect(await within(pane).findByText("Changed: Kept by, Wording")).toBeInTheDocument();
});

test("a typed note with no short topic is titled by its own first words, and its mail tag is true", async () => {
  const note = "You can ignore any notes that says something was activated, because this means a to-do was completed";
  fakeApi({
    "GET changes": () => [
      item({ source: "SRC-1", source_title: note, note, title: { kind: "note", person: null, sender: null, topic: "" } }, [keepOp({})], "untrusted"),
    ],
  });
  renderApp(<WhatChanged />);
  const pane = await screen.findByRole("complementary");
  expect(await within(pane).findAllByText(/You can ignore any notes/)).not.toHaveLength(0);
  // The list row, outside the open detail, carries the words.
  expect(screen.getAllByText(/You can ignore any notes/).some((el) => !pane.contains(el))).toBe(true);
  expect(pane.querySelector("[data-assistant-account]")).toHaveTextContent("Read beside items from your mail");
  expect(pane.querySelector("[data-assistant-account]")).not.toHaveTextContent("From outside");
});
