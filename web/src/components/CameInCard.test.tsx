// What a check says (the toast) and what stays on the card after it (the kept line): "Nothing new" only for sources that were
// read; a source that couldn't be checked is named with why and when it is tried again or was last read (S-0930).
import "@testing-library/jest-dom/vitest";
import { cleanup, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { S } from "../lib/api";
import { setClockZone, wallWhen } from "../lib/dates";
import { renderApp } from "../test-utils";
import { useWords } from "../lib/wording";
import { LastCheckLine, checkedText } from "./CameInCard";

afterEach(cleanup);

const RETRY = "2026-12-01T19:29:17+00:00";
const GOOD = "2026-12-01T18:10:00+00:00";

const base = { items: [], total: 0, mailboxes: [], left_out: 0, set_aside: 0, quiet: 0, new_items: 0, changed_items: 0, removed_items: 0, older_found: 0, sources_read: 0, sources_failed: 0, sources_offline: 0, sources_throttled: 0, sources_busy: 0, problems: [] };
const kept = { at: GOOD, new: 0, changed: 0, removed: 0, older_found: 0, read: 0, failed: 0, offline: 0, throttled: 0, busy: 0, problems: [] };

function Toast(props: { result: S["InboxCheckView"] }) {
  const { t, tn } = useWords();
  return <p data-testid="toast">{checkedText(props.result, t, tn)}</p>;
}

const held = (source: string, extra: Partial<S["CheckProblem"]> = {}): S["CheckProblem"] => ({ kind: "throttled", source, until: RETRY, last_read: null, ...extra });

test("a check that read no source says nothing could be checked, names each source with its retry time, and never says Nothing new", () => {
  const problems = [held("Your inbox"), held("Your calendar", { last_read: GOOD })];
  const result = { ...base, sources_throttled: 2, problems } as S["InboxCheckView"];
  renderApp(
    <>
      <Toast result={result} />
      <LastCheckLine check={{ ...kept, throttled: 2, problems } as S["LastCheckView"]} stillReading={false} />
    </>,
  );
  const toast = screen.getByTestId("toast");
  const line = document.querySelector("[data-last-check]") as HTMLElement;
  for (const text of [toast.textContent ?? "", line.textContent ?? ""]) {
    expect(text).not.toMatch(/nothing new/i);
    expect(text).toMatch(/couldn't check/i);
    expect(text).toContain("Your inbox");
    expect(text).toContain("Your calendar");
    expect(text).toContain(wallWhen(RETRY));
    expect(text).toContain(wallWhen(GOOD));
  }
  expect(line).toHaveTextContent(/^Checked /);
});

test("with one source read and one held, Nothing new covers the read one and the held one is named", () => {
  const problems = [held("Your calendar")];
  const result = { ...base, sources_read: 1, sources_throttled: 1, problems } as S["InboxCheckView"];
  renderApp(
    <>
      <Toast result={result} />
      <LastCheckLine check={{ ...kept, read: 1, throttled: 1, problems } as S["LastCheckView"]} stillReading={false} />
    </>,
  );
  for (const text of [screen.getByTestId("toast").textContent ?? "", document.querySelector("[data-last-check]")?.textContent ?? ""]) {
    expect(text).toContain("Nothing new");
    expect(text).toContain("Your calendar");
    expect(text).toContain(wallWhen(RETRY));
    expect(text).not.toMatch(/couldn't check your connections/i);
  }
});

test("when every source was read, the check says Nothing new as before", () => {
  const result = { ...base, sources_read: 2 } as S["InboxCheckView"];
  renderApp(
    <>
      <Toast result={result} />
      <LastCheckLine check={{ ...kept, read: 2 } as S["LastCheckView"]} stillReading={false} />
    </>,
  );
  expect(screen.getByTestId("toast")).toHaveTextContent(/^Nothing new$/);
  expect(document.querySelector("[data-last-check]")).toHaveTextContent(/^Checked .*: Nothing new\.$/);
});

test("a check in the evening says the evening's time in the person's own zone, on a computer in another one (S-2744)", () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-26T03:00:00Z"));
  setClockZone("America/New_York");
  try {
    renderApp(<LastCheckLine check={{ ...kept, read: 2, at: "2026-12-26T02:37:00Z" } as S["LastCheckView"]} stillReading={false} />);
    expect(document.querySelector("[data-last-check]")).toHaveTextContent(/^Checked 0?9:37 PM: Nothing new\.$/);
  } finally {
    setClockZone(undefined);
    vi.useRealTimers();
  }
});

test("an offline or failed source with no retry time says when it was last read, and a never-read one says nothing about it", () => {
  const problems: S["CheckProblem"][] = [
    { kind: "offline", source: "Your inbox", until: null, last_read: GOOD },
    { kind: "failed", source: "Your calendar", why: "the service refused the sign-in", until: null, last_read: null },
  ];
  const result = { ...base, sources_offline: 1, sources_failed: 1, problems } as S["InboxCheckView"];
  renderApp(<Toast result={result} />);
  const text = screen.getByTestId("toast").textContent ?? "";
  expect(text).not.toMatch(/nothing new/i);
  expect(text).toContain(wallWhen(GOOD));
  expect(text).toContain("the service refused the sign-in");
});

test("a mailbox the others have left behind is named with when it was last read, beside what the latest reading found (S-2789)", () => {
  const problems = [{ kind: "behind", source: "Second inbox", why: null, until: null, last_read: RETRY }];
  renderApp(<LastCheckLine check={{ ...kept, read: 1, problems } as S["LastCheckView"]} stillReading={false} />);
  const line = document.querySelector("[data-last-check]");
  expect(line).toHaveTextContent(/Nothing new\. Second inbox hasn't been read as lately\. Last read /);
  expect(line).toHaveTextContent(wallWhen(RETRY));
});
