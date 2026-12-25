// Follow-ups lists each person once on a tab, whatever number of sides they have follow-ups on; the sides sit inside the one
// row, each under its own heading with its own message (S-1440). The recipient line offers Add one when there is no address,
// the wording style is in the message's menu, and the project level is not drawn when there are no projects.
import "@testing-library/jest-dom/vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeSettings, settingItem } from "../lib/settings-fixtures";
import { besidePane, fakeApi, renderApp } from "../test-utils";
import { FollowUps } from "./FollowUps";
import { groupBySide } from "./FollowUpsByProject";

const question = (id: string, title: string, extra: Partial<S["FollowupQuestion"]> = {}): S["FollowupQuestion"] => ({
  id, title, text: "", links: [], kind: "question", status: "open", sent: null, waiting_days: null, chase_due: false, chases: 0, about: null, options: [], ...extra,
});
const person = (id: string, name: string, extra: Partial<S["FollowupSection"]> = {}): S["FollowupSection"] => ({
  person: id, name, is_pm: false, questions: [question(`Q-${id}`, `Question for ${name}`)], actions: [], message: `Hi ${name},\n\nQuestion for ${name}\n\nThanks!`, to_send: 1, ...extra,
});
const sent = (id: string, title: string) => question(id, title, { status: "sent", sent: "2026-10-08", waiting_days: 3 });

// Robin is on two sides: two sections from the server, one row on screen.
const two: S["FollowupSection"][] = [
  person("PER-1", "Ana Person"),
  person("PER-2", "Robin Sample", { side: "PRJ-a", side_name: "Harbor Works", reach: ["robin@example.com"], questions: [question("Q-A", "Is the index final?", { side: "PRJ-a", side_name: "Harbor Works" })], message: "Hi Robin, index?" }),
  person("PER-2", "Robin Sample", { side: "PRJ-b", side_name: "Book Club", reach: ["robin@example.com"], questions: [question("Q-B", "Who brings the tea?", { side: "PRJ-b", side_name: "Book Club" })], message: "Hi Robin, tea?" }),
];
const routes = (list: () => S["FollowupSection"][]) => ({ "GET followups": list, "GET people": () => [], "GET acts": () => [] });

describe("one row per person", () => {
  beforeEach(() => besidePane());

  test("a person on two sides is one row on To send, the tab counts their to-dos and questions, and the detail holds each side under its own heading with its own message", async () => {
    fakeApi(routes(() => two));
    renderApp(<FollowUps />);
    await screen.findByRole("listitem", { name: "Robin Sample" });
    expect(screen.getAllByRole("listitem", { name: "Robin Sample" })).toHaveLength(1);
    expect(screen.getByRole("listitem", { name: "Robin Sample" })).toHaveTextContent("2 to send");
    // The tab counts what is to send (Ana's one question and Robin's two), the unit of the menu's count, not the two people.
    expect(screen.getByRole("button", { name: /^To send/ })).toHaveTextContent("3");
    await userEvent.click(screen.getByRole("listitem", { name: "Robin Sample" }));
    const pane = await screen.findByRole("complementary", { name: "Robin Sample" });
    expect(within(pane).getByRole("heading", { name: "Harbor Works" })).toBeInTheDocument();
    expect(within(pane).getByRole("heading", { name: "Book Club" })).toBeInTheDocument();
    const boxes = within(pane).getAllByRole("textbox", { name: /Message to Robin Sample/ });
    expect(boxes.map((b) => (b as HTMLTextAreaElement).value)).toEqual(["Hi Robin, index?", "Hi Robin, tea?"]);
    // Each side has its own Copy: the two messages are never one.
    expect(within(pane).getAllByRole("button", { name: "Copy message" }).length).toBeGreaterThanOrEqual(2);
  });

  test("on Waiting on them a person on two sides is one row too, and the tab counts what waits on them", async () => {
    const waiting = two.map((s) => ({ ...s, to_send: 0, questions: s.questions.map((q) => sent(q.id, q.title)) }));
    fakeApi(routes(() => waiting));
    renderApp(<FollowUps />);
    await userEvent.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
    expect(await screen.findAllByRole("listitem", { name: "Robin Sample" })).toHaveLength(1);
    expect(screen.getByRole("listitem", { name: "Robin Sample" })).toHaveTextContent("2 waiting");
    expect(screen.getByRole("button", { name: /^Waiting on them/ })).toHaveTextContent("3");
  });
});

describe("the message's recipient and menu", () => {
  beforeEach(() => besidePane());

  test("a person with no address says so with Add one, a link to their page; a person with one has no such link", async () => {
    fakeApi(routes(() => [person("PER-1", "Ana Person", { reach: [] }), person("PER-2", "Robin Sample", { reach: ["robin@example.com"] })]));
    renderApp(<FollowUps />);
    const pane = await screen.findByRole("complementary", { name: "Ana Person" });
    const line = within(pane).getByLabelText("Who it goes to");
    expect(line).toHaveTextContent(/^To Ana Person · no address on file · Add one/);
    expect(within(line).getByRole("link", { name: "Add one address for Ana Person" })).toHaveAttribute("href", expect.stringContaining("PER-1"));
    await userEvent.click(screen.getByRole("listitem", { name: "Robin Sample" }));
    const robin = await screen.findByRole("complementary", { name: "Robin Sample" });
    expect(within(robin).queryByRole("link", { name: /^Add one/ })).toBeNull();
  });

  test("Change the wording style is in the message's menu and opens the style, not a button in the header", async () => {
    fakeSettings([settingItem("language.messages.greeting", { value: "Hi {first_name},", default: "Hi {first_name}," }), settingItem("language.messages.closing", { value: "Thanks!", default: "Thanks!" })], routes(() => [person("PER-1", "Ana Person")]));
    renderApp(<FollowUps />);
    await screen.findByRole("heading", { name: "Ana Person" });
    expect(screen.queryByRole("button", { name: "Change the wording style" })).toBeNull();
    const menu = screen.getAllByRole("button", { name: "More actions for Ana Person" }).at(-1)!;
    await userEvent.click(menu);
    await userEvent.click(await screen.findByRole("menuitem", { name: "Change the wording style" }));
    expect(await screen.findByRole("dialog", { name: "How your messages start and end" })).toBeInTheDocument();
  });
});

describe("by project", () => {
  const w = { t: (k: string) => ({ "followups.by_project.unplaced": "Not in a project", "followups.by_project.no_side": "No side" })[k] ?? k, tn: (k: string) => k } as never;

  test("with no project anywhere each side is the line itself, never 'Not in a project'", () => {
    const groups = groupBySide(two, [{ id: "PRJ-a", name: "Harbor Works" }, { id: "PRJ-b", name: "Book Club" }], w);
    expect(groups.flatMap((s) => s.groups.map((g) => g.title))).toEqual(["Harbor Works", "Book Club", "No side"]);
  });

  test("with a project somewhere an item filed on none is still 'Not in a project'", () => {
    const some = [person("PER-2", "Robin Sample", { side: "PRJ-a", side_name: "Harbor Works", questions: [question("Q-A", "x", { side: "PRJ-a", side_name: "Harbor Works", project_name: "Index" }), question("Q-B", "y", { side: "PRJ-a", side_name: "Harbor Works" })] })];
    const groups = groupBySide(some, [{ id: "PRJ-a", name: "Harbor Works" }], w);
    expect(groups[0].groups.map((g) => g.title)).toEqual(["Index", "Not in a project"]);
  });

  test("a to-do says the state its own row says: paused, waiting on them, or to send (S-2125)", () => {
    const todo = (id: string, extra: object) => ({ id, text: id, due: null, project_name: "Index", told: null, to_send: false, told_days: null, followed_up: null, chase_due: false, chases: 0, ...extra });
    const rows = [person("PER-2", "Robin Sample", { actions: [todo("a", { on_hold: "the venue" }), todo("b", { out: true }), todo("c", { to_send: true }), todo("d", { told: "2026-10-01", told_days: 4, chase_due: true })] })];
    const groups = groupBySide(rows, [], w);
    expect(groups[0].groups[0].items.map((item) => item.state)).toEqual(["hold.pill", "followups.filter.waiting", "followups.by_project.to_send", "followups.waiting_pill.chase"]);
  });
});
