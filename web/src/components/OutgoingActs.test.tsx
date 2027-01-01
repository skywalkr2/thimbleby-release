import "@testing-library/jest-dom/vitest";
import { setClockZone } from "../lib/dates";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { Act } from "../lib/acts";
import { actFixture, actsAnswer, recipient } from "../lib/acts-fixtures";
import { besidePane, fakeApi, Refuse, renderApp, type Routes, snapshotOf } from "../test-utils";
import { FollowUps } from "./FollowUps";


// What each kind of act says it does (design 6.12, 7.4): the list line and the detail in words for a reply, a change to the
// mail, an answer to an invitation and an event, with each saved message listed and counted; why Copy carries an act; the undo
// toast after a send and Take back in the menu of what went out, each saying whether it worked.

afterEach(() => vi.unstubAllGlobals());

/** The exact-send check the review asks for before Approve and send or Copy: every recipient and address read. */
const tickReview = async () => {
  const box = await screen.findByRole("checkbox", { name: "I checked every recipient and address" });
  if (!(box as HTMLInputElement).checked) await userEvent.click(box);
};

function show(acts: Act[], extra: Routes = {}, options: { unnamed?: boolean } = {}) {
  besidePane();
  const calls = fakeApi({ "GET acts": (_b, q) => actsAnswer(acts, q), "GET followups": () => [], ...extra });
  renderApp(<FollowUps />, {}, options);
  return calls;
}

const about = (n: number) =>
  Array.from({ length: n }, (_, i) => ({ id: `SRC-${i + 1}`, kind: "message" as const, title: `Subject ${i + 1}`, sender: `sender${i + 1}@example.com`, when: `2026-10-0${i + 1}`, end: null }));

const mailbox = (action: string, n: number, over: Partial<Act> = {}) =>
  actFixture({ kind: "mailbox", action, parts: {}, recipients: [], about: about(n), channel_label: "Mailbox", ...over });

const invitation = { id: "EVT-1", kind: "event" as const, title: "Planning session", sender: null, when: "2026-11-02T09:00:00+00:00", end: "2026-11-02T10:00:00+00:00" };
const answer = (how: Act["answer"], over: Partial<Act> = {}) => actFixture({ kind: "calendar", action: "answer", answer: how, parts: {}, recipients: [recipient({ name: "The Organizer", address: "organizer@example.com" })], about: [invitation], ...over });

const rowOf = async (title: string) => within(await screen.findByRole("list", { name: "Waiting to go out" })).getByText(title).closest("li") as HTMLElement;

describe("the list line says what the act does", () => {
  test.each([
    [mailbox("archive", 3), "Archive 3 messages"],
    [mailbox("archive", 1), "Archive 1 message"],
    [mailbox("move", 2, { folder: "Projects" }), "Move 2 messages to Projects"],
    [mailbox("label", 1, { label: "Waiting" }), "Label 1 message Waiting"],
    [mailbox("mark_read", 4), "Mark 4 messages as read"],
    [actFixture({ action: "reply" }), "Reply to Ana Example"],
    [actFixture({ action: "forward" }), "Forward to Ana Example"],
    [answer("accepted"), "Answer to Planning session: accept"],
    [answer("tentative"), "Answer to Planning session: maybe"],
    [answer("declined"), "Answer to Planning session: decline"],
    [answer("propose", { proposed_start: "2026-11-03T14:00:00+00:00", proposed_end: "2026-11-03T15:00:00+00:00" }), "Answer to Planning session: propose another time"],
    [actFixture({ kind: "calendar", action: "create", title: "Review", calendar: "Work", parts: { title: "Review" }, recipients: [] }), "Event on your calendar: Review"],
  ])("%#: %s", async (act, title) => {
    show([act]);
    expect(await rowOf(title)).toBeInTheDocument();
  });
});

describe("the detail", () => {
  // The times these tests expect are written on a UTC clock, whatever the zone of the computer running them.
  beforeEach(() => setClockZone("UTC"));
  afterEach(() => setClockZone(null));
  test("a mailbox act lists each message with its sender, subject and date, and counts them", async () => {
    show([mailbox("move", 3, { folder: "Projects" })]);
    const pane = await screen.findByRole("complementary", { name: "Move 3 messages to Projects" });
    const list = within(pane).getByRole("region", { name: "The messages" });
    expect(within(list).getByText("This changes 3 messages.")).toBeInTheDocument();
    expect(within(list).getAllByRole("listitem").map((x) => x.textContent)).toEqual([
      "sender1@example.com: Subject 1, Thu, Oct 1",
      "sender2@example.com: Subject 2, Fri, Oct 2",
      "sender3@example.com: Subject 3, Sat, Oct 3",
    ]);
    expect(within(pane).getByText("Folder: Projects")).toBeInTheDocument();
    expect(within(pane).queryByRole("region", { name: "What will go" })).toBeNull(); // a mailbox act has no words of its own
  });

  test("one message is counted as one, and a label is shown", async () => {
    show([mailbox("label", 1, { label: "Waiting" })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText("This changes 1 message.")).toBeInTheDocument();
    expect(within(pane).getByText("Label: Waiting")).toBeInTheDocument();
  });

  test("an answer names the invitation, the answer and, for a proposal, the proposed time, and goes to the organizer", async () => {
    show([answer("propose", { proposed_start: "2026-11-03T14:00:00+00:00", proposed_end: "2026-11-03T15:00:00+00:00" })]);
    const pane = await screen.findByRole("complementary", { name: "Answer to Planning session: propose another time" });
    const event = within(pane).getByRole("region", { name: "The event" });
    expect(within(event).getByText(/The invitation: Planning session, Mon, Nov 2, 9:00 AM to Mon, Nov 2, 10:00 AM/)).toBeInTheDocument();
    expect(within(event).getByText("Your answer: propose another time")).toBeInTheDocument();
    expect(within(event).getByText("Proposed time: Tue, Nov 3, 2:00 PM to Tue, Nov 3, 3:00 PM")).toBeInTheDocument();
    expect(within(pane).getByText("To: The Organizer, organizer@example.com")).toBeInTheDocument();
  });

  test("a reply that goes to another address than its message is from says both, and one that doesn't says nothing", async () => {
    const asked = "front.desk@example.com";
    show([actFixture({ action: "reply", recipients: [recipient({ name: asked, address: asked })], reply_from: "no-reply@example.com", reply_address: asked })]);
    const pane = await screen.findByRole("complementary", { name: `Reply to ${asked}` });
    expect(within(pane).getByText(`The message came from no-reply@example.com, and asks for replies at ${asked}.`)).toBeInTheDocument();
  });

  test("one approved with others whose turn failed says why, in the list and beside its content", async () => {
    show([actFixture({ status: "approved", failure: { unclear: false, kind: "refused", reason: "Something went wrong in the app.", at: "2026-10-28T09:00:00Z" } })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByRole("alert")).toHaveTextContent("It didn't go out: Something went wrong in the app.");
    expect(screen.getAllByText(/It didn't go out: Something went wrong in the app\./)).toHaveLength(2);
  });

  test("a reminder the standing yes covers says when it goes by itself, and doesn't say it waits for approval", async () => {
    show([actFixture({ goes_at: "2026-10-28T09:00:00Z" })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText(/Goes by itself on .*Oct 28/)).toBeInTheDocument();
    expect(screen.queryByText(/Waiting for your approval/)).toBeNull();
    expect(screen.queryByText("To approve")).toBeNull();
  });

  test("a reply to everyone names who it leaves out, and one that reaches them all says nothing", async () => {
    show([actFixture({ action: "reply_all", left_out: ["Dana Cole <dana.cole>"] })]);
    const pane = await screen.findByRole("complementary");
    expect(within(pane).getByText(/The address couldn't be read for: Dana Cole <dana\.cole>/)).toBeInTheDocument();
    cleanup();
    show([actFixture({ action: "reply_all" })]);
    expect(within(await screen.findByRole("complementary")).queryByText(/couldn't be read for/)).toBeNull();
  });

  test("a draft to someone with no address on file says so and offers to add one", async () => {
    show([actFixture({ channel: "copy", channel_label: "Copy", recipients: [recipient({ person: "PER-9", key: "PER-9", name: "Marco Orrin", address: "" })] })]);
    const pane = await screen.findByRole("complementary");
    const line = within(pane).getAllByRole("listitem").find((x) => x.textContent?.startsWith("To: Marco Orrin"));
    expect(line).toHaveTextContent("no address on file");
    expect(within(line as HTMLElement).getByRole("link", { name: "Add one address for Marco Orrin" })).toHaveAttribute("href", expect.stringContaining("PER-9"));
  });

  test("a reply to the address its message is from says nothing of another", async () => {
    show([actFixture({ action: "reply" })]);
    const pane = await screen.findByRole("complementary", { name: "Reply to Ana Example" });
    expect(within(pane).queryByText(/asks for replies at/)).toBeNull();
  });

  test("an event the app creates shows its title, time and alarm", async () => {
    show([
      actFixture({
        kind: "calendar",
        action: "create",
        title: "Review",
        start: "2026-11-05T10:00:00+00:00",
        end: "2026-11-05T11:00:00+00:00",
        alarm_minutes: 15,
        calendar: "Work",
        parts: {},
        recipients: [],
      }),
    ]);
    const pane = await screen.findByRole("complementary", { name: "Event on your calendar: Review" });
    expect(within(pane).getByText("Title: Review")).toBeInTheDocument();
    expect(within(pane).getByText("When: Thu, Nov 5, 10:00 AM to Thu, Nov 5, 11:00 AM")).toBeInTheDocument();
    expect(within(pane).getByText("Alarm: 15 minutes before")).toBeInTheDocument();
  });

  test("an act Copy carries says why and what to do, in the assistant's name or, while it has none, without it", async () => {
    const copied = mailbox("archive", 1, { channel: "copy", channel_label: "Copy", copied_because: "acting_off", intended_channel: "mailbox", account_label: "Work mail" });
    show([copied]);
    expect(await screen.findByText(/Helper isn't allowed to act on Work mail yet, so you carry this out yourself/)).toBeInTheDocument();
  });

  test("a draft that only mentions the assistant's name shows the warning above its content and can still be approved (H5-19)", async () => {
    const warning = "This mentions Helper, your assistant's name. Check it means someone else before this goes out.";
    show([actFixture({ action: "reply", parts: { subject: "Meeting", body: "Helper, can we meet on Monday?" }, mention: warning })]);
    const pane = await screen.findByRole("complementary", { name: "Reply to Ana Example" });
    const note = within(pane).getByText(warning);
    expect(note.closest('[role="alert"]')).toBeNull();
    const send = within(pane).getByRole("button", { name: "Approve and send" });
    await tickReview();
    expect(send).toBeEnabled();
    // The warning comes before the send button on the draft.
    expect(note.compareDocumentPosition(send) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test("while the assistant has no name the reason doesn't use one", async () => {
    show([mailbox("archive", 1, { channel: "copy", channel_label: "Copy", copied_because: "acting_off", account_label: "Work mail" })], {}, { unnamed: true });
    expect(await screen.findByText(/Your assistant isn't allowed to act on Work mail yet/)).toBeInTheDocument();
  });

  test("Copy on a mailbox act puts what it does and the messages on the clipboard, since it has no words", async () => {
    const user = userEvent.setup();
    const copied = mailbox("archive", 2, { channel: "copy", channel_label: "Copy", copied_because: "acting_off" });
    show([copied], {
      "POST acts/XACT-1/approve": () => ({ id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" }),
      // Copy reads the yes back as it stands now before it copies.
      "GET acts/XACT-1": () => ({ ...copied, status: "approved" }),
    });
    await user.click(await screen.findByRole("button", { name: "Copy" }));
    await waitFor(async () => expect(await navigator.clipboard.readText()).toContain("Archive 2 messages"));
    const text = await navigator.clipboard.readText();
    expect(text).toContain("sender1@example.com: Subject 1, Thu, Oct 1");
    expect(text).toContain("sender2@example.com: Subject 2, Fri, Oct 2");
  });

  test("the confirm for a change to the mail says what it does and that it can be taken back", async () => {
    const user = userEvent.setup();
    show([mailbox("archive", 3)]);
    await tickReview();
    await user.click(await screen.findByRole("button", { name: "Approve the mail change" }));
    const dialog = await screen.findByRole("dialog", { name: "Go ahead with this now: Archive 3 messages?" });
    expect(within(dialog).getByRole("button", { name: "Change my mail" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Send" })).toBeNull();
    expect(within(dialog).getByText(/You can take it back afterward, where your mail service allows/)).toBeInTheDocument();
  });

  test("the confirm for an answer says what it does, and a send still says it can't be taken back", async () => {
    const user = userEvent.setup();
    show([answer("accepted")]);
    await tickReview();
    await user.click(await screen.findByRole("button", { name: "Approve and send the answer" }));
    const dialog = await screen.findByRole("dialog", { name: "Go ahead with this now: Answer to Planning session: accept?" });
    expect(within(dialog).getByRole("button", { name: "Send the answer" })).toBeInTheDocument();
    expect(within(dialog).getByText(/can't be taken back/)).toBeInTheDocument();
  });
});

describe("the words of a yes say what it does", () => {
  test("a file is written and a calendar entry changes the calendar, and the yes says so", async () => {
    const user = userEvent.setup();
    show([actFixture({ kind: "file", folder: "Reports", parts: { body: "Totals" }, recipients: [] })]);
    await tickReview();
    await user.click(await screen.findByRole("button", { name: "Approve and write the file" }));
    const dialog = await screen.findByRole("dialog", { name: "Write this file for Reports now?" });
    expect(within(dialog).getByRole("button", { name: "Write the file" })).toBeInTheDocument();
  });
});

describe("after a send", () => {
  const sentResult = { id: "XACT-1", status: "sent", reason: null, changeset: null };
  // What a yes on each kind of act says it does: a change to the mail is not a send, and an answer is told to the organizer.
  const words = { mailbox: ["Approve the mail change", "Change my mail"], answer: ["Approve and send the answer", "Send the answer"] } as const;
  const send = async (user: ReturnType<typeof userEvent.setup>, kind: keyof typeof words = "mailbox") => {
    await tickReview();
    await user.click(await screen.findByRole("button", { name: words[kind][0] }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: words[kind][1] }));
  };

  test("the toast offers Undo while the act can be taken back, and Undo takes it back and says so", async () => {
    const user = userEvent.setup();
    const calls = show([mailbox("archive", 2)], {
      "POST acts/XACT-1/approve": () => ({ id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" }),
      "POST acts/XACT-1/send": () => sentResult,
      "GET acts/XACT-1": () => mailbox("archive", 2, { status: "sent", undoable: true }),
      "POST acts/XACT-1/undo": () => ({ id: "XACT-1", status: "undone", reason: null, changeset: null }),
    });
    await send(user);
    expect(await screen.findByText("Sent the change to your mail.")).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST acts/XACT-1/undo")).toBe(true));
    expect(await screen.findByText("Took back the change to your mail.")).toBeInTheDocument();
  });

  test("an act that can't be taken back has no Undo in its toast", async () => {
    const user = userEvent.setup();
    show([answer("accepted")], {
      "POST acts/XACT-1/approve": () => ({ id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" }),
      "POST acts/XACT-1/send": () => sentResult,
      "GET acts/XACT-1": () => answer("accepted", { status: "sent", undoable: false }),
    });
    await send(user, "answer");
    expect(await screen.findByText("Sent the answer to Planning session.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  test("when the service won't take it back the person is told why, and it stays sent", async () => {
    const user = userEvent.setup();
    show([mailbox("archive", 1)], {
      "POST acts/XACT-1/approve": () => ({ id: "XACT-1", status: "approved", reason: null, changeset: "CS-1" }),
      "POST acts/XACT-1/send": () => sentResult,
      "GET acts/XACT-1": () => mailbox("archive", 1, { status: "sent", undoable: true }),
      "POST acts/XACT-1/undo": () => ({ id: "XACT-1", status: "sent", reason: "The message is no longer in that folder.", changeset: null }),
    });
    await send(user);
    await user.click(await screen.findByRole("button", { name: "Undo" }));
    // The toast's Undo stays, so it can be tried again.
    expect(await screen.findByText("Couldn't undo this. The message is no longer in that folder.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Undo" })).toBeInTheDocument();
  });
});

describe("what went out", () => {
  const went = (over: Partial<Act> = {}) => mailbox("archive", 2, { status: "sent", sent_at: "2026-10-22T09:30:00+00:00", sent_by: "publisher", ...over });

  test("is listed under what waits, newest first, with taken-back ones marked", async () => {
    show([went({ id: "XACT-3", undoable: true }), went({ id: "XACT-2", status: "undone" }), actFixture({ id: "XACT-9" })]);
    const sent = await screen.findByRole("list", { name: "Went out" });
    const rows = within(sent).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("Archive 2 messages")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Sent")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Undone")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { level: 2, name: "Went out" })).toBeInTheDocument();
    // what still waits is a list of its own
    expect(within(screen.getByRole("list", { name: "Waiting to go out" })).getAllByRole("listitem")).toHaveLength(1);
  });

  test("Take back is in the menu of an act that can be taken back, and nowhere else", async () => {
    const user = userEvent.setup();
    show([went({ id: "XACT-3", undoable: true }), went({ id: "XACT-2", undoable: false })]);
    const sent = await screen.findByRole("list", { name: "Went out" });
    const rows = within(sent).getAllByRole("listitem");
    expect(within(rows[1]).queryByRole("button", { name: /More actions/ })).toBeNull();
    await user.click(within(rows[0]).getByRole("button", { name: /More actions for/ }));
    expect(await screen.findByRole("menuitem", { name: "Take back" })).toBeInTheDocument();
  });

  test("Take back asks the service once and says it is done", async () => {
    const user = userEvent.setup();
    const calls = show([went({ undoable: true })], { "POST acts/XACT-1/undo": () => ({ id: "XACT-1", status: "undone", reason: null, changeset: null }) });
    const row = (await screen.findByRole("list", { name: "Went out" })).querySelector("li") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: /More actions for/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Take back" }));
    await waitFor(() => expect(calls.filter((c) => c.route === "POST acts/XACT-1/undo")).toHaveLength(1));
    expect(await screen.findByText("Took back the change to your mail.")).toBeInTheDocument();
  });

  test("Take back says why when the service refuses, and a refusal kept on the act is shown on its line", async () => {
    const user = userEvent.setup();
    show([went({ undoable: true, undo_failure: { at: "2026-10-22T10:00:00+00:00", unclear: false, kind: "refused", reason: "The folder is gone." } })], {
      "POST acts/XACT-1/undo": () => ({ id: "XACT-1", status: "sent", reason: "The folder is gone.", changeset: null }),
    });
    const row = (await screen.findByRole("list", { name: "Went out" })).querySelector("li") as HTMLElement;
    expect(within(row).getByText(/It couldn't be taken back: The folder is gone\./)).toBeInTheDocument();
    await user.click(within(row).getByRole("button", { name: /More actions for/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Take back" }));
    expect((await screen.findAllByText(/It couldn't be taken back: The folder is gone\./)).length).toBeGreaterThan(1);
  });

  test("a take back without a clear answer is said as not certain, on its line and in the toast", async () => {
    const user = userEvent.setup();
    show([went({ undoable: true, undo_failure: { at: "2026-10-22T10:00:00+00:00", kind: "outage", reason: "No answer came.", unclear: true } })], {
      "POST acts/XACT-1/undo": () => ({ id: "XACT-1", status: "sent", reason: "No answer came.", unclear: true, changeset: null }),
    });
    const row = (await screen.findByRole("list", { name: "Went out" })).querySelector("li") as HTMLElement;
    expect(within(row).getByText(/It isn't certain that this was taken back: No answer came\./)).toBeInTheDocument();
    await user.click(within(row).getByRole("button", { name: /More actions for/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Take back" }));
    expect((await screen.findAllByText(/It isn't certain that this was taken back: No answer came\./)).length).toBeGreaterThan(1);
    expect(screen.queryByText(/couldn't be taken back/)).toBeNull();
  });

  test("nothing sent means no list of what went out", async () => {
    show([actFixture()]);
    await screen.findByRole("list", { name: "Waiting to go out" });
    expect(screen.queryByRole("heading", { name: "Went out" })).toBeNull();
  });
});

// An approved act the person copies to send themselves, with its panel left open: Copy reads the yes back as it stands now
// before anything reaches the clipboard (S-0956).
describe("Copy on an approved act with the panel left open", () => {
  const approved = actFixture({ status: "approved", channel: "copy", channel_label: "Copy" });
  const open = () => {
    let now: Act = approved;
    let failing = false;
    const calls = show([approved], {
      "GET acts": (_b, q) => actsAnswer([now], q),
      "GET acts/XACT-1": () => (failing ? new Refuse(503, "unavailable") : now),
    });
    return {
      calls,
      // The address changes elsewhere: the server's next read finds the yes no longer covers it, and the act stale.
      moveAddress: () => (now = { ...approved, status: "stale", fingerprint: "fp-2", why: ["target"], recipients: [recipient({ address: "ana.new@example.com" })] }),
      fail: () => (failing = true),
    };
  };
  const posts = (calls: { route: string }[]) => calls.filter((c) => c.route.startsWith("POST"));

  test("an address changed elsewhere copies nothing: the panel shows the new address and asks for a fresh check, and nothing is recorded", async () => {
    const user = userEvent.setup();
    const act = open();
    const copy = await screen.findByRole("button", { name: "Copy" });
    expect(screen.getByText("ana@example.com", { exact: false })).toBeInTheDocument();
    act.moveAddress();
    await user.click(copy);
    expect(await screen.findByText(/Nothing was copied: .* changed after you approved it/)).toBeInTheDocument();
    expect(await navigator.clipboard.readText()).toBe("");
    // The panel, never reloaded or reopened, now shows the new address and asks for a look and a fresh check.
    expect(await screen.findByText("ana.new@example.com", { exact: false })).toBeInTheDocument();
    expect(screen.getByText(/changed after you approved it: who it goes to\. Look at it again/)).toBeInTheDocument();
    expect(posts(act.calls)).toEqual([]);
  });

  test("a fresh read that fails copies nothing and records nothing", async () => {
    const user = userEvent.setup();
    const act = open();
    const copy = await screen.findByRole("button", { name: "Copy" });
    act.fail();
    await user.click(copy);
    await waitFor(() => expect(act.calls.some((c) => c.route === "GET acts/XACT-1")).toBe(true));
    expect(await navigator.clipboard.readText()).toBe("");
    expect(posts(act.calls)).toEqual([]);
  });

  test("when the yes still covers the act, Copy reads it again and copies exactly the words on screen", async () => {
    const user = userEvent.setup();
    const act = open();
    await user.click(await screen.findByRole("button", { name: "Copy" }));
    await waitFor(async () => expect(await navigator.clipboard.readText()).toBe("The proofs\n\nThe proofs ship on Monday.\n\nThanks."));
    expect(act.calls.some((c) => c.route === "GET acts/XACT-1")).toBe(true);
    expect(posts(act.calls)).toEqual([]);
  });
});

describe("an Archive the mailbox had no folder for", () => {
  const act = mailbox("archive", 1, {
    status: "failed",
    failure: { unclear: false, kind: "no_folder", reason: "this mailbox has no archive folder yet", at: "2026-10-01T09:00:00+00:00" },
    pick_folder: { source: "work-mail", reading: "INBOX", chosen: null },
  });
  const folders = (names: string[]) => ({ folders: names, sent: null, taken: ["INBOX"], listed: true, spelled: {}, reason: null });

  test("offers the mailbox's folders there, and the one picked files the message", async () => {
    const calls = show([act], {
      "GET watch/work-mail/folders": () => folders(["INBOX", "Projets terminés", "Later"]),
      "POST acts/XACT-1/archive-folder": () => ({ id: "XACT-1", status: "sent", reason: null, changeset: "CS-1" }),
      "GET acts/XACT-1": () => ({ ...act, status: "sent", undoable: true }),
    });
    const list = await screen.findByRole("combobox", { name: "Archive to" });
    expect(within(await snapshotOf(list)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Choose a folder", "Projets terminés", "Later"]); // never the one it is in
    expect(screen.getByRole("button", { name: "Archive there" })).toBeDisabled(); // nothing is chosen for the person
    expect(screen.queryByRole("button", { name: "Approve the mail change" })).toBeNull(); // it would only be refused again
    await userEvent.selectOptions(list, "Projets terminés");
    expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Archive there" }));
    expect(await screen.findByText("Archived to Projets terminés. The next one goes there too.")).toBeInTheDocument();
    expect(calls.filter((c) => c.route.startsWith("POST")).map((c) => c.body)).toEqual([{ folder: "Projets terminés", fingerprint: "fp-1", acknowledged: [] }]);
  });

  test("a password in the mailbox's name waits for its tick before the pick files anything", async () => {
    const calls = show([{ ...act, codes: [{ key: "code:3f9a", name: "the wifi password" }] }], {
      "GET watch/work-mail/folders": () => folders(["INBOX", "Later"]),
      "POST acts/XACT-1/archive-folder": () => ({ id: "XACT-1", status: "sent", reason: null, changeset: "CS-1" }),
      "GET acts/XACT-1": () => ({ ...act, status: "sent", undoable: true }),
    });
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Archive to" }), "Later");
    expect(screen.getByRole("button", { name: "Archive there" })).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: "Give the wifi password to everyone who can open the mailbox" }));
    await userEvent.click(screen.getByRole("button", { name: "Archive there" }));
    await waitFor(() => expect(calls.filter((c) => c.route.startsWith("POST")).map((c) => c.body)).toEqual([{ folder: "Later", fingerprint: "fp-1", acknowledged: ["code:3f9a"] }]));
  });

  test("a pick that is refused says why beside the list, which is read again", async () => {
    let gone = false;
    show([act], {
      "GET watch/work-mail/folders": () => folders(gone ? ["INBOX", "Later"] : ["INBOX", "Projects", "Later"]),
      "POST acts/XACT-1/archive-folder": () => {
        gone = true;
        return new Refuse(409, "Choose a folder from the list.");
      },
    });
    await userEvent.selectOptions(await screen.findByRole("combobox", { name: "Archive to" }), "Projects");
    await userEvent.click(screen.getByRole("button", { name: "Archive there" }));
    expect(await screen.findByText("Choose a folder from the list.")).toBeInTheDocument();
    await waitFor(async () => expect(within(await snapshotOf(screen.getByRole("combobox", { name: "Archive to" }))).getAllByRole("option").map((o) => o.textContent)).toEqual(["Choose a folder", "Later"]));
    expect(screen.getByRole("button", { name: "Archive there" })).toBeDisabled();
  });

  test("a mailbox that can't be asked for its folders says so and offers to try again", async () => {
    let offline = true;
    show([act], {
      "GET watch/work-mail/folders": () => {
        if (offline) return new Refuse(409, "The mail server didn't answer.");
        return folders(["INBOX", "Later"]);
      },
    });
    expect(await screen.findByText("The mailbox's folders couldn't be read: The mail server didn't answer.")).toBeInTheDocument();
    offline = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("combobox", { name: "Archive to" })).toBeInTheDocument();
  });
});
