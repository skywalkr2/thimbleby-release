import "@testing-library/jest-dom/vitest";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fakeApi, Refuse, renderApp } from "../test-utils";
import { SearchBox } from "./SearchBox";

const results = [
  { kind: "person", id: "P-1", title: "Priya Example", detail: "Engineer" },
  { kind: "action", id: "A-1", title: "Move the ladder to the shed", detail: null },
  { kind: "file", id: "FILE-1", title: "ladder-safety.pdf", detail: null },
  { kind: "lesson", id: "LES-1", title: "Check the ladder before lending it", detail: null },
];

function open() {
  const calls = fakeApi({ "GET search": (_b, q) => ({ results: q?.get("q") ? results : [] }), "POST ask": () => ({ id: "ASK-1" }) });
  const onOpenRecord = vi.fn();
  const onAsk = vi.fn();
  renderApp(<SearchBox onOpenRecord={onOpenRecord} onAsk={onAsk} />);
  return { calls, onOpenRecord, onAsk };
}

test("typing finds records and people locally, with Ask about it last, and sends no question", async () => {
  const user = userEvent.setup();
  const { calls } = open();
  await user.type(screen.getByRole("searchbox"), "ladder");
  const rows = await screen.findAllByRole("button", { name: /Priya Example|ladder/i });
  expect(rows.map((r) => r.textContent)).toEqual([expect.stringContaining("Priya Example"), expect.stringContaining("Move the ladder"), expect.stringContaining("ladder-safety.pdf"), expect.stringContaining("Check the ladder"), expect.stringContaining("Ask Helper about “ladder”")]);
  expect(calls.some((c) => c.route === "POST ask")).toBe(false);
});

test("a result opens its record; Ask about it opens Ask with the words, unsent", async () => {
  const user = userEvent.setup();
  const { onOpenRecord, onAsk, calls } = open();
  await user.type(screen.getByRole("searchbox"), "priya");
  await user.click(await screen.findByRole("button", { name: /Priya Example/ }));
  expect(onOpenRecord).toHaveBeenCalledWith("person", "P-1");
  await user.type(screen.getByRole("searchbox"), "priya");
  await user.click(await screen.findByRole("button", { name: /Ask Helper about/ }));
  expect(onAsk).toHaveBeenCalledWith("priya");
  expect(calls.some((c) => c.route === "POST ask")).toBe(false);
});

test("Ask about it carries where it was asked", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET search": () => ({ results }), "POST ask": () => ({ id: "ASK-1" }) });
  const onAsk = vi.fn();
  renderApp(<SearchBox onOpenRecord={() => undefined} onAsk={onAsk} from={{ kind: "project", id: "PRJ-9" }} />);
  await user.type(screen.getByRole("searchbox"), "priya");
  await user.click(await screen.findByRole("button", { name: /Ask Helper about/ }));
  // The record page the field was on goes with the words, so Ask can say where it came from; nothing is sent yet.
  expect(onAsk).toHaveBeenCalledWith("priya", { kind: "project", id: "PRJ-9" });
});

test("with nothing typed there is nothing to ask or find, and nothing found says so", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET search": () => ({ results: [] }) });
  renderApp(<SearchBox onOpenRecord={() => undefined} onAsk={() => undefined} />);
  expect(screen.queryByRole("button", { name: /Ask Helper about/ })).toBeNull();
  await user.type(screen.getByRole("searchbox"), "zzz");
  await waitFor(() => expect(screen.getByText(/Nothing found/)).toBeInTheDocument());
  expect(screen.getByRole("button", { name: /Ask Helper about “zzz”/ })).toBeInTheDocument();
});

test("a file and a piece of what was learned are rows under their own headings", async () => {
  const user = userEvent.setup();
  open();
  await user.type(screen.getByRole("searchbox"), "ladder");
  const file = await screen.findByRole("button", { name: /ladder-safety\.pdf/ });
  expect(file).toBeInTheDocument();
  expect(screen.getByText("Files")).toBeInTheDocument();
  expect(screen.getByText("Noted")).toBeInTheDocument();
});

test("the field is named for the assistant, and with nothing typed the one row is Ask", async () => {
  const user = userEvent.setup();
  const { onAsk } = open();
  const field = screen.getByRole("searchbox");
  expect(field).toHaveAttribute("placeholder", "Search or ask Helper");
  await user.click(field);
  const rows = screen.getAllByRole("button");
  expect(rows).toHaveLength(1);
  await user.click(rows[0]);
  expect(onAsk).toHaveBeenCalledWith("");
});

test("a row works where a pressed button takes no focus: the press leaves the cursor in the field, so the list stays until the click lands (S-3186)", async () => {
  const user = userEvent.setup();
  const { onAsk, onOpenRecord } = open();
  const field = screen.getByRole("searchbox");
  // What WebKit does on a mouse press on a button: unless the press is refused, the field loses the cursor to nothing.
  const press = (row: HTMLElement) => {
    if (fireEvent.mouseDown(row)) act(() => field.blur());
    expect(row).toBeInTheDocument();
    fireEvent.mouseUp(row);
    fireEvent.click(row);
  };
  await user.click(field);
  press(screen.getByRole("button", { name: "Ask Helper, or read earlier answers" }));
  expect(onAsk).toHaveBeenCalledWith("");
  await user.type(field, "ladder");
  press(await screen.findByRole("button", { name: /ladder-safety\.pdf/ }));
  expect(onOpenRecord).toHaveBeenCalledTimes(1);
});

test("results drop down from the field and close on Escape; the field does not take the cursor by itself", async () => {
  const user = userEvent.setup();
  open();
  const field = screen.getByRole("searchbox");
  expect(field).not.toHaveFocus();
  await user.type(field, "ladder");
  expect(await screen.findByRole("list", { name: "Results" })).toBeInTheDocument();
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("list", { name: "Results" })).toBeNull();
});

test("Enter in the field opens the first row", async () => {
  const user = userEvent.setup();
  const { onOpenRecord } = open();
  await user.type(screen.getByRole("searchbox"), "ladder");
  await screen.findByRole("button", { name: /Priya Example/ });
  await user.keyboard("{Enter}");
  expect(onOpenRecord).toHaveBeenCalledWith("person", "P-1");
});

// The title is the one its story cites. What Enter does since: words nothing was found for, and a question, go to Ask and are sent.
test("Enter with nothing found, or before the search has answered, never opens Ask; the question stays its own row (S-1138)", async () => {
  const user = userEvent.setup();
  let release: (v: unknown) => void = () => undefined;
  const gate = new Promise((r) => (release = r));
  fakeApi({ "GET search": async () => (await gate, { results: [] }) });
  const onAsk = vi.fn();
  renderApp(<SearchBox onOpenRecord={() => undefined} onAsk={onAsk} />);
  await user.type(screen.getByRole("searchbox"), "proposal");
  // Before the search has answered nobody knows whether there is something to open, so nothing is asked yet.
  await user.keyboard("{Enter}");
  expect(onAsk).not.toHaveBeenCalled();
  release(null);
  await waitFor(() => expect(onAsk).toHaveBeenCalledWith("proposal", null, true));
  expect(onAsk).toHaveBeenCalledTimes(1);
});

test("Enter on words nothing was found for asks and sends them, and the row says so; the row itself opens Ask without sending (S-2809)", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET search": () => ({ results: [] }) });
  const onAsk = vi.fn();
  renderApp(<SearchBox onOpenRecord={() => undefined} onAsk={onAsk} />);
  await user.type(screen.getByRole("searchbox"), "proposal");
  expect(await screen.findByText(/Nothing found for “proposal”/)).toBeInTheDocument();
  const row = screen.getByRole("button", { name: /Ask .* about “proposal”/ });
  expect(row).toHaveAccessibleDescription(/Enter/);
  await user.keyboard("{Enter}");
  expect(onAsk).toHaveBeenLastCalledWith("proposal", null, true);
  await user.click(screen.getByRole("searchbox"));
  await user.type(screen.getByRole("searchbox"), "proposal");
  await user.click(await screen.findByRole("button", { name: /Ask .* about “proposal”/ }));
  expect(onAsk).toHaveBeenLastCalledWith("proposal");
});

test("Enter on a question asks it even when the search found something, and on other words opens the first result (S-2809)", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET search": () => ({ results: [{ kind: "project", id: "PRJ-1", title: "Harbor", detail: null }] }) });
  const onAsk = vi.fn();
  const onOpen = vi.fn();
  renderApp(<SearchBox onOpenRecord={onOpen} onAsk={onAsk} />);
  await user.type(screen.getByRole("searchbox"), "when does Harbor start?");
  await user.keyboard("{Enter}");
  expect(onAsk).toHaveBeenCalledWith("when does Harbor start?", null, true);
  expect(onOpen).not.toHaveBeenCalled();
  await user.clear(screen.getByRole("searchbox"));
  await user.type(screen.getByRole("searchbox"), "Harbor");
  await screen.findByRole("button", { name: /^Harbor/ });
  await user.keyboard("{Enter}");
  expect(onOpen).toHaveBeenCalledWith("project", "PRJ-1");
  expect(onAsk).toHaveBeenCalledTimes(1);
});

test("a search that failed found nothing out, so Enter leaves the words in Ask without sending them (S-2809)", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET search": () => { throw new Error("no answer"); } });
  const onAsk = vi.fn();
  renderApp(<SearchBox onOpenRecord={() => undefined} onAsk={onAsk} />);
  await user.type(screen.getByRole("searchbox"), "proposal");
  await user.keyboard("{Enter}");
  await waitFor(() => expect(onAsk).toHaveBeenCalledWith("proposal"));
});

function alone(justMe: boolean) {
  const personal = { id: "PRJ-me", name: "My life", parent: null };
  fakeApi({
    "GET setup/business": () => ({ business: !justMe, name: null, personal: "PRJ-me", sides: justMe ? [] : [{ project: "PRJ-firm", kind: "business", name: "Orchard Press" }], chosen: null }),
    "GET projects": () => (justMe ? [personal] : [personal, { id: "PRJ-firm", name: "Orchard Press", parent: null }]),
    "GET search": (_b, q) => ({ results: q?.get("q") ? [{ kind: "project", id: "PRJ-me", title: "My life", detail: null }] : [] }),
  });
  renderApp(<SearchBox onOpenRecord={() => undefined} onAsk={() => undefined} />);
}

test("for a person with only their own life the field uses no work words and the Personal page is labelled by its name", async () => {
  const user = userEvent.setup();
  alone(true);
  await waitFor(() => expect(screen.getByRole("searchbox")).toHaveAttribute("placeholder", "A person or a to-do"));
  await user.type(screen.getByRole("searchbox"), "life");
  const row = await screen.findByRole("button", { name: /My life/ });
  expect(row).toHaveTextContent("My life");
  expect(screen.getByText("Areas")).toBeInTheDocument();
  expect(screen.queryByText("Projects")).toBeNull();
});

test("a work workspace keeps the usual placeholder and the Project label", async () => {
  const user = userEvent.setup();
  alone(false);
  await user.type(screen.getByRole("searchbox"), "life");
  await screen.findByRole("button", { name: /My life/ });
  expect(screen.getByText("Projects")).toBeInTheDocument();
  expect(screen.getByRole("searchbox")).toHaveAttribute("placeholder", "Search or ask Helper");
});

test("a result's title and detail never show a day as year-month-day", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET search": () => ({ results: [{ kind: "action", id: "A-2", title: "Send the venue list by 2026-11-02.", detail: "Due 2026-11-02" }] }) });
  renderApp(<SearchBox onOpenRecord={vi.fn()} onAsk={vi.fn()} />);
  await user.type(screen.getByRole("searchbox"), "venue");
  const row = await screen.findByRole("button", { name: /Send the venue list/ });
  expect(row.textContent).not.toMatch(/2026-11-02/);
});

test("each result has a glyph and no square tag, and Asking is set apart from the results by a rule and its own glyph", async () => {
  const user = userEvent.setup();
  open();
  await user.type(screen.getByRole("searchbox"), "ladder");
  const person = (await screen.findByRole("button", { name: /Priya Example/ })).closest("li")!;
  expect(person.querySelector("svg")).not.toBeNull();
  expect(person.querySelector("[data-pill]")).toBeNull();
  expect(screen.getByRole("button", { name: /Move the ladder/ }).closest("li")!.querySelector("[data-pill]")).toBeNull();
  // The Ask row is not a result: it has no kind tag, its own glyph and a rule above it (its own list item).
  const ask = screen.getByRole("button", { name: /Ask Helper about/ }).closest("li")!;
  expect(ask.querySelector("[data-pill]")).toBeNull();
  expect(ask.querySelector("svg")).not.toBeNull();
  expect(ask.className).toMatch(/askItem/);
  // The note about what asking does is inside the same panel as the rows.
  const panel = screen.getByRole("list", { name: "Results" }).parentElement!;
  expect(panel.textContent).toContain("Opens Ask with your question filled in. Helper gets it only when you send it.");
  expect(panel.textContent).not.toContain("Searching is free");
});

const COVERS = "Search looks through your people, projects, open to-dos, files, settings, the user guide's sections and what Helper has noted. It does not search the schedule, finished to-dos, mail or notes.";

test("nothing found names every kind search reads and every kind it leaves out (S-1115)", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET search": () => ({ results: [] }) });
  renderApp(<SearchBox onOpenRecord={() => undefined} onAsk={() => undefined} />);
  await user.type(screen.getByRole("searchbox"), "zzz");
  expect(await screen.findByText("Nothing found for “zzz”.")).toBeInTheDocument();
  expect(screen.getByText(COVERS)).toBeInTheDocument();
});

test("with results showing, what is searched is one click away behind a link, not above the results (S-1115, S-1303)", async () => {
  const user = userEvent.setup();
  open();
  await user.type(screen.getByRole("searchbox"), "ladder");
  await screen.findByRole("button", { name: /Priya Example/ });
  expect(screen.queryByText(COVERS)).toBeNull();
  await user.click(screen.getByRole("button", { name: "What's searched?" }));
  expect(screen.getByText(COVERS)).toBeInTheDocument();
});

test("a group that shows fewer than matched says so and lists every match on Show all; the count is every match (S-1303)", async () => {
  const user = userEvent.setup();
  const five = Array.from({ length: 5 }, (_, i) => ({ kind: "person", id: `P-${i}`, title: `Person ${i}`, detail: null }));
  const more = [...five, { kind: "person", id: "P-5", title: "Person 5", detail: null }, { kind: "person", id: "P-6", title: "Person 6", detail: null }];
  fakeApi({
    "GET search": (_b, q) => ({ results: q?.get("all") ? more : five, totals: { person: 7 } }),
  });
  renderApp(<SearchBox onOpenRecord={vi.fn()} onAsk={vi.fn()} />);
  await user.type(screen.getByRole("searchbox"), "person");
  expect(await screen.findByText("7 matches")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Person 6/ })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Show all 7 people" }));
  expect(await screen.findByRole("button", { name: /Person 6/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Show all/ })).toBeNull();
});

test("an open to-do's glyph is an open circle, never a check that reads as done (S-1303)", async () => {
  const user = userEvent.setup();
  open();
  await user.type(screen.getByRole("searchbox"), "ladder");
  const row = (await screen.findByRole("button", { name: /Move the ladder/ })).closest("li")!;
  expect(row.querySelector("svg circle")).not.toBeNull();
  expect(row.querySelector("svg path")).toBeNull();
});

test("results are grouped under what they are and counted, and the question to ask is the last of the same list", async () => {
  const user = userEvent.setup();
  open();
  await user.type(screen.getByRole("searchbox"), "ladder");
  await screen.findByRole("button", { name: /Priya Example/ });
  for (const heading of ["People", "To-dos", "Files", "Noted"]) expect(screen.getByText(heading)).toBeInTheDocument();
  expect(screen.getByText("4 matches")).toBeInTheDocument();
  const list = screen.getByRole("list", { name: "Results" });
  const items = within(list).getAllByRole("listitem");
  expect(items[items.length - 1]).toContainElement(screen.getByRole("button", { name: /Ask Helper about/ }));
  // A row says no kind of its own: the glyph and the group's heading do.
  expect(screen.getByRole("button", { name: /Priya Example/ })).not.toHaveTextContent("Person");
});

test("a long result title keeps to two lines and the question to ask stays at the foot of the scrolling panel", () => {
  const css = readFileSync(join(__dirname, "SearchBox.module.css"), "utf8");
  expect(css).toMatch(/\.main \{[^}]*-webkit-line-clamp: 2/);
  expect(css).toMatch(/\.drop \{[^}]*overflow-y: auto/);
  expect(css).toMatch(/\.askItem \{[^}]*position: sticky; bottom:/);
});

test("the key that reaches the search box shows in it while it is empty, and goes once something is typed", async () => {
  fakeApi({ "GET search": () => ({ results: [] }) });
  renderApp(<SearchBox keyHint="/" onOpenRecord={vi.fn()} onAsk={vi.fn()} />);
  const hint = document.querySelector("[data-key-hint]");
  expect(hint).toHaveTextContent("/");
  await userEvent.setup().type(screen.getByRole("searchbox"), "x");
  expect(document.querySelector("[data-key-hint]")).toBeNull();
});

test("the header's search also finds a setting by its words, under Settings, and opens the page that holds it", async () => {
  const user = userEvent.setup();
  const setting = {
    key: "steward.hold_outside_hours",
    group: "steward",
    description: "Hold what arrives outside working hours.",
    type: "yes_no",
    value: true,
    default: true,
    source: "default",
    locked: false,
    basic: true,
    editable: true,
    page: "today",
    topic: null,
    advanced: false,
  };
  fakeApi({ "GET search": () => ({ results }), "GET settings": () => ({ items: [setting], fingerprint: "f", search_words: {} }) });
  const onOpenRecord = vi.fn();
  renderApp(<SearchBox onOpenRecord={onOpenRecord} onAsk={() => undefined} />);
  await user.type(screen.getByRole("searchbox"), "working hours");
  await user.click(await screen.findByRole("button", { name: /Hold what arrives outside working hours/ }));
  expect(onOpenRecord).toHaveBeenCalledWith("setting", "today");
});

test("a section of the user guide is found by its title, offline and free, and opens the guide there (S-1851)", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET search": () => ({ results: [] }),
    "GET guide": () => ({
      sections: [
        { id: "today", title: "Today", text: "Today is the home screen." },
        { id: "when-something-goes-wrong", title: "When something goes wrong", text: "Every waiting item says why." },
        { id: "what-assistant-learned", title: "What {assistant} has learned", text: "Lessons." },
      ],
    }),
  });
  const onOpenRecord = vi.fn();
  renderApp(<SearchBox onOpenRecord={onOpenRecord} onAsk={vi.fn()} />);
  await user.type(screen.getByRole("searchbox"), "goes wrong");
  const row = await screen.findByRole("button", { name: /When something goes wrong/ });
  expect(screen.getByText("In the user guide")).toBeInTheDocument();
  // Every word typed has to be in the title: a section with only one of them is not offered.
  expect(screen.queryByRole("button", { name: /^Today/ })).not.toBeInTheDocument();
  await user.click(row);
  expect(onOpenRecord).toHaveBeenCalledWith("guide", "when-something-goes-wrong");
  // The assistant's name stands in its place in a title, so the person can find it by the name they know.
  await user.type(screen.getByRole("searchbox"), "helper learned");
  expect(await screen.findByRole("button", { name: /What Helper has learned/ })).toBeInTheDocument();
  expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
});

test("for words that are a question the way to ask stands above what wasn't found; for other words it stays last (S-3236)", async () => {
  const user = userEvent.setup();
  fakeApi({ "GET search": () => ({ results: [] }) });
  renderApp(<SearchBox onOpenRecord={() => undefined} onAsk={vi.fn()} />);
  const box = screen.getByRole("searchbox");
  await user.type(box, "where is the parcel of bulbs?");
  const none = await screen.findByText("Nothing found for “where is the parcel of bulbs?”.");
  const asks = () => screen.getAllByRole("button", { name: /^Ask / });
  expect(asks()).toHaveLength(1);
  expect(asks()[0]!.compareDocumentPosition(none) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(asks()[0]).toHaveAccessibleDescription(/Enter/);
  // The arrow from the field lands on it first.
  await user.keyboard("{ArrowDown}");
  expect(asks()[0]).toHaveFocus();
  await user.clear(box);
  await user.type(box, "bulbs");
  const other = await screen.findByText("Nothing found for “bulbs”.");
  expect(asks()).toHaveLength(1);
  expect(asks()[0]!.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
});

test("a question that found something, and one whose search failed, can still be asked first, once", async () => {
  const user = userEvent.setup();
  let down = false;
  fakeApi({ "GET search": () => (down ? new Refuse(503, "down") : { results: [{ kind: "person", id: "ana", title: "Ana", detail: null }] }) });
  const onAsk = vi.fn();
  renderApp(<SearchBox onOpenRecord={() => undefined} onAsk={onAsk} />);
  await user.type(screen.getByRole("searchbox"), "is Ana in?");
  const found = await screen.findByRole("button", { name: "Ana" });
  const ask = screen.getByRole("button", { name: /^Ask / });
  expect(ask.compareDocumentPosition(found) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  down = true;
  await user.clear(screen.getByRole("searchbox"));
  await user.type(screen.getByRole("searchbox"), "is Gideon in?");
  await waitFor(() => expect(screen.queryByRole("button", { name: "Ana" })).toBeNull());
  await user.click(screen.getByRole("button", { name: /^Ask / }));
  expect(onAsk).toHaveBeenLastCalledWith("is Gideon in?");
});
