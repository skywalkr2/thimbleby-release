import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { RestartProvider } from "../lib/restart";
import { fakeApi, renderApp, statusFixture } from "../test-utils";
import { Today } from "./Today";

// A workspace opened at a new place asks once whether it was moved or copied; nothing is copied until the answer, and the
// answer can be taken back until the next copy (design 5.0).

const line: S["QueueLineView"] = { key: "backup", group: "risk", kind: "backup", state: "place_asked", count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };

function show() {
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
    "GET status": () => statusFixture(),
    "GET runtime-config": () => ({ instance: null }),
    "POST backup/place/moved": () => ({ ok: "moved" }),
    "POST backup/place/copy": () => ({ ok: "copy" }),
    "POST backup/place-undo": () => ({ ok: "undone" }),
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={vi.fn()} shortcuts={{ next: "j", previous: "k" }} />
    </RestartProvider>,
  );
  return calls;
}

test("a workspace opened somewhere new asks whether it was moved or copied, and Moved is said at once with Undo", async () => {
  const calls = show();
  expect(await screen.findByText("Tell me whether this workspace was moved or copied")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "It was moved" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST backup/place/moved")).toBe(true));
  await userEvent.click(await screen.findByRole("button", { name: /undo/i }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST backup/place-undo")).toBe(true));
});

test("Copy is in the line's menu, and says it gave the workspace its own backups", async () => {
  const calls = show();
  await screen.findByText("Tell me whether this workspace was moved or copied");
  await userEvent.click(screen.getByRole("button", { name: /more|menu|actions/i }));
  await userEvent.click(await screen.findByRole("menuitem", { name: "It's a copy" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST backup/place/copy")).toBe(true));
  expect(await screen.findByText(/the original's copies are left alone/)).toBeInTheDocument();
});
