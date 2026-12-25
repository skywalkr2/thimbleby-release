import "@testing-library/jest-dom/vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { forgetLine } from "../lib/today";
import { RestartProvider } from "../lib/restart";
import { fakeApi, renderApp, statusFixture } from "../test-utils";
import { Today } from "./Today";

// What the assistant wrote for a to-do waits on Today, not only on the to-do's row: one line that opens the draft.

const line: S["QueueLineView"] = {
  key: "work_draft:ACT-1",
  group: "review",
  kind: "work_draft",
  count: 1,
  untrusted: false,
  unpriced: 0,
  actions: ["ACT-1"],
  questions: [],
  outcome: {},
  subject: "Order the lanterns",
  draft: "TXT-1",
};

afterEach(() => {
  vi.unstubAllGlobals();
  forgetLine();
});

test("a draft that waits is a line that opens it", async () => {
  const user = userEvent.setup();
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const calls = fakeApi({
    "GET today/queue": () => [line],
    "GET changes": () => [],
    "GET followups": () => [],
    "GET plugin-today": () => [],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/todo": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET watch": () => [],
    "GET projects": () => [],
    "GET people": () => [],
    "GET status": () => statusFixture(),
    "GET runtime-config": () => ({ instance: null }),
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={vi.fn()} shortcuts={{ next: "j", previous: "k" }} />
    </RestartProvider>,
  );
  const row = await screen.findByRole("group", { name: "Review the draft for: Order the lanterns" });
  await user.click(within(row).getByRole("button", { name: /^Review the draft$/ }));
  expect(await screen.findByRole("dialog")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "GET text-versions/TXT-1/review")).toBe(true);
});
