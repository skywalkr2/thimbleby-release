import { act } from "@testing-library/react";
import { useState } from "react";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { useReminderNotices } from "./ReminderLine";
import { renderApp } from "../test-utils";

// Work the assistant releases on its own keeps the person's hours (design 6.35): a line that is held is not in the queue at
// all, so there is nothing to notify about until it is released, and what is released is no reminder.

type Line = S["QueueLineView"];

function line(kind: Line["kind"], over: Partial<Line> = {}): Line {
  return { key: `${kind}:1`, group: "decide", kind, count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over };
}

const decision = line("decision", { key: "question:Q-1", text: "Which printer?", question: "Q-1" });

afterEach(() => {
  vi.unstubAllGlobals();
});

function lineSource(first: Line[]) {
  let set: (lines: Line[]) => void = () => undefined;
  function Host() {
    const [lines, setLines] = useState(first);
    set = setLines;
    useReminderNotices(lines);
    return null;
  }
  return { Host, show: (lines: Line[]) => act(() => set(lines)) };
}

function stubNotification() {
  const shown: string[] = [];
  class Fake {
    static permission: NotificationPermission = "granted";
    static requestPermission = vi.fn(async () => "granted" as NotificationPermission);
    constructor(title: string) {
      shown.push(title);
    }
  }
  vi.stubGlobal("Notification", Fake);
  return shown;
}

test("a held line is not in the queue, so nothing is shown for it, and released lines show no notification", () => {
  const shown = stubNotification();
  const source = lineSource([]);
  renderApp(<source.Host />);
  // Held: the queue holds nothing new while the hours are out.
  source.show([]);
  expect(shown).toEqual([]);
  // Released: the lines arrive together at the start of the hours; none of them is a reminder.
  source.show([decision, line("go", { key: "go:REQ-1" })]);
  expect(shown).toEqual([]);
});

test("a reminder the person set still notifies at its own time", () => {
  const shown = stubNotification();
  const source = lineSource([]);
  renderApp(<source.Host />);
  source.show([line("reminder", { key: "reminder:ACT-1", group: "risk", text: "Call the printer", late: false })]);
  expect(shown).toEqual(["Call the printer · due now"]);
});
