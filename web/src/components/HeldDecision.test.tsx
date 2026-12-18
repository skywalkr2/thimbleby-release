import { vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { actFixture } from "../lib/acts-fixtures";
import type { S } from "../lib/api";
import { useOutgoing } from "../lib/acts";
import { besidePane, fakeApi, Refuse, renderApp } from "../test-utils";
import { DraftOfferDetail } from "./DraftOfferDetail";
import { HeldDetail } from "./HeldDetail";
import { SendBackForm } from "./WhatChanged";

// A decision the assistant holds is shown one way (design 7.6): what happens if the person says yes, the words it rests on,
// the answers. Every kind of held question, and the draft the assistant offers, go through it; each answer says what it did once.
beforeEach(() => besidePane({ room: true }));
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const KINDS: Array<S["HeldAsk"]> = [
  { ask: "close", item: "Send the proofs", quote: "that one is done", reporter: "Ana Example" },
  { ask: "date", item: "Send the proofs", value: "2026-10-22", from_value: "2026-10-20", quote: "push it to Thursday" },
  { ask: "owner", item: "Send the proofs", to_name: "Ana Example", quote: "Ana has it" },
  { ask: "routing", item: "Send the proofs", to_name: "Print run", quote: "that is for print" },
  { ask: "drop", item: "Send the proofs", told: ["Ana Example"], told_on: "2026-10-10", quote: "forget it" },
  { ask: "move", item: "Send the proofs", value: "2026-10-23", quote: "later this week" },
  { ask: "part", item: "Send the proofs", quote: "that is part of the launch" },
  { ask: "ending", item: "Launch reading", owners: ["Ana Example"], quote: "we are done" },
  { ask: "effort", item: "Send the proofs", value: "90", quote: "about an hour and a half" },
  { ask: "remind", item: "Send the proofs", value: "2026-10-21T09:00:00", quote: "remind me Wednesday" },
  { ask: "contradiction", item: "A to-do never needs a project.", against: ["Every to-do names a project."], record: "RULE-3" },
  { ask: "fact_date", item: "Print date", value: "2026-11-02", quote: "printing moved to the second" },
  { ask: "organization", item: "Ana Example", quote: "Ana is at the printer" },
];

test("a held decision of every kind is one decision: what yes does, then its answers", async () => {
  fakeApi({ "GET changes": () => [] });
  for (const held of KINDS) {
    const view = renderApp(<HeldDetail line={{ changeset: "CS-1", op: 0, request: "REQ-1", title: null, waiting: "waits", held }} />);
    await screen.findByText("If you say yes");
    const region = document.querySelector<HTMLElement>("[data-held-decision]")!;
    expect(region, held.ask).toBeTruthy();
    const effect = region.querySelector("[data-effect]");
    expect(effect?.textContent?.trim().length, held.ask).toBeGreaterThan(5);
    expect(effect?.textContent, held.ask).not.toMatch(/\{|undefined/);
    expect(within(region).getAllByRole("button").length, held.ask).toBeGreaterThanOrEqual(held.ask === "organization" ? 1 : 2);
    // One decision per held item, never a second copy of it.
    expect(document.querySelectorAll("[data-held-decision]"), held.ask).toHaveLength(1);
    view.unmount();
  }
});

const offer: Parameters<typeof DraftOfferDetail>[0]["line"] = {
  key: "draft_offer:ACT-1",
  group: "decide",
  kind: "draft_offer",
  actions: ["ACT-1"],
  person: "PER-2",
  person_name: "Ana Example",
  text: "the proofs",
  quote: "please send Ana a note about the proofs",
  evidence_source: "SRC-1",
  state: "offered",
  offer_seen: "v1",
} as never;

test("an offered draft says what yes does, shows the request it rests on, and answers Create draft or Not now", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET sources/SRC-1": () => ({ id: "SRC-1", title: "A request", received_at: "2026-10-20T09:00:00Z", url: null, text: "Hello. please send Ana a note about the proofs. Thanks.", trust: "untrusted" }),
    "POST actions/ACT-1/create-draft": () => ({ changeset: "CS-5", held: 0, applied: 1 }),
    "POST changesets/CS-5/undo": () => ({ restored: [0], skipped: [] }),
  });
  renderApp(<DraftOfferDetail line={offer} />);
  const region = await screen.findByRole("region", { name: "Prepare a reply about the proofs?" });
  expect(region).toHaveTextContent("Helper can draft a message for Ana Example");
  expect(region).toHaveTextContent("nothing is sent until you approve the exact message");
  await user.click(within(region).getByRole("button", { name: "View the original request" }));
  expect(within(region).getByRole("button", { name: "Hide the original request" })).toBeInTheDocument();
  await user.click(within(region).getByRole("button", { name: "Create draft" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/create-draft")?.body).toEqual({ seen: "v1" }));
  expect(await screen.findByText("Writing the draft for Ana Example about the proofs. It shows here when it is ready.")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-5/undo")).toBe(true));
});

test("a refused go (the offer changed) is said in the server's words and nothing is claimed as started", async () => {
  const user = userEvent.setup();
  fakeApi({ "POST actions/ACT-1/create-draft": () => new Refuse(409, "That offer changed since you saw it.") });
  renderApp(<DraftOfferDetail line={offer} />);
  await user.click(await screen.findByRole("button", { name: "Create draft" }));
  expect(await screen.findByText("That offer changed since you saw it.")).toBeInTheDocument();
  expect(screen.queryByText(/Writing the draft/)).not.toBeInTheDocument();
});

function Approve() {
  const out = useOutgoing();
  return <button onClick={() => void out.send(actFixture({ id: "ACT-9" }), [])}>Approve the exact message</button>;
}

test("Keep, Correct, Create draft and an exact approval each say what they did once, in four different words", async () => {
  const user = userEvent.setup();
  const held: S["HeldAsk"] = { ask: "close", item: "Send the proofs", quote: "that one is done" };
  fakeApi({
    "GET changes": () => [],
    "POST changesets/CS-1/ops/0/decline": () => ({ ok: "CS-1", request: null }),
    "POST changesets/CS-2/send-back": () => ({ ok: "CS-2", request: "REQ-2" }),
    "POST actions/ACT-1/create-draft": () => ({ changeset: "CS-5", held: 0, applied: 1 }),
    "POST acts/ACT-9/approve": () => ({}),
    "POST acts/ACT-9/send": () => ({ status: "approved" }),
  });
  renderApp(
    <>
      <HeldDetail line={{ changeset: "CS-1", op: 0, request: "REQ-1", title: null, waiting: "waits", held }} />
      <SendBackForm cs="CS-2" onDone={() => undefined} />
      <DraftOfferDetail line={offer} />
      <Approve />
    </>,
  );
  await screen.findAllByText("If you say yes");
  // One receipt shows at a time (the newest replaces the one before it): each answer's own words, exactly once, none repeated.
  const toast = () => [...document.querySelectorAll("[data-toast]")].map((e) => e.textContent ?? "");
  const seen: string[] = [];
  const receipt = async (pattern: RegExp) => {
    await waitFor(() => expect(toast().filter((x) => pattern.test(x))).toHaveLength(1));
    const text = toast().find((x) => pattern.test(x))!;
    expect(seen).not.toContain(text);
    seen.push(text);
  };
  // Keep: the held item's first answer leaves it as it was.
  await user.click(within(document.querySelector<HTMLElement>("[data-held-decision]")!).getAllByRole("button")[0]!);
  await receipt(/Kept as it was: 'Send the proofs'/);
  // Correct: a note sent back.
  await user.type(screen.getByRole("textbox"), "the date is wrong");
  await user.click(screen.getByRole("button", { name: /send/i }));
  await receipt(/Sent your correction\. Helper will revisit that change\./);
  // Create draft.
  await user.click(screen.getByRole("button", { name: "Create draft" }));
  await receipt(/Writing the draft for Ana Example about the proofs/);
  // Exact approval of a message.
  await user.click(screen.getByRole("button", { name: "Approve the exact message" }));
  await receipt(/You approved the message to Ana Example\. It has not gone yet\./);
  expect(seen).toHaveLength(4);
});
