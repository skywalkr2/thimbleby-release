import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setClockZone } from "../lib/dates";
import { dayValue, fakeApi, renderApp } from "../test-utils";
import { EntryEditor, splitMoment } from "./EntryDetailsEditor";

// An entry that runs past midnight can be edited: its end is on the day after its start, so its end time of day is earlier than
// its start, and saving keeps the end on that later day.

const record = {
  kind: "event",
  id: "EVT-1",
  version: 3,
  fields: { id: "EVT-1", title: "Late class", start: "2026-11-10T23:38:00", end: "2026-11-11T00:38:00", where: "", trust: "trusted" },
  long_text: [],
} as never;

test("an entry ending after midnight saves a changed place, and its end stays on the next day", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET projects": () => [],
    "GET sides": () => ({ sides: [], just_me: true }),
    "POST records/edit": () => ({ changeset: "CS-1" }),
  });
  renderApp(<EntryEditor record={record} onClose={() => {}} />);
  expect(screen.queryByText(/before it starts|after it starts/i)).toBeNull();
  await user.type(await screen.findByLabelText("Place"), "The studio");
  const save = screen.getByRole("button", { name: "Save" });
  await waitFor(() => expect(save).toBeEnabled());
  await user.click(save);
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")).toBeDefined());
  expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({
    kind: "event",
    id: "EVT-1",
    fields: { where: "The studio" },
    read_version: 3,
  });
});

test("moving the day of an entry that ends after midnight moves its end with it", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET projects": () => [],
    "GET sides": () => ({ sides: [], just_me: true }),
    "POST records/edit": () => ({ changeset: "CS-1" }),
  });
  renderApp(<EntryEditor record={record} onClose={() => {}} />);
  const day = await screen.findByLabelText("Day");
  await user.clear(day);
  await user.type(day, "2026-11-12");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")).toBeDefined());
  expect(calls.find((c) => c.route === "POST records/edit")?.body).toMatchObject({
    fields: { start: "2026-11-12T23:38:00", end: "2026-11-13T00:38:00" },
  });
});

// A delivery over several days is kept as bare days. Opening its editor changes nothing, so the X closes it at once and Save
// never drops its last day; it has no times of day and no part to play.
const parcel = {
  kind: "event",
  id: "EVT-2",
  version: 5,
  fields: { id: "EVT-2", title: "Parcel on its way", start: "2026-12-17", end: "2026-12-21", window: true, delivery: { order: "ORD-1", carrier: null, tracking: null, status: "on_its_way", dated: true }, trust: "trusted" },
  long_text: [],
} as never;

test("a delivery's editor opens unchanged: the X closes it without asking, and a new title keeps its last day", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET projects": () => [],
    "GET sides": () => ({ sides: [], just_me: true }),
    "POST records/edit": () => ({ changeset: "CS-1" }),
  });
  let closed = 0;
  const first = renderApp(<EntryEditor record={parcel} onClose={() => (closed += 1)} />);
  await screen.findByLabelText("What");
  expect(screen.queryByLabelText("Your part")).toBeNull();
  expect(screen.queryByLabelText("Starts at")).toBeNull();
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Close" }));
  expect(closed).toBe(1);
  expect(screen.queryByText("Discard what you typed?")).toBeNull();
  first.unmount();
  renderApp(<EntryEditor record={parcel} onClose={() => {}} />);
  const what = await screen.findByLabelText("What");
  await user.type(what, " (signed)");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")).toBeDefined());
  expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({
    kind: "event",
    id: "EVT-2",
    fields: { title: "Parcel on its way (signed)" },
    read_version: 5,
  });
});

test("moving a delivery's first day moves its last day with it", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET projects": () => [],
    "GET sides": () => ({ sides: [], just_me: true }),
    "POST records/edit": () => ({ changeset: "CS-1" }),
  });
  renderApp(<EntryEditor record={parcel} onClose={() => {}} />);
  const day = await screen.findByLabelText("Day");
  await user.clear(day);
  await user.type(day, "2026-12-18");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")).toBeDefined());
  expect(calls.find((c) => c.route === "POST records/edit")?.body).toMatchObject({ fields: { start: "2026-12-18", end: "2026-12-22" } });
});

test("a delivery's editor has a tracking number and a carrier to pick, starting at 'Work it out from the number', and saves both as the person gave them", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET projects": () => [],
    "GET sides": () => ({ sides: [], just_me: true }),
    "GET delivery-carriers": () => ({ carriers: ["UPS", "FedEx"] }),
    "POST records/edit": () => ({ changeset: "CS-1" }),
  });
  renderApp(<EntryEditor record={parcel} onClose={() => {}} />);
  const number = await screen.findByLabelText("Tracking number");
  expect(screen.getByLabelText("Carrier")).toHaveTextContent("Work it out from the number");
  await user.type(number, "  1Z999AA10123456784  ");
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")).toBeDefined());
  expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({
    kind: "event",
    id: "EVT-2",
    fields: { delivery: { order: "ORD-1", carrier: null, tracking: "1Z999AA10123456784", status: "on_its_way", dated: true } },
    read_version: 5,
  });
});

test("a delivery whose tracking number was stored with spaces opens unchanged, and Escape closes it without asking", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET projects": () => [], "GET sides": () => ({ sides: [], just_me: true }), "GET delivery-carriers": () => ({ carriers: ["UPS"] }) });
  const spaced = { ...(parcel as { fields: object }), fields: { ...(parcel as { fields: object }).fields, delivery: { order: "ORD-1", carrier: null, tracking: "9400 1118 9922 3197 4284 90", status: "on_its_way", dated: true } } } as never;
  let closed = 0;
  renderApp(<EntryEditor record={spaced} onClose={() => (closed += 1)} />);
  await screen.findByLabelText("Tracking number");
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  await user.keyboard("{Escape}");
  expect(screen.queryByText("Discard what you typed?")).toBeNull();
  await waitFor(() => expect(closed).toBe(1));
});

describe("an entry that repeats", () => {
  const weekly = {
    kind: "event",
    id: "EVT-3",
    version: 4,
    fields: { id: "EVT-3", title: "Print sync", start: "2026-10-05T10:00:00", end: "2026-10-05T11:00:00", repeat: { every: "week" }, where: "", trust: "trusted" },
    long_text: [],
  } as never;
  const routes = {
    "GET projects": () => [],
    "GET sides": () => ({ sides: [], just_me: true }),
    "POST records/edit": () => ({ changeset: "CS-1" }),
  };

  test("the editor opens on the date its page is about, says the others move with it, and saves which one it was", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes);
    renderApp(<EntryEditor record={weekly} occurrence="2026-11-16T10:00:00" onClose={() => {}} />);
    const day = await screen.findByLabelText("Day");
    expect(dayValue(day)).toBe("2026-11-16");
    expect(screen.getByText(/every other one with it/)).toBeInTheDocument();
    await user.clear(day);
    await user.type(day, "2026-11-17");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")).toBeDefined());
    expect(calls.find((c) => c.route === "POST records/edit")?.body).toMatchObject({
      opened: "2026-11-16T10:00:00",
      fields: { start: "2026-11-17T10:00:00", end: "2026-11-17T11:00:00" },
    });
  });

  test("a changed place says nothing about a date", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes);
    renderApp(<EntryEditor record={weekly} occurrence="2026-11-16T10:00:00" onClose={() => {}} />);
    await user.type(await screen.findByLabelText("Place"), "The studio");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST records/edit")).toBeDefined());
    expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({ kind: "event", id: "EVT-3", fields: { where: "The studio" }, read_version: 4 });
  });
});

test("a start stored with its distance from UTC is shown and saved on the person's own clock", () => {
  setClockZone("America/New_York");
  try {
    expect(splitMoment("2026-11-11T18:30:00+00:00")).toEqual({ day: "2026-11-11", time: "13:30" });
    expect(splitMoment("2026-11-12T01:30:00Z")).toEqual({ day: "2026-11-11", time: "20:30" });
    expect(splitMoment("2026-11-11T18:30:00")).toEqual({ day: "2026-11-11", time: "18:30" });
    expect(splitMoment("2026-11-11")).toEqual({ day: "2026-11-11", time: "" });
  } finally {
    setClockZone(null);
  }
});
