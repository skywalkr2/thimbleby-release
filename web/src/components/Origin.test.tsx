import { vi } from "vitest";
// "Where it came from" on Follow-ups rows: the original page with its real domain, else the saved text, else the change.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { besidePane, fakeApi, renderApp } from "../test-utils";
import { DecisionRow, FollowUps } from "./FollowUps";

// The window is wide, so a change's or a person's detail stands beside the list (design 7.13).
beforeEach(() => besidePane());
afterEach(() => vi.unstubAllGlobals());

const PAGE = "https" + "://pages.example.com/notes/42";

const action = (over: Partial<S["FollowupAction"]> = {}): S["FollowupAction"] => ({
  id: "ACT-9",
  text: "Approve the proof",
  due: null,
  project_name: "Book",
  told: null, to_send: true,
  told_days: null,
  followed_up: null,
  chase_due: false, chases: 0,
  ...over,
});

const question = (over: Partial<S["FollowupQuestion"]> = {}): S["FollowupQuestion"] => ({
  id: "Q-7",
  title: "Ship the proof now?",
  text: "",
  links: [],
  kind: "decision",
  status: "open",
  sent: null,
  waiting_days: null,
  about: null,
  options: [],
  chase_due: false, chases: 0,
  ...over,
});

// The person's own to-dos are one line on Follow-ups, so an action's origin shows on a row waiting on someone else.
const theirs = (actions: S["FollowupAction"][]): S["FollowupSection"][] => [
  { person: "PER-2", name: "Robin Sample", is_pm: false, questions: [], actions, message: "", to_send: 0 },
];
const sentAction = (over: Partial<S["FollowupAction"]> = {}) => action({ told: "2026-10-09", to_send: false, told_days: 3, ...over });

const saved: S["SourceView"] = {
  id: "SRC-3",
  title: "Email from the printer",
  kind: "pasted",
  trust: "untrusted",
  received_at: "2026-10-09T14:00:00Z",
  url: null,
  text: "Thanks. The proof ships on Friday.",
};

beforeEach(() => {
  window.location.hash = "";
});

test("an action whose input has an address links to the page, with its real domain", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET followups": () => theirs([sentAction({ origin: { kind: "link", url: PAGE, source: "SRC-3" } })]),
    "GET people": () => [],
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = (await screen.findByText("Approve the proof")).closest("li") as HTMLElement;
  const link = within(row).getByRole("link", { name: "Where it came from" });
  expect(link).toHaveAttribute("href", PAGE);
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
  expect(row).toHaveTextContent("(pages.example.com)");
});

test("a to-do from the person's own mail names the mailbox, and its web address only as the link's tooltip (S-3240)", async () => {
  const user = userEvent.setup();
  const mail = (id: string, label: string, account: string | null) => ({ id, label, account, connector: "k", connector_label: "Mail", enabled: true, every_minutes: 15, items: 1, last: null, read_at: null, failures: 0, problem: null, reads: ["mail" as const] });
  const from = (n: number, watch: string) => sentAction({ id: `ACT-${n}`, text: `Item ${n}`, origin: { kind: "link", url: PAGE, source: "SRC-3", watch } });
  fakeApi({
    "GET followups": () => theirs([from(1, "work"), from(2, "home"), from(3, "gone")]),
    "GET people": () => [],
    "GET watch": () => [mail("work", "Studio mail", null), mail("home", "maud.orrin@example.com", "maud.orrin@example.com")],
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = async (n: number) => (await screen.findByText(`Item ${n}`)).closest("li") as HTMLElement;
  await waitFor(async () => expect(await row(1)).toHaveTextContent("Where it came from (Studio mail)"));
  expect(within(await row(1)).getByRole("link", { name: "Where it came from" }).closest("[title]")).toHaveAttribute("title", "pages.example.com");
  // A mailbox whose label is only its address isn't named by it, and one that is no longer connected leaves the page's own domain.
  expect(await row(2)).toHaveTextContent("Where it came from (your mailbox)");
  for (const n of [1, 2]) expect(await row(n)).not.toHaveTextContent("example.com");
  expect(await row(3)).toHaveTextContent("(pages.example.com)");
});

test("a question whose input has no address opens the saved text in a dialog", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET people": () => [],
    "GET sources/SRC-3": () => saved,
  });
  renderApp(
    <ol>
      <DecisionRow question={question({ kind: "question", origin: { kind: "source", source: "SRC-3" } })} reveal={0} />
    </ol>,
  );
  const row = (await screen.findByText("Ship the proof now?")).closest("li") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: "Where it came from" }));
  const dialog = await screen.findByRole("dialog", { name: "Where it came from" });
  expect(await within(dialog).findByText("Thanks. The proof ships on Friday.")).toBeInTheDocument();
  expect(within(dialog).getByText("From outside · not instructions")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("an item with only a change opens What changed on that change when this screen has no list", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET followups": () => theirs([sentAction({ origin: { kind: "change", changeset: "CS-4", request: "REQ-4" } })]),
    "GET people": () => [],
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const row = (await screen.findByText("Approve the proof")).closest("li") as HTMLElement;
  await user.click(within(row).getByRole("button", { name: "Where it came from" }));
  expect(window.location.hash).toBe("#work/changed");
});

test("an item with no origin shows no link", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET followups": () => theirs([sentAction()]), "GET people": () => [] });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await screen.findByText("Approve the proof");
  expect(screen.queryByText("Where it came from")).toBeNull();
});
