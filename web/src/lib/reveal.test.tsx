import "@testing-library/jest-dom/vitest";
import { render, screen } from "@testing-library/react";
import { useState } from "react";
import { vi } from "vitest";
import { onRevealNote, reveal, revealOrKeep, useReveal, type RevealNote, type RevealResult } from "./reveal";
import { setSideChoice, stored } from "./sides";

// A list that holds the row asked for opens it; a request made before the list had its rows is kept for a short while.

function Screen(props: { rows: string[] }) {
  const [open, setOpen] = useState("");
  useReveal("question", (id) => {
    if (!props.rows.includes(id)) return false;
    setOpen(id);
    return true;
  });
  return <p>{open ? `opened ${open}` : "nothing opened"}</p>;
}

afterEach(() => vi.useRealTimers());

test("a list that holds the row opens it when asked, and says so", () => {
  render(<Screen rows={["Q-1"]} />);
  expect(reveal("question", "Q-1")).toBe(true);
  expect(reveal("question", "Q-9")).toBe(false);
});

test("a request kept for a screen that mounts before its rows have loaded opens the row once they have", () => {
  expect(revealOrKeep("question", "Q-2")).toBe(false);
  const view = render(<Screen rows={[]} />);
  expect(screen.getByText("nothing opened")).toBeInTheDocument();
  view.rerender(<Screen rows={["Q-2"]} />);
  expect(screen.getByText("opened Q-2")).toBeInTheDocument();
});

test("a kept request that the rows never answer is dropped after a while, and does not open a row that arrives much later", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-10-26T09:00:00Z"));
  expect(revealOrKeep("question", "Q-3")).toBe(false);
  const view = render(<Screen rows={[]} />);
  vi.setSystemTime(new Date("2026-10-26T09:01:00Z"));
  view.rerender(<Screen rows={["Q-3"]} />);
  expect(screen.getByText("nothing opened")).toBeInTheDocument();
});

test("a hand-in's own row, which waits for the assistant's result, is still opened when the row arrives a minute later", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-10-26T09:00:00Z"));
  function Own(props: { rows: string[] }) {
    const [open, setOpen] = useState("");
    useReveal("request", (id) => {
      if (!props.rows.includes(id)) return false;
      setOpen(id);
      return true;
    });
    return <p>{open ? `opened ${open}` : "nothing opened"}</p>;
  }
  expect(revealOrKeep("request", "REQ-1")).toBe(false);
  const view = render(<Own rows={[]} />);
  vi.setSystemTime(new Date("2026-10-26T09:01:00Z"));
  view.rerender(<Own rows={["REQ-1"]} />);
  expect(screen.getByText("opened REQ-1")).toBeInTheDocument();
});

function Hiding(props: { answer: RevealResult }) {
  useReveal("question", () => props.answer);
  return <p>list</p>;
}

function notes(): { seen: RevealNote[]; off: () => void } {
  const seen: RevealNote[] = [];
  return { seen, off: onRevealNote((note) => seen.push(note)) };
}

test("a row hidden by the side filter offers that one side and never All", () => {
  setSideChoice("side-one");
  const { seen, off } = notes();
  render(<Hiding answer={{ hidden: "side-two", name: "Side Two" }} />);
  // The list holds the row, so the request is answered (the caller sends the person nowhere else), and the offer names the one side.
  expect(reveal("question", "Q-1")).toBe(true);
  off();
  expect(seen).toEqual([{ type: "question", id: "Q-1", hidden: { side: "side-two", name: "Side Two" } }]);
  // Nothing changed the person's pick: it is still the side they chose, and was never set to All.
  expect(stored()).toBe("side-one");
  setSideChoice("all");
});

test("a target that can't be opened stays closed and says why, naming nothing from it", () => {
  const { seen, off } = notes();
  render(<Hiding answer={{ closed: "forgotten" }} />);
  expect(reveal("question", "Q-2")).toBe(true);
  off();
  expect(seen).toEqual([{ type: "question", id: "Q-2", closed: "forgotten" }]);
  // The note carries the reason and the target's id only: no title, quote, name or text.
  expect(Object.keys(seen[0]).sort()).toEqual(["closed", "id", "type"]);
});
