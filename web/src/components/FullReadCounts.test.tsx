import "@testing-library/jest-dom/vitest";
import { act, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import type { S } from "../lib/api";
import { refreshFamilies } from "../lib/write";
import { inHours, fakeApi, renderApp } from "../test-utils";
import { FullReadChoice } from "./FullReadChoice";
import { OlderReadWaiting } from "./OlderReadWaiting";

function source(over: Partial<S["WatchSourceView"]> = {}): S["WatchSourceView"] {
  return {
    id: "m",
    label: "Inbox",
    connector: "kind-a",
    connector_label: "A kind",
    enabled: true,
    every_minutes: 10,
    items: 9,
    last: null,
    failures: 0,
    problem: null,
    account: "person@example.com",
    looked_back_to: "2026-10-05",
    full_read_open: true,
    ...over,
  };
}

const offered: S["FullReadView"] = {
  answered: null,
  options: [{ days: 30, count: 12, estimate_usd: 0.4, unpriced: 0, held: 0, reaches: true, capped: false, estimate: false, unknown: false, most_items: 0 }],
};

test("the full-read choice asks for its counts once while open: not again on window focus or a change to something else", async () => {
  const calls = fakeApi({ "GET watch/m/full-read": () => offered });
  const { client } = renderApp(<FullReadChoice sources={[source()]} account="person@example.com" />);
  await screen.findByRole("combobox");
  const asked = () => calls.filter((c) => c.route === "GET watch/m/full-read").length;
  expect(asked()).toBe(1);
  await act(async () => {
    window.dispatchEvent(new Event("focus"));
    document.dispatchEvent(new Event("visibilitychange"));
    await refreshFamilies(client, ["settings", "today"]);
    await refreshFamilies(client, ["watch"]);
  });
  expect(asked()).toBe(1);
});

test("a source whose read stopped shows the read waiting with its time and no full-read choice, and asks no counts", async () => {
  const at = inHours(2);
  // The card reads the source's one reading state (S-0928), as `/api/watch` serves it beside the older read.
  const waiting = source({
    full_read_open: false,
    older_read: { kind: "throttled", at, gave_up: false, taken: 412, tries: 1 },
    reading: { phase: "held", why: "throttled", until: at, taken: 412, about: null, last_read_at: null, check: "ok", window: "partial", window_finished_at: null },
  } as unknown as Partial<S["WatchSourceView"]>);
  const calls = fakeApi({ "GET watch/m/full-read": () => offered });
  renderApp(
    <>
      <OlderReadWaiting sources={[waiting]} />
      <FullReadChoice sources={[waiting]} account="person@example.com" />
    </>,
  );
  const said = await screen.findByRole("status");
  expect(said.textContent).toMatch(/^Taking in 412 older items from Inbox\. The mail service asked to slow down, so the older mail isn't fully read\. Next try around \d{1,2}:42/);
  expect(screen.queryByRole("combobox")).toBeNull();
  expect(calls.filter((c) => c.route === "GET watch/m/full-read")).toHaveLength(0);
});

test("an account's inbox and sent mail, both queued for older mail, say it once on the card; lines that differ stay apart (H5-35)", () => {
  const queued = { kind: "queued", at: inHours(0), gave_up: false, taken: 0 } as S["WatchSourceView"]["older_read"];
  const inLine = { phase: "queued", why: null, until: null, taken: 0, about: null, last_read_at: null, check: "ok", window: "partial", window_finished_at: null } as S["WatchSourceView"]["reading"];
  const { unmount } = renderApp(<OlderReadWaiting sources={[source({ id: "m", label: "Your inbox", older_read: queued, reading: inLine } as Partial<S["WatchSourceView"]>), source({ id: "s", label: "Your sent mail", older_read: queued, reading: inLine } as Partial<S["WatchSourceView"]>)]} />);
  expect(screen.getAllByRole("status").map((x) => x.textContent)).toEqual(["Reading the older mail in the background."]);
  unmount();
  // Each has taken some in: the lines name their own source and count, so both are said.
  const reading = (taken: number) => ({ kind: "reading", at: inHours(0), gave_up: false, taken }) as S["WatchSourceView"]["older_read"];
  const moving = (taken: number) => ({ ...inLine, phase: "reading", taken, about: 60 }) as S["WatchSourceView"]["reading"];
  renderApp(<OlderReadWaiting sources={[source({ id: "m", label: "Your inbox", older_read: reading(40), reading: moving(40) } as Partial<S["WatchSourceView"]>), source({ id: "s", label: "Your sent mail", older_read: reading(7), reading: moving(7) } as Partial<S["WatchSourceView"]>)]} />);
  expect(screen.getAllByRole("status")).toHaveLength(2);
});
