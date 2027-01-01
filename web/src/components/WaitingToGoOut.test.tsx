import "@testing-library/jest-dom/vitest";
import { act as inAct, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import type { Act } from "../lib/acts";
import { actFixture, actsAnswer, recipient } from "../lib/acts-fixtures";
import { reveal, revealOrKeep } from "../lib/reveal";
import { besidePane, fakeApi, Refuse, renderApp, type Routes } from "../test-utils";
import { FollowUps } from "./FollowUps";

// Waiting to go out, now Follow-ups' To send tab (design 7.4, 6.12): one line for each thing that will leave, its state in
// words and an icon, its one button; the one chosen in full beside the list, with its exact content, its target, the recipients
// called out to acknowledge by name, and Approve and send, which confirms and then says yes on exactly what is shown and sends.
// The guards are the ones the screen had on its own.

afterEach(() => vi.unstubAllGlobals());

/** The exact-send check the review asks for before Approve and send or Copy: every recipient and address read. */
const tickReview = async () => {
  const box = await screen.findByRole("checkbox", { name: "I checked every recipient and address" });
  if (!(box as HTMLInputElement).checked) await userEvent.click(box);
};

function show(acts: Act[], extra: Routes = {}) {
  besidePane();
  const calls = fakeApi({ "GET acts": (_b, q) => actsAnswer(acts, q), "GET followups": () => [], ...extra });
  const view = renderApp(<FollowUps />);
  return { calls, client: view.client };
}

const sent = (status: Act["status"] = "sent") => ({ id: "XACT-1", status, reason: null, changeset: null });

describe("nothing waiting", () => {
  test("the To send tab is Follow-ups' own: nothing is listed to approve and the screen says nobody is waiting", async () => {
    show([]);
    expect(screen.getByRole("heading", { level: 1, name: "Follow-ups" })).toBeInTheDocument();
    expect(await screen.findByText("A follow-up starts when you ask someone for something in mail you send, hand in a message or add a to-do for someone. It shows here until they answer.")).toBeInTheDocument();
    // With nothing on any tab the tabs change nothing, so they are not drawn.
    expect(screen.queryByRole("button", { name: /^To send/ })).toBeNull();
    expect(screen.queryByRole("list", { name: "Waiting to go out" })).toBeNull();
  });

  test("acts that have gone out or been taken back are not listed", async () => {
    show([actFixture({ status: "sent" }), actFixture({ id: "XACT-2", status: "withdrawn" })]);
    expect(await screen.findByText("A follow-up starts when you ask someone for something in mail you send, hand in a message or add a to-do for someone. It shows here until they answer.")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Waiting to go out" })).toBeNull();
  });
});

describe("what stands beside a message before the yes", () => {
  const mail = { source: "mail", label: "Home mail", status: "stale" as const, last_checked_at: "2026-10-18T20:10:00Z", unprocessed: 0, tied_older: 0 };
  const coverage: S["WeekAheadView"]["coverage"] = { state: "preparing", sources: [mail], gaps: ["mail"], unprocessed: 0, new_unprocessed: 0, checked_by: mail.last_checked_at };
  const week = { "GET week-ahead": () => ({ first: "2026-10-19", last: "2026-10-25", state: "rules", rows: [], read_again: true, days_off: [], working_days: 5, coverage }) };

  test("the week's message says which source it was written without; another message doesn't", async () => {
    show([actFixture({ week: "WEEK-1" })], week);
    expect(await screen.findByText(/^Home mail hasn't been read since .+\. This may leave something out\.$/)).toBeInTheDocument();
    cleanup();
    show([actFixture()], week);
    await screen.findByRole("checkbox", { name: "I checked every recipient and address" });
    expect(document.querySelector("[data-source-behind]")).toBeNull();
  });

  test("one a code was left out of says so", async () => {
    show([actFixture({ secret_left_out: true })]);
    expect(await screen.findByText(/was left out of this draft/)).toBeInTheDocument();
  });
});

describe("the To send tab holds what waits to go out with the messages to send", () => {
  const person = (): S["FollowupSection"] => ({
    person: "PER-2",
    name: "Robin Sample",
    is_pm: false,
    questions: [
      { id: "Q-1", title: "Is the index final?", text: "", links: [], kind: "question", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [] },
    ],
    actions: [],
    message: "Hi Robin,\n\nIs the index final?\n\nThanks!",
    to_send: 1,
  });

  test("the acts come first under their own heading, and a person's message to copy is below them in the same list", async () => {
    show([actFixture()], { "GET followups": () => [person()] });
    const waiting = await screen.findByRole("list", { name: "Waiting to go out" });
    expect(within(waiting).getByText("Message to Ana Example")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Waiting to go out" })).toBeInTheDocument();
    const row = await screen.findByRole("listitem", { name: "Robin Sample" });
    // The line opens the person's message; the Copy is in the detail, not on the line.
    expect(within(row).queryByRole("button", { name: "Copy message" })).toBeNull();
    // Both are in the one tab, and the act is the one chosen beside the list.
    expect(screen.getByRole("button", { name: /^To send/ })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByRole("complementary", { name: "Message to Ana Example" })).toBeInTheDocument();
  });

  test("choosing the person's line shows their message in the same pane, and choosing the act shows the act again", async () => {
    const user = userEvent.setup();
    show([actFixture()], { "GET followups": () => [person()] });
    await screen.findByRole("complementary", { name: "Message to Ana Example" });
    await user.click(within(await screen.findByRole("listitem", { name: "Robin Sample" })).getByRole("button", { name: /Robin Sample/ }));
    expect(await screen.findByRole("complementary", { name: "Robin Sample" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve and send" })).toBeNull();
    await user.click(within(await screen.findByRole("list", { name: "Waiting to go out" })).getByRole("button", { name: "Review and send" }));
    expect(await screen.findByRole("complementary", { name: "Message to Ana Example" })).toBeInTheDocument();
  });

  test("the other tabs list only follow-ups: no act is shown under Later or Waiting on them", async () => {
    const user = userEvent.setup();
    show([actFixture()], { "GET followups": () => [person()] });
    await screen.findByRole("list", { name: "Waiting to go out" });
    await user.click(screen.getByRole("button", { name: /^Waiting on them/ }));
    expect(screen.queryByRole("list", { name: "Waiting to go out" })).toBeNull();
  });
});

describe("the list", () => {
  test("a line for each act names its target in plain words, with its state as a word, and one button", async () => {
    show([
      actFixture(),
      actFixture({ id: "XACT-2", kind: "calendar", calendar: "Planning", when: "2026-10-23 10:00", parts: { title: "Planning call" }, recipients: [], status: "approved" }),
      actFixture({ id: "XACT-3", kind: "file", folder: "Reports", parts: { body: "Totals" }, recipients: [] }),
    ]);
    const list = await screen.findByRole("list", { name: "Waiting to go out" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    expect(within(rows[0]).getByText("Message to Ana Example")).toBeInTheDocument();
    expect(within(rows[0]).getByText("To approve")).toBeInTheDocument();
    expect(within(rows[0]).getByRole("button", { name: "Review and send" })).toBeInTheDocument();
    expect(within(rows[1]).getByText("Calendar entry on Planning")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Approved")).toBeInTheDocument();
    expect(within(rows[2]).getByText("File for Reports")).toBeInTheDocument();
  });

  test.each([
    ["draft", "To approve", "Review and send"],
    ["approved", "Approved", "Review and send"],
    ["stale", "Changed", "Look again"],
    ["failed", "Not sent", "Review and send"],
    ["uncertain", "Unsure", "Check it"],
  ] as const)("a %s act says %s, with an icon beside the word, and its button is %s", async (status, word, button) => {
    show([actFixture({ status, failure: status === "failed" ? { unclear: false, kind: "outage", reason: "The service was down.", at: "2026-10-22T09:00:00Z" } : null })]);
    const row = (await screen.findByRole("list", { name: "Waiting to go out" })).querySelector("li") as HTMLElement;
    const pill = within(row).getByText(word);
    expect(pill.closest("[data-tone]")?.querySelector("svg")).not.toBeNull();
    expect(within(row).getByRole("button", { name: button })).toBeInTheDocument();
  });

  test("an act being sent has no button, only its state", async () => {
    show([actFixture({ status: "sending" })]);
    const row = (await screen.findByRole("list", { name: "Waiting to go out" })).querySelector("li") as HTMLElement;
    expect(within(row).getByText("Sending")).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: /Review|Check|Look/ })).toBeNull();
  });

  test("the first act is chosen and its exact content is shown as plain text, every part, beside the list", async () => {
    show([actFixture({ parts: { subject: "The <b>proofs</b>", body: "Line one.\n\nLine two." } })]);
    const pane = await screen.findByRole("complementary", { name: "Message to Ana Example" });
    expect(within(pane).getByText("Subject")).toBeInTheDocument();
    expect(within(pane).getByText("The <b>proofs</b>")).toBeInTheDocument();
    expect(pane.querySelector("b")).toBeNull();
    expect(pane.querySelector('[data-part="body"]')?.textContent).toBe("Line one.\n\nLine two.");
  });

  test("the target is shown in full: each recipient by name with the address as it is now, and the channel", async () => {
    show([actFixture({ recipients: [recipient(), recipient({ key: "PER-3", person: "PER-3", name: "Ben Example", address: "ben@example.com", role: "cc" })] })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText("To: Ana Example, ana@example.com")).toBeInTheDocument();
    expect(within(pane).getByText("Copy: Ben Example, ben@example.com")).toBeInTheDocument();
    expect(within(pane).getByText("Goes by Test channel")).toBeInTheDocument();
  });

  test("Withdraw is in the menu and takes it back at once, with Undo", async () => {
    const user = userEvent.setup();
    const { calls } = show([actFixture()], {
      "POST acts/XACT-1/withdraw": () => ({ id: "XACT-1", status: "withdrawn", reason: null, changeset: "CS-9" }),
      "POST changesets/CS-9/undo": () => ({}),
    });
    const row = (await screen.findByRole("list", { name: "Waiting to go out" })).querySelector("li") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: /More actions for/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Take it back" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST acts/XACT-1/withdraw")).toBe(true));
    await user.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-9/undo")).toBe(true));
  });
});

describe("links in what will go", () => {
  const https = "https:" + "//";
  test("each address in the content is listed with the domain it really goes to, before Approve and send is used", async () => {
    const trick = `${https}bank.example.com@other.example.net/pay?id=1`;
    show([actFixture({ parts: { body: `Pay at ${trick}, then see ${https}docs.example.org/help.` } })]);
    const pane = await screen.findByRole("complementary");
    const section = within(pane).getByRole("region", { name: "Where its links go" });
    const rows = within(section).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("other.example.net");
    expect(rows[0]).toHaveTextContent(trick);
    expect(rows[1]).toHaveTextContent("docs.example.org");
    expect(within(pane).getByRole("button", { name: /Approve and send|Copy/ })).toBeInTheDocument();
  });

  test("content with no address has no such section", async () => {
    show([actFixture({ parts: { body: "No links here." } })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).queryByRole("region", { name: "Where its links go" })).toBeNull();
  });
});

describe("Approve and send", () => {
  test("a recipient called out must be acknowledged by name before Approve and send is offered", async () => {
    const user = userEvent.setup();
    show([actFixture({ recipients: [recipient({ reasons: ["new", "outside"] })] })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeDisabled();
    expect(within(pane).getByText("Tick each one above first.")).toBeInTheDocument();
    expect(within(pane).getByText("You haven't written to them before.")).toBeInTheDocument();
    expect(within(pane).getByText("They are outside the people in your workspace.")).toBeInTheDocument();
    await user.click(within(pane).getByRole("checkbox", { name: "I know about Ana Example (ana@example.com)" }));
    await tickReview();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeEnabled();
  });

  const alarm = { key: "code:3f9a", name: "the alarm code" };
  const twoReaders = [recipient(), recipient({ key: "team@example.com", person: null, name: "team@example.com", address: "team@example.com" })];

  test("a stored code is a line of its own that names it and everyone who gets it, and goes in the yes by its key", async () => {
    const user = userEvent.setup();
    const { calls } = show([actFixture({ codes: [alarm], recipients: twoReaders })], {
      "POST acts/XACT-1/approve": () => ({ id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" }),
      "POST acts/XACT-1/send": () => sent(),
    });
    const pane = await screen.findByRole("complementary");
    await tickReview();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeDisabled();
    await user.click(within(pane).getByRole("checkbox", { name: "Give the alarm code to Ana Example and team@example.com" }));
    await user.click(within(pane).getByRole("button", { name: "Approve and send" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Send" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST acts/XACT-1/send")).toBe(true));
    expect(calls.find((c) => c.route === "POST acts/XACT-1/approve")?.body).toEqual({ fingerprint: "fp-1", acknowledged: ["code:3f9a"] });
  });

  test("a tick on a code covers only the draft it was given on: a change to it asks again", async () => {
    const user = userEvent.setup();
    let act = actFixture({ codes: [alarm] });
    const { client } = show([], { "GET acts": (_b, q) => actsAnswer([act], q) });
    const line = () => screen.findByRole("checkbox", { name: "Give the alarm code to Ana Example" });
    await user.click(await line());
    expect(await line()).toBeChecked();
    act = { ...act, version: 2, fingerprint: "fp-2" };
    await inAct(() => client.invalidateQueries({ queryKey: ["acts"] }));
    await waitFor(async () => expect(await line()).not.toBeChecked());
  });

  test("a tick on a code is for its value: another one under the same name asks again", async () => {
    const user = userEvent.setup();
    let act = actFixture({ codes: [alarm] });
    const { client } = show([], { "GET acts": (_b, q) => actsAnswer([act], q) });
    const line = () => screen.findByRole("checkbox", { name: "Give the alarm code to Ana Example" });
    await user.click(await line());
    expect(await line()).toBeChecked();
    act = { ...act, codes: [{ ...alarm, key: "code:77c1" }] };
    await inAct(() => client.invalidateQueries({ queryKey: ["acts"] }));
    await waitFor(async () => expect(await line()).not.toBeChecked());
  });

  test.each([
    [{ kind: "file", action: "write", folder: "Shared" }, "everyone who can open the folder Shared"],
    [{ kind: "calendar", action: "create", calendar: "Team", title: "Studio opens" }, "everyone who can see the calendar entry"],
    [{ kind: "calendar", action: "answer", answer: "accepted" }, "whoever sent the invitation"],
    [{ kind: "mailbox", action: "move", folder: "Studio" }, "everyone who can open the mailbox"],
  ] as [Partial<Act>, string][])("a code in something with no recipients says who can read it (%#)", async (what, who) => {
    show([actFixture({ ...what, recipients: [], codes: [alarm] })]);
    expect(await screen.findByRole("checkbox", { name: `Give the alarm code to ${who}` })).toBeInTheDocument();
  });

  test("a yes refused over a code stored since the draft was opened reads the draft again, so the code is there to tick", async () => {
    const user = userEvent.setup();
    let act = actFixture();
    show([], {
      "GET acts": (_b, q) => actsAnswer([act], q),
      "POST acts/XACT-1/approve": () => {
        act = { ...act, codes: [alarm] };
        throw new Refuse(409, "tick the alarm code first");
      },
    });
    const pane = await screen.findByRole("complementary");
    await tickReview();
    await user.click(within(pane).getByRole("button", { name: "Approve and send" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Send" }));
    expect(await screen.findByRole("checkbox", { name: "Give the alarm code to Ana Example" })).not.toBeChecked();
  });

  test("an act that went stale over a code says so", async () => {
    show([actFixture({ status: "stale", why: ["code"], codes: [alarm] })]);
    expect(await screen.findByText(/the passwords and codes it gives away/)).toBeInTheDocument();
  });

  test("a recipient outside the limit of a message the draft may use is called out with that message's title", async () => {
    show([actFixture({ recipients: [recipient({ reasons: ["limited"], limited_by: "Vendor audit" })] })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText(/This may use something from "Vendor audit"/)).toBeInTheDocument();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeDisabled();
  });

  test("an address taken from an email says so at the step that uses it, and one that was not says nothing", async () => {
    show([actFixture({ recipients: [recipient({ reasons: ["untrusted"] })] })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText("From an email; check the address before you send.")).toBeInTheDocument();
    cleanup();
    show([actFixture({ recipients: [recipient({ reasons: ["new"] })] })]);
    const other = await screen.findByRole("complementary");
    expect(within(other).queryByText(/From an email/)).toBeNull();
  });

  test("it confirms in words, then says yes on the fingerprint shown with the acknowledgements, then sends", async () => {
    const user = userEvent.setup();
    const { calls } = show([actFixture({ fingerprint: "fp-shown", recipients: [recipient({ reasons: ["untrusted"] })] })], {
      "POST acts/XACT-1/approve": () => ({ id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" }),
      "POST acts/XACT-1/send": () => sent(),
    });
    const pane = await screen.findByRole("complementary");
    await user.click(within(pane).getByRole("checkbox", { name: /I know about Ana Example/ }));
    await tickReview();
    await user.click(within(pane).getByRole("button", { name: "Approve and send" }));
    const dialog = await screen.findByRole("dialog", { name: "Send this message to Ana Example now?" });
    // Nothing has gone before the person says so.
    expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: "Send" }));
    await waitFor(() => expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(2));
    const posts = calls.filter((c) => c.route.startsWith("POST"));
    expect(posts.map((c) => c.route)).toEqual(["POST acts/XACT-1/approve", "POST acts/XACT-1/send"]);
    expect(posts[0].body).toEqual({ fingerprint: "fp-shown", acknowledged: ["PER-2"] });
    expect(posts[1].body).toEqual({ fingerprint: "fp-shown", acknowledged: ["PER-2"] });
    expect(await screen.findByText("Sent the message to Ana Example.")).toBeInTheDocument();
  });

  test.each([
    { owed: "nothing was owed", replies: null, status: "sent", said: "Sent the message to Ana Example.", undo: false },
    { owed: "one to-do was", replies: { count: 1, changeset: "CS-9" }, status: "sent", said: "Sent the message to Ana Example. The to-do to reply is done, and Undo opens it again.", undo: true },
    { owed: "two were", replies: { count: 2, changeset: "CS-9" }, status: "sent", said: "Sent the message to Ana Example. The 2 to-dos to reply are done, and Undo opens them again.", undo: true },
    { owed: "one is, and it is still on its way", replies: { count: 1, changeset: null }, status: "sending", said: /^Still sending the message to Ana Example\..*the to-do to reply is done once it has gone\.$/, undo: false },
    { owed: "one is, and nobody can tell whether it went", replies: { count: 1, changeset: null }, status: "uncertain", said: /The to-do to reply stays open until then\.$/, undo: false },
  ] as const)("sending a reply says what became of the to-do when $owed (S-3224)", async ({ replies, status, said, undo }) => {
    const user = userEvent.setup();
    const { calls } = show([actFixture()], {
      "POST acts/XACT-1/approve": () => ({ id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" }),
      "POST acts/XACT-1/send": () => ({ ...sent(status), replies }),
      "POST changesets/CS-9/undo": () => ({ undone: true }),
    });
    await tickReview();
    await user.click(await screen.findByRole("button", { name: "Approve and send" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Send" }));
    const words = await screen.findByText(said);
    const toast = words.closest<HTMLElement>("[role=status], li, .toast") ?? words.parentElement!;
    if (!undo) return expect(within(toast).queryByRole("button", { name: /^Undo/ })).toBeNull();
    // Undo opens the to-dos again; the message is not asked back.
    await user.click(await screen.findByRole("button", { name: /^Undo/ }));
    await waitFor(() => expect(calls.some((c) => c.route.startsWith("POST") && c.route.includes("CS-9"))).toBe(true));
    expect(calls.some((c) => c.route === "POST acts/XACT-1/undo")).toBe(false);
  });

  test("saying a reply was sent says its to-do is done too (S-3224)", async () => {
    const user = userEvent.setup();
    show([actFixture({ status: "uncertain" })], {
      "POST acts/XACT-1/settle": () => ({ ...sent(), changeset: "CS-5", replies: { count: 1, changeset: "CS-5" } }),
    });
    await user.click(await screen.findByRole("button", { name: "It went through" }));
    expect(await screen.findByText("Marked the message to Ana Example as sent. The to-do to reply is done too, and Undo opens it again.")).toBeInTheDocument();
  });

  test("Cancel in the confirm sends nothing", async () => {
    const user = userEvent.setup();
    const { calls } = show([actFixture()]);
    await tickReview();
    await user.click(await screen.findByRole("button", { name: "Approve and send" }));
    const dialog = await screen.findByRole("dialog", { name: "Send this message to Ana Example now?" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
  });

  test("an act that already has the yes is only sent", async () => {
    const user = userEvent.setup();
    const { calls } = show([actFixture({ status: "approved", recipients: [recipient({ reasons: ["new"] })] })], { "POST acts/XACT-1/send": () => sent() });
    const pane = await screen.findByRole("complementary");
    expect(within(pane).queryByRole("checkbox")).toBeNull();
    await user.click(within(pane).getByRole("button", { name: "Approve and send" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Send" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST acts/XACT-1/send")).toBe(true));
    expect(calls.some((c) => c.route === "POST acts/XACT-1/approve")).toBe(false);
  });

  test("a send that fails says why, and one that the server refuses says what it says", async () => {
    const user = userEvent.setup();
    show([actFixture()], {
      "POST acts/XACT-1/approve": () => new Refuse(409, "this act is different from the one you were shown; look at it again"),
    });
    await tickReview();
    await user.click(await screen.findByRole("button", { name: "Approve and send" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Send" }));
    expect(await screen.findByText(/different from the one you were shown/)).toBeInTheDocument();
  });

  test("a channel's refusal is told in the toast", async () => {
    const user = userEvent.setup();
    show([actFixture({ status: "approved" })], {
      "POST acts/XACT-1/send": () => ({ id: "XACT-1", status: "failed", reason: "The service was down.", changeset: null }),
    });
    await user.click(await screen.findByRole("button", { name: "Approve and send" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Send" }));
    expect(await screen.findByText("It didn't go out: The service was down.")).toBeInTheDocument();
  });

  test("content that still names the assistant is not offered", async () => {
    show([actFixture({ withheld: "The message to Ana still names the assistant." })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText("The message to Ana still names the assistant.")).toBeInTheDocument();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeDisabled();
  });
});

describe("a message held for crediting the assistant, or without a subject", () => {
  test("it waits with Edit draft and the name is a person, and saying so adds them and asks for the person's yes", async () => {
    const user = userEvent.setup();
    const held = actFixture({ withheld: "Held back: the message to Ana credits Echo.", credited_name: "Echo" });
    const { calls } = show([held], {
      "POST acts/XACT-1/name-is-a-person": () => ({ ...held, withheld: null, credited_name: null }),
    });
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeDisabled();
    expect(within(pane).getByRole("button", { name: "Edit draft" })).toBeInTheDocument();
    await user.click(within(pane).getByRole("button", { name: "Echo is a person" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST acts/XACT-1/name-is-a-person")).toBe(true));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(calls.some((c) => c.route.endsWith("/send"))).toBe(false);
  });

  test("Reword saves the parts as the person wrote them, against the version they saw", async () => {
    const user = userEvent.setup();
    const held = actFixture({ version: 4, withheld: "Held back.", credited_name: "Echo" });
    const { calls } = show([held], { "POST acts/XACT-1/edit": () => ({ ...held, version: 5, withheld: null }) });
    await user.click(await screen.findByRole("button", { name: "Edit draft" }));
    const body = await screen.findByLabelText("Message");
    expect(screen.getByLabelText("Subject")).toHaveValue("The proofs");
    await user.clear(body);
    await user.type(body, "It ships Monday.");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST acts/XACT-1/edit")).toBe(true));
    expect(calls.find((c) => c.route === "POST acts/XACT-1/edit")?.body).toEqual({
      read_version: 4,
      parts: { subject: "The proofs", body: "It ships Monday." },
    });
  });

  test("a message with no subject can't be approved until one is written", async () => {
    show([actFixture({ parts: { body: "The proofs ship on Monday." } })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText(/has no subject/)).toBeInTheDocument();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeDisabled();
    expect(within(pane).getByRole("button", { name: "Edit draft" })).toBeInTheDocument();
  });
});

describe("an act the person sends themselves", () => {
  const byHand = (over: Partial<Act> = {}) => actFixture({ channel: "copy", channel_label: "Copy", ...over });

  test("it has Copy and Mark sent instead of Approve and send", async () => {
    show([byHand()]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).queryByRole("button", { name: "Approve and send" })).toBeNull();
    expect(within(pane).getByRole("button", { name: "Copy" })).toBeInTheDocument();
    expect(within(pane).getByRole("button", { name: "I've sent it" })).toBeDisabled();
    expect(within(pane).getByText(/copy it, send it, then mark it sent/)).toBeInTheDocument();
  });

  test("Copy says yes on what is shown, puts exactly that on the clipboard and sends nothing", async () => {
    const user = userEvent.setup();
    const { calls } = show([byHand({ fingerprint: "fp-copy" })], {
      "POST acts/XACT-1/approve": () => ({ id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" }),
      // Copy reads the yes back before the clipboard (S-0956): the server still holds it on the same content.
      "GET acts/XACT-1": () => byHand({ fingerprint: "fp-copy", status: "approved" }),
    });
    await user.click(await screen.findByRole("button", { name: "Copy" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST acts/XACT-1/approve")).toBe(true));
    expect(calls.find((c) => c.route === "POST acts/XACT-1/approve")?.body).toEqual({ fingerprint: "fp-copy", acknowledged: [] });
    expect(await navigator.clipboard.readText()).toBe("The proofs\n\nThe proofs ship on Monday.\n\nThanks.");
    expect(calls.some((c) => c.route.endsWith("/send"))).toBe(false);
  });

  // S-1380: the person copies the text and sends it themselves, so Copy works at once; the recipient tick stays for Approve and send.
  test("Copy needs no recipient tick: there is none beside it, Copy is enabled at once, and nothing is approved or copied until it is pressed", async () => {
    const plain = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
    const { calls } = show([byHand({ fingerprint: "fp-copy", recipients: [] })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).queryByRole("checkbox", { name: "I checked every recipient and address" })).toBeNull();
    expect(within(pane).getByRole("button", { name: "Copy" })).toBeEnabled();
    expect(plain).not.toHaveBeenCalled();
    expect(calls.some((c) => c.route === "POST acts/XACT-1/approve")).toBe(false);
  });

  test("a message that Thimbleby sends still waits for the tick, and its Approve and send is blocked without it", async () => {
    show([actFixture()]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByRole("checkbox", { name: "I checked every recipient and address" })).not.toBeChecked();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeDisabled();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toHaveAccessibleDescription("Tick that you checked every recipient and address first.");
  });

  test("a changed recipient address after the tick takes the tick back and Approve and send is blocked again", async () => {
    let acts = [actFixture({ fingerprint: "fp-1" })];
    const { client } = show(acts);
    await tickReview();
    expect(await screen.findByRole("button", { name: "Approve and send" })).toBeEnabled();
    acts = [actFixture({ fingerprint: "fp-2", recipients: [recipient({ address: "changed@example.com" })] })];
    // The list is read again, as the live stream makes it.
    fakeApi({ "GET acts": (_b, q) => actsAnswer(acts, q), "GET followups": () => [] });
    await inAct(() => client.invalidateQueries());
    await waitFor(() => expect(screen.getByRole("button", { name: "Approve and send" })).toBeDisabled());
    expect(screen.getByRole("checkbox", { name: "I checked every recipient and address" })).not.toBeChecked();
  });

  // S-0956: an act that changed since review is refused at the yes, so nothing is approved and nothing is copied.
  test("Copy on an act whose content changed since review leaves the clipboard untouched and nothing is approved", async () => {
    const user = userEvent.setup();
    let approved = false;
    show([byHand({ fingerprint: "fp-1" })], {
      "POST acts/XACT-1/approve": (b) => {
        if ((b as { fingerprint?: string }).fingerprint !== "fp-2") return new Refuse(409, "this act changed since you looked at it; look at it again");
        approved = true;
        return { id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" };
      },
      "GET acts/XACT-1": () => byHand({ fingerprint: "fp-2", status: approved ? "approved" : "draft" }),
    });
    const plain = vi.spyOn(navigator.clipboard, "writeText");
    await user.click(await screen.findByRole("button", { name: "Copy" }));
    expect(await screen.findByText(/changed since you looked at it/)).toBeInTheDocument();
    expect(plain).not.toHaveBeenCalled();
    expect(approved).toBe(false);
  });

  test("Mark sent is the person's answer, with Undo, and needs no confirm", async () => {
    const user = userEvent.setup();
    const { calls } = show([byHand({ status: "approved" })], {
      "POST acts/XACT-1/settle": () => ({ id: "XACT-1", status: "sent", reason: null, changeset: "CS-5" }),
      "POST changesets/CS-5/undo": () => ({}),
    });
    await user.click(await screen.findByRole("button", { name: "I've sent it" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST acts/XACT-1/settle")?.body).toEqual({ answer: "sent" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-5/undo")).toBe(true));
  });
});

describe("an act that went stale", () => {
  test("it says what changed and offers to look again before the yes, which comes after a fresh read", async () => {
    const user = userEvent.setup();
    const { calls } = show([actFixture({ status: "stale", why: ["target", "content"] })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText(/changed after you approved it: who it goes to and what will be sent/)).toBeInTheDocument();
    expect(within(pane).queryByRole("button", { name: "Approve and send" })).toBeNull();
    const before = calls.filter((c) => c.route.startsWith("GET acts?")).length;
    await user.click(within(pane).getByRole("button", { name: "Look again" }));
    expect(await within(pane).findByRole("button", { name: "Approve and send" })).toBeInTheDocument();
    expect(calls.filter((c) => c.route.startsWith("GET acts?")).length).toBeGreaterThan(before);
    expect(within(pane).getByText(/Here is how it reads now/)).toBeInTheDocument();
  });

  test("the row's button looks again and opens it, and the yes is then offered", async () => {
    const user = userEvent.setup();
    show([actFixture({ status: "stale", why: ["content"] })]);
    const row = (await screen.findByRole("list", { name: "Waiting to go out" })).querySelector("li") as HTMLElement;
    expect(within(row).getByText(/Changed: what will be sent/)).toBeInTheDocument();
    await user.click(within(row).getByRole("button", { name: "Look again" }));
    expect(await screen.findByRole("button", { name: "Approve and send" })).toBeInTheDocument();
  });
});

describe("failed and unsure", () => {
  test("a failure says why in the detail and the yes can be given again", async () => {
    show([actFixture({ status: "failed", failure: { unclear: false, kind: "auth", reason: "Sign in to Work mail again", at: "2026-10-22T09:00:00Z" } })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText("It didn't go out: Sign in to Work mail again")).toBeInTheDocument();
    expect(within(pane).getByText("Sign in again first, then approve it again.")).toBeInTheDocument();
    await tickReview();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeEnabled();
  });

  test("an unsure act has It went through and Try it again, and Try it again confirms", async () => {
    const user = userEvent.setup();
    const { calls } = show([actFixture({ status: "uncertain", why: ["lost_answer"] })], {
      "POST acts/XACT-1/settle": () => ({ id: "XACT-1", status: "sent", reason: null, changeset: "CS-2" }),
    });
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText(/Look in the place it would have gone/)).toBeInTheDocument();
    await user.click(within(pane).getByRole("button", { name: "Try it again" }));
    const dialog = await screen.findByRole("dialog", { name: "Send this message to Ana Example again?" });
    expect(calls.some((c) => c.route === "POST acts/XACT-1/settle")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Send" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST acts/XACT-1/settle")?.body).toEqual({ answer: "again" }));
  });

  test("It went through is the person's answer and needs no confirm", async () => {
    const user = userEvent.setup();
    const { calls } = show([actFixture({ status: "uncertain" })], {
      "POST acts/XACT-1/settle": () => ({ id: "XACT-1", status: "sent", reason: null, changeset: "CS-2" }),
    });
    await user.click(await screen.findByRole("button", { name: "It went through" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST acts/XACT-1/settle")?.body).toEqual({ answer: "sent" }));
  });
});

describe("opened from Today", () => {
  const two = () => [actFixture(), actFixture({ id: "XACT-2", kind: "file", folder: "Reports", parts: { body: "Totals" }, recipients: [], status: "failed", failure: { unclear: false, kind: "outage", reason: "Down.", at: "2026-10-22T09:00:00Z" } })];

  test("a line asked for before the list has loaded is the one chosen when it has", async () => {
    revealOrKeep("act", "XACT-2");
    show(two());
    expect(await screen.findByRole("complementary", { name: "File for Reports" })).toBeInTheDocument();
  });

  test("a line asked for while the screen is open is chosen, and the cursor goes into its detail", async () => {
    show(two());
    await screen.findByRole("complementary", { name: "Message to Ana Example" });
    reveal("act", "XACT-2");
    const pane = await screen.findByRole("complementary", { name: "File for Reports" });
    await waitFor(() => expect(pane.contains(document.activeElement)).toBe(true));
  });

  test("a line asked for while the list it was read from is older than the line is chosen once the list is read again", async () => {
    // A second act drafted in one visit: the screen opens with the list kept from the first visit, which doesn't hold the new
    // act, and reads it again; the request waits for that read instead of being dropped by the old list.
    besidePane();
    let acts = [actFixture()];
    let gate: Promise<void> | null = null;
    fakeApi({ "GET acts": async (_b, q) => (await gate, actsAnswer(acts, q)), "GET followups": () => [] });
    const { client } = renderApp(<FollowUps />);
    await screen.findByRole("complementary", { name: "Message to Ana Example" });
    let release = () => {};
    gate = new Promise((done) => (release = done));
    acts = two();
    void client.invalidateQueries({ queryKey: ["acts"] });
    reveal("act", "XACT-2");
    await new Promise((done) => setTimeout(done, 50)); // the list is being read again; the line isn't in the one kept
    release();
    expect(await screen.findByRole("complementary", { name: "File for Reports" })).toBeInTheDocument();
  });
});


describe("the lists ask the server for the states they show", () => {
  test("Waiting to go out asks for the states that wait, and what went out for the latest ten that went out or were taken back", async () => {
    const { calls } = show([actFixture()]);
    await screen.findByRole("list", { name: "Waiting to go out" });
    const asked = calls.filter((c) => c.route.startsWith("GET acts?")).map((c) => new URLSearchParams(c.route.split("?")[1]));
    const waiting = asked.find((q) => q.getAll("status").includes("draft"));
    expect(waiting?.getAll("status").sort()).toEqual(["approved", "draft", "failed", "sending", "stale", "uncertain"]);
    expect(waiting?.get("limit")).toBeNull();
    const went = asked.find((q) => q.getAll("status").includes("sent"));
    expect(went?.getAll("status").sort()).toEqual(["sent", "undone"]);
    expect(went?.get("limit")).toBe("10");
    expect(calls.some((c) => c.route === "GET acts")).toBe(false);
  });
});

describe("a stale act shows what changed", () => {
  const stale = (over: Partial<Act> = {}) =>
    actFixture({
      status: "stale",
      why: ["target", "content"],
      changes_known: true,
      changes: [
        { part: "target", field: "to", name: null, before: "ana@example.com", after: "ana.new@example.com" },
        { part: "content", field: "body", name: null, before: "The proofs ship on Monday.", after: "The proofs ship on Tuesday." },
      ],
      ...over,
    });

  test("each change names its field and gives the words the yes covered and the words now, before the person looks again", async () => {
    show([stale()]);
    const pane = await screen.findByRole("complementary");
    const section = within(pane).getByRole("region", { name: "What changed since you approved it" });
    const to = section.querySelector('[data-change="target:to"]') as HTMLElement;
    expect(within(to).getByText("Sent to")).toBeInTheDocument();
    expect(to.querySelector("[data-before]")).toHaveTextContent("You approved: ana@example.com");
    expect(to.querySelector("[data-after]")).toHaveTextContent("Now: ana.new@example.com");
    const body = section.querySelector('[data-change="content:body"]') as HTMLElement;
    expect(within(body).getByText("Message")).toBeInTheDocument();
    expect(body.querySelector("[data-before]")).toHaveTextContent("You approved: The proofs ship on Monday.");
    expect(body.querySelector("[data-after]")).toHaveTextContent("Now: The proofs ship on Tuesday.");
  });

  test("a thing that was not there says so, and a yes given before the words were kept says only the kind of change is shown", async () => {
    show([
      stale({
        changes_known: false,
        changes: [],
      }),
    ]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText(/before the exact words were kept/)).toBeInTheDocument();
    expect(within(pane).getByText(/changed after you approved it: who it goes to and what will be sent/)).toBeInTheDocument();
  });

  test("an act that is not stale shows no list of changes", async () => {
    show([actFixture()]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).queryByRole("region", { name: "What changed since you approved it" })).toBeNull();
  });
});

describe("an act that uses information from other sides", () => {
  const across = (over: Partial<Act> = {}) =>
    actFixture({ fingerprint: "fp-before", uses_sides: [{ id: "PRJ-1", name: "Salt Orchard" }, { id: "PRJ-2", name: "Home" }], uses_unknown_side: false, sides_allowed: false, ...over });

  test("it names each side by the person's own name and Approve waits for the tick", async () => {
    const user = userEvent.setup();
    const { calls } = show([across()]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText("Uses information from: Salt Orchard and Home")).toBeInTheDocument();
    const approve = within(pane).getByRole("button", { name: "Approve and send" });
    expect(approve).toBeDisabled();
    await user.click(within(pane).getByRole("checkbox", { name: "Allow information from Salt Orchard and Home in this message" }));
    await tickReview();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeEnabled();
    expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
  });

  test("the tick is recorded first, then the yes names the fingerprint that holds the sides, then it sends", async () => {
    const user = userEvent.setup();
    const { calls } = show([across()], {
      "POST acts/XACT-1/allow-sides": () => across({ fingerprint: "fp-after", sides_allowed: true }),
      "POST acts/XACT-1/approve": () => ({ id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" }),
      "POST acts/XACT-1/send": () => sent(),
    });
    const pane = await screen.findByRole("complementary");
    await user.click(within(pane).getByRole("checkbox", { name: /Allow information from/ }));
    await tickReview();
    await user.click(within(pane).getByRole("button", { name: "Approve and send" }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Send" }));
    await waitFor(() => expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(3));
    const posts = calls.filter((c) => c.route.startsWith("POST"));
    expect(posts.map((c) => c.route)).toEqual(["POST acts/XACT-1/allow-sides", "POST acts/XACT-1/approve", "POST acts/XACT-1/send"]);
    // The tick names the act the screen showed, so one that changed since is refused rather than allowed.
    expect(posts[0].body).toEqual({ allow: true, fingerprint: "fp-before" });
    expect(posts[1].body).toEqual({ fingerprint: "fp-after", acknowledged: [] });
    expect(posts[2].body).toEqual({ fingerprint: "fp-after", acknowledged: [] });
  });

  // S-0956: Copy on an act that uses other sides. The person's own tick changes the fingerprint; the yes and the read back
  // compare with the fingerprint the tick returned, and a tick on an act that changed since is refused with nothing recorded.
  const byHandAcross = (over: Partial<Act> = {}) => across({ channel: "copy", channel_label: "Copy", ...over });

  test("Copy after the tick for other sides copies on the first press, the yes naming the fingerprint the tick returned (no recipient tick)", async () => {
    const user = userEvent.setup();
    const { calls } = show([byHandAcross()], {
      "POST acts/XACT-1/allow-sides": (b) =>
        (b as { fingerprint?: string }).fingerprint === "fp-before"
          ? byHandAcross({ fingerprint: "fp-after", sides_allowed: true })
          : new Refuse(409, "this act is different from the one you were shown; look at it again"),
      "POST acts/XACT-1/approve": () => ({ id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" }),
      "GET acts/XACT-1": () => byHandAcross({ fingerprint: "fp-after", sides_allowed: true, status: "approved" }),
    });
    const pane = await screen.findByRole("complementary");
    await user.click(within(pane).getByRole("checkbox", { name: /Allow information from/ }));
    await user.click(within(pane).getByRole("button", { name: "Copy" }));
    await waitFor(async () => expect(await navigator.clipboard.readText()).toBe("The proofs\n\nThe proofs ship on Monday.\n\nThanks."));
    const posts = calls.filter((c) => c.route.startsWith("POST"));
    expect(posts.map((c) => c.route)).toEqual(["POST acts/XACT-1/allow-sides", "POST acts/XACT-1/approve"]);
    expect(posts[1].body).toEqual({ fingerprint: "fp-after", acknowledged: [] });
  });

  test("Copy on an act whose address or content changed since review leaves the clipboard untouched and approves nothing", async () => {
    const user = userEvent.setup();
    // The server holds the act as it is now (fp-changed): a tick naming the act the screen showed is refused. A tick that
    // named nothing would be recorded on the changed act and hand back its fingerprint, which the yes would then cover.
    const { calls } = show([byHandAcross()], {
      "POST acts/XACT-1/allow-sides": (b) =>
        (b as { fingerprint?: string }).fingerprint === undefined
          ? byHandAcross({ fingerprint: "fp-changed", sides_allowed: true })
          : new Refuse(409, "this act is different from the one you were shown; look at it again"),
      "POST acts/XACT-1/approve": () => ({ id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" }),
      "GET acts/XACT-1": () => byHandAcross({ fingerprint: "fp-changed", sides_allowed: true, status: "approved" }),
    });
    const pane = await screen.findByRole("complementary");
    await user.click(within(pane).getByRole("checkbox", { name: /Allow information from/ }));
    const plain = vi.spyOn(navigator.clipboard, "writeText");
    await user.click(within(pane).getByRole("button", { name: "Copy" }));
    expect(await screen.findByText(/different from the one you were shown/)).toBeInTheDocument();
    expect(plain).not.toHaveBeenCalled();
    expect(calls.some((c) => c.route === "POST acts/XACT-1/approve")).toBe(false);
  });

  test("a side that could not be told is named as such and needs the tick too", async () => {
    show([across({ uses_sides: [], uses_unknown_side: true })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText("Uses information from: a side that could not be told")).toBeInTheDocument();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeDisabled();
  });

  test("an act that uses nothing from another side shows no tick and keeps Approve ready", async () => {
    show([actFixture()]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).queryByRole("checkbox", { name: /Allow information/ })).toBeNull();
    await tickReview();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeEnabled();
  });

  test("an act whose allowance still stands says so and needs no new tick", async () => {
    show([across({ sides_allowed: true })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText("You allowed information from Salt Orchard and Home in this message.")).toBeInTheDocument();
    await tickReview();
    expect(within(pane).getByRole("button", { name: "Approve and send" })).toBeEnabled();
  });
});
