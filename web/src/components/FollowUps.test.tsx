import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { forgetHeld } from "../lib/address";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { actFixture } from "../lib/acts-fixtures";
import { nextMonday } from "../lib/dates";
import { FILTER_BAR_MIN, setFilterBarMin } from "../lib/filterbar";
import { besidePane, fakeApi, Refuse, renderApp, snapshotOf } from "../test-utils";
import { reveal } from "../lib/reveal";
import { setSideChoice } from "../lib/sides";
import { onPasteIt, type PasteIt } from "../lib/paste-it";
import { DecisionRow, FollowUps } from "./FollowUps";

// The window is wide, so a person's detail stands beside the list (design 7.13).
beforeEach(() => {
  besidePane();
  window.localStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

/** The detail pane beside the list: the chosen person's message and asks. */
const findPane = () => screen.findByRole("complementary");
/** The one group shown in place of a list and a pane: its items, with the group's name as their heading. */
const findInPlace = async () => {
  await screen.findByRole("heading", { name: /./, level: 2 });
  return document.querySelector<HTMLElement>("[data-in-place]")!;
};
const OWN = "See your own to-dos";

/** The Copy under the message box: the last of the identical buttons on the screen (the line's and the detail's come first). */
const underBox = () => screen.getAllByRole("button", { name: "Copy message" }).at(-1)!;
/** Press the Copy under the box. */
const copyChecked = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(underBox());
};

/** Made-up addresses are built from this, so no address is written out whole. */
const WEB = "https" + "://";

const sections: S["FollowupSection"][] = [
  {
    person: "PER-1",
    name: "Pat Example",
    is_pm: true,
    questions: [],
    actions: [{ id: "ACT-9", text: "Approve the proof", due: "2026-11-03", project_name: "Book", told: null, to_send: true, told_days: null, followed_up: null, chase_due: false, chases: 0 }],
    message: "",
    to_send: 0,
  },
  {
    person: "PER-2",
    name: "Robin Sample",
    is_pm: false,
    questions: [
      { id: "Q-1", title: "Is the index final?", text: "", links: [], kind: "question", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [] },
    ],
    actions: [{ id: "ACT-1", text: "Send the index", due: "2026-10-16", project_name: "Book", told: null, to_send: true, told_days: null, followed_up: null, chase_due: false, chases: 0 }],
    message: "Hi Robin,\n\nIs the index final?\n\nAction items with you:\n- Send the index\n\nThanks!",
    to_send: 2,
  },
  // A second person with something to send keeps the list beside its pane: one person alone is shown in place.
  {
    person: "PER-9",
    name: "Tess Example",
    is_pm: false,
    questions: [],
    actions: [{ id: "ACT-8", text: "Send the cover", due: null, project_name: "Book", told: null, to_send: true, told_days: null, followed_up: null, chase_due: false, chases: 0 }],
    message: "Hi Tess,\n\nAction items with you:\n- Send the cover\n\nThanks!",
    to_send: 1,
  },
];

test("the time this screen is open and in view is counted as time spent looking over the assistant's work, once, when the person leaves it", async () => {
  const start = Date.now();
  const clock = vi.spyOn(Date, "now").mockReturnValue(start);
  const calls = fakeApi({ "GET followups": () => sections, "GET people": () => [], "POST quality/review-time": () => ({ seconds: 30 }) });
  renderApp(<FollowUps />);
  await screen.findByRole("listitem", { name: "Robin Sample" });
  clock.mockReturnValue(start + 30_000);
  cleanup();
  clock.mockRestore();
  expect(calls.filter((c) => c.route === "POST quality/review-time").map((c) => c.body)).toEqual([{ screen: "followups", seconds: 30 }]);
});

test("the compact follow-ups on Today are part of Today and count nothing of their own", async () => {
  const start = Date.now();
  const clock = vi.spyOn(Date, "now").mockReturnValue(start);
  const calls = fakeApi({ "GET followups": () => sections, "GET people": () => [], "POST quality/review-time": () => ({ seconds: 30 }) });
  renderApp(<FollowUps compact />);
  await waitFor(() => expect(calls.some((c) => c.route === "GET followups")).toBe(true));
  clock.mockReturnValue(start + 30_000);
  cleanup();
  clock.mockRestore();
  expect(calls.filter((c) => c.route === "POST quality/review-time")).toEqual([]);
});

test("each other person is a row, and only the pane holds Copy", async () => {
  fakeApi({ "GET followups": () => sections, "GET people": () => [] });
  renderApp(<FollowUps />);
  const robin = await screen.findByRole("listitem", { name: "Robin Sample" });
  // A line only opens the pane: the one Copy for the person is in the pane, so the same action is not in view twice.
  expect(within(robin).queryByRole("button", { name: "Copy message" })).toBeNull();
  expect(within(await findPane()).getAllByRole("button", { name: "Copy message" })).not.toHaveLength(0);
  expect(within(robin).getByText("2 to send")).toBeInTheDocument();
  // The own to-dos line belongs under Waiting on them, not here.
  expect(screen.queryByRole("link", { name: OWN })).toBeNull();
});

const markSentRoutes = {
  "GET followups": () => sections,
  "GET people": () => [],
  "POST followups/PER-2/mark-sent": () => ({ questions: 1, actions: 1, question_ids: ["Q-1"], action_ids: ["ACT-1"] }),
  "POST followups/PER-2/unmark-sent": () => ({ ok: "PER-2" }),
};
const posts = (calls: { route: string }[]) => calls.filter((c) => c.route.startsWith("POST"));
/** What Robin's message holds, as Mark sent hands it back: each item to send with its version, and the words as drafted. */
const heldByRobin = { questions: [{ id: "Q-1", version: 0 }], actions: [{ id: "ACT-1", version: 0 }], message: sections[1].message, as_copied: false, copied_text: null, copy_basis: null };
/** The same once the person copied `text`: Mark sent hands back those exact words, and what they were bound to. */
const heldCopying = (text: string) => ({ ...heldByRobin, copied_text: text });
/** The same follow-ups with the versions the server gives each item. */
const versioned: S["FollowupSection"][] = [
  sections[0],
  { ...sections[1], questions: [{ ...sections[1].questions[0], version: 4 }], actions: [{ ...sections[1].actions[0], version: 2 }] },
  sections[2],
];

test("Copy puts the edited message on the clipboard and changes nothing on the server", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(markSentRoutes);
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  const box = screen.getByRole("textbox", { name: /Message to Robin Sample/ });
  await user.type(box, " PS");
  await copyChecked(user);
  expect(await navigator.clipboard.readText()).toBe(sections[1].message + " PS");
  expect(await screen.findByText("Copied. Nothing has been sent yet. Paste it into your email and send it there.")).toBeInTheDocument();
  expect(posts(calls)).toHaveLength(0);
  expect(screen.queryByText(/Marked as sent/)).toBeNull();
});

test("a message that still names the assistant shows why it is held back and cannot be copied", async () => {
  const user = userEvent.setup();
  const reason = "Held back: the message to Robin Sample names Helper. Take the name out before this goes to anyone.";
  const held = [sections[0], { ...sections[1], message: "", withheld: reason }, sections[2]];
  const calls = fakeApi({ ...markSentRoutes, "GET followups": () => held });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  expect((await screen.findByText(reason)).closest('[role="alert"]')).not.toBeNull();
  expect(underBox()).toBeDisabled();
  expect(posts(calls)).toHaveLength(0);
});

test("a message whose questions use another side's information is withheld until the person ticks, then it can be copied", async () => {
  const user = userEvent.setup();
  const reason = "This uses information from Salt Orchard. Allow it first, or take it out of the draft.";
  let allowed = false;
  const blocked = { ...sections[1], message: "", withheld: reason, uses_sides: [{ id: "PRJ-1", name: "Salt Orchard" }], uses_unknown_side: false };
  const calls = fakeApi({
    ...markSentRoutes,
    "GET followups": () => (allowed ? [sections[0], sections[1], sections[2]] : [sections[0], blocked, sections[2]]),
    "POST followups/PER-2/allow-sides": () => {
      allowed = true;
      return { changeset: "CS-1" };
    },
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  expect(await screen.findByText(reason)).toBeInTheDocument();
  expect(underBox()).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Allow information from Salt Orchard in this message" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST followups/PER-2/allow-sides")).toHaveLength(1));
  // The yes names the message it stands under and exactly the questions shown there.
  const open = blocked.questions.filter((q) => q.status === "open").map((q) => ({ id: q.id, version: q.version ?? 0 }));
  expect(open.length).toBeGreaterThan(0);
  expect(calls.find((c) => c.route === "POST followups/PER-2/allow-sides")?.body).toMatchObject({ allow: true, message: "first", questions: open });
  // Allowing it does not copy it: the recipient-and-address check is still the person's to tick (S-0956).
  await waitFor(async () => {
    expect(underBox()).toBeEnabled();
  });
});

test("a message that only mentions the assistant's name shows a warning and can still be copied (H5-19)", async () => {
  const user = userEvent.setup();
  const warning = "This mentions Helper, your assistant's name. Check it means someone else before this goes out.";
  const calls = fakeApi({ ...markSentRoutes, "GET followups": () => [sections[0], { ...sections[1], mention: warning }, sections[2]] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  expect((await screen.findByText(warning)).closest('[role="alert"]')).toBeNull();
  expect(underBox()).toBeEnabled();
  expect(posts(calls)).toHaveLength(0);
});

test("a to-do the person is outside the limit of is left out of their message, and the detail says so", async () => {
  const user = userEvent.setup();
  const limited = [{ kind: "action" as const, id: "ACT-7", text: "Check the print run", limited_to: "Pat Example, Lee Sample" }];
  fakeApi({ ...markSentRoutes, "GET followups": () => [sections[0], { ...sections[1], limited_out: limited }, sections[2]] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  const pane = await findPane();
  expect(within(pane).getByText("Left out of every message to Robin Sample: Check the print run. It is limited to Pat Example, Lee Sample.")).toBeInTheDocument();
});

test("a message with many items is its box and its menu; the items are listed once, in the box, and the list above it is for a screen reader only (S-1440)", async () => {
  const user = userEvent.setup();
  const many = Array.from({ length: 9 }, (_, i) => ({ ...sections[1].actions[0], id: `ACT-M${i}`, text: `Item number ${i}`, due: null }));
  fakeApi({ ...markSentRoutes, "GET followups": () => [sections[0], { ...sections[1], actions: many }, sections[2]] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  const pane = await findPane();
  const list = within(pane).getByRole("list", { name: "In this message" });
  expect(list).toHaveClass("visually-hidden");
  // Nobody sees this list, so nothing in it takes the cursor: a title long enough to be cut would (S-1985).
  expect(list.querySelector("a, button, input, [tabindex], [data-clamp]")).toBeNull();
  // One question and nine to-dos, none left behind a "Show more".
  expect(within(list).getAllByRole("listitem")).toHaveLength(10);
  expect(within(pane).queryByRole("button", { name: /^Show \d+ more$/ })).toBeNull();
  expect(within(pane).queryByText("In this message")).toBeNull();
});

afterEach(() => {
  // A test that gave the browser a rich clipboard takes it away again.
  vi.unstubAllGlobals();
  if (navigator.clipboard) Reflect.deleteProperty(navigator.clipboard, "write");
});

/** What a rich copy put on the clipboard, as text by kind. */
async function richCopies(): Promise<Record<string, string>[]> {
  const text = (blob: Blob) =>
    new Promise<string>((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.readAsText(blob);
    });
  const written: FakeClipboardItem[] = [];
  vi.stubGlobal("ClipboardItem", FakeClipboardItem);
  Object.defineProperty(navigator.clipboard, "write", { configurable: true, value: async (items: FakeClipboardItem[]) => void written.push(...items) });
  return new Proxy([] as Record<string, string>[], {
    get: (_, key) => (key === "read" ? async () => Promise.all(written.map(async (item) => Object.fromEntries(await Promise.all(item.types.map(async (type) => [type, await text(await item.getType(type))]))))) : undefined),
  });
}

test("Copy puts the message on the clipboard formatted and plain together, and what is pasted is the text in the box", async () => {
  const user = userEvent.setup();
  fakeApi(markSentRoutes);
  const rich = (await richCopies()) as unknown as { read: () => Promise<Record<string, string>[]> };
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  const box = screen.getByRole("textbox", { name: /Message to Robin Sample/ });
  await user.type(box, " <b>PS</b>");
  await copyChecked(user);
  const [item] = await rich.read();
  expect(item["text/plain"]).toBe(sections[1].message + " <b>PS</b>");
  expect(item["text/html"]).toContain("<p>Hi Robin,</p>");
  expect(item["text/html"]).toContain("Thanks! &lt;b&gt;PS&lt;/b&gt;</p>");
  expect(item["text/html"]).not.toContain("<b>");
});

test("the menu's Copy as plain text puts only the plain text on the clipboard, and then the card offers Mark sent", async () => {
  const user = userEvent.setup();
  fakeApi(markSentRoutes);
  const rich = (await richCopies()) as unknown as { read: () => Promise<Record<string, string>[]> };
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click(screen.getByRole("button", { name: "More actions for Robin Sample" }));
  await user.click(await screen.findByRole("menuitem", { name: "Copy as plain text" }));
  // The copy waits for the server's check, so it is one clipboard item started inside the click, with the plain text alone.
  expect(await screen.findByText("Copied as plain text")).toBeInTheDocument();
  expect(await rich.read()).toEqual([{ "text/plain": sections[1].message }]);
  expect(screen.getAllByRole("button", { name: "I've sent it" }).length).toBeGreaterThan(0);
});


test("Waiting on them holds only what the person waits for from others: their own to-dos are not there, not as a link and not as a count (S-1440)", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET followups": () => sections, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  expect(await screen.findByText(/You're not waiting for any replies/)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: OWN })).toBeNull();
  expect(screen.queryByText(/to-dos? of yours/)).toBeNull();
  // Follow-ups lists other people only: no You group, the to-do itself is not listed here, with no button or menu either.
  expect(screen.queryByRole("listitem", { name: "You" })).toBeNull();
  expect(screen.queryByRole("button", { name: /^You/ })).toBeNull();
  expect(screen.queryByText("Approve the proof")).toBeNull();
  await user.click(screen.getByRole("button", { name: /^To send/ }));
  // The list holds only the other people, and the pane opens on the first of them.
  expect(screen.getByRole("listitem", { name: "Robin Sample" })).toHaveAttribute("aria-current", "true");
});

test("what waits to go out is the first row chosen even when the messages are here before it", async () => {
  fakeApi({
    "GET followups": () => sections,
    "GET people": () => [],
    // The server answers for the acts later than for the messages.
    "GET acts": async () => {
      await new Promise((resolve) => setTimeout(resolve, 60));
      return { acts: [actFixture()] };
    },
  });
  renderApp(<FollowUps />);
  expect(await screen.findByRole("complementary", { name: "Message to Ana Example" })).toBeInTheDocument();
  expect(screen.queryByRole("complementary", { name: "Robin Sample" })).toBeNull();
});

test("a click on another person's line opens their message and copies nothing; the one Copy is under the box", async () => {
  const user = userEvent.setup();
  // Robin's message is the one shown first, so the card that is closed and unseen is another person's.
  const more = structuredClone(sections);
  more.push({ ...structuredClone(sections[1]), person: "PER-3", name: "Sam Other", message: "Hi Sam,\n\nIs the index final?\n\nThanks!" });
  const calls = fakeApi({ ...markSentRoutes, "GET followups": () => more });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Sam Other/ }));
  const box = await screen.findByRole("textbox", { name: /Message to Sam Other/ });
  expect(box).toHaveValue(more[3].message);
  expect(await navigator.clipboard.readText()).toBe("");
  expect(screen.queryByText(/^Copied/)).toBeNull();
  expect(posts(calls)).toHaveLength(0);
  // Only the message on screen is copied, and then the card offers Mark sent.
  await copyChecked(user);
  expect(await navigator.clipboard.readText()).toBe(more[3].message);
  expect(await screen.findByText("Copied. Nothing has been sent yet. Paste it into your email and send it there.")).toBeInTheDocument();
});

test("after copying, the button under the box becomes Mark sent, and the line has no button", async () => {
  const user = userEvent.setup();
  fakeApi(markSentRoutes);
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click(within(await findPane()).getAllByRole("button", { name: "Copy message" })[0]);
  // The button under the box says it now; the line holds none and the detail's top holds only its menu.
  expect(await screen.findAllByRole("button", { name: "I've sent it" })).toHaveLength(1);
  expect(within(screen.getByRole("listitem", { name: "Robin Sample" })).queryByRole("button", { name: "Copy message" })).toBeNull();
  expect(within(await findPane()).queryByRole("button", { name: "Copy message" })).toBeNull();
});

test("the pane opens on the first person to message", async () => {
  fakeApi(markSentRoutes);
  renderApp(<FollowUps />);
  const robin = await screen.findByRole("listitem", { name: "Robin Sample" });
  await waitFor(() => expect(robin).toHaveAttribute("aria-current", "true"));
  expect(await screen.findByRole("textbox", { name: /Message to Robin Sample/ })).toBeInTheDocument();
});

test("Mark sent records the box's text and offers Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(markSentRoutes);
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.type(screen.getByRole("textbox", { name: /Message to Robin Sample/ }), " PS");
  await copyChecked(user);
  await user.click((await screen.findAllByRole("button", { name: "I've sent it" }))[0]);
  await waitFor(() => expect(calls.some((c) => c.route === "POST followups/PER-2/mark-sent")).toBe(true));
  expect(calls.find((c) => c.route === "POST followups/PER-2/mark-sent")!.body).toEqual({ text: sections[1].message + " PS", held: heldCopying(sections[1].message + " PS") });
  expect(await screen.findByText("Marked as sent to Robin Sample")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST followups/PER-2/unmark-sent")?.body).toEqual({
      question_ids: ["Q-1"],
      action_ids: ["ACT-1"],
    }),
  );
});

// H2-02: the button turns into Mark sent under the cursor once it has copied; the second click of a double click must not press it.
test("a double click on Copy copies once and never marks the message sent", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(markSentRoutes);
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.dblClick(underBox());
  expect(await screen.findAllByRole("button", { name: "I've sent it" })).toHaveLength(1);
  expect(calls.some((c) => c.route === "POST followups/PER-2/mark-sent")).toBe(false);
  expect(screen.queryByText("Marked as sent to Robin Sample")).toBeNull();
  // A later, deliberate press is the next step.
  await user.click(screen.getAllByRole("button", { name: "I've sent it" })[0]);
  await waitFor(() => expect(calls.some((c) => c.route === "POST followups/PER-2/mark-sent")).toBe(true));
});

test("words typed for one person are not carried to the next person chosen", async () => {
  const user = userEvent.setup();
  fakeApi(markSentRoutes);
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for Robin Sample" }));
  await user.click(await screen.findByRole("menuitem", { name: "I've sent it" }));
  const sent = await screen.findByRole("textbox", { name: /What you actually sent to Robin Sample/ });
  await user.type(sent, " (typed for Robin)");
  await user.click(screen.getByRole("button", { name: /^Tess Example/ }));
  // Tess's own message shows, with nothing of Robin's under her name.
  expect(await screen.findByRole("textbox", { name: /Message to Tess Example/ })).toHaveValue(sections[2].message);
  expect(screen.queryByRole("textbox", { name: /What you actually sent/ })).toBeNull();
  expect(screen.queryByDisplayValue(/typed for Robin/)).toBeNull();
});

test("switching the side with I've sent it open for the one person shown clears the box for the next person (S-1708)", async () => {
  const user = userEvent.setup();
  const onSideOf = (s: S["FollowupSection"], side: string) => ({
    ...s,
    questions: [],
    actions: s.actions.length ? s.actions.map((a) => ({ ...a, side, side_name: side })) : [{ ...sections[1].actions[0], id: `ACT-${side}`, side, side_name: side }],
  });
  const robin = onSideOf(sections[1], "SIDE-A");
  const tess = onSideOf(sections[2], "SIDE-B");
  fakeApi({
    ...markSentRoutes,
    "GET followups": () => [robin, tess],
    "GET setup/business": () => ({
      business: true,
      name: "Side A",
      personal: "PRJ-personal",
      sides: [
        { project: "SIDE-A", kind: "business", name: "Side A" },
        { project: "SIDE-B", kind: "business", name: "Side B" },
      ],
      chosen: "work",
    }),
    "GET views": () => [],
  });
  setSideChoice("SIDE-A");
  try {
    renderApp(<FollowUps />);
    expect(await screen.findByRole("heading", { name: robin.name, level: 2 })).toBeInTheDocument();
    expect(document.querySelector("[data-in-place]")).not.toBeNull();
    await user.click(await screen.findByRole("button", { name: `More actions for ${robin.name}` }));
    await user.click(await screen.findByRole("menuitem", { name: "I've sent it" }));
    const sent = await screen.findByRole("textbox", { name: new RegExp(`What you actually sent to ${robin.name}`) });
    await user.type(sent, " (typed for Robin)");
    act(() => setSideChoice("SIDE-B"));
    expect(await screen.findByRole("heading", { name: tess.name, level: 2 })).toBeInTheDocument();
    // Nothing typed for Robin sits under Tess's name, so a Confirm can't mark Tess's items sent with Robin's words.
    expect(screen.queryByDisplayValue(/typed for Robin/)).toBeNull();
    expect(screen.queryByRole("textbox", { name: /What you actually sent/ })).toBeNull();
  } finally {
    setSideChoice("all");
  }
});

test("the row menu's Mark sent without a copy asks what was actually sent, and marks nothing until the person confirms those words", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(markSentRoutes);
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for Robin Sample" }));
  await user.click(await screen.findByRole("menuitem", { name: "I've sent it" }));
  // The box is prefilled with the draft, has the cursor, and nothing is sent to the server yet.
  const box = await screen.findByRole("textbox", { name: /What you actually sent to Robin Sample/ });
  expect(box).toHaveValue(sections[1].message);
  expect(box).toHaveFocus();
  expect(posts(calls)).toHaveLength(0);
  await user.type(box, " (sent from my phone)");
  await user.click(screen.getByRole("button", { name: "Mark as sent" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST followups/PER-2/mark-sent")?.body).toEqual({
      text: sections[1].message + " (sent from my phone)",
      held: heldByRobin,
      reconciled: true,
    }),
  );
  expect(await screen.findByText("Marked as sent to Robin Sample")).toBeInTheDocument();
});

// A Copy is bound to the exact words: once the box differs from what was copied, the primary is Copy again, and nothing is marked.
test("after Copy, an edit to the message returns the primary to Copy and marks nothing sent", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(markSentRoutes);
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await copyChecked(user);
  expect(await screen.findAllByRole("button", { name: "I've sent it" })).toHaveLength(1);
  await user.type(screen.getByRole("textbox", { name: /Message to Robin Sample/ }), " PS");
  expect(await screen.findAllByRole("button", { name: "Copy message" })).not.toHaveLength(0);
  expect(screen.queryAllByRole("button", { name: "I've sent it" })).toHaveLength(0);
  expect(posts(calls)).toHaveLength(0);
  // Copying again binds the new words, and Mark sent hands back exactly those.
  await copyChecked(user);
  await user.click(screen.getAllByRole("button", { name: "I've sent it" })[0]);
  await waitFor(() => expect(calls.find((c) => c.route === "POST followups/PER-2/mark-sent")?.body).toEqual({ text: sections[1].message + " PS", held: heldCopying(sections[1].message + " PS") }));
});

test("a refused Mark sent says the message changed since it was copied and offers Copy again, or saying what was sent", async () => {
  const user = userEvent.setup();
  const sentence = "This message has changed since you copied it. Copy the updated message before marking it sent.";
  const calls = fakeApi({ ...markSentRoutes, "POST followups/PER-2/mark-sent": () => new Refuse(409, sentence, { "X-Cockpit-Needs": "copy-again" }) });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await copyChecked(user);
  await user.click((await screen.findAllByRole("button", { name: "I've sent it" }))[0]);
  const note = await waitFor(() => {
    const found = document.querySelector<HTMLElement>("[data-copy-voided]");
    expect(found).not.toBeNull();
    return found!;
  });
  expect(note).toHaveTextContent(sentence);
  expect(screen.queryByText(/Marked as sent/)).toBeNull();
  // The primary is Copy again, and the other way is saying what was actually sent.
  expect(within(note).getByRole("button", { name: "Copy again" })).toBeInTheDocument();
  await user.click(within(note).getByRole("button", { name: "I sent something else" }));
  expect(await screen.findByRole("textbox", { name: /What you actually sent to Robin Sample/ })).toHaveValue(sections[1].message);
  expect(calls.filter((c) => c.route === "POST followups/PER-2/mark-sent")).toHaveLength(1);
});

// H5-29 O2: between Copy and Mark sent the assistant may add to the person's message or change it. Mark sent says what the
// copied message held, so the server marks that and nothing that came after.
test("Mark sent hands back what the message held when it was copied, not what it holds now", async () => {
  const user = userEvent.setup();
  let now = versioned;
  const calls = fakeApi({ ...markSentRoutes, "GET followups": () => now });
  const { client } = renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await copyChecked(user);
  expect(await navigator.clipboard.readText()).toBe(versioned[1].message);
  // A question arrives and the one that was copied is reworded, while the person is in their mail program.
  const later = { ...versioned[1].questions[0], id: "Q-7", version: 1, title: "Who signs off the cover?" };
  const reworded = { ...versioned[1].questions[0], version: 5, title: "Is the index final, or is a third pass coming?" };
  now = [versioned[0], { ...versioned[1], questions: [reworded, later], message: "Hi Robin,\n\nTwo things now.", to_send: 3 }, versioned[2]];
  await act(() => client.invalidateQueries());
  await screen.findByText("Who signs off the cover?");
  await user.click(screen.getAllByRole("button", { name: "I've sent it" })[0]);
  await waitFor(() => expect(calls.some((c) => c.route === "POST followups/PER-2/mark-sent")).toBe(true));
  expect(calls.find((c) => c.route === "POST followups/PER-2/mark-sent")!.body).toEqual({
    text: versioned[1].message,
    held: { questions: [{ id: "Q-1", version: 4 }], actions: [{ id: "ACT-1", version: 2 }], message: versioned[1].message, as_copied: false, copied_text: versioned[1].message, copy_basis: null },
  });
});

test("an item that changed after the copy is asked about, and the answer marks it as it was copied", async () => {
  const user = userEvent.setup();
  const answers = [
    { questions: 0, actions: 1, question_ids: [], action_ids: ["ACT-1"], changed: [{ kind: "question", id: "Q-1", text: "Is the index final, or is a third pass coming?" }], arrived: 0 },
    { questions: 1, actions: 0, question_ids: ["Q-1"], action_ids: [], changed: [], arrived: 0 },
  ];
  const calls = fakeApi({ ...markSentRoutes, "GET followups": () => versioned, "POST followups/PER-2/mark-sent": () => answers.shift() });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await copyChecked(user);
  await user.click((await screen.findAllByRole("button", { name: "I've sent it" }))[0]);
  const asked = await waitFor(() => {
    const note = document.querySelector<HTMLElement>("[data-changed-since-copy]");
    expect(note).not.toBeNull();
    return note!;
  });
  expect(asked).toHaveTextContent("This changed after you copied the message to Robin Sample, so it isn't marked as sent. Did it go as you copied it?");
  expect(within(asked).getByText("Is the index final, or is a third pass coming?")).toBeInTheDocument();
  await user.click(within(asked).getByRole("button", { name: "Yes, mark as sent" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST followups/PER-2/mark-sent")).toHaveLength(2));
  expect(calls.filter((c) => c.route === "POST followups/PER-2/mark-sent")[1].body).toEqual({
    text: versioned[1].message,
    held: { questions: [{ id: "Q-1", version: 0 }], actions: [], message: null, as_copied: true, copied_text: versioned[1].message, copy_basis: null },
  });
  await waitFor(() => expect(document.querySelector("[data-changed-since-copy]")).toBeNull());
});

test("when the clipboard is blocked nothing is marked, the card keeps Copy, and Mark sent is offered beside the box, not only in the menu", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET followups": () => sections, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValueOnce(new Error("blocked"));
  await copyChecked(user);
  expect(await screen.findByText(/Copying was blocked/)).toBeInTheDocument();
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
  expect(screen.queryByText(/Marked as sent/)).toBeNull();
  expect(screen.queryByText(/^Copied/)).toBeNull();
  expect(screen.getAllByRole("button", { name: /^Copy/ }).length).toBeGreaterThan(0);
  expect(screen.getAllByRole("button", { name: "I've sent it" })).toHaveLength(1);
});

test("a card lists only what is still to send, with no buttons or pills on the items", async () => {
  const user = userEvent.setup();
  const mixed = structuredClone(sections);
  mixed[1].questions.push({
    id: "Q-2", title: "Did the cover ship?", text: "", links: [], kind: "question", status: "sent", sent: "2026-10-08", waiting_days: 2, chase_due: false, chases: 0, about: null, options: [],
  });
  mixed[1].actions.push({ id: "ACT-2", text: "Return the proof", due: null, project_name: "Book", told: "2026-10-08", to_send: false, told_days: 2, followed_up: null, chase_due: false, chases: 0 });
  mixed[1].to_send = 2;
  fakeApi({ "GET followups": () => mixed, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  const list = screen.getByRole("list", { name: "In this message" });
  expect(within(list).getAllByRole("listitem")).toHaveLength(2);
  expect(within(list).getByText("Is the index final?")).toBeInTheDocument();
  expect(within(list).getByText(/Send the index/)).toBeInTheDocument();
  expect(within(list).queryByRole("button")).toBeNull();
  expect(screen.queryByText("Did the cover ship?")).toBeNull();
  expect(screen.queryByText("Return the proof")).toBeNull();
  expect(screen.getByRole("button", { name: /^Robin Sample/ }).closest("li")!).toHaveTextContent("2 to send");
});

test("the workspace can rename the section", async () => {
  fakeApi({ "GET followups": () => sections, "GET people": () => [] });
  renderApp(<FollowUps />, { "followups.title": "Chasers" });
  expect(await screen.findByRole("heading", { name: "Chasers" })).toBeInTheDocument();
});


function waitingSections(): S["FollowupSection"][] {
  const sent = structuredClone(sections.slice(1, 2));
  sent[0].questions[0].status = "sent";
  sent[0].questions[0].sent = "2026-10-08";
  sent[0].questions[0].waiting_days = 2;
  sent[0].actions[0].told = "2026-10-09";
  sent[0].actions[0].to_send = false;
  sent[0].actions[0].told_days = 1;
  sent[0].message = "";
  sent[0].to_send = 0;
  return sent;
}

test("the default view hides what was already sent; Waiting on them shows it, one line each", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET followups": () => waitingSections(), "GET people": () => [] });
  renderApp(<FollowUps />);
  expect(await screen.findByText("Nothing left to send.")).toBeInTheDocument();
  expect(screen.queryByText("Is the index final?")).toBeNull();
  expect(screen.queryByRole("button", { name: /Copy/ })).toBeNull();
  await user.click(screen.getByRole("button", { name: /^Waiting on them/ }));
  // With one person waiting there is nothing to choose between: their name heads one line for each, in place.
  expect(await screen.findByRole("heading", { name: "Robin Sample", level: 2 })).toBeInTheDocument();
  expect(screen.queryByRole("complementary")).toBeNull();
  const rows = within(await findInPlace())
    .getAllByRole("listitem")
    .filter((li) => li.hasAttribute("data-item"));
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent(/Is the index final\?/);
  expect(rows[0]).toHaveTextContent(/sent .* \(2 days\)/);
  expect(rows[1]).toHaveTextContent(/sent .* \(1 day\)/);
  expect(within(rows[0]).getByRole("button", { name: "Record reply" })).toBeInTheDocument();
  expect(within(rows[1]).getByRole("button", { name: "Mark their work done" })).toBeInTheDocument();
  expect(screen.queryByRole("textbox")).toBeNull();
});

// First day (promise P77): with nothing to follow up on any tab, the choices between tabs and groupings change nothing, so they
// are not drawn until there is something; the heading and the empty message are what is there.
test("with nothing on any tab, By person, By project, To send, Later and Waiting on them are not drawn; with something they are", async () => {
  fakeApi({ "GET followups": () => [], "GET people": () => [], "GET acts": () => [] });
  const empty = renderApp(<FollowUps />);
  // One line says what a follow-up is for and where to go: the people, whom a follow-up is for.
  expect(await screen.findByText("A follow-up starts when you ask someone for something in mail you send, hand in a message or add a to-do for someone. It shows here until they answer.")).toBeInTheDocument();
  // The button starts it: Hand in opens, from this page, with no trip to another screen.
  const opened = vi.fn();
  window.addEventListener("open-hand-in", opened);
  await userEvent.click(screen.getByRole("button", { name: "Hand something in" }));
  window.removeEventListener("open-hand-in", opened);
  expect(opened).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("link", { name: OWN })).toBeNull();
  for (const name of ["By person", "By project", "To send", "Put off", "Waiting on them"]) expect(screen.queryByRole("button", { name })).toBeNull();
  empty.unmount();
  fakeApi({ "GET followups": () => sections, "GET people": () => [], "GET acts": () => [] });
  renderApp(<FollowUps />);
  await screen.findByRole("listitem", { name: "Robin Sample" });
  for (const name of ["To send", "Put off", "Waiting on them"]) expect(screen.getByRole("button", { name: new RegExp(`^${name}`) })).toBeInTheDocument();
});

test("Waiting on them has its own empty state, and no line about the person's own to-dos on any tab", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET followups": () => sections, "GET people": () => [] });
  renderApp(<FollowUps />);
  await screen.findByRole("listitem", { name: "Robin Sample" });
  expect(screen.queryByRole("link", { name: OWN })).toBeNull();
  await user.click(screen.getByRole("button", { name: /^Waiting on them/ }));
  expect(screen.getByText(/You're not waiting for any replies/)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: OWN })).toBeNull();
});

test("a waiting question takes its reply right on its line", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET followups": () => waitingSections(),
    "GET people": () => [],
    "POST questions/Q-1/reply": () => ({ request: "REQ-5", source: "SRC-5" }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(screen.getByRole("button", { name: "Record reply" }));
  await user.type(screen.getByRole("textbox", { name: /Robin's reply/ }), "Yes, the index is final.");
  await user.click(screen.getByRole("button", { name: "Add reply" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST questions/Q-1/reply")?.body).toEqual({ text: "Yes, the index is final." }),
  );
});

test("a reply handed in while Today waits for Start says it waits until the person chooses Start", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET followups": () => waitingSections(),
    "GET people": () => [],
    "GET today/queue": () => [{ key: "first_go", group: "decide", kind: "first_go", count: 2, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} }],
    "POST questions/Q-1/reply": () => ({ request: "REQ-5", source: "SRC-5" }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(screen.getByRole("button", { name: "Record reply" }));
  await user.type(screen.getByRole("textbox", { name: /Robin's reply/ }), "Yes, the index is final.");
  await user.click(screen.getByRole("button", { name: "Add reply" }));
  expect(await screen.findByText("Handed in. It waits until you choose Start on Today.")).toBeInTheDocument();
  expect(screen.queryByText(/is on it/)).toBeNull();
});

const finishRoutes = {
  "POST followups/PER-2/actions/ACT-1/finished": () => ({ ok: "ACT-1" }),
  "POST actions/ACT-1/status": () => ({ ok: "ACT-1" }),
  "POST followups/PER-2/actions/ACT-1/followed-up": () => ({ on: "2026-10-13", previous_told: "2026-10-09" }),
  "POST followups/PER-2/actions/ACT-1/unfollow": () => ({ ok: "ACT-1" }),
};

function chaseSections(): S["FollowupSection"][] {
  const waiting = waitingSections();
  waiting[0].actions[0].told_days = 5;
  waiting[0].actions[0].chase_due = true;
  return waiting;
}

test("Mark their work done closes the action as the person's work and offers Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET followups": () => waitingSections(), "GET people": () => [], ...finishRoutes });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  expect(screen.queryByRole("button", { name: "Followed up" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Mark their work done" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST followups/PER-2/actions/ACT-1/finished")).toBe(true));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/status")?.body).toEqual({ status: "open" }));
});

test("once the follow-up rule says it is time, Followed up is the primary and Mark their work done moves to the row's menu", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET followups": () => chaseSections(), "GET people": () => [], ...finishRoutes });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = screen.getByText("Send the index").closest("li") as HTMLElement;
  expect(within(row).getByRole("button", { name: "Followed up" })).toBeInTheDocument();
  expect(within(row).queryByRole("button", { name: "Mark their work done" })).toBeNull();
  await user.click(within(row).getByRole("button", { name: "More actions for Send the index" }));
  expect(await screen.findByRole("menuitem", { name: "Mark their work done" })).toBeInTheDocument();
});

test("Followed up records the chase, says so on the row and can be undone", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET followups": () => chaseSections(), "GET people": () => [], ...finishRoutes });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(screen.getByRole("button", { name: "Followed up" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST followups/PER-2/actions/ACT-1/followed-up")).toBe(true));
  expect(calls.some((c) => c.route === "POST actions/ACT-1/status")).toBe(false);
  expect(await screen.findByText("Recorded your follow-up with Robin. It stays open.")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST followups/PER-2/actions/ACT-1/unfollow")?.body).toEqual({
      on: "2026-10-13",
      previous_told: "2026-10-09",
    }),
  );
});

// H2-01: two presses fast send one record, so the one Undo takes it all back.
test("Followed up pressed twice fast records the chase once", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET followups": () => chaseSections(), "GET people": () => [], ...finishRoutes });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const button = screen.getByRole("button", { name: "Followed up" });
  await user.dblClick(button);
  await waitFor(() => expect(calls.some((c) => c.route === "POST followups/PER-2/actions/ACT-1/followed-up")).toBe(true));
  await screen.findByText("Recorded your follow-up with Robin. It stays open.");
  expect(calls.filter((c) => c.route === "POST followups/PER-2/actions/ACT-1/followed-up")).toHaveLength(1);
});

test("a followed-up row shows when, and the menu can chase again", async () => {
  const user = userEvent.setup();
  const chased = chaseSections();
  chased[0].actions[0].followed_up = "2026-10-10";
  chased[0].actions[0].chase_due = false;
  const calls = fakeApi({ "GET followups": () => chased, "GET people": () => [], ...finishRoutes });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = screen.getByText("Send the index").closest("li") as HTMLElement;
  expect(row).toHaveTextContent(/followed up .*/);
  expect(row).not.toHaveTextContent(/sent .*\(/);
  await user.click(within(row).getByRole("button", { name: "More actions for Send the index" }));
  await user.click(await screen.findByRole("menuitem", { name: "Followed up" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST followups/PER-2/actions/ACT-1/followed-up")).toBe(true));
});

test("a waiting pill says how long, and says follow up in words as well as color once it is time", async () => {
  const user = userEvent.setup();
  const waiting = waitingSections();
  waiting[0].actions[0].told_days = 3;
  waiting[0].questions[0].waiting_days = 6;
  waiting[0].questions[0].chase_due = true;
  fakeApi({ "GET followups": () => waiting, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const pane = await findInPlace();
  const calm = within(pane).getByText("waiting 3 days");
  expect(calm).toHaveAttribute("data-tone", "need");
  const late = within(pane).getByText("waiting 6 days · follow up");
  expect(late).toHaveAttribute("data-tone", "danger");
});

test("one day of waiting is singular, in the pill and with follow up", async () => {
  const user = userEvent.setup();
  const waiting = waitingSections();
  waiting[0].actions[0].told_days = 1;
  waiting[0].questions[0].waiting_days = 1;
  waiting[0].questions[0].chase_due = true;
  fakeApi({ "GET followups": () => waiting, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const pane = await findInPlace();
  expect(within(pane).getByText("waiting 1 day")).toHaveAttribute("data-tone", "need");
  expect(within(pane).getByText("waiting 1 day · follow up")).toHaveAttribute("data-tone", "danger");
  expect(document.body).not.toHaveTextContent("1 days");
});

test("an action on hold shows what it waits for with its old due date in the tooltip, and is not chased", async () => {
  const user = userEvent.setup();
  const waiting = waitingSections();
  waiting[0].actions[0].told_days = 30;
  waiting[0].actions[0].on_hold = "the printer's quote";
  fakeApi({ "GET followups": () => waiting, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = screen.getByText("Send the index").closest("li") as HTMLElement;
  const pill = within(row).getByText("Paused: the printer's quote");
  expect(pill).toHaveAttribute("title", expect.stringMatching(/^Was due .*16/));
  expect(within(row).queryByText(/waiting 30d/)).toBeNull();
  expect(within(row).queryByRole("button", { name: "Followed up" })).toBeNull();
  await user.click(within(row).getByRole("button", { name: "More actions for Send the index" }));
  expect(await screen.findByRole("menuitem", { name: "Resume" })).toBeInTheDocument();
});

test("Pause asks what it waits for with the cursor in the field, acts at once and can be undone", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET followups": () => waitingSections(),
    "GET people": () => [],
    "POST actions/ACT-1/hold": () => ({ ok: "ACT-1", previous: null }),
    "POST actions/ACT-1/hold/restore": () => ({ ok: "ACT-1" }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = screen.getByText("Send the index").closest("li") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: "More actions for Send the index" }));
  await user.click(await screen.findByRole("menuitem", { name: "Pause" }));
  const field = within(row).getByRole("textbox", { name: "What is it waiting for?" });
  expect(field).toHaveFocus();
  expect(within(row).getByRole("button", { name: "Pause" })).toBeDisabled();
  await user.type(field, "the printer's quote");
  await user.click(within(row).getByRole("button", { name: "Pause" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/hold")?.body).toEqual({ waiting_for: "the printer's quote" }));
  expect(await screen.findByText("Paused, waiting for the printer's quote.")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/hold/restore")?.body).toEqual({ hold: null }));
});

test("Pause can take the day it comes back on, and sends it with the words", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET followups": () => waitingSections(),
    "GET people": () => [],
    "POST actions/ACT-1/hold": () => ({ ok: "ACT-1", previous: null }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = screen.getByText("Send the index").closest("li") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: "More actions for Send the index" }));
  await user.click(await screen.findByRole("menuitem", { name: "Pause" }));
  await user.type(within(row).getByRole("textbox", { name: "What is it waiting for?" }), "the holiday");
  fireEvent.change(within(row).getByLabelText("Comes back on (optional)"), { target: { value: "2099-01-05" } });
  await user.click(within(row).getByRole("button", { name: "Pause" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/hold")?.body).toEqual({ waiting_for: "the holiday", until: "2099-01-05" }));
});

test("Drop on an action row asks why with the cursor in the field, acts at once and Undo takes it back", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET followups": () => waitingSections(),
    "GET people": () => [],
    "POST actions/ACT-1/drop": () => ({ changeset: "CS-9", drafts: [], acts: [] }),
    "POST changesets/CS-9/undo": () => ({ restored: [0], skipped: [] }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = screen.getByText("Send the index").closest("li") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: "More actions for Send the index" }));
  await user.click(await screen.findByRole("menuitem", { name: "Drop" }));
  const field = within(row).getByRole("textbox", { name: "Why isn't it needed?" });
  expect(field).toHaveFocus();
  expect(within(row).getByRole("button", { name: "Drop it" })).toBeDisabled();
  await user.type(field, "The printer did it already");
  await user.click(within(row).getByRole("button", { name: "Drop it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/drop")?.body).toEqual({ reason: "The printer did it already" }));
  expect(await screen.findByText("Dropped as no longer needed.")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-9/undo")).toBe(true));
});

test("Escape closes the Drop form and sends nothing", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET followups": () => waitingSections(), "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for Send the index" }));
  await user.click(await screen.findByRole("menuitem", { name: "Drop" }));
  const field = await screen.findByRole("textbox", { name: "Why isn't it needed?" });
  await user.type(field, "x{Escape}");
  expect(screen.queryByRole("textbox", { name: "Why isn't it needed?" })).toBeNull();
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
});

test("Resume acts at once and Undo puts the old hold back", async () => {
  const user = userEvent.setup();
  const held = waitingSections();
  held[0].actions[0].on_hold = "the printer's quote";
  const previous = { waiting_for: "the printer's quote", since: "2026-10-10" };
  const calls = fakeApi({
    "GET followups": () => held,
    "GET people": () => [],
    "POST actions/ACT-1/unhold": () => ({ ok: "ACT-1", previous }),
    "POST actions/ACT-1/hold/restore": () => ({ ok: "ACT-1" }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = screen.getByText("Send the index").closest("li") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: "More actions for Send the index" }));
  await user.click(await screen.findByRole("menuitem", { name: "Resume" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST actions/ACT-1/unhold")).toBe(true));
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST actions/ACT-1/hold/restore")?.body).toEqual({ hold: previous }));
});

// ---- the table view (design 7.5) ----------------------------------------------------------------------------------------

const tableSections: S["FollowupSection"][] = [
  sections[0],
  {
    person: "PER-2",
    name: "Robin Sample",
    is_pm: false,
    questions: [
      { id: "Q-1", title: "Is the index final?", text: "", links: [{ label: "Book page", url: `${WEB}example.com/book` }], kind: "question", status: "open", project_name: "Book", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [] },
      { id: "Q-2", title: "Who writes the jacket copy?", text: "", links: [], kind: "question", status: "open", project_name: "Book", sent: "2026-10-10", waiting_days: null, chase_due: false, chases: 0, about: null, options: [] },
    ],
    actions: [
      { id: "ACT-2", text: "Send the acknowledgments page", due: "2099-10-23", project_name: "Book", links: [], told: null, to_send: true, told_days: null, followed_up: null, chase_due: false, chases: 0 },
      { id: "ACT-1", text: "Send the index", due: "2020-10-14", project_name: "Book", links: [{ label: "Book page", url: `${WEB}example.com/book` }], told: null, to_send: true, told_days: null, followed_up: null, chase_due: false, chases: 0 },
    ],
    message: "Hi Robin",
    to_send: 4,
  },
  sections[2],
].map((s) => ({
  ...s,
  questions: s.questions.map((q) => ({ ...q, outgoing: { text: q.title, project_name: q.project_name ?? "", side_name: (q as { side_name?: string | null }).side_name ?? null, links: q.links } })),
  actions: s.actions.map((a) => ({ ...a, outgoing: { text: a.text, project_name: a.project_name, side_name: (a as { side_name?: string | null }).side_name ?? null, links: a.links ?? [] } })),
})) as S["FollowupSection"][];

const tableRoutes = { ...markSentRoutes, "GET followups": () => tableSections };

async function showTable(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click(screen.getByRole("button", { name: "More actions for Robin Sample" }));
  await user.click(await screen.findByRole("menuitem", { name: "Show as a table" }));
}

test("the message is what shows first; the table is one choice in the person's menu, with no switch on the card", async () => {
  const user = userEvent.setup();
  fakeApi(tableRoutes);
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  expect(screen.queryByRole("radiogroup", { name: "Show as" })).toBeNull();
  expect(screen.getByRole("textbox", { name: /Message to Robin Sample/ })).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
  await user.click(screen.getByRole("button", { name: "More actions for Robin Sample" }));
  expect(await screen.findByRole("menuitem", { name: "Show as a table" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Show as a message" })).toBeNull();
});

test("the table says when a value was left out, and a message held back is not copied as a table either", async () => {
  const user = userEvent.setup();
  const held = "This names another client.";
  fakeApi({ ...tableRoutes, "GET followups": () => tableSections.map((s) => ({ ...s, secret_left_out: true, withheld: s.is_pm ? null : held })) });
  renderApp(<FollowUps />);
  await showTable(user);
  expect(screen.getByText(/was left out of this draft/)).toBeInTheDocument();
  expect(screen.getByText(held)).toHaveAttribute("role", "alert");
  expect(screen.getByRole("button", { name: "Copy as table" })).toBeDisabled();
});

test("the table is on screen before anything is copied: actions by due date with overdue first, questions by first asked", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(tableRoutes);
  renderApp(<FollowUps />);
  await showTable(user);
  const [actions, questions] = screen.getAllByRole("table");
  expect(within(actions).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Side or project", "To-do", "Due", "Link", "Your update"]);
  expect(within(questions).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Side or project", "Question", "First asked", "Link", "Your answer"]);
  const bodyRows = (table: HTMLElement) => within(table).getAllByRole("row").slice(1);
  const a = bodyRows(actions).map((r) => within(r).getAllByRole("cell").map((c) => c.textContent));
  expect(a.map((r) => r[1])).toEqual(["Send the index", "Send the acknowledgments page"]);
  // The project is on every row; overdue is said in words; no link is a dash; the fill-in column is empty.
  expect(a.map((r) => r[0])).toEqual(["Book", "Book"]);
  expect(a[0][2]).toMatch(/ · overdue$/);
  expect(a[1][2]).not.toMatch(/overdue/);
  expect(a[0][3]).toContain("Book page");
  expect(a[1][3]).toBe("—");
  expect(a.map((r) => r[4])).toEqual(["", ""]);
  const q = bodyRows(questions).map((r) => within(r).getAllByRole("cell").map((c) => c.textContent));
  expect(q.map((r) => r[1])).toEqual(["Who writes the jacket copy?", "Is the index final?"]);
  expect(q[0][2]).toMatch(/Oct 10/);
  expect(q[1][2]).toBe("Not sent yet");
  expect(q.map((r) => r[4])).toEqual(["", ""]);
  // Nothing has been copied, and no AI run or other request was made for it.
  expect(await navigator.clipboard.readText()).toBe("");
  expect(posts(calls)).toHaveLength(0);
});

test("the fill-in column is the last one, and the menu's Show as a message keeps the message", async () => {
  const user = userEvent.setup();
  fakeApi(tableRoutes);
  renderApp(<FollowUps />);
  await showTable(user);
  for (const table of screen.getAllByRole("table")) {
    const headers = within(table).getAllByRole("columnheader");
    expect(headers[headers.length - 1].textContent).toMatch(/^Your (update|answer)$/);
  }
  await user.click(screen.getByRole("button", { name: "More actions for Robin Sample" }));
  await user.click(await screen.findByRole("menuitem", { name: "Show as a message" }));
  expect(screen.getByRole("textbox", { name: /Message to Robin Sample/ })).toHaveValue("Hi Robin");
});

/** The browser's rich clipboard item, which the test browser lacks. */
class FakeClipboardItem {
  constructor(private data: Record<string, Blob>) {}
  get types() {
    return Object.keys(this.data);
  }
  async getType(type: string) {
    return this.data[type];
  }
}

test("Copy as table puts an HTML table on the clipboard and Copy for a spreadsheet puts tab-separated cells with full addresses", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(tableRoutes);
  renderApp(<FollowUps />);
  await showTable(user);
  await user.click(screen.getByRole("button", { name: "Copy for a spreadsheet" }));
  const sheet = await navigator.clipboard.readText();
  expect(sheet.split("\n")[0]).toBe("Side or project\tTo-do\tDue\tLink\tYour update");
  expect(sheet).toContain("Send the index");
  expect(sheet).toContain(`${WEB}example.com/book`);
  expect(sheet).not.toContain("Book page");
  expect(await screen.findByText("Copied for a spreadsheet.")).toBeInTheDocument();
  // The rich copy needs the browser's clipboard item, which the test browser lacks.
  vi.stubGlobal("ClipboardItem", FakeClipboardItem);
  const written: FakeClipboardItem[] = [];
  Object.defineProperty(navigator.clipboard, "write", { configurable: true, value: async (items: FakeClipboardItem[]) => void written.push(...items) });
  await user.click(screen.getByRole("button", { name: "Copy as table" }));
  await waitFor(() => expect(written).toHaveLength(1));
  const textOf = (blob: Blob) =>
    new Promise<string>((done) => {
      const reader = new FileReader();
      reader.onload = () => done(String(reader.result));
      reader.readAsText(blob);
    });
  const html = await textOf(await written[0].getType("text/html"));
  expect(html).toContain("<table");
  expect(html).toContain(`<a href="${WEB}example.com/book">Book page</a>`);
  expect(html).not.toContain("<caption");
  expect(await textOf(await written[0].getType("text/plain"))).toBe(sheet);
  expect(await screen.findByText("Copied as a table.")).toBeInTheDocument();
  expect(posts(calls)).toHaveLength(0);
});

test("when the browser can't copy a table the person is told, and nothing is marked sent", async () => {
  vi.stubGlobal("ClipboardItem", undefined);
  const user = userEvent.setup();
  const calls = fakeApi(tableRoutes);
  renderApp(<FollowUps />);
  await showTable(user);
  await user.click(screen.getByRole("button", { name: "Copy as table" }));
  expect(await screen.findByText(/Copying was blocked/)).toBeInTheDocument();
  // The table is selected, so the toast is true: it can be copied by hand.
  expect(window.getSelection()?.toString()).toContain("Send the index");
  expect(posts(calls)).toHaveLength(0);
});

test("the two copy buttons are named for where the table goes, with one hint, and Mark sent sits beside them", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(tableRoutes);
  renderApp(<FollowUps />);
  await showTable(user);
  const buttons = screen.getAllByRole("button").map((b) => b.textContent);
  const at = buttons.indexOf("Copy as table");
  expect(buttons.slice(at, at + 3)).toEqual(["Copy as table", "Copy for a spreadsheet", "I've sent it"]);
  expect(screen.getByText(/Copy for a spreadsheet to paste into cells/)).toBeInTheDocument();
  // Mark sent without a copy asks what was sent; after a copy of the table it marks the message as copied.
  await user.click(screen.getByRole("button", { name: "Copy for a spreadsheet" }));
  await user.click(screen.getAllByRole("button", { name: "I've sent it" })[0]);
  await waitFor(() => expect(calls.some((c) => c.route === "POST followups/PER-2/mark-sent")).toBe(true));
  expect(await screen.findByText("Marked as sent to Robin Sample")).toBeInTheDocument();
});

test("a link to a person's group opens the list that shows them, with the cursor on their group", async () => {
  const waiting: S["FollowupSection"] = {
    person: "PER-3",
    name: "Quinn Sample",
    is_pm: false,
    questions: [
      { id: "Q-5", title: "Can proof copies ship by Nov 3?", text: "", links: [], kind: "question", status: "sent", sent: "2026-10-12", waiting_days: 6, chase_due: false, chases: 0, about: null, options: [] },
    ],
    actions: [],
    message: "",
    to_send: 0,
  };
  const alsoWaiting: S["FollowupSection"] = { ...waiting, person: "PER-4", name: "Sam Sample", questions: [{ ...waiting.questions[0], id: "Q-6", title: "Is the jacket proof back?" }] };
  fakeApi({ "GET followups": () => [...sections, waiting, alsoWaiting], "GET people": () => [] });
  renderApp(<FollowUps />);
  await screen.findByRole("button", { name: /^Robin Sample/ });
  expect(screen.getByRole("button", { name: /^To send/ })).toHaveAttribute("aria-pressed", "true");
  const { reveal } = await import("../lib/reveal");
  act(() => {
    expect(reveal("person", "PER-3")).toBe(true);
  });
  const row = await screen.findByRole("listitem", { name: "Quinn Sample" });
  expect(screen.getByRole("button", { name: /^Waiting on them/ })).toHaveAttribute("aria-pressed", "true");
  // Their line has the cursor and is the one chosen, so their detail stands beside the list.
  await waitFor(() => expect(row).toHaveFocus());
  expect(await screen.findByRole("complementary", { name: "Quinn Sample" })).toBeInTheDocument();
});

const waitingQuestion = (extra: Partial<S["FollowupQuestion"]> = {}): S["FollowupQuestion"] => ({
  id: "Q-7",
  title: "Do we have written permission for the epigraph?",
  text: "",
  links: [],
  kind: "question",
  status: "sent",
  sent: "2026-10-10",
  followed_up: null,
  chases: 0,
  waiting_days: 6,
  chase_due: true,
  about: null,
  options: [],
  ...extra,
});

const nudgeText = "Hi Quinn,\n\nFollowing up on one thing from my note on Sat, Oct 10:\n\nDo we have written permission for the epigraph?\n\nA quick yes or no, or a date, is plenty.\n\nThanks!";
const nudgeSection = (extra: Partial<S["FollowupSection"]> = {}): S["FollowupSection"] => ({
  person: "PER-4",
  name: "Quinn Sample",
  is_pm: false,
  questions: [waitingQuestion()],
  actions: [],
  message: "",
  to_send: 0,
  nudge: { text: nudgeText, round: 1, question_ids: ["Q-7"], action_ids: [] },
  ...extra,
});

const nudgeRoutes = {
  "GET followups": () => [nudgeSection()],
  "GET people": () => [],
  "POST followups/PER-4/followed-up": () => ({ questions: 1, actions: 0, question_ids: ["Q-7"], action_ids: [], on: "2026-10-16", previous_told: {}, signal_at: null }),
  "POST followups/PER-4/unfollow": () => ({ ok: "PER-4" }),
};

test("a person who hasn't answered gets a drafted nudge: the items, the box with the template's text, then Copy and Mark sent", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(nudgeRoutes);
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(await screen.findByRole("button", { name: "Write a reminder" }));
  // The cursor is in the message, and what it lists is above it.
  const box = screen.getByRole("textbox", { name: /Message to Quinn Sample/ });
  expect(box).toHaveFocus();
  expect(box).toHaveValue(nudgeText);
  // All of a usual message is in view: the box is as many lines high as its words, never two.
  expect(Number(box.getAttribute("rows"))).toBeGreaterThan(nudgeText.split("\n").length);
  const card = box.closest("[data-nudge]") as HTMLElement;
  expect(within(card).getByText("Do we have written permission for the epigraph?", { selector: "li *, li" })).toBeInTheDocument();
  expect(within(card).getByText("1st follow-up")).toBeInTheDocument();
  // Copy puts the edited text on the clipboard and records nothing; Mark sent records the text as sent, with Undo.
  await user.type(box, " PS");
  await user.click(within(card).getByRole("button", { name: "Copy" }));
  expect(await navigator.clipboard.readText()).toBe(nudgeText + " PS");
  expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
  await user.click(within(card).getByRole("button", { name: "I've sent it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST followups/PER-4/followed-up")?.body).toEqual({
    text: nudgeText + " PS",
    question_ids: ["Q-7"],
    action_ids: [],
    held: { questions: [{ id: "Q-7", version: 0 }], actions: [], message: nudgeText, as_copied: false, copied_text: nudgeText + " PS", copy_basis: null },
    reconciled: false,
  }));
  expect(await screen.findByText(/Recorded your follow-up with Quinn/)).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST followups/PER-4/unfollow")?.body).toEqual({
      question_ids: ["Q-7"],
      action_ids: [],
      on: "2026-10-16",
      previous_told: {},
      signal_at: null,
    }),
  );
});

test("a nudge edited after Copy goes back to Copy and records nothing, and saying what was sent records those words as reconciled", async () => {
  const user = userEvent.setup();
  const calls = fakeApi(nudgeRoutes);
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(await screen.findByRole("button", { name: "Write a reminder" }));
  const box = screen.getByRole("textbox", { name: /Message to Quinn Sample/ });
  const card = box.closest("[data-nudge]") as HTMLElement;
  await user.click(within(card).getByRole("button", { name: "Copy" }));
  // Copied: the primary is Mark sent. An edit makes the box differ from the words copied, so it is Copy again.
  expect(await within(card).findByRole("button", { name: "I've sent it" })).toBeInTheDocument();
  await user.type(box, " PS");
  expect(await within(card).findByRole("button", { name: "Copy" })).toBeInTheDocument();
  expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
  // Marking it sent anyway asks what was actually sent, prefilled with the box, and records those words as reconciled.
  await user.click(within(card).getByRole("button", { name: "I've sent it" }));
  const sent = await within(card).findByRole("textbox", { name: /What you actually sent to Quinn Sample/ });
  expect(sent).toHaveValue(nudgeText + " PS");
  expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
  await user.click(within(card).getByRole("button", { name: "Mark as sent" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST followups/PER-4/followed-up")?.body).toEqual({
      text: nudgeText + " PS",
      question_ids: ["Q-7"],
      action_ids: [],
      held: { questions: [{ id: "Q-7", version: 0 }], actions: [], message: nudgeText, as_copied: false, copied_text: null, copy_basis: null },
      reconciled: true,
    }),
  );
});

test("a nudge whose question changed since it was allowed is withheld until the person ticks again, then it can be sent", async () => {
  const user = userEvent.setup();
  const reason = "This uses information from Salt Orchard. Allow it first, or take it out of the draft.";
  let allowed = false;
  const blocked = nudgeSection({
    nudge: { text: "", round: 1, question_ids: ["Q-7"], action_ids: [], withheld: reason, uses_sides: [{ id: "PRJ-1", name: "Salt Orchard" }] },
  });
  const calls = fakeApi({
    ...nudgeRoutes,
    "GET followups": () => [allowed ? nudgeSection() : blocked],
    "POST followups/PER-4/allow-sides": () => {
      allowed = true;
      return { changeset: "CS-2" };
    },
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(await screen.findByRole("button", { name: "Write a reminder" }));
  expect(await screen.findByText(reason)).toBeInTheDocument();
  const card = screen.getByRole("button", { name: "I've sent it" }).closest("[data-nudge]") as HTMLElement;
  expect(within(card).getByRole("button", { name: "I've sent it" })).toBeDisabled();
  await user.click(within(card).getByRole("button", { name: "Allow information from Salt Orchard in this message" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST followups/PER-4/allow-sides")).toHaveLength(1));
  expect(calls.find((c) => c.route === "POST followups/PER-4/allow-sides")?.body).toMatchObject({ allow: true, message: "follow_up", questions: [{ id: "Q-7" }] });
  await waitFor(() => expect(screen.getByRole("button", { name: "I've sent it" })).toBeEnabled());
});

test("a second nudge says which follow-up it is, and an item chased before shows when", async () => {
  const user = userEvent.setup();
  fakeApi({
    ...nudgeRoutes,
    "GET followups": () => [
      nudgeSection({
        questions: [waitingQuestion({ chases: 1, followed_up: "2026-10-12" })],
        nudge: { text: "Hi Quinn,\n\nChecking in again.", round: 2, question_ids: ["Q-7"], action_ids: [] },
      }),
    ],
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(await screen.findByRole("button", { name: "Write a reminder" }));
  expect(screen.getByText("2nd follow-up")).toBeInTheDocument();
  expect(screen.getByText(/first asked/)).toBeInTheDocument();
});

test("nothing is offered to draft while nothing has waited long enough", async () => {
  const user = userEvent.setup();
  fakeApi({ ...nudgeRoutes, "GET followups": () => [nudgeSection({ nudge: null, questions: [waitingQuestion({ chase_due: false, chases: 0, waiting_days: 1 })] })] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await screen.findByRole("heading", { name: "Quinn Sample" });
  expect(screen.queryByRole("button", { name: "Write a reminder" })).toBeNull();
});

// ---- Later: a question held for a meeting or a day ---------------------------------------------------------------------

function withLater(): S["FollowupSection"][] {
  const held = structuredClone(sections);
  const [first] = held[1].questions;
  held[1].questions = [];
  held[1].later = [{ ...first, id: "Q-1", held_until: "2026-10-20", held_for_name: null }];
  held[1].to_send = 1;
  return held;
}

test("Later lists the questions held for a meeting or a day, per person, and To send does not", async () => {
  const user = userEvent.setup();
  const held = withLater();
  const later = held[1].later ?? [];
  held[1].later = [...later, { ...later[0], id: "Q-5", title: "Is the cover final?", held_until: "2026-10-22", held_for_name: "Print sync" }];
  fakeApi({ "GET followups": () => held, "GET people": () => [] });
  renderApp(<FollowUps />);
  expect((await screen.findByRole("button", { name: /^Robin Sample/ })).closest("li")!).toHaveTextContent("1 to send");
  expect(screen.queryByText("Is the index final?")).toBeNull();
  await user.click(screen.getByRole("button", { name: /^Put off/ }));
  // One person holds all that is for later, so their items stand in place.
  const rows = within(await findInPlace())
    .getAllByRole("listitem")
    .filter((li) => li.parentElement?.tagName === "UL");
  expect(rows[0]).toHaveTextContent(/Is the index final\?/);
  expect(rows[0]).toHaveTextContent(/Waiting until .*20/);
  expect(rows[1]).toHaveTextContent(/Is the cover final\?/);
  expect(rows[1]).toHaveTextContent(/Waiting for Print sync, .*22/);
  expect(screen.queryByRole("button", { name: /Copy/ })).toBeNull();
});

test("Later says so when nothing is held, and Bring back to send brings a question back with Undo", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET followups": () => sections, "GET people": () => [] });
  const { unmount } = renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Put off/ }));
  expect(screen.getByText(/Nothing is put off until later\./)).toBeInTheDocument();
  unmount();
  const previous = { on: "2026-10-20", since: "2026-10-14" };
  const calls = fakeApi({
    "GET followups": () => withLater(),
    "GET people": () => [],
    "POST questions/Q-1/held-for": () => ({ ok: "Q-1", previous }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Put off/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for Is the index final?" }));
  await user.click(await screen.findByRole("menuitem", { name: "Bring back to send" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/held-for")?.body).toEqual({ held_for: null }));
  expect(await screen.findByText("Brought back to what is left to send.")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST questions/Q-1/held-for").at(-1)?.body).toEqual({ held_for: previous }));
});

test("Hold for later on a card holds a question for a day, with the cursor in the field, at once and with Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET followups": () => sections,
    "GET people": () => [],
    "GET today/agenda": () => [],
    "POST questions/Q-1/held-for": () => ({ ok: "Q-1", previous: null }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for Robin Sample" }));
  await user.click(await screen.findByRole("menuitem", { name: "Hold for later…" }));
  const choice = screen.getByRole("combobox", { name: "Hold it for" });
  expect(choice).toHaveFocus();
  const save = screen.getByRole("button", { name: "Hold for later" });
  expect(save).toBeDisabled();
  await user.type(screen.getByLabelText("On this day"), "2099-01-05");
  expect(save).toBeEnabled();
  await user.click(save);
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/held-for")?.body).toEqual({ held_for: { on: "2099-01-05" } }));
  expect(await screen.findByText(/^Kept for later, until /)).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST questions/Q-1/held-for").at(-1)?.body).toEqual({ held_for: null }));
});

test("Hold for later has one choice for next Monday: a day hold for the coming Monday, at once and with Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET followups": () => sections,
    "GET people": () => [],
    "GET today/agenda": () => [],
    "POST questions/Q-1/held-for": () => ({ ok: "Q-1", previous: null }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for Robin Sample" }));
  await user.click(await screen.findByRole("menuitem", { name: "Hold for later…" }));
  const choice = screen.getByRole("combobox", { name: "Hold it for" });
  await user.selectOptions(choice, within(await snapshotOf(choice)).getByRole("option", { name: /^Until next Monday, / }));
  expect(screen.queryByLabelText("On this day")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Hold for later" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/held-for")?.body).toEqual({ held_for: { on: nextMonday(new Date()) } }));
  const [y, m, d] = nextMonday(new Date()).split("-").map(Number);
  expect(new Date(y, m - 1, d).getDay()).toBe(1);
  expect(await screen.findByText(/^Kept for later, until /)).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST questions/Q-1/held-for").at(-1)?.body).toEqual({ held_for: null }));
});

test("Hold for later offers the meetings the calendar keeps entries for, a series as its next one, and holds for the one picked", async () => {
  const user = userEvent.setup();
  const meeting = (extra: Partial<S["AgendaItemView"]>): S["AgendaItemView"] => ({
    snapshot: "s", source: "c", title: "Print sync", start: "2026-10-20", all_day: true, cancelled: false, days: ["2026-10-20"], own: true, open_items: 0, entry: "EVT-1", ...extra,
  });
  const calls = fakeApi({
    "GET followups": () => sections,
    "GET people": () => [],
    "GET today/agenda": () => [meeting({ series: "SER-1" }), meeting({ title: "One-off review", entry: "EVT-2", series: null }), meeting({ title: "No entry", entry: null }), meeting({ title: "Called off", entry: "EVT-3", cancelled: true })],
    "POST questions/Q-1/held-for": () => ({ ok: "Q-1", previous: null }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for Robin Sample" }));
  await user.click(await screen.findByRole("menuitem", { name: "Hold for later…" }));
  const choice = await screen.findByRole("combobox", { name: "Hold it for" });
  await waitFor(async () => expect(within(await snapshotOf(choice)).getAllByRole("option")).toHaveLength(4));
  expect(within(await snapshotOf(choice)).getByRole("option", { name: "Print sync, the next one" })).toBeTruthy();
  expect(within(await snapshotOf(choice)).getByRole("option", { name: /^One-off review, / })).toBeTruthy();
  expect(within(await snapshotOf(choice)).queryByRole("option", { name: /No entry|Called off/ })).toBeNull();
  await user.selectOptions(choice, "series:SER-1");
  expect(screen.queryByLabelText("On this day")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Hold for later" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/held-for")?.body).toEqual({ held_for: { series: "SER-1" } }));
});

const twoQuestions: S["FollowupSection"][] = [
  sections[0],
  {
    ...sections[1],
    questions: [...sections[1].questions, { ...sections[1].questions[0], id: "Q-2", title: "Who signs off the proof?" }],
    to_send: 3,
  },
  sections[2],
];

test("a message with several questions can be held whole: one choice, with the cursor in its field, at once and with Undo", async () => {
  const user = userEvent.setup();
  const previous = [
    { id: "Q-1", held_for: null },
    { id: "Q-2", held_for: null },
  ];
  const calls = fakeApi({
    "GET followups": () => twoQuestions,
    "GET people": () => [],
    "GET today/agenda": () => [],
    "POST followups/PER-2/held-for": () => ({ ok: "PER-2", previous }),
    "POST followups/PER-2/held-for/restore": () => ({ ok: "PER-2" }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for Robin Sample" }));
  await user.click(await screen.findByRole("menuitem", { name: "Hold this message for later…" }));
  // the whole message is held, so no question is picked
  expect(screen.queryByRole("combobox", { name: "Which question" })).toBeNull();
  expect(screen.getByRole("combobox", { name: "Hold it for" })).toHaveFocus();
  const save = screen.getByRole("button", { name: "Hold for later" });
  expect(save).toBeDisabled();
  await user.type(screen.getByLabelText("On this day"), "2099-01-05");
  await user.click(save);
  await waitFor(() => expect(calls.find((c) => c.route === "POST followups/PER-2/held-for")?.body).toEqual({ held_for: { on: "2099-01-05" } }));
  expect(calls.some((c) => c.route.startsWith("POST questions/"))).toBe(false);
  expect(await screen.findByText(/^Kept for later, until /)).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST followups/PER-2/held-for/restore")?.body).toEqual({ holds: previous }));
});

test("the message for one side is held for that side alone (S-2127)", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET followups": () => twoQuestions.map((s) => ({ ...s, side: "PRJ-9", side_name: "Harbor Works" })),
    "GET people": () => [],
    "GET today/agenda": () => [],
    "POST followups/PER-2/held-for": () => ({ ok: "PER-2", previous: [] }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click((await screen.findAllByRole("button", { name: "More actions for Robin Sample" }))[0]);
  await user.click(await screen.findByRole("menuitem", { name: "Hold this message for later…" }));
  await user.type(screen.getByLabelText("On this day"), "2099-01-05");
  await user.click(screen.getByRole("button", { name: "Hold for later" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST followups/PER-2/held-for")?.body).toEqual({ held_for: { on: "2099-01-05" }, scope: { side: "PRJ-9" } }),
  );
});

test("a to-do paused before it was ever sent says so, with nothing to follow up or put off (S-2125)", async () => {
  const user = userEvent.setup();
  const paused = waitingSections();
  Object.assign(paused[0].actions[0], { told: null, told_days: null, to_send: false, out: false, on_hold: "the venue" });
  fakeApi({ "GET followups": () => paused, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  expect(await screen.findByText("Paused: the venue")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: `More actions for ${paused[0].actions[0].text}` }));
  expect(await screen.findByRole("menuitem", { name: "Resume" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Followed up" })).toBeNull();
  expect(screen.queryByRole("menuitem", { name: "Put off follow-up…" })).toBeNull();
});

test("each tab says how many people it holds, and Later is called Put off (S-1328)", async () => {
  fakeApi({ "GET followups": () => sections, "GET people": () => [], "GET acts": () => [] });
  renderApp(<FollowUps />);
  await screen.findByRole("listitem", { name: "Robin Sample" });
  const tabs = within(screen.getByRole("group", { name: "Show" })).getAllByRole("button").map((b) => b.textContent?.replace(/\s+/g, " ").trim());
  expect(tabs).toEqual([expect.stringMatching(/^To send \d+$/), expect.stringMatching(/^Put off \d+$/), expect.stringMatching(/^Waiting on them \d+$/)]);
  expect(screen.queryByRole("button", { name: /^Later/ })).toBeNull();
});

test("a message with one question offers only the one hold, not a second choice for the whole message", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET followups": () => sections, "GET people": () => [], "GET today/agenda": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for Robin Sample" }));
  expect(await screen.findByRole("menuitem", { name: "Hold for later…" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Hold this message for later…" })).toBeNull();
});

// By person or by project (design 7.5): the same open items, grouped under the project each belongs to.

const byProject: S["FollowupSection"][] = [
  sections[0],
  {
    ...sections[1],
    questions: [{ ...sections[1].questions[0], project_name: "Cover" }],
    actions: [{ ...sections[1].actions[0], project_name: "Book" }],
  },
];

test("a switch groups the open items by project, each saying who it is with and where it stands, the ones with no project last", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET followups": () => byProject, "GET people": () => [] });
  renderApp(<FollowUps />);
  expect(await screen.findByRole("radio", { name: "By person" })).toBeChecked();
  await user.click(screen.getByRole("radio", { name: "By project" }));
  const list = await screen.findByRole("list", { name: "Open follow-ups by project" });
  // One line per project, how many are open; the first project is chosen, and its items are in the detail beside the list.
  expect(within(list).getAllByRole("listitem").map((li) => li.getAttribute("aria-label"))).toEqual(["Book", "Cover"]);
  expect(within(list).getByRole("listitem", { name: "Book" })).toHaveTextContent("1 open");
  const book = await screen.findByRole("complementary", { name: "Book" });
  // One anatomy for every line: the words, then who it is with (their name is the button that opens their messages) and where it stands.
  expect(book).toHaveTextContent("Robin Sample · To-do · To send");
  expect(within(book).getByRole("button", { name: "Open Robin Sample's follow-ups" })).toHaveTextContent("Robin Sample");
  expect(within(book).queryByRole("button", { name: "Open" })).toBeNull();
  await user.click(within(list).getByRole("listitem", { name: "Cover" }));
  expect(await screen.findByRole("complementary", { name: "Cover" })).toHaveTextContent("Robin Sample · Question · To send");
  // The same To send / Later / Waiting on them switch as by person stays, and it picks the rows each project holds.
  expect(screen.getByRole("group", { name: "Show" })).toBeInTheDocument();
});

test("by project the To send, Later and Waiting on them switch stays and picks the rows each project lists", async () => {
  const user = userEvent.setup();
  const waiting = structuredClone(byProject);
  waiting[1].questions = [{ ...waiting[1].questions[0], status: "sent", sent: "2026-10-12", waiting_days: 5, chase_due: true, project_name: "Cover" }];
  waiting[1].later = [{ ...waiting[1].questions[0], id: "Q-8", title: "Is the jacket final?", status: "open", held_until: "2026-11-02", project_name: "Jacket" }];
  fakeApi({ "GET followups": () => waiting, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("radio", { name: "By project" }));
  expect(screen.getByRole("button", { name: /^To send/ })).toHaveAttribute("aria-pressed", "true");
  // Only Book holds anything to send: with one group its items are shown in place.
  expect(await screen.findByRole("heading", { name: "Book", level: 2 })).toBeInTheDocument();
  expect(screen.queryByRole("list", { name: "Open follow-ups by project" })).toBeNull();
  await user.click(screen.getByRole("button", { name: /^Waiting on them/ }));
  const cover = await screen.findByRole("heading", { name: "Cover", level: 2 });
  expect(cover).toBeInTheDocument();
  expect(document.body).toHaveTextContent("Robin Sample · Question · waiting 5 days · follow up");
  await user.click(screen.getByRole("button", { name: /^Put off/ }));
  expect(await screen.findByRole("heading", { name: "Jacket", level: 2 })).toBeInTheDocument();
  expect(document.body).toHaveTextContent("Robin Sample · Question · Later");
  expect(screen.getByRole("radio", { name: "By project" })).toBeChecked();
});

test("an item on no side has a heading of its own, never sitting under the side above it (S-1314)", async () => {
  const user = userEvent.setup();
  const onASide = { ...sections[1], questions: [], actions: [{ ...sections[1].actions[0], project_name: "Book", side: "SIDE-A", side_name: "Northfield" }] };
  const onNone = { ...sections[2], questions: [], actions: [{ ...sections[1].actions[0], id: "ACT-99", text: "Loose end", project_name: "", side: null, side_name: null }] };
  fakeApi({ "GET followups": () => [onASide, onNone], "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("radio", { name: "By project" }));
  const headings = (await screen.findAllByRole("heading", { level: 2 })).map((h) => h.textContent);
  expect(headings).toEqual(expect.arrayContaining(["Northfield", "No side"]));
  // The no-side line is the one under its own heading, after the side's.
  const noSide = screen.getByRole("heading", { name: "No side", level: 2 }).closest("section")!;
  expect(within(noSide).getAllByRole("listitem").map((li) => li.getAttribute("aria-label"))).toEqual(["Not in a project"]);
  const north = screen.getByRole("heading", { name: "Northfield", level: 2 }).closest("section")!;
  expect(within(north).queryByRole("listitem", { name: "Not in a project" })).toBeNull();
});

test("an item with no project is gathered under Not in a project, after the projects, never under No project", async () => {
  const user = userEvent.setup();
  const loose = [{ ...sections[1], questions: [], actions: [{ ...sections[1].actions[0], project_name: "" }] }, sections[2]];
  fakeApi({ "GET followups": () => loose, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("radio", { name: "By project" }));
  const list = await screen.findByRole("list", { name: "Open follow-ups by project" });
  expect(within(list).getAllByRole("listitem").map((li) => li.getAttribute("aria-label"))).toEqual(["Book", "Not in a project"]);
  expect(screen.queryByText("No project")).toBeNull();
});

test("an item filed on a side and in none of its projects is grouped as Not in a project under the side, never as a project", async () => {
  const user = userEvent.setup();
  const onSide = [{ ...sections[1], questions: [], actions: [{ ...sections[1].actions[0], project_name: "", side_name: "Orchard Press" }] }, sections[2]];
  fakeApi({ "GET followups": () => onSide, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("radio", { name: "By project" }));
  const list = await screen.findByRole("list", { name: "Open follow-ups by project" });
  expect(within(list).getAllByRole("listitem").map((li) => li.getAttribute("aria-label"))).toEqual(["Book", "Not in a project"]);
});

test("by project the lines are grouped by side first, each side under its name, then by project", async () => {
  const user = userEvent.setup();
  const orchard = { project: "PRJ-orchard", kind: "business", name: "Orchard Press" };
  const mixed: S["FollowupSection"][] = [
    {
      ...sections[1],
      questions: [{ ...sections[1].questions[0], project_name: "Cider", side: "PRJ-orchard" }],
      actions: [
        { ...sections[1].actions[0], project_name: "Garden", side: "PRJ-personal" },
        { ...sections[1].actions[0], id: "ACT-3", text: "Pick the apples", project_name: "", side_name: "Orchard Press", side: "PRJ-orchard" },
      ],
    },
  ];
  fakeApi({
    "GET followups": () => mixed,
    "GET people": () => [],
    "GET setup/business": () => ({ business: true, name: orchard.name, personal: "PRJ-personal", sides: [orchard], chosen: "work" }),
    "GET projects": () => [],
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("radio", { name: "By project" }));
  // Personal first, then the side; each side's projects under its own heading, the one in none of them last.
  const personal = await screen.findByRole("list", { name: "Personal" });
  expect(within(personal).getAllByRole("listitem").map((li) => li.getAttribute("aria-label"))).toEqual(["Garden"]);
  const side = screen.getByRole("list", { name: "Orchard Press" });
  expect(within(side).getAllByRole("listitem").map((li) => li.getAttribute("aria-label"))).toEqual(["Cider", "Not in a project"]);
  const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
  expect(headings.indexOf("Personal")).toBeLessThan(headings.indexOf("Orchard Press"));
  expect(screen.queryByText("No project")).toBeNull();
});

test("with only one group its items show in place, not as a list beside a pane that holds everything", async () => {
  const asked: S["FollowupSection"] = {
    ...sections[1],
    questions: [{ ...sections[1].questions[0], id: "Q-4", title: "Which printer do we use?", kind: "question", about: null }],
    actions: [],
    to_send: 1,
  };
  fakeApi({ "GET followups": () => [asked], "GET people": () => [] });
  renderApp(<FollowUps />);
  expect(await screen.findByRole("heading", { name: "Robin Sample", level: 2 })).toBeInTheDocument();
  expect(await screen.findByText("Which printer do we use?")).toBeInTheDocument();
  // No list of one line, and no pane.
  expect(screen.queryByRole("listitem", { name: "Robin Sample" })).toBeNull();
  expect(screen.queryByRole("complementary")).toBeNull();
  expect(document.querySelector("[data-in-place]")).not.toBeNull();
});

test("a link to the only group's items puts the cursor on its heading", async () => {
  const waiting: S["FollowupSection"] = { ...waitingSections()[0] };
  fakeApi({ "GET followups": () => [waiting], "GET people": () => [] });
  renderApp(<FollowUps />);
  await screen.findByText(/Nothing left to send/);
  const { reveal } = await import("../lib/reveal");
  act(() => {
    expect(reveal("person", "PER-2")).toBe(true);
  });
  const heading = await screen.findByRole("heading", { name: "Robin Sample", level: 2 });
  await waitFor(() => expect(heading).toHaveFocus());
});

test("a row's Open goes to that person's group, on the list that holds what is waiting on them", async () => {
  const user = userEvent.setup();
  const sent = structuredClone(byProject);
  sent[1].questions = [{ ...sent[1].questions[0], status: "sent", sent: "2026-10-12", waiting_days: 5, chase_due: true }];
  sent[1].actions = [];
  sent[1].to_send = 0;
  fakeApi({ "GET followups": () => sent, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("radio", { name: "By project" }));
  await user.click(screen.getByRole("button", { name: /^Waiting on them/ }));
  await user.click((await screen.findAllByRole("button", { name: "Open Robin Sample's follow-ups" }))[0]);
  expect(screen.getByRole("radio", { name: "By person" })).toBeChecked();
  expect(await screen.findByRole("heading", { name: "Robin Sample" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Waiting on them/ })).toHaveAttribute("aria-pressed", "true");
  expect(screen.queryByRole("list", { name: "Open follow-ups by project" })).toBeNull();
});

test("with no side besides Personal the follow-ups are by person only: there is no switch to group by project", async () => {
  fakeApi({
    "GET followups": () => byProject,
    "GET people": () => [],
    "GET setup/business": () => ({ business: false, name: null, personal: "PRJ-personal", sides: [], chosen: "me" }),
    "GET projects": () => [{ id: "PRJ-personal", name: "Personal", group: null, status: null, phase: null, target: null, owner: null, owner_name: null, summary: null, language: "en-US", language_own: false, role: "run", completed: false, spent_usd: 0, open_actions: 0, open_questions: 0, no_end: true }],
  });
  renderApp(<FollowUps />);
  await screen.findByRole("heading", { name: "Robin Sample", level: 2 });
  await waitFor(() => expect(screen.queryByRole("radiogroup", { name: "Group by" })).toBeNull());
  await waitFor(() => expect(screen.queryByRole("radio", { name: "By project" })).toBeNull());
  await waitFor(() => expect(screen.queryByRole("radio", { name: "By person" })).toBeNull());
  // The person filters stay.
  expect(screen.getByRole("group", { name: "Show" })).toBeInTheDocument();
});

test("on Today the switch is not shown", async () => {
  fakeApi({ "GET followups": () => byProject, "GET people": () => [] });
  renderApp(<FollowUps compact />);
  await screen.findByRole("button", { name: /^Robin Sample/ });
  expect(screen.queryByRole("radio", { name: "By project" })).toBeNull();
});

// ---- an ask that is an action: its project with the project it is part of, its notes, and Reassign (roadmap B-6a) -----------

function detailedSections(): S["FollowupSection"][] {
  const waiting = waitingSections();
  Object.assign(waiting[0].actions[0], {
    parent_name: "Upper Shelf",
    notes: "Ask about the paper too",
    version: 4,
    owners: [{ person: "PER-2", name: "Robin Sample" }],
  });
  return waiting;
}

const reassignRoutes = {
  "GET people": () => [
    { id: "PER-1", name: "Pat Example", status: "active" },
    { id: "PER-2", name: "Robin Sample", status: "active" },
    { id: "PER-3", name: "Sam Twin", status: "active" },
  ],
  "POST records/edit": () => ({ changeset: "CS-1" }),
  "POST changesets/CS-1/undo": () => ({ restored: [0], skipped: [] }),
};

test("a waiting ask that is an action names its project with the project it is part of", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET followups": () => detailedSections(), ...reassignRoutes });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = screen.getByText("Send the index").closest("li") as HTMLElement;
  expect(within(row).getByText("Upper Shelf › Book")).toBeInTheDocument();
  // Its date is said in words with the day it was sent; whether that date is past depends on the day the test runs.
  expect(row).toHaveTextContent(/Upper Shelf › Book · (due|overdue since) .*Oct 16 · sent Fri, Oct 9/);
});

test("an ask's notes are on hover, on focus and to a screen reader; an ask with none has neither", async () => {
  const user = userEvent.setup();
  const found = detailedSections();
  found[0].actions.push({ ...found[0].actions[0], id: "ACT-2", text: "Order the copies", notes: null });
  fakeApi({ "GET followups": () => found, ...reassignRoutes });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = screen.getByText("Send the index").closest("li") as HTMLElement;
  const title = within(row).getByText("Send the index");
  expect(title.closest("[title]")).toHaveAttribute("title", "Ask about the paper too");
  // Focus on the row reads the notes: the row's words point at a description a screen reader reads.
  const described = title.closest("[aria-describedby]")!.getAttribute("aria-describedby")!;
  expect(document.getElementById(described)).toHaveTextContent("Ask about the paper too");
  const plain = screen.getByText("Order the copies").closest("li") as HTMLElement;
  expect(plain.querySelector("[title]")).toBeNull();
});

test("on a phone the notes are a second line, as there is no hover", async () => {
  document.documentElement.setAttribute("data-narrow", "");
  try {
    const user = userEvent.setup();
    fakeApi({ "GET followups": () => detailedSections(), ...reassignRoutes });
    renderApp(<FollowUps />);
    await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
    const line = await screen.findByText("Ask about the paper too");
    expect(line).toBeVisible();
    expect(line.closest("[title]")).toBeNull();
  } finally {
    document.documentElement.removeAttribute("data-narrow");
  }
});

test("Reassign on a waiting ask picks a person from a list, changes the owner and offers Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET followups": () => detailedSections(), ...reassignRoutes });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = screen.getByText("Send the index").closest("li") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: "More actions for Send the index" }));
  await user.click(await screen.findByRole("menuitem", { name: "Reassign…" }));
  const picker = await screen.findByRole("combobox", { name: "Reassign to" });
  await waitFor(() => expect(picker).toHaveFocus());
  await user.selectOptions(picker, "PER-3");
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST records/edit")?.body).toEqual({
      kind: "action",
      id: "ACT-1",
      read_version: 4,
      fields: { owners: [{ person: "PER-3" }] },
    }),
  );
  expect(await screen.findByText("Reassigned to Sam Twin.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST changesets/CS-1/undo")).toBe(true));
});

test("on a shared ask, Reassign changes the part of the person whose message it is and leaves the other owners", async () => {
  const user = userEvent.setup();
  const found = detailedSections();
  found[0].actions[0].owners = [
    { person: "PER-2", name: "Robin Sample" },
    { person: "PER-1", name: "Pat Example" },
  ];
  const calls = fakeApi({ "GET followups": () => found, ...reassignRoutes });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = screen.getByText("Send the index").closest("li") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: "More actions for Send the index" }));
  await user.click(await screen.findByRole("menuitem", { name: "Reassign…" }));
  expect(screen.queryByRole("combobox", { name: /Whose part/ })).toBeNull();
  await user.selectOptions(await screen.findByRole("combobox", { name: "Reassign to" }), "PER-3");
  await waitFor(() =>
    expect((calls.find((c) => c.route === "POST records/edit")?.body as { fields: unknown }).fields).toEqual({
      owners: [{ person: "PER-3" }, { person: "PER-1" }],
    }),
  );
});

test("a person chosen while what waits to go out is still loading stays chosen when it arrives", async () => {
  besidePane();
  type Acts = { acts: ReturnType<typeof actFixture>[] };
  let release: (value: Acts) => void = () => undefined;
  fakeApi({
    "GET followups": () => sections,
    "GET people": () => [],
    "GET acts": () => new Promise<Acts>((resolve) => (release = resolve)),
  });
  renderApp(<FollowUps />);
  const robin = await screen.findByRole("listitem", { name: "Robin Sample" });
  await userEvent.click(within(robin).getByRole("button", { name: /^Robin Sample/ }));
  expect(await screen.findByRole("complementary", { name: "Robin Sample" })).toBeInTheDocument();
  await act(async () => release({ acts: [] }));
  await waitFor(() => expect(screen.queryByRole("complementary", { name: OWN })).toBeNull());
  expect(screen.getByRole("complementary", { name: "Robin Sample" })).toBeInTheDocument();
});

// ---- a link that came from an email says so before it is opened (design 7.7) --------------------------------------------

test("a question's link that came from an email says so beside the link, and one the person wrote does not", async () => {
  const link = [{ label: "The portal", url: `${WEB}example.com/pay` }];
  const question = (id: string, title: string, from_outside: boolean) => ({ id, title, text: "", links: link, kind: "question", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [], from_outside });
  fakeApi({ "GET people": () => [] });
  renderApp(
    <ol>
      <DecisionRow question={question("Q-8", "Pay the printer?", true) as S["FollowupQuestion"]} reveal={0} />
      <DecisionRow question={question("Q-9", "Book the room?", false) as S["FollowupQuestion"]} reveal={0} />
    </ol>,
  );
  await screen.findByText("Pay the printer?");
  const rows = screen.getAllByRole("listitem").filter((r) => r.hasAttribute("data-item"));
  const asked = rows.filter((r) => r.textContent?.includes("Pay the printer?"));
  const own = rows.filter((r) => r.textContent?.includes("Book the room?"));
  expect(asked.some((r) => within(r).queryByText("From an email; check the address before you open it."))).toBe(true);
  expect(own.length).toBeGreaterThan(0);
  expect(own.every((r) => within(r).queryByText("From an email; check the address before you open it.") === null)).toBe(true);
});

// What is due soon (design 7.5): at the top of a person's group on every tab, so a date on another tab is never out of sight.

/** Robin with a message to send and a to-do already told to them that is overdue (so it is on Waiting on them, not on this tab). */
function dueElsewhere(): S["FollowupSection"][] {
  const robin = structuredClone(sections[1]);
  robin.actions = [
    { ...robin.actions[0], id: "ACT-1", text: "Send the index", due: "2020-10-14", told: "2020-10-09", to_send: false, told_days: 5, chase_due: true, due_soon: true },
  ];
  return [robin];
}

test("a to-do due soon that sits on Waiting on them is listed at the top of the person's group while To send is open, with its own primary", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "GET followups": () => dueElsewhere(), "GET people": () => [], ...finishRoutes });
  renderApp(<FollowUps />);
  const band = await screen.findByRole("heading", { name: "1 due soon" });
  const row = within(band.closest("[data-due-soon]") as HTMLElement).getByText("Send the index").closest("li") as HTMLElement;
  expect(row).toHaveTextContent("overdue since");
  // The same primary as on its own tab, and it acts at once.
  await user.click(within(row).getByRole("button", { name: "Followed up" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST followups/PER-2/actions/ACT-1/followed-up")).toBe(true));
  // The message to send is still there below it.
  expect(screen.getAllByRole("button", { name: "Copy message" }).length).toBeGreaterThan(0);
});

test("a to-do that is not sent yet and is due soon is listed while Waiting on them is open, and Show message opens the message", async () => {
  const user = userEvent.setup();
  const robin = structuredClone(sections[1]);
  robin.questions = [{ ...robin.questions[0], id: "Q-2", status: "sent", sent: "2026-10-08", waiting_days: 2 }];
  robin.actions = [{ ...robin.actions[0], id: "ACT-2", text: "Order the signs", due: "2020-10-14", to_send: true, due_soon: true }];
  fakeApi({ "GET followups": () => [robin], "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const band = (await screen.findByRole("heading", { name: "1 due soon" })).closest("[data-due-soon]") as HTMLElement;
  expect(within(band).getByText("Order the signs")).toBeInTheDocument();
  await user.click(within(band).getByRole("button", { name: "Show message to Robin Sample" }));
  expect(screen.getByRole("button", { name: /^To send/ })).toHaveAttribute("aria-pressed", "true");
  expect(await screen.findByRole("textbox", { name: /Message to Robin Sample/ })).toBeInTheDocument();
  // On its own tab it is in the message, not in a band.
  expect(screen.queryByRole("heading", { name: /due soon/ })).toBeNull();
});

test("a sent to-do that is due soon but whose follow-up is not due waits on the other person, so it is not in the band (X89)", async () => {
  const sentOnly = dueElsewhere();
  sentOnly[0].actions = sentOnly[0].actions.map((a) => ({ ...a, chase_due: false }));
  fakeApi({ "GET followups": () => sentOnly, "GET people": () => [] });
  renderApp(<FollowUps />);
  await screen.findByRole("button", { name: "Copy message" });
  expect(screen.queryByRole("heading", { name: /due soon/ })).toBeNull();
  expect(screen.queryByText("Send the index")).toBeNull();
});

test("a to-do already listed on the open tab is not repeated in the band, and with nothing due soon there is no band", async () => {
  const user = userEvent.setup();
  const waiting = waitingSections();
  waiting[0].actions[0].due_soon = true;
  fakeApi({ "GET followups": () => waiting, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await findInPlace();
  expect(screen.queryByRole("heading", { name: /due soon/ })).toBeNull();
  // Opened afresh, on its first tab.
  cleanup();
  forgetHeld();
  fakeApi({ "GET followups": () => [{ ...dueElsewhere()[0], actions: dueElsewhere()[0].actions.map((a) => ({ ...a, due_soon: false })) }], "GET people": () => [] });
  renderApp(<FollowUps />);
  await screen.findByRole("button", { name: "Copy message" });
  expect(screen.queryByRole("heading", { name: /due soon/ })).toBeNull();
});

test("by project, what is due soon on another tab opens the project's detail, with the same person link as its other rows", async () => {
  const user = userEvent.setup();
  const robin = dueElsewhere()[0];
  robin.actions[0].project_name = "Book";
  robin.questions = [{ ...robin.questions[0], project_name: "Book" }];
  fakeApi({ "GET followups": () => [robin], "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("radio", { name: "By project" }));
  const band = (await screen.findByRole("heading", { name: "1 due soon" })).closest("[data-due-soon]") as HTMLElement;
  expect(within(band).getByText("Send the index")).toBeInTheDocument();
  expect(band).toHaveTextContent(/Robin Sample · (To-do|Question) · overdue since/);
  expect(within(band).getByRole("button", { name: "Open Robin Sample's follow-ups" })).toHaveTextContent("Robin Sample");
  // Its own tab is Waiting on them: there it is listed once, in the project's items.
  await user.click(screen.getByRole("button", { name: /^Waiting on them/ }));
  await screen.findByRole("heading", { name: "Book", level: 2 });
  expect(screen.queryByRole("heading", { name: /due soon/ })).toBeNull();
});

test("each draft says which mailbox it is sent from: a list to pick from when several can send, starting on the conversation's own", async () => {
  const user = userEvent.setup();
  const several = sections.map((s) => (s.person === "PER-2" ? { ...s, send_from: ["alex@example.com", "blake@example.com", "casey@example.com"], send_from_default: "blake@example.com" } : s.person === "PER-9" ? { ...s, send_from: ["alex@example.com"], send_from_default: "alex@example.com" } : s));
  fakeApi({ "GET followups": () => several, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: "Robin Sample" }));
  const pane = await findPane();
  const pick = within(pane).getByRole("combobox", { name: "Send to Robin Sample from" });
  expect(within(await snapshotOf(pick)).getAllByRole("option").map((o) => o.textContent)).toEqual(["alex@example.com", "blake@example.com", "casey@example.com"]);
  expect(pick).toHaveValue("blake@example.com");
  // The pick is remembered for that person on this browser.
  await user.selectOptions(pick, "casey@example.com");
  expect(window.localStorage.getItem("cockpit:followups:send-from:PER-2")).toBe("casey@example.com");
  // Where one mailbox can send it is named, with nothing to pick.
  await user.click(screen.getByRole("button", { name: "Tess Example" }));
  const second = await findPane();
  expect(within(second).queryByRole("combobox", { name: /Send to/ })).toBeNull();
  expect(within(second).getByText("Send it from alex@example.com.")).toBeInTheDocument();
});

test("a draft with no mailbox to name says nothing about one", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET followups": () => sections, "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: "Robin Sample" }));
  const pane = await findPane();
  expect(within(pane).queryByText(/Send it from/)).toBeNull();
  expect(within(pane).queryByRole("combobox", { name: /Send to/ })).toBeNull();
});

test("a tab that holds nothing shows no side counts and no grouping switch, and a short list has no filter bar", async () => {
  setFilterBarMin(FILTER_BAR_MIN);
  const user = userEvent.setup();
  const orchard = { project: "PRJ-orchard", kind: "business", name: "Orchard Press" };
  fakeApi({
    "GET followups": () => sections,
    "GET people": () => [],
    "GET setup/business": () => ({ business: true, name: orchard.name, personal: "PRJ-personal", sides: [orchard], chosen: "work" }),
    "GET waiting": () => ({ changed: { total: 0 }, followups: { total: 4, sides: [{ side: "PRJ-orchard", count: 4 }] }, handled: { total: 0 }, open: { total: 0 } }),
    "GET projects": () => [],
  });
  renderApp(<FollowUps />);
  await screen.findByRole("button", { name: /^To send/ });
  // The few follow-ups on the first tab are fewer than the bar's minimum, so no side counts and no grouping switch are drawn.
  expect(screen.queryByRole("radio", { name: /Orchard Press/ })).toBeNull();
  expect(screen.queryByRole("radio", { name: "By project" })).toBeNull();
  await user.click(screen.getByRole("button", { name: /^Put off/ }));
  expect(screen.queryByRole("radio", { name: /waiting/ })).toBeNull();
});

test("a to-do's Nudge opens the person's group with the drafted message, ready to copy and not sent", async () => {
  const calls = fakeApi(nudgeRoutes);
  renderApp(<FollowUps />);
  await screen.findByRole("button", { name: /^Waiting on them/ });
  await waitFor(() => expect(reveal("nudge", "PER-4")).toBe(true));
  const box = await screen.findByRole("textbox", { name: /Message to Quinn Sample/ });
  expect(box).toHaveValue(nudgeText);
  expect(calls.some((c) => c.route === "POST followups/PER-4/followed-up")).toBe(false);
});

test("a question that came back open because the answer points at something not read says so on its card, as Today shows it, and Paste it opens Hand in (S-0936)", async () => {
  const heard: PasteIt[] = [];
  const stop = onPasteIt((request) => heard.push(request));
  const gone = `${WEB}example.com/pages/never-saved`;
  const question = (id: string, title: string, pointed: S["PointedView"] | null) => ({ id, title, text: "", links: [], kind: "question", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [], from_outside: false, pointed });
  fakeApi({ "GET people": () => [] });
  renderApp(
    <ol>
      <DecisionRow question={question("Q-5", "Which proof day?", { read: [], unread: [{ words: gone, reason: "unreadable", limit: null, choices: [] }], side: null, project: "PRJ-1" }) as S["FollowupQuestion"]} reveal={0} inLine />
      <DecisionRow question={question("Q-6", "Book the room?", null) as S["FollowupQuestion"]} reveal={0} inLine />
    </ol>,
  );
  const rows = await screen.findAllByRole("listitem");
  const [kept, plain] = rows.filter((r) => r.hasAttribute("data-item"));
  expect(within(kept).getByText("Your answer points at something that couldn't be read here, so this question stays open.")).toBeInTheDocument();
  expect(within(kept).getByText(`“${gone}”`)).toBeInTheDocument();
  expect(within(kept).getByText("couldn't be read here")).toBeInTheDocument();
  await userEvent.setup().click(within(kept).getByRole("button", { name: `Paste it: ${gone}` }));
  expect(heard).toEqual([{ project: "PRJ-1", words: gone }]);
  expect(within(plain).queryByText(/couldn't be read here/)).toBeNull();
  stop();
});

test("opened from Today, a decision whose row had to shorten its title says the whole original title, and a short one says it only once", async () => {
  const wall = `Confirm ${"the venue, the catering, the seating and the late arrivals for the autumn launch ".repeat(6).trim()}?`;
  const question = (id: string, title: string) => ({ id, title, text: "", links: [], kind: "decision", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [], from_outside: false });
  fakeApi({ "GET people": () => [] });
  const { unmount } = renderApp(
    <ol>
      <DecisionRow question={question("Q-7", wall) as S["FollowupQuestion"]} reveal={0} inLine />
    </ol>,
  );
  expect(await screen.findByText(wall)).toHaveAttribute("data-full-title");
  unmount();
  renderApp(
    <ol>
      <DecisionRow question={question("Q-6", "Book the room?") as S["FollowupQuestion"]} reveal={0} inLine />
    </ol>,
  );
  await screen.findByRole("listitem");
  expect(document.querySelector("[data-full-title]")).toBeNull();
});

// ---- B6a: waiting rows by person and side, the exact-send check, nudge wording -----------------------------------------

describe("a waiting row names person and side, and keeps the waiting age and the last verified contact apart", () => {
  const goWaiting = async (user: ReturnType<typeof userEvent.setup>, q: Partial<S["FollowupQuestion"]>, extra: Partial<S["FollowupSection"]> = {}) => {
    fakeApi({ "GET followups": () => [nudgeSection({ nudge: undefined, questions: [waitingQuestion(q)], ...extra })], "GET people": () => [] });
    renderApp(<FollowUps />);
    await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
    return (await screen.findByText("Do we have written permission for the epigraph?")).closest("li") as HTMLElement;
  };

  test("the first send and the last verified contact are two lines, the person is named with their side, and the next step is said", async () => {
    const row = await goWaiting(userEvent.setup(), {
      person_name: "Quinn Sample",
      person_where: "Example Works",
      waiting_since: "2026-10-01",
      waiting_since_days: 15,
      last_contact: "2026-10-12",
      last_contact_days: 4,
      next_step: "Follow up now",
    });
    expect(within(row).getByText("Quinn Sample · Example Works")).toBeInTheDocument();
    expect(within(row).getByText(/^Waiting since .* \(15 days\)$/)).toBeInTheDocument();
    expect(within(row).getByText(/^Last verified contact: .* \(4 days ago\)$/)).toBeInTheDocument();
    expect(within(row).getByText("Next: Follow up now")).toBeInTheDocument();
  });

  test("a row with no recorded contact says so and writes no date it does not have", async () => {
    const row = await goWaiting(userEvent.setup(), { waiting_since: null, waiting_since_days: null, last_contact: null, last_contact_days: null });
    expect(within(row).getByText("No verified contact date")).toBeInTheDocument();
    expect(within(row).queryByText(/Waiting since/)).toBeNull();
    expect(within(row).queryByText(/Last verified contact/)).toBeNull();
  });

  test("the row links to the message sent, what it holds up, and the record page", async () => {
    const row = await goWaiting(userEvent.setup(), {
      sent_message: { kind: "source", source: "SRC-1" },
      holds_up: [{ id: "ACT-9", text: "Print the proofs" }],
    });
    expect(within(row).getByText("The message you sent")).toBeInTheDocument();
    expect(within(row).getByRole("link", { name: "Holds up your own to-do: Print the proofs" })).toHaveAttribute("href", expect.stringMatching(/#records\/action\/ACT-9$/));
    expect(within(row).getByRole("link", { name: "Open the record" })).toHaveAttribute("href", expect.stringMatching(/#records\/question\/Q-7$/));
  });
});

describe("the exact-send check on a Follow-ups message", () => {
  const person: Partial<S["FollowupSection"]> = { reach: ["robin@example.com"], side: "SIDE-B", side_name: "Example Works", attachments: [] };
  const show = () => {
    const calls = fakeApi({ ...markSentRoutes, "GET followups": () => [sections[0], { ...sections[1], ...person }, sections[2]] });
    renderApp(<FollowUps />);
    return calls;
  };

  test("it names the recipient, the address and the side, says there are no attachments, and has no tick: Copy works at once and Mark sent follows it (S-1380)", async () => {
    const user = userEvent.setup();
    const calls = show();
    await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
    const pane = await findPane();
    // Who it is to, the address and the side are one line; there is nothing to say about attachments when there are none.
    expect(within(pane).getByText("To Robin Sample · robin@example.com · About: Example Works")).toBeInTheDocument();
    expect(within(pane).queryByText(/Attachments/)).toBeNull();
    // The person sends it themselves, so nothing is ticked first: Copy is enabled at once, and Mark sent follows the copy.
    expect(screen.queryByRole("checkbox", { name: "I checked every recipient and address" })).toBeNull();
    expect(underBox()).toBeEnabled();
    await copyChecked(user);
    const sent = within(pane).getAllByRole("button", { name: "I've sent it" })[0];
    expect(sent).toBeEnabled();
    await user.click(sent);
    await waitFor(() => expect(calls.some((c) => c.route === "POST followups/PER-2/mark-sent")).toBe(true));
    // The request is for the side the person saw.
    expect(calls.find((c) => c.route === "POST followups/PER-2/mark-sent")!.body).toMatchObject({ scope: { side: "SIDE-B" } });
  });

  test("Copy needs no address and no tick: it is enabled on the button and in the menu, and a person with no address on file copies too", async () => {
    const user = userEvent.setup();
    const plain = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
    const calls = fakeApi({ ...markSentRoutes, "GET followups": () => [sections[0], { ...sections[1], reach: [], attachments: [] }, sections[2]] });
    renderApp(<FollowUps />);
    await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
    await findPane();
    expect(underBox()).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "More actions for Robin Sample" }));
    expect(await screen.findByRole("menuitem", { name: /Copy as plain text/ })).not.toHaveAttribute("aria-disabled", "true");
    expect(plain).not.toHaveBeenCalled();
    expect(posts(calls)).toHaveLength(0);
  });

  test("a change to the words still copies exactly the words on screen", async () => {
    const user = userEvent.setup();
    show();
    await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
    await user.type(screen.getByRole("textbox", { name: /Message to Robin Sample/ }), " PS");
    expect(underBox()).toBeEnabled();
    await user.click(underBox());
    expect(await navigator.clipboard.readText()).toBe(sections[1].message + " PS");
  });

  // With the panel left open, Copy holds the message as the server has it now before it writes to the clipboard.
  const openRobin = async (user: ReturnType<typeof userEvent.setup>, extra: Record<string, (b: unknown) => unknown> = {}) => {
    let section: S["FollowupSection"] = { ...sections[1], ...person };
    let failing = false;
    const calls = fakeApi({
      ...markSentRoutes,
      "GET followups": () => (failing ? new Refuse(503, "unavailable") : [sections[0], section, sections[2]]),
      ...extra,
    });
    renderApp(<FollowUps />);
    await user.click(await screen.findByRole("button", { name: /^Robin Sample/ }));
    await findPane();
    return {
      calls,
      change: (patch: Partial<S["FollowupSection"]>) => (section = { ...section, ...patch }),
      fail: () => (failing = true),
      reads: () => calls.filter((c) => c.route === "GET followups").length,
    };
  };

  test("with the panel left open, an address changed elsewhere copies nothing: the panel shows the new address and nothing is recorded", async () => {
    const user = userEvent.setup();
    const robin = await openRobin(user);
    // The address changes on the server; the screen is not read again, reloaded or reopened.
    robin.change({ reach: ["robin.new@example.com"] });
    await user.click(underBox());
    expect(await screen.findByText(/Nothing was copied: the message to Robin Sample, its recipient or its address changed/)).toBeInTheDocument();
    expect(await navigator.clipboard.readText()).toBe("");
    const pane = await findPane();
    expect(within(pane).getByText("robin.new@example.com", { exact: false })).toBeInTheDocument();
    expect(posts(robin.calls)).toHaveLength(0);
    // Copy again, on the new address: the words are copied and the ask stays open.
    await user.click(underBox());
    await waitFor(async () => expect(await navigator.clipboard.readText()).toBe(sections[1].message));
    expect(posts(robin.calls)).toHaveLength(0);
  });

  test("with the panel left open, a fresh read that fails copies nothing and records nothing", async () => {
    const user = userEvent.setup();
    const robin = await openRobin(user);
    robin.fail();
    await user.click(underBox());
    expect(await screen.findByText("Nothing was copied: the recipient and address couldn't be checked just now. Try Copy again.")).toBeInTheDocument();
    expect(await navigator.clipboard.readText()).toBe("");
    expect(posts(robin.calls)).toHaveLength(0);
    // The screen keeps what it showed: the message and its review are still there to try again.
    expect(within(await findPane()).getByRole("textbox", { name: /Message to Robin Sample/ })).toHaveValue(sections[1].message);
  });

  test("when the review still matches, Copy reads it again and copies the words on screen, the person's own edit included", async () => {
    const user = userEvent.setup();
    const robin = await openRobin(user);
    await user.type(screen.getByRole("textbox", { name: /Message to Robin Sample/ }), " PS");
    const before = robin.reads();
    await user.click(underBox());
    await waitFor(async () => expect(await navigator.clipboard.readText()).toBe(`${sections[1].message} PS`));
    expect(robin.reads()).toBeGreaterThan(before);
    expect(posts(robin.calls)).toHaveLength(0);
  });

  test("a nudge's Copy needs no tick either, on the button and in the menu", async () => {
    const user = userEvent.setup();
    const calls = fakeApi({ ...nudgeRoutes, "GET followups": () => [nudgeSection({ reach: ["quinn@example.com"], attachments: [] })] });
    const plain = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
    renderApp(<FollowUps />);
    await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
    await user.click(await screen.findByRole("button", { name: "Write a reminder" }));
    const card = screen.getByRole("textbox", { name: /Message to Quinn Sample/ }).closest("[data-nudge]") as HTMLElement;
    const copy = () => within(card).getByRole("button", { name: "Copy" });
    expect(within(card).queryByRole("checkbox", { name: "I checked every recipient and address" })).toBeNull();
    expect(copy()).toBeEnabled();
    await user.click(within(card).getByRole("button", { name: "More actions for Quinn Sample" }));
    expect(await screen.findByRole("menuitem", { name: /Copy as plain text/ })).not.toHaveAttribute("aria-disabled", "true");
    await user.keyboard("{Escape}");
    await user.type(within(card).getByRole("textbox", { name: /Message to Quinn Sample/ }), " PS");
    await user.click(copy());
    await waitFor(() => expect(plain).toHaveBeenCalledWith(nudgeText + " PS"));
    expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
  });
});

test("a nudge needs no tick: Copy works at once, Mark sent follows it, and the request carries the side", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    ...nudgeRoutes,
    "GET followups": () => [nudgeSection({ side: "SIDE-B", side_name: "Example Works", reach: ["quinn@example.com"], attachments: [] })],
    "POST followups/PER-4/followed-up": () => ({ questions: 1, actions: 0, question_ids: ["Q-7"], action_ids: [], on: "2026-10-16", previous_told: {}, signal_at: null }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(await screen.findByRole("button", { name: "Write a reminder" }));
  const card = screen.getByRole("textbox", { name: /Message to Quinn Sample/ }).closest("[data-nudge]") as HTMLElement;
  expect(within(card).getByText("To Quinn Sample · quinn@example.com · About: Example Works")).toBeInTheDocument();
  expect(within(card).queryByRole("checkbox", { name: "I checked every recipient and address" })).toBeNull();
  expect(within(card).getByRole("button", { name: "Copy" })).toBeEnabled();
  await user.click(within(card).getByRole("button", { name: "Copy" }));
  expect(within(card).getByRole("button", { name: "I've sent it" })).toBeEnabled();
  await user.click(within(card).getByRole("button", { name: "I've sent it" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST followups/PER-4/followed-up")?.body).toMatchObject({ scope: { side: "SIDE-B" } }));
});

test("the To send tab counts the to-dos and questions to send, the unit of the menu and of each row, never the people (S-1683)", async () => {
  fakeApi({ "GET followups": () => sections, "GET people": () => [] });
  renderApp(<FollowUps />);
  await screen.findByRole("listitem", { name: "Robin Sample" });
  // Robin has 2 to send and Tess 1: the tab says 3, as the rows' "2 to send" and "1 to send" add up, not the 2 people.
  expect(screen.getByRole("listitem", { name: "Robin Sample" })).toHaveTextContent("2 to send");
  const tab = screen.getByRole("button", { name: "To send, 3 to-dos and questions" });
  expect(tab).toHaveTextContent("3");
});

test("what a read couldn't fetch has Done in place of an answer box, and Done can be undone", async () => {
  const user = userEvent.setup();
  const unread = { id: "Q-9", title: "Look for the 1 item in Your inbox that couldn't be read", text: "One that came up around Dec 30, 8:56 AM.", links: [], kind: "decision", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: "watch_unreadable", options: [] } as unknown as S["FollowupQuestion"];
  const calls = fakeApi({ "POST questions/Q-9/drop": () => ({ changeset: "CS-9" }), "POST changesets/CS-9/undo": () => ({ restored: [0], skipped: [] }), "GET people": () => [] });
  renderApp(<DecisionRow question={unread} reveal={0} />);
  expect(await screen.findByText(/One that came up around Dec 30/)).toBeInTheDocument();
  expect(screen.queryByRole("textbox")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Done" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST questions/Q-9/drop")).toBe(true));
  expect(await screen.findByText("Done. It won't be brought up again.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Undo/ })).toBeInTheDocument();
});
