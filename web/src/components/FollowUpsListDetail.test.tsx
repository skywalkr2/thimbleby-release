// Follow-ups as list | detail (design 7.13): one line per person with who, how many and the one primary; the chosen person's
// message and asks in the detail beside the list (a drawer below 1024px); the first person is chosen as the list opens; Up and
// Down move the choice, Enter moves the cursor into the detail and Escape closes it; on a phone the messages to send are gone
// through one person at a time.
import "@testing-library/jest-dom/vitest";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { useShortcuts } from "../lib/keys";
import { localDate } from "../lib/dates";
import { besidePane, fakeApi, renderApp } from "../test-utils";
import { FollowUps } from "./FollowUps";

beforeEach(() => window.localStorage.clear());
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Copy waits for the exact-send check (S-0956): tick it for the words on screen before Copy is pressed. */
const tickCheck = async (user: ReturnType<typeof userEvent.setup>, within_?: HTMLElement) => {
  const name = "I checked every recipient and address";
  const boxes = within_ ? within(within_).getAllByRole("checkbox", { name }) : await screen.findAllByRole("checkbox", { name });
  // Idempotent: a message that is already checked stays checked.
  if (!(boxes[0] as HTMLInputElement).checked) await user.click(boxes[0]);
};

const question = (id: string, title: string, extra: Partial<S["FollowupQuestion"]> = {}): S["FollowupQuestion"] => ({
  id,
  title,
  text: "",
  links: [],
  kind: "question",
  status: "open",
  sent: null,
  waiting_days: null,
  chase_due: false,
  chases: 0,
  about: null,
  options: [],
  ...extra,
});

const person = (id: string, name: string, extra: Partial<S["FollowupSection"]> = {}): S["FollowupSection"] => ({
  person: id,
  name,
  is_pm: false,
  questions: [question(`Q-${id}`, `Question for ${name}`)],
  actions: [],
  message: `Hi ${name},\n\nQuestion for ${name}\n\nThanks!`,
  to_send: 1,
  ...extra,
});

const sections = [person("PER-1", "Ana Person"), person("PER-2", "Robin Sample"), person("PER-3", "Casey Moor")];

const routes = (list: () => S["FollowupSection"][] = () => sections, extra: Record<string, (b: unknown) => unknown> = {}) => ({
  "GET followups": list,
  "GET people": () => [],
  "POST followups/PER-1/mark-sent": () => ({ questions: 1, actions: 0, question_ids: ["Q-PER-1"], action_ids: [] }),
  ...extra,
});

function WithShortcuts() {
  useShortcuts({ next: "j", previous: "k", primary: "a" }, { undo: () => undefined, hand_in: () => undefined, ask: () => undefined, help: () => undefined });
  return <FollowUps />;
}

const line = (name: string) => screen.findByRole("listitem", { name });
const chosenId = () => document.querySelector("[aria-current]")?.getAttribute("data-choice");

describe("beside the list", () => {
  beforeEach(() => besidePane());

  test("a person is one line, and the first person is chosen as the list opens, with their message and asks in the detail", async () => {
    fakeApi(routes());
    renderApp(<FollowUps />);
    const pane = await screen.findByRole("complementary", { name: "Ana Person" });
    expect(chosenId()).toBe("PER-1");
    expect(within(pane).getByRole("textbox", { name: /Message to Ana Person/ })).toHaveValue(sections[0].message);
    expect(within(pane).getByText("Question for Ana Person")).toBeInTheDocument();
    // The line says who and how many and only opens the detail, which holds the one Copy; nothing of the message.
    const robin = await line("Robin Sample");
    expect(robin).toHaveTextContent("1 to send");
    expect(within(robin).getAllByRole("button").map((b) => b.textContent)).toEqual([expect.stringMatching(/^Robin Sample/)]);
    expect(within(pane).getAllByRole("button", { name: "Copy message" })).not.toHaveLength(0);
    expect(within(robin).queryByRole("textbox")).toBeNull();
    expect(screen.queryByText("Question for Robin Sample")).toBeNull();
  });

  test("a click on a line chooses that person, and Copy in the detail copies their message, after which the detail says Mark sent", async () => {
    const user = userEvent.setup();
    fakeApi(routes());
    renderApp(<FollowUps />);
    await screen.findByRole("complementary", { name: "Ana Person" });
    await user.click(await line("Robin Sample"));
    const pane = await screen.findByRole("complementary", { name: "Robin Sample" });
    expect(within(pane).getByText("Question for Robin Sample")).toBeInTheDocument();
    expect(chosenId()).toBe("PER-2");
    await tickCheck(user, pane);
    await user.click(within(pane).getAllByRole("button", { name: "Copy message" }).at(-1)!);
    expect(await navigator.clipboard.readText()).toBe(sections[1].message);
    expect(within(pane).getAllByRole("button", { name: "I've sent it" }).length).toBeGreaterThan(0);
    // No line carries a Copy or a Mark sent of its own.
    expect(within(await line("Robin Sample")).queryByRole("button", { name: /Copy message|Mark sent/ })).toBeNull();
    expect(within(await line("Casey Moor")).queryByRole("button", { name: /Copy message|Mark sent/ })).toBeNull();
  });

  test("a line to send says since when its oldest ask has been ready, as a weekday for a few days and a date after that, and nothing when it is new", async () => {
    const ago = (days: number) => {
      const d = new Date();
      d.setDate(d.getDate() - days);
      return localDate(d);
    };
    const weekday = new Intl.DateTimeFormat(undefined, { weekday: "short" }).format(new Date(`${ago(3)}T12:00:00`));
    fakeApi(routes(() => [person("PER-1", "Ana Person", { ready_since: ago(0) }), person("PER-2", "Robin Sample", { ready_since: ago(3) }), person("PER-3", "Casey Moor", { ready_since: ago(30) })]));
    renderApp(<FollowUps />);
    expect(await line("Robin Sample")).toHaveTextContent(`1 to send · ready since ${weekday}`);
    expect(await line("Casey Moor")).toHaveTextContent(/1 to send · ready since [A-Z][a-z]{2} \d{1,2}/);
    expect(await line("Ana Person")).not.toHaveTextContent("ready since");
    expect(document.body.textContent).not.toMatch(/ready since \d{4}-/);
  });

  test("a person who is away shows Out until the day they are back, and one at work shows nothing", async () => {
    fakeApi(routes(() => [person("PER-1", "Ana Person", { out_until: "2026-11-30" }), person("PER-2", "Robin Sample")]));
    renderApp(<FollowUps />);
    expect(await line("Ana Person")).toHaveTextContent("Out until Mon, Nov 30");
    expect(await line("Robin Sample")).not.toHaveTextContent("Out until");
  });

  test("a person away with no return date shows Out since the first day, never a made-up Out until", async () => {
    fakeApi(routes(() => [person("PER-1", "Ana Person", { out_since: "2026-12-07" }), person("PER-2", "Robin Sample", { out_until: "2026-11-30" })]));
    renderApp(<FollowUps />);
    expect(await line("Ana Person")).toHaveTextContent("Out since Mon, Dec 7, no return date given");
    expect(await line("Ana Person")).not.toHaveTextContent("Out until");
    expect(await line("Robin Sample")).toHaveTextContent("Out until Mon, Nov 30");
    expect(await line("Robin Sample")).not.toHaveTextContent("Out since");
  });

  test("Mark sent, from the detail, records the message and the person leaves the list, so the next is chosen", async () => {
    const user = userEvent.setup();
    let list = sections;
    const calls = fakeApi(
      routes(() => list, {
        "POST followups/PER-1/mark-sent": () => {
          list = sections.slice(1);
          return { questions: 1, actions: 0, question_ids: ["Q-PER-1"], action_ids: [] };
        },
        "POST followups/PER-1/unmark-sent": () => ({ ok: "PER-1" }),
      }),
    );
    renderApp(<FollowUps />);
    const pane = await screen.findByRole("complementary", { name: "Ana Person" });
    await user.click(within(pane).getByRole("button", { name: "More actions for Ana Person" }));
    await user.click(await screen.findByRole("menuitem", { name: "I've sent it" }));
    // With no copy it asks what was sent, prefilled with the draft; the person confirms those words.
    await user.click(await screen.findByRole("button", { name: "Mark as sent" }));
    // The words as shown, and what the message held (the items and their versions), so later items are never marked with it.
    await waitFor(() => expect(calls.find((c) => c.route === "POST followups/PER-1/mark-sent")?.body).toMatchObject({ text: sections[0].message, reconciled: true }));
    expect(calls.find((c) => c.route === "POST followups/PER-1/mark-sent")?.body).toHaveProperty("held");
    expect(await screen.findByRole("complementary", { name: "Robin Sample" })).toBeInTheDocument();
    expect(chosenId()).toBe("PER-2");
  });

  test("Down and Up move the choice with the cursor, Enter moves the cursor into the detail, Escape closes it and returns to the line", async () => {
    const user = userEvent.setup();
    fakeApi(routes());
    renderApp(<WithShortcuts />);
    await screen.findByRole("complementary", { name: "Ana Person" });
    (await line("Ana Person")).focus();
    await user.keyboard("{ArrowDown}");
    expect(await screen.findByRole("complementary", { name: "Robin Sample" })).toBeInTheDocument();
    expect(await line("Robin Sample")).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(await screen.findByRole("complementary", { name: "Casey Moor" })).toBeInTheDocument();
    await user.keyboard("{ArrowUp}");
    expect(await screen.findByRole("complementary", { name: "Robin Sample" })).toBeInTheDocument();
    await user.keyboard("{Enter}");
    const pane = screen.getByRole("complementary", { name: "Robin Sample" });
    await waitFor(() => expect(pane.contains(document.activeElement)).toBe(true));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("complementary")).toBeNull());
    await waitFor(async () => expect(await line("Robin Sample")).toHaveFocus());
  });

  test("Waiting on them: a line says who, how many and the longest wait; the detail has each ask with its own button and menu", async () => {
    const user = userEvent.setup();
    const waiting = person("PER-2", "Robin Sample", {
      to_send: 0,
      questions: [question("Q-7", "Is the index final?", { status: "sent", sent: "2026-10-10", waiting_days: 6, chase_due: true })],
      actions: [{ id: "ACT-1", text: "Send the index", due: null, project_name: "Book", told: "2026-10-12", to_send: false, told_days: 2, followed_up: null, chase_due: false, chases: 0 }],
    });
    // A second person is waited on too, so there is a list to choose from (one group alone is shown in place).
    const other = person("PER-3", "Casey Moor", { to_send: 0, questions: [question("Q-9", "Is the cover final?", { status: "sent", sent: "2026-10-11", waiting_days: 3 })] });
    fakeApi(routes(() => [waiting, other]));
    renderApp(<FollowUps />);
    await user.click(await screen.findByRole("button", { name: "Waiting on them" }));
    const row = await line("Robin Sample");
    expect(row).toHaveTextContent("2 waiting");
    expect(within(row).getByText("waiting 6 days · follow up")).toBeInTheDocument();
    const pane = await screen.findByRole("complementary", { name: "Robin Sample" });
    expect(within(pane).getByRole("button", { name: "Record reply" })).toBeInTheDocument();
    expect(within(pane).getByRole("button", { name: "Mark their work done" })).toBeInTheDocument();
    expect(within(pane).getByRole("button", { name: "More actions for Is the index final?" })).toBeInTheDocument();
    expect(within(pane).getByRole("button", { name: "More actions for Send the index" })).toBeInTheDocument();
  });
});

// A line never copies by itself (S-0956): its Copy, on Today's compact list or by the row's key on Follow-ups, goes to the
// detail's exact-send review. Having seen the message before proves nothing about the recipient and address as they are now.
const CHECK = "I checked every recipient and address";
const reach = { reach: ["robin@example.com"], attachments: [] };
const posts = (calls: { route: string }[]) => calls.filter((c) => c.route.startsWith("POST"));

function WithCopyKey(props: { compact?: boolean }) {
  useShortcuts({ next: "j", previous: "k", primary: "a", copy: "c" }, { undo: () => undefined, hand_in: () => undefined, ask: () => undefined, help: () => undefined });
  return <FollowUps compact={props.compact} />;
}

describe("a line's Copy on Today's compact list", () => {
  const copyOn = (name: string) => within(screen.getByRole("listitem", { name })).getByRole("button", { name: "Copy message" });
  const drawerCheck = async (name: string) => within(await screen.findByRole("dialog", { name })).getByRole("checkbox", { name: CHECK });

  test("on a message not shown before, it opens the review with the cursor on its check, and copies nothing", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes());
    renderApp(<FollowUps compact />);
    await line("Casey Moor");
    await user.click(copyOn("Casey Moor"));
    const check = await drawerCheck("Casey Moor");
    await waitFor(() => expect(check).toHaveFocus());
    expect(check).not.toBeChecked();
    expect(await navigator.clipboard.readText()).toBe("");
    expect(posts(calls)).toEqual([]);
  });

  test("on the exact message opened before, it still opens the review and copies nothing until the check is ticked", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes());
    renderApp(<FollowUps compact />);
    await line("Robin Sample");
    await user.click(copyOn("Robin Sample"));
    await drawerCheck("Robin Sample");
    await user.click(within(screen.getByRole("dialog", { name: "Robin Sample" })).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    // The same words, already on screen once: the line still copies nothing by itself.
    await user.click(copyOn("Robin Sample"));
    const check = await drawerCheck("Robin Sample");
    await waitFor(() => expect(check).toHaveFocus());
    expect(await navigator.clipboard.readText()).toBe("");
    // The fresh check, then Copy: the exact words are copied and nothing is recorded, so the ask stays open.
    await user.click(check);
    const drawer = screen.getByRole("dialog", { name: "Robin Sample" });
    await user.click(within(drawer).getByRole("button", { name: "Copy message" }));
    expect(await navigator.clipboard.readText()).toBe(sections[1].message);
    expect(within(drawer).getByRole("button", { name: "I've sent it" })).toBeInTheDocument();
    expect(posts(calls)).toEqual([]);
    // The line is still on the list to send (behind the drawer, so hidden from the accessibility tree while it is open).
    expect(screen.getByRole("listitem", { name: "Robin Sample", hidden: true })).toBeInTheDocument();
  });

  test("after the address changes with the same words, Copy opens the review unchecked and copies nothing, and a fresh check copies", async () => {
    const user = userEvent.setup();
    let robin = { ...sections[1], ...reach };
    const calls = fakeApi(routes(() => [sections[0], robin, sections[2]]));
    const view = renderApp(<FollowUps compact />);
    await line("Robin Sample");
    await user.click(copyOn("Robin Sample"));
    await user.click(await drawerCheck("Robin Sample"));
    await user.click(within(screen.getByRole("dialog", { name: "Robin Sample" })).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    robin = { ...robin, reach: ["robin.new@example.com"] };
    await act(() => view.client.invalidateQueries());
    await user.click(copyOn("Robin Sample"));
    const check = await drawerCheck("Robin Sample");
    expect(check).not.toBeChecked();
    await waitFor(() => expect(check).toHaveFocus());
    expect(await navigator.clipboard.readText()).toBe("");
    const drawer = screen.getByRole("dialog", { name: "Robin Sample" });
    expect(within(drawer).getByText(/robin\.new@example\.com/)).toBeInTheDocument();
    await user.click(check);
    await user.click(within(drawer).getByRole("button", { name: "Copy message" }));
    expect(await navigator.clipboard.readText()).toBe(robin.message);
    expect(posts(calls)).toEqual([]);
  });

  test("with browser storage blocked the line still opens the review and copies nothing", async () => {
    const user = userEvent.setup();
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    fakeApi(routes());
    renderApp(<FollowUps compact />);
    await line("Robin Sample");
    await user.click(copyOn("Robin Sample"));
    await waitFor(async () => expect(await drawerCheck("Robin Sample")).toHaveFocus());
    expect(await navigator.clipboard.readText()).toBe("");
  });
});

describe("a line's Copy key on Follow-ups", () => {
  beforeEach(() => besidePane());

  test("on a line not chosen, the key opens its review with the cursor on the check, copies nothing unticked, and once ticked copies and records nothing", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes());
    renderApp(<WithCopyKey />);
    await screen.findByRole("complementary", { name: "Ana Person" });
    (await line("Robin Sample")).focus();
    await user.keyboard("c");
    const pane = await screen.findByRole("complementary", { name: "Robin Sample" });
    const check = within(pane).getByRole("checkbox", { name: CHECK });
    await waitFor(() => expect(check).toHaveFocus());
    expect(await navigator.clipboard.readText()).toBe("");
    // The detail is shown now: the key goes to it, and with the check unticked it still copies nothing.
    (await line("Robin Sample")).focus();
    await user.keyboard("c");
    await waitFor(() => expect(check).toHaveFocus());
    expect(await navigator.clipboard.readText()).toBe("");
    await user.click(check);
    (await line("Robin Sample")).focus();
    await user.keyboard("c");
    await waitFor(async () => expect(await navigator.clipboard.readText()).toBe(sections[1].message));
    expect(posts(calls)).toEqual([]);
    expect(await line("Robin Sample")).toBeInTheDocument();
  });
});

describe("a line's Copy key on Follow-ups below 1024px, where the detail is a drawer", () => {
  test("after the address changes with the same words, the key copies nothing and opens the review unticked, and a fresh check copies", async () => {
    const user = userEvent.setup();
    let robin = { ...sections[1], ...reach };
    const calls = fakeApi(routes(() => [sections[0], robin, sections[2]]));
    const view = renderApp(<WithCopyKey />);
    const row = await line("Robin Sample");
    // The message is opened and checked once, then the drawer is closed.
    await user.click(within(row).getByRole("button", { name: /^Robin Sample/ }));
    const first = await screen.findByRole("dialog", { name: "Robin Sample" });
    await user.click(within(first).getByRole("checkbox", { name: CHECK }));
    await user.click(within(first).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    robin = { ...robin, reach: ["robin.new@example.com"] };
    await act(() => view.client.invalidateQueries());
    (await line("Robin Sample")).focus();
    await user.keyboard("c");
    // Seen before with these exact words, but nothing is copied: the review opens on the new address, unticked.
    const drawer = await screen.findByRole("dialog", { name: "Robin Sample" });
    const check = within(drawer).getByRole("checkbox", { name: CHECK });
    expect(await navigator.clipboard.readText()).toBe("");
    expect(check).not.toBeChecked();
    await waitFor(() => expect(check).toHaveFocus());
    expect(within(drawer).getByText(/robin\.new@example\.com/)).toBeInTheDocument();
    await user.click(check);
    await user.click(within(drawer).getByRole("button", { name: "Copy message" }));
    expect(await navigator.clipboard.readText()).toBe(robin.message);
    expect(posts(calls)).toEqual([]);
  });
});

describe("below 1024px", () => {
  test("nothing is chosen as the list opens; a line opens its detail as a drawer, and closing it puts the cursor back on the line", async () => {
    const user = userEvent.setup();
    fakeApi(routes());
    renderApp(<FollowUps />);
    const row = await line("Robin Sample");
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.click(within(row).getByRole("button", { name: /^Robin Sample/ }));
    const drawer = await screen.findByRole("dialog", { name: "Robin Sample" });
    expect(within(drawer).getByRole("textbox", { name: /Message to Robin Sample/ })).toBeInTheDocument();
    await user.click(within(drawer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(async () => expect(await line("Robin Sample")).toHaveFocus());
  });
});

describe("review mode on a phone", () => {
  beforeEach(() => document.documentElement.setAttribute("data-narrow", ""));
  afterEach(() => document.documentElement.removeAttribute("data-narrow"));

  test("goes through the messages to send one person at a time, with Copy and Mark sent on the message and Next at the bottom", async () => {
    const user = userEvent.setup();
    const calls = fakeApi(routes());
    renderApp(<FollowUps />);
    await user.click(await screen.findByRole("button", { name: "Send one at a time" }));
    expect(await screen.findByRole("heading", { name: "1 of 3 to send" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: /Message to Ana Person/ })).toHaveValue(sections[0].message);
    expect(screen.queryByRole("textbox", { name: /Message to Robin Sample/ })).toBeNull();
    // The bar has Next only: nothing here is looked at and approved or sent back.
    const bar = screen.getByRole("group", { name: "What to do with this one" });
    expect(within(bar).getAllByRole("button").map((b) => b.textContent)).toEqual(["Next"]);
    await tickCheck(user);
    await user.click(screen.getAllByRole("button", { name: "Copy message" }).at(-1)!);
    expect(await navigator.clipboard.readText()).toBe(sections[0].message);
    expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
    await user.click(within(bar).getByRole("button", { name: "Next" }));
    expect(await screen.findByRole("heading", { name: "2 of 3 to send" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: /Message to Robin Sample/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Back to the list" }));
    expect(await screen.findByRole("heading", { name: "Follow-ups" })).toBeInTheDocument();
  });

  test("is offered only on a phone, and only on the list of messages to send", async () => {
    const user = userEvent.setup();
    fakeApi(routes());
    renderApp(<FollowUps />);
    await screen.findByRole("button", { name: "Send one at a time" });
    await user.click(screen.getByRole("button", { name: "Later" }));
    expect(screen.queryByRole("button", { name: "Send one at a time" })).toBeNull();
  });

  test("on a wide window there is no review mode", async () => {
    document.documentElement.removeAttribute("data-narrow");
    fakeApi(routes());
    renderApp(<FollowUps />);
    await line("Ana Person");
    expect(screen.queryByRole("button", { name: "Send one at a time" })).toBeNull();
  });
});
