import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, renderApp } from "../test-utils";
import { useReadingOff } from "../lib/reading-off";
import type { View } from "../lib/views";
import { ReadingOffRows } from "./ReadingOffRow";

// A connection whose add-on isn't running stops being read; Today says so with the verb first and opens Add-ons.

const source = (id: string, connector: string, over: Partial<S["WatchSourceView"]> = {}): S["WatchSourceView"] => ({
  id,
  label: `Source ${id}`,
  connector,
  connector_label: "",
  enabled: true,
  every_minutes: 15,
  items: 0,
  last: null,
  read_at: null,
  failures: 0,
  problem: null,
  ...over,
});
/** The rows as Today draws them, for the add-ons the app finds. */
const Off = (props: { onView?: (view: View) => void }) => <ReadingOffRows off={useReadingOff().off} onView={props.onView} />;

const packs = (installed: string[]): S["PacksView"] => ({
  enabled: true,
  feeds: [],
  available: [],
  installed: installed.map((name) => ({ name, version: "1.0.0", description: "", enabled: false, state: "off", reason: null, removable: false, what: { adds: { item_types: [], screens: 0, today: 0, ai_work: 0, actions: 0, setup_steps: 0, sources: 0 }, reaches: { sign_ins: [], hosts: [], programs: [], keys: 0 }, keeps: "open" } })),
});

test("one line for each add-on that is off while a connection needs it, saying it has stopped and opening Add-ons", async () => {
  const user = userEvent.setup();
  const opened: string[] = [];
  fakeApi({
    "GET watch": () => [source("S1", "journey-mail/inbox"), source("S2", "journey-mail/calendar"), source("S3", "folder", { connector_label: "A folder" }), source("S4", "other-pack/x", { enabled: false })],
    "GET packs": () => packs(["journey-mail"]),
  });
  renderApp(<Off onView={(v) => void opened.push(v)} />);
  const line = await screen.findByRole("listitem", { name: "Journey mail" });
  expect(line).toHaveTextContent("Turn on Journey mail: reading 2 connections has stopped.");
  expect(document.querySelectorAll("[data-reading-off]")).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "Open Add-ons" }));
  expect(opened).toEqual(["settings/addons"]);
});

test("an add-on that is not installed says Install, and nothing shows while every connection can be read", async () => {
  fakeApi({ "GET watch": () => [source("S1", "journey-mail/inbox")], "GET packs": () => packs([]) });
  const first = renderApp(<Off />);
  expect(await screen.findByText("Install Journey mail: reading 1 connection has stopped.")).toBeInTheDocument();
  first.unmount();
  const calls = fakeApi({ "GET watch": () => [source("S1", "journey-mail/inbox", { connector_label: "Mail" })], "GET packs": () => packs([]) });
  renderApp(<Off />);
  // With every connection readable the list of add-ons isn't asked for at all.
  await waitFor(() => expect(calls.some((c) => c.route === "GET watch/account-health")).toBe(true));
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(calls.some((c) => c.route === "GET packs")).toBe(false);
  expect(document.querySelector("[data-reading-off]")).toBeNull();
});

test("an add-on that is on but that the app stopped has no Turn on line here (its own line says Start again)", async () => {
  const stopped = packs(["journey-mail"]);
  stopped.installed[0] = { ...stopped.installed[0], enabled: true, state: "disabled", reason: "it kept failing" };
  const calls = fakeApi({ "GET watch": () => [source("S1", "journey-mail/inbox")], "GET packs": () => stopped });
  renderApp(<Off />);
  await waitFor(() => expect(calls.filter((c) => c.route === "GET watch/account-health" || c.route === "GET packs").length).toBeGreaterThanOrEqual(2));
  expect(document.querySelector("[data-reading-off]")).toBeNull();
});
