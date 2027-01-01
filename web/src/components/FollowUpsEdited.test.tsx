// What an edited message covers, that it is kept until it is sent, and that one press is one act (S-1441, S-1483, S-1438,
// S-1467, S-1468).
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { besidePane, fakeApi, renderApp } from "../test-utils";
import { FollowUps, PersonSection } from "./FollowUps";
import { FollowUpsByProject } from "./FollowUpsByProject";

beforeEach(() => {
  besidePane();
  window.localStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

const question = (id: string, title: string, extra: Partial<S["FollowupQuestion"]> = {}): S["FollowupQuestion"] => ({
  id, version: 1, title, text: "", links: [], kind: "question", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [], ...extra,
});
const action = (id: string, text: string, extra: Partial<S["FollowupAction"]> = {}): S["FollowupAction"] => ({
  id, version: 1, text, due: null, project_name: "Book", told: null, to_send: true, told_days: null, followed_up: null, chase_due: false, chases: 0, ...extra,
});
const robin = (extra: Partial<S["FollowupSection"]> = {}): S["FollowupSection"] => ({
  person: "PER-2",
  name: "Robin Sample",
  is_pm: false,
  questions: [question("Q-1", "Is the index final?")],
  actions: [action("ACT-1", "Send the cover")],
  message: "Hi Robin,\n\nIs the index final?\n\nAction items with you:\n- Send the cover (Book)\n\nThanks!",
  to_send: 2,
  ...extra,
});
const tess = (extra: Partial<S["FollowupSection"]> = {}): S["FollowupSection"] => ({
  person: "PER-9", name: "Tess Example", is_pm: false, questions: [], actions: [action("ACT-8", "Order the paper")], message: "Hi Tess,\n\n- Order the paper (Book)\n\nThanks!", to_send: 1, ...extra,
});
const sent = () => ({ questions: 1, actions: 0, question_ids: ["Q-1"], action_ids: [] });
const routes = { "GET people": () => [], "POST followups/PER-2/mark-sent": sent, "POST followups/PER-4/followed-up": () => ({ questions: 1, actions: 0, question_ids: ["Q-7"], action_ids: [], on: "2026-10-16", previous_told: {}, signal_at: null }) };
const box = (name = /Message to Robin Sample/) => screen.findByRole("textbox", { name });
/** The box's words replaced at once, as a paste does. */
const write = async (user: ReturnType<typeof userEvent.setup>, area: HTMLElement, words: string) => {
  await user.clear(area);
  await user.paste(words);
};
const notIn = () => document.querySelector<HTMLElement>("[data-not-in-message]");
const bodyOf = (calls: { route: string; body?: unknown }[], route: string) => calls.filter((c) => c.route === route).at(-1)?.body as { held: S["HeldItems"]; question_ids?: string[] };

test("an item added after the message was edited is not marked sent and is flagged", async () => {
  const user = userEvent.setup();
  let now = [robin(), tess()];
  const calls = fakeApi({ ...routes, "GET followups": () => now });
  const { client } = renderApp(<FollowUps />);
  await user.type(await box(), " PS");
  expect(notIn()).toBeNull();
  now = [robin({ actions: [action("ACT-1", "Send the cover"), action("ACT-7", "Book the hall")], message: "Hi Robin,\n\nThree things.", to_send: 3 }), tess()];
  await act(() => client.invalidateQueries());
  await waitFor(() => expect(notIn()).toHaveTextContent("Your message doesn't say this as it stands now, so it won't be marked as sent."));
  expect(within(notIn()!).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Book the hall"]);
  await user.click(screen.getAllByRole("button", { name: "Copy message" }).at(-1)!);
  await user.click((await screen.findAllByRole("button", { name: "I've sent it" }))[0]);
  await waitFor(() => expect(bodyOf(calls, "POST followups/PER-2/mark-sent")).toBeDefined());
  expect(bodyOf(calls, "POST followups/PER-2/mark-sent").held).toMatchObject({ questions: [{ id: "Q-1", version: 1 }], actions: [{ id: "ACT-1", version: 1 }], message: robin().message });
});

test("an item whose line the person deleted is not marked sent", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ ...routes, "GET followups": () => [robin(), tess()] });
  renderApp(<FollowUps />);
  const area = await box();
  await write(user, area, "Hi Robin, is the index final?");
  expect(within(notIn()!).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Send the cover"]);
  await user.click(screen.getAllByRole("button", { name: "Copy message" }).at(-1)!);
  await user.click((await screen.findAllByRole("button", { name: "I've sent it" }))[0]);
  await waitFor(() => expect(bodyOf(calls, "POST followups/PER-2/mark-sent")).toBeDefined());
  expect(bodyOf(calls, "POST followups/PER-2/mark-sent").held).toMatchObject({ questions: [{ id: "Q-1", version: 1 }], actions: [] });
});

test("an item the edited words don't name is marked sent when the person says their message covers it", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ ...routes, "GET followups": () => [robin(), tess()] });
  renderApp(<FollowUps />);
  await write(user, await box(), "Usual two things, as we said on the phone");
  expect(notIn()).toHaveTextContent("Your message doesn't say these 2 as they stand now, so they won't be marked as sent.");
  await user.click(within(notIn()!).getByRole("button", { name: "My message covers them" }));
  expect(notIn()).toBeNull();
  await user.click(screen.getAllByRole("button", { name: "Copy message" }).at(-1)!);
  await user.click((await screen.findAllByRole("button", { name: "I've sent it" }))[0]);
  await waitFor(() => expect(calls.filter((c) => c.route === "POST followups/PER-2/mark-sent")).toHaveLength(1));
  expect(bodyOf(calls, "POST followups/PER-2/mark-sent").held).toMatchObject({ questions: [{ id: "Q-1", version: 1 }], actions: [{ id: "ACT-1", version: 1 }] });
});

test("saying what was actually sent marks only what those words say, and words that say none of it mark nothing", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ ...routes, "GET followups": () => [robin(), tess()] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: "More actions for Robin Sample" }));
  await user.click(await screen.findByRole("menuitem", { name: "I've sent it" }));
  const words = await screen.findByRole("textbox", { name: /What you actually sent to Robin Sample/ });
  const form = words.closest<HTMLElement>("[data-reconcile]")!;
  await write(user, words, "Hello there");
  expect(within(form).getByRole("button", { name: /^Mark as sent/ })).toBeDisabled();
  expect(form).toHaveTextContent("Your message covers none of these, so there is nothing to mark as sent.");
  await write(user, words, "Please send the cover");
  await user.click(within(form).getByRole("button", { name: "Mark as sent" }));
  await waitFor(() => expect(bodyOf(calls, "POST followups/PER-2/mark-sent")).toBeDefined());
  expect(bodyOf(calls, "POST followups/PER-2/mark-sent").held).toMatchObject({ questions: [], actions: [{ id: "ACT-1", version: 1 }] });
});

const nudgeText = "Hi Quinn,\n\nFollowing up on two things:\n\n1. Do we have permission for the epigraph?\n2. Who signs the contract?\n\nThanks!";
const quinn = (): S["FollowupSection"] => ({
  person: "PER-4",
  name: "Quinn Sample",
  is_pm: false,
  questions: [question("Q-7", "Do we have permission for the epigraph?", { status: "sent", sent: "2026-10-10", waiting_days: 6, chase_due: true }), question("Q-8", "Who signs the contract?", { status: "sent", sent: "2026-10-10", waiting_days: 6, chase_due: true })],
  actions: [],
  message: "",
  to_send: 0,
  nudge: { text: nudgeText, round: 1, question_ids: ["Q-7", "Q-8"], action_ids: [] },
});

test("a follow-up marks as chased only what its edited words still ask", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ ...routes, "GET followups": () => [quinn()] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(await screen.findByRole("button", { name: "Write a reminder" }));
  const area = await box(/Message to Quinn Sample/);
  await write(user, area, "Hi Quinn, do we have permission for the epigraph?");
  const card = area.closest<HTMLElement>("[data-nudge]")!;
  expect(within(notIn()!).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Who signs the contract?"]);
  await user.click(within(card).getByRole("button", { name: "Copy" }));
  await user.click(await within(card).findByRole("button", { name: "I've sent it" }));
  await waitFor(() => expect(bodyOf(calls, "POST followups/PER-4/followed-up")).toBeDefined());
  expect(bodyOf(calls, "POST followups/PER-4/followed-up")).toMatchObject({ question_ids: ["Q-7"], held: { questions: [{ id: "Q-7", version: 1 }] } });
});

test("an edited message is still there after leaving and returning to Follow-ups, and never comes back once sent or put back", async () => {
  const user = userEvent.setup();
  fakeApi({ ...routes, "GET followups": () => [robin(), tess()] });
  const leaveAndReturn = async () => {
    cleanup();
    renderApp(<FollowUps />);
    return box();
  };
  renderApp(<FollowUps />);
  await user.type(await box(), " PS");
  const area = await leaveAndReturn();
  expect(area).toHaveValue(robin().message + " PS");
  // Undo my edits drops it.
  await user.click(screen.getByRole("button", { name: "Undo my edits" }));
  expect(await leaveAndReturn()).toHaveValue(robin().message);
  // So does sending it.
  await user.type(screen.getByRole("textbox", { name: /Message to Robin Sample/ }), " PPS");
  await user.click(screen.getAllByRole("button", { name: "Copy message" }).at(-1)!);
  await user.click((await screen.findAllByRole("button", { name: "I've sent it" }))[0]);
  expect(await screen.findByText("Marked as sent to Robin Sample")).toBeInTheDocument();
  expect(await leaveAndReturn()).toHaveValue(robin().message);
});

test("an edit about things that no longer wait never opens on the person's next message", async () => {
  const user = userEvent.setup();
  let now = [robin(), tess()];
  fakeApi({ ...routes, "GET followups": () => now });
  renderApp(<FollowUps />);
  await user.type(await box(), " PS");
  cleanup();
  now = [robin({ questions: [], actions: [action("ACT-20", "Book the hall")], message: "Hi Robin,\n\n- Book the hall\n\nThanks!", to_send: 1 }), tess()];
  renderApp(<FollowUps />);
  expect(await box()).toHaveValue(now[0].message);
  cleanup();
  now = [robin(), tess()];
  renderApp(<FollowUps />);
  expect(await box()).toHaveValue(robin().message);
});

test("an edited message is the same one in Follow-ups and where Today shows it", async () => {
  const user = userEvent.setup();
  fakeApi({ ...routes, "GET followups": () => [robin(), tess()] });
  renderApp(<FollowUps />);
  await user.type(await box(), " PS");
  cleanup();
  renderApp(<PersonSection section={robin()} open />);
  expect(await box()).toHaveValue(robin().message + " PS");
});

test("an edited follow-up is open with its words after leaving and returning, and is gone once sent", async () => {
  const user = userEvent.setup();
  fakeApi({ ...routes, "GET followups": () => [quinn()] });
  const waiting = async () => {
    renderApp(<FollowUps />);
    await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  };
  await waiting();
  await user.click(await screen.findByRole("button", { name: "Write a reminder" }));
  await user.type(await box(/Message to Quinn Sample/), " PS");
  cleanup();
  await waiting();
  const area = await box(/Message to Quinn Sample/);
  expect(area).toHaveValue(nudgeText + " PS");
  const card = area.closest<HTMLElement>("[data-nudge]")!;
  await user.click(within(card).getByRole("button", { name: "Copy" }));
  await user.click(await within(card).findByRole("button", { name: "I've sent it" }));
  await screen.findByRole("button", { name: "Write a reminder" });
  cleanup();
  await waiting();
  expect(await screen.findByRole("button", { name: "Write a reminder" })).toBeInTheDocument();
});

// One press, one act (S-1438): the second press of a double press arrives before the server has answered the first.
const waitingRobin = () => robin({ questions: [question("Q-1", "Is the index final?", { status: "sent", sent: "2026-10-08", waiting_days: 2 })], actions: [], message: "", to_send: 0 });
const slowly = (answer: unknown) => () => new Promise((done) => setTimeout(() => done(answer), 30));

test("pressing Record reply twice sends one reply", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ ...routes, "GET followups": () => [waitingRobin()], "POST questions/Q-1/reply": slowly({ request: "REQ-5", source: "SRC-5" }) });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(await screen.findByRole("button", { name: "Record reply" }));
  await user.type(screen.getByRole("textbox", { name: /Robin's reply/ }), "Yes, it is final.");
  await user.dblClick(screen.getByRole("button", { name: "Add reply" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Add reply" })).toBeNull());
  expect(calls.filter((c) => c.route === "POST questions/Q-1/reply")).toHaveLength(1);
});

type Typing = ReturnType<typeof userEvent.setup>;
test.each<[string, (user: Typing) => Promise<void>, string, string]>([
  ["Reword", (user) => user.type(screen.getByRole("textbox", { name: "Question" }), " Really?"), "Reword", "POST questions/Q-1/reword"],
  ["Ask someone else", (user) => user.selectOptions(screen.getByRole("combobox", { name: "Ask instead" }), "PER-3"), "Ask them", "POST questions/Q-1/reroute"],
  ["Drop", (user) => user.type(screen.getByRole("textbox", { name: "Why isn't it needed?" }), "Answered"), "Drop it", "POST questions/Q-1/drop"],
  ["Correct Helper", (user) => user.type(screen.getByRole("textbox", { name: "Your note" }), "About the cover"), "Ask for the change", "POST items/question/Q-1/change"],
])("pressing twice on %s sends one change", async (entry, fill, go, route) => {
  const user = userEvent.setup();
  const calls = fakeApi({
    ...routes,
    "GET people": () => [{ id: "PER-3", name: "Sam Other", status: "active" }],
    "GET followups": () => [waitingRobin()],
    [route]: slowly({ changeset: "CS-1", request: null }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for Is the index final?" }));
  await user.click(await screen.findByRole("menuitem", { name: entry }));
  await fill(user);
  await user.dblClick(screen.getByRole("button", { name: go }));
  await waitFor(() => expect(screen.queryByRole("button", { name: go })).toBeNull());
  expect(calls.filter((c) => c.route === route)).toHaveLength(1);
});

test("By project on Later lists a section with only later_actions", async () => {
  const user = userEvent.setup();
  const putOff = robin({ questions: [], actions: [], message: "", to_send: 0, later_actions: [action("ACT-2", "Send the proofs", { told: "2026-10-01", to_send: false, held_until: "2099-01-04", project_name: "Cover" })] });
  fakeApi({ ...routes, "GET followups": () => [putOff, tess()] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("radio", { name: "By project" }));
  await user.click(screen.getByRole("button", { name: /^Put off/ }));
  expect(await screen.findByRole("heading", { name: "Cover", level: 2 })).toBeInTheDocument();
  expect(screen.getByText("Send the proofs")).toBeInTheDocument();
  expect(document.body).toHaveTextContent("Robin Sample · To-do · Later");
});

test("by project says so when there is nothing to list", async () => {
  fakeApi(routes);
  renderApp(<FollowUpsByProject empty="Nothing is put off." sections={[robin({ is_pm: true })]} compact={false} onOpenPerson={() => undefined} />);
  expect(await screen.findByText("Nothing is put off.")).toBeInTheDocument();
});

// A person with something on two sides has a section for each, named by the person and the side: at a narrow width the drawer opens
// on the person, so Show message has to find it from either section.
test("Show message on a due-soon to-do in a sided section opens that section's message at a narrow width", async () => {
  vi.unstubAllGlobals();
  const user = userEvent.setup();
  const side = (id: string, name: string) => ({ side: id, side_name: name });
  const north = robin({
    ...side("PRJ-1", "Northfield"),
    questions: [question("Q-1", "Is the index final?", { status: "sent", sent: "2026-10-08", waiting_days: 2 })],
    actions: [action("ACT-2", "Order the signs", { due: "2020-10-14", due_soon: true, side: "PRJ-1", side_name: "Northfield" })],
    message: "Hi Robin,\n\n- Order the signs\n\nThanks!",
    to_send: 1,
  });
  fakeApi({ ...routes, "GET followups": () => [tess({ questions: [question("Q-9", "Is the paper in?", { status: "sent", sent: "2026-10-08", waiting_days: 2 })] }), north] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click(await screen.findByRole("button", { name: "Show message to Robin Sample" }));
  expect(await box()).toHaveValue(north.message);
  expect(screen.queryByRole("textbox", { name: /Message to Tess Example/ })).toBeNull();
});
