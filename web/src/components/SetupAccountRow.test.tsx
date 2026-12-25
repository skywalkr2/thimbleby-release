import { screen } from "@testing-library/react";
import type { S } from "../lib/api";
import { wallWhen } from "../lib/dates";
import { fakeApi, renderApp } from "../test-utils";
import { SetupAccountRow } from "./SetupAccountRow";

function source(id: string, last_read_at: string | null): S["WatchSourceView"] {
  return { id, label: id, data_level: "restricted", reading: { phase: "complete", why: null, until: null, item: null, taken: 0, about: null, last_read_at, check: "ok", window: "none", window_finished_at: null } } as unknown as S["WatchSourceView"];
}

test("an account on the Mail and calendar step says when its mail was last read, the latest of what is read there (S-1938)", () => {
  fakeApi({});
  const latest = "2026-11-21T09:30:00Z";
  renderApp(
    <ul>
      <SetupAccountRow address="sam@example.com" service="Example mail" reads="" sources={[source("Your inbox", latest), source("Your sent mail", "2026-11-21T08:00:00Z")]} />
      <SetupAccountRow address="new@example.com" service="Example mail" reads="" sources={[source("Your inbox", null)]} />
    </ul>,
  );
  const lines = screen.getAllByText(/^Last successful check/);
  expect(lines).toHaveLength(1);
  expect(lines[0]).toHaveTextContent(`Last successful check ${wallWhen(latest)}.`);
});
