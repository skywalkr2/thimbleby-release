import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { reveal, useReveal } from "../lib/reveal";
import { fakeApi, renderApp, snapshotOf } from "../test-utils";
import { HoldNote, HoldPill, useHold } from "./OnHold";

const person = (id: string, name: string): S["PersonView"] => ({ id, version: 1, name, role: null, org: null, aliases: [], status: "active", is_pm: false, track_only: false, open_items: 0, waiting_on_them: 0 });
const people = [person("P-1", "Quinn Sample"), person("P-2", "Robin Sample"), person("P-3", "Sam Twin"), person("P-4", "Sam Twin")];

function Listener(props: { on: (id: string) => void }) {
  useReveal("person", (id) => {
    props.on(id);
    return true;
  });
  return null;
}

test("a person named in what a to-do waits for is a link to their group in Follow-ups", async () => {
  fakeApi({ "GET people": () => people });
  const user = userEvent.setup();
  const seen = vi.fn();
  renderApp(
    <>
      <Listener on={seen} />
      <HoldPill what="Quinn Sample's answer" due={null} />
    </>,
  );
  const link = await screen.findByRole("link", { name: "Quinn Sample" });
  expect(link).toHaveAttribute("href", expect.stringMatching(/#work\/followups$/));
  expect(screen.getByText(/Paused:/)).toHaveTextContent("Paused: Quinn Sample's answer");
  await user.click(link);
  expect(seen).toHaveBeenCalledWith("P-1");
});

test("words that name nobody, only a first name, or two people alike stay plain text", async () => {
  fakeApi({ "GET people": () => people });
  renderApp(
    <>
      <HoldPill what="the legal review" />
      <HoldPill what="Quinn's answer" />
      <HoldPill what="Sam Twin to reply" />
    </>,
  );
  await waitFor(() => expect(screen.getAllByText(/Paused:/)).toHaveLength(3));
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.queryByRole("link")).toBeNull();
  expect(reveal("person", "P-1")).toBe(false);
});

// ---- blocked: a hold that names its blocker ------------------------------------------------------------------------

type Blocker = NonNullable<S["TodoView"]["blocker"]>;
const blocker = (over: Partial<Blocker>): Blocker => ({ kind: "person", id: "P-1", name: "Quinn Sample", state: "waiting", ...over });

test("a to-do blocked on a person reads Blocked, waiting on them, with their name a link to their group in Follow-ups", async () => {
  const user = userEvent.setup();
  const seen = vi.fn();
  fakeApi({ "GET people": () => people });
  renderApp(
    <>
      <Listener on={seen} />
      <HoldNote on_hold="Quinn Sample" blocker={blocker({})} due="2026-10-01" />
    </>,
  );
  const pill = await screen.findByText(/Blocked, waiting on/);
  expect(pill).toHaveTextContent("Blocked, waiting on Quinn Sample");
  expect(pill).toHaveAttribute("title", expect.stringMatching(/^Was due .*1/));
  await user.click(screen.getByRole("link", { name: "Quinn Sample" }));
  expect(seen).toHaveBeenCalledWith("P-1");
});

test("a to-do blocked on an action names that action's words and links to its page", async () => {
  fakeApi({ "GET people": () => people });
  renderApp(<HoldNote on_hold="Send the index" blocker={blocker({ kind: "action", id: "ACT-7", name: "Send the index" })} />);
  const link = await screen.findByRole("link", { name: "Send the index" });
  expect(link).toHaveAttribute("href", expect.stringMatching(/#records\/action\/ACT-7$/));
  expect(link.closest("[data-pill]")).toHaveTextContent("Blocked, waiting on Send the index");
});

test("a to-do tied to a question says Waits on the question with who was asked and when it went out, linking to it", async () => {
  fakeApi({ "GET people": () => people });
  const tied = blocker({ kind: "question", id: "Q-4", name: "Can proof copies ship by Nov 3?", who: "Morgan Sample", sent: "2026-10-12" });
  const { unmount } = renderApp(<HoldNote on_hold="Can proof copies ship by Nov 3?" blocker={tied} />);
  const link = await screen.findByRole("link", { name: "Can proof copies ship by Nov 3?" });
  expect(link).toHaveAttribute("href", expect.stringMatching(/#records\/question\/Q-4$/));
  expect(link.closest("[data-pill]")).toHaveTextContent(/^Waits on: Can proof copies ship by Nov 3\? \(Morgan Sample, sent .*12\)$/);
  unmount();
  renderApp(<HoldNote on_hold="x" blocker={{ ...tied, sent: null }} />);
  expect((await screen.findByRole("link", { name: "Can proof copies ship by Nov 3?" })).closest("[data-pill]")).toHaveTextContent(
    "Waits on: Can proof copies ship by Nov 3? (Morgan Sample, not sent yet)",
  );
});

test("once the question is answered the note reads Unblocked with who answered and when, and a finished to-do says so", async () => {
  fakeApi({ "GET people": () => people });
  const answered = blocker({ kind: "question", id: "Q-4", name: "Can proof copies ship?", who: "Morgan Sample", state: "answered", answered: "2026-10-16" });
  const { unmount } = renderApp(<HoldNote on_hold={null} blocker={answered} />);
  expect(await screen.findByText(/^Unblocked: Morgan Sample answered .*16$/)).toBeInTheDocument();
  expect(screen.queryByRole("link")).toBeNull();
  unmount();
  renderApp(<HoldNote on_hold={null} blocker={blocker({ kind: "action", id: "ACT-7", name: "Send the index", state: "done" })} />);
  expect(await screen.findByText("Unblocked: Send the index is done")).toBeInTheDocument();
});

test("a hold with only words still reads Paused, and no hold shows nothing", async () => {
  fakeApi({ "GET people": () => people });
  const { container, unmount } = renderApp(<HoldNote on_hold="the legal review" blocker={null} />);
  expect(await screen.findByText("Paused: the legal review")).toBeInTheDocument();
  unmount();
  const empty = renderApp(<HoldNote on_hold={null} blocker={null} />);
  expect(empty.container).toHaveTextContent("");
  expect(container).toBeTruthy();
});

// ---- the picker on Pause -----------------------------------------------------------------------------------------

function Harness(props: { id: string; repeats?: boolean }) {
  const hold = useHold({ id: props.id, repeat: props.repeats ? { phrase: "every Friday" } : undefined });
  return (
    <>
      <button type="button" onClick={hold.entry.run}>
        {hold.entry.label}
      </button>
      {hold.form}
    </>
  );
}

const section = (over: Partial<S["FollowupSection"]>): S["FollowupSection"] => ({ person: "P-2", name: "Robin Sample", is_pm: false, questions: [], actions: [], message: "", to_send: 0, ...over });
const action = (id: string, text: string): S["FollowupAction"] => ({ id, text, due: null, project_name: "", told: null, to_send: true, told_days: null, followed_up: null, chase_due: false, chases: 0 });
const question = (id: string, title: string): S["FollowupQuestion"] => ({ id, title, text: "", links: [], kind: "question", status: "sent", sent: "2026-10-12", waiting_days: 3, chase_due: false, chases: 0, about: null, options: [] });

const pickerRoutes = {
  "GET people": () => people,
  "GET followups": () => [
    section({
      actions: [action("ACT-1", "Send the index"), action("ACT-2", "Approve the cover")],
      questions: [question("Q-4", "Can proof copies ship by Nov 3?")],
    }),
  ],
};

test("Pause offers people, the other to-dos and the open questions to pick from, never to type, and not the to-do itself", async () => {
  const user = userEvent.setup();
  fakeApi(pickerRoutes);
  renderApp(<Harness id="ACT-1" />);
  await user.click(screen.getByRole("button", { name: "Pause" }));
  const field = screen.getByRole("textbox", { name: "What is it waiting for?" });
  expect(field).toHaveFocus();
  const pick = screen.getByRole("combobox", { name: "Or pick what it waits on" });
  await waitFor(async () => expect(within(await snapshotOf(pick)).getAllByRole("option").length).toBeGreaterThan(5));
  const groups = within(await snapshotOf(pick));
  expect(groups.getByRole("group", { name: "People" })).toHaveTextContent("Quinn Sample");
  expect(groups.getByRole("group", { name: "To-dos" })).toHaveTextContent("Approve the cover");
  expect(groups.getByRole("group", { name: "To-dos" })).not.toHaveTextContent("Send the index");
  expect(groups.getByRole("group", { name: "Questions" })).toHaveTextContent("Can proof copies ship by Nov 3?");
});

test("picking a person puts the to-do on hold for them with no words typed, and Undo puts the old hold back", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    ...pickerRoutes,
    "POST actions/ACT-1/hold": () => ({ ok: "ACT-1", previous: null }),
    "POST actions/ACT-1/hold/restore": () => ({ ok: "ACT-1" }),
  });
  renderApp(<Harness id="ACT-1" />);
  await user.click(screen.getByRole("button", { name: "Pause" }));
  const submit = screen.getAllByRole("button", { name: "Pause" }).find((b) => (b as HTMLButtonElement).type === "submit")!;
  expect(submit).toBeDisabled();
  const pick = screen.getByRole("combobox", { name: "Or pick what it waits on" });
  await waitFor(async () => expect(within(await snapshotOf(pick)).getAllByRole("option").length).toBeGreaterThan(5));
  await user.selectOptions(pick, "P-1");
  expect(submit).toBeEnabled();
  await user.click(submit);
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/hold")?.body).toEqual({ waiting_for: "", on: "P-1" }));
  expect(await screen.findByText("Paused, waiting for Quinn Sample.")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/hold/restore")?.body).toEqual({ hold: null }));
});

test("picking a to-do or a question sends its id with whatever words were typed", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ ...pickerRoutes, "POST actions/ACT-1/hold": () => ({ ok: "ACT-1", previous: null }) });
  renderApp(<Harness id="ACT-1" />);
  await user.click(screen.getByRole("button", { name: "Pause" }));
  const pick = screen.getByRole("combobox", { name: "Or pick what it waits on" });
  await waitFor(async () => expect(within(await snapshotOf(pick)).getAllByRole("option").length).toBeGreaterThan(5));
  await user.selectOptions(pick, "Q-4");
  await user.type(screen.getByRole("textbox", { name: "What is it waiting for?" }), "the printer");
  await user.click(screen.getAllByRole("button", { name: "Pause" }).find((b) => (b as HTMLButtonElement).type === "submit")!);
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/hold")?.body).toEqual({ waiting_for: "the printer", on: "Q-4" }));
});

test("pausing a chore that repeats asks until when, not what it is waiting for, and offers no one to wait on", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ ...pickerRoutes, "POST actions/ACT-1/hold": () => ({ ok: "ACT-1", previous: null }) });
  renderApp(<Harness id="ACT-1" repeats />);
  await user.click(screen.getByRole("button", { name: "Pause" }));
  expect(await screen.findByRole("textbox", { name: "Paused until when?" })).toBeInTheDocument();
  expect(screen.queryByText("What is it waiting for?")).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Or pick what it waits on" })).toBeNull();
  await user.type(screen.getByRole("textbox", { name: "Paused until when?" }), "after the holidays");
  await user.click(screen.getAllByRole("button", { name: "Pause" }).find((b) => (b as HTMLButtonElement).type === "submit")!);
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/hold")?.body).toEqual({ waiting_for: "after the holidays" }));
});

test("the to-dos Pause offers are written as the lists write them: a day in the words is a day, never year-month-day", async () => {
  const user = userEvent.setup();
  fakeApi({
    ...pickerRoutes,
    "GET followups": () => [section({ actions: [action("ACT-1", "Send the index"), action("ACT-2", "Send the venue list by 2026-11-02.")], questions: [question("Q-4", "Can it ship by 2026-11-03?")] })],
  });
  renderApp(<Harness id="ACT-1" />);
  await user.click(screen.getByRole("button", { name: "Pause" }));
  const pick = screen.getByRole("combobox", { name: "Or pick what it waits on" });
  await waitFor(async () => expect(within(await snapshotOf(pick)).getAllByRole("option").length).toBeGreaterThan(3));
  expect(pick.textContent).not.toMatch(/2026-11-0\d/);
  expect(within(await snapshotOf(pick)).getByRole("group", { name: "To-dos" })).toHaveTextContent(/Send the venue list, due|Send the venue list by \w{3}, Nov 2/);
});

test("words typed while a pause is still being saved are kept when the form is opened again", async () => {
  const user = userEvent.setup();
  let answer: (value: unknown) => void = () => undefined;
  const held = new Promise((resolve) => (answer = resolve));
  const calls = fakeApi({ ...pickerRoutes, "POST actions/ACT-1/hold": () => held });
  renderApp(<Harness id="ACT-1" />);
  await user.click(screen.getByRole("button", { name: "Pause" }));
  const field = screen.getByRole("textbox", { name: "What is it waiting for?" });
  await user.type(field, "the printer");
  await user.click(screen.getAllByRole("button", { name: "Pause" }).find((b) => (b as HTMLButtonElement).type === "submit")!);
  await waitFor(() => expect(calls.some((c) => c.route === "POST actions/ACT-1/hold")).toBe(true));
  await user.type(field, " again");
  answer({ ok: "ACT-1", previous: null });
  expect(await screen.findByText("Paused, waiting for the printer.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByRole("textbox", { name: "What is it waiting for?" })).toBeNull());
  await user.click(screen.getByRole("button", { name: "Pause" }));
  expect(screen.getByRole("textbox", { name: "What is it waiting for?" })).toHaveValue("the printer again");
});

test("a long reason for a pause is written whole, with a space each side of the name that is a link (S-2827)", async () => {
  fakeApi({ "GET people": () => people });
  const what = "word from Quinn Sample in writing that the hall is ours for the whole of the second weekend, with the keys and the code";
  renderApp(<HoldPill what={what} />);
  const link = await screen.findByRole("link", { name: "Quinn Sample" });
  const pill = link.closest("[data-pill]")!;
  expect(pill).toHaveTextContent(`Paused: ${what}`);
  expect(link.previousSibling?.textContent).toMatch(/ $/);
  expect(link.nextSibling?.textContent).toMatch(/^ /);
  // The mark is a run of words that wraps where they do, never a flex line, which drops the spaces beside the link.
  expect(pill.className).toMatch(/wraps/);
});
