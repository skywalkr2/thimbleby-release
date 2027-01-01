import "@testing-library/jest-dom/vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { longDay } from "../lib/dates";
import type { S } from "../lib/api";
import { day } from "../lib/dates";
import { actFixture } from "../lib/acts-fixtures";
import { person, project } from "../lib/records-fixtures";
import { fakeApi, handedSheet, renderApp, type Routes, wholeText } from "../test-utils";
import { RecordPage } from "./RecordPage";

// A person's page (design 7.14), built from the record-page parts: a header with a crumb, who they are and Edit; tabs for the
// overview, what is open and the history; and a details panel that says each fact once: how to reach them, who they are to you,
// the sides they are on, when you were last in touch, their dates and what matters to them.

/** An address is drawn in parts, so it breaks only after its "@" or a dot. */
const address = (whole: string) => (_: string, el: Element | null) => el?.hasAttribute("data-address") === true && el.textContent === whole;
const ANA = "Ana Example";
type Item = S["OpenItemView"];
const item = (over: Partial<Item> & Pick<Item, "kind" | "id" | "text">): Item => ({ record: "action", quiet: 0, promised: over.kind.startsWith("promised"), ...over });

const memory = (over: Partial<S["PersonMemoryView"]> = {}): S["PersonMemoryView"] => ({
  person: "PER-2",
  name: ANA,
  last_in_touch: { kind: "to", on: "2026-10-19", untrusted: false },
  asked_of: [],
  asked_by: [],
  promised_to: [item({ kind: "promised_to", id: "ACT-1", text: "Send the cover" })],
  promised_by: [item({ kind: "promised_by", id: "ACT-2", text: "Return the contract" })],
  reach: { kept: { email: ["ana@example.com"] }, replies_on: "email", replies_record: "SRC-1" },
  dates: [{ fact: "FACT-1", text: "Birthday is March 3", on: "2027-03-03", yearly: true }],
  matters: [{ fact: "FACT-3", text: "Prefers short notes", as_of: "2026-10-01" }],
  ...over,
});

const action = (id: string, text: string, extra: Partial<S["RecordPageView"]["open_actions"][number]> = {}) => ({ id, text, due: null, owners: [], project: "PRJ-1", project_name: "Harbor", origin: null, ...extra });

const pageOf = (over: Partial<S["RecordPageView"]> = {}): S["RecordPageView"] => ({
  kind: "person",
  id: "PER-2",
  version: 2,
  name: ANA,
  details: [],
  open_actions: [action("ACT-1", "Send the cover"), action("ACT-2", "Return the contract", { owners: [ANA] }), action("ACT-3", "Pick the paper"), action("ACT-4", "Book the room")],
  open_questions: [],
  completed_actions: [{ id: "ACT-9", text: "Choose the font", project: "PRJ-1", project_name: "Harbor", done_by: [], done_on: "2026-10-12" }],
  facts: [],
  fact_source: null,
  activity: [{ at: "2026-10-12T09:00:00Z", kind: "action", id: "ACT-9", name: "Choose the font", op: "action.add#0", fields: [], actor: "pm", by_assistant: false }],
  ...over,
});

const sideState = {
  "GET setup/business": () => ({ business: true, name: "Shop", personal: "PRJ-personal", sides: [{ project: "PRJ-shop", name: "Shop", kind: "business" }], chosen: "both" }),
  "GET projects": () => [project("PRJ-personal", "Personal"), project("PRJ-shop", "Shop")],
};

function serve(who: Partial<S["PersonView"]>, extra: Routes = {}, shown: S["RecordPageView"] = pageOf()) {
  return fakeApi({
    "GET record?kind=person&id=PER-2": () => ({ kind: "person", id: "PER-2", version: 3, fields: { id: "PER-2", full_name: ANA, how_to_reach: { email: ["ana@example.com"] }, aliases: [], name_verified: true, stance: null, ...(who.relation ? { relation: who.relation } : {}) }, long_text: [] }),
    "GET kinds/person": () => ({ kind: "person", fields: [{ name: "full_name", description: "", type: "text", required: true, editable: true }] }),
    "GET record-pages/PER-2?kind=person": () => shown,
    "GET people": () => [person("PER-1", "Robin Sample", { is_pm: true }), person("PER-2", ANA, { how_to_reach: { email: ["ana@example.com"] }, ...who })],
    "GET people/PER-2/memory": () => memory(),
    "GET me": () => ({ full_name: "Robin Sample", person: "PER-1" }),
    "GET settings": () => ({ fingerprint: "fp", items: [{ key: "workspace.contact_kinds", value: ["email", "phone"] }] }),
    "GET lists": () => [],
    "GET organizations": () => [],
    "GET records/person/PER-2/conversation": () => ({ kind: "person", id: "PER-2", turns: [] }),
    "GET plugin-actions?kind=person&id=PER-2": () => [],
    "GET task-kinds?kind=person&id=PER-2": () => [],
    ...sideState,
    ...extra,
  });
}

const friend = { relation: "my sister", side: "personal" as const, sides: ["PRJ-personal"] };
const colleague = { role: "customer", side: "business" as const, sides: ["PRJ-shop"], org: "ORG-1", org_name: "Shop" };

async function loaded() {
  renderApp(<RecordPage kind="person" id="PER-2" onBack={() => {}} />);
  return screen.findByRole("region", { name: "Details" });
}

test("the page has a crumb back to People, says who they are under the name, and has Edit beside its menu", async () => {
  serve(friend);
  await loaded();
  const crumb = screen.getByRole("link", { name: "Back to People" });
  expect(crumb.getAttribute("href")).toMatch(/#records\/people$/);
  expect(await screen.findByRole("heading", { level: 1, name: ANA })).toBeInTheDocument();
  expect(screen.getAllByText("your sister").length).toBeGreaterThan(0);
  // The one filled button drafts a message (they have an address); a to-do is added beside it; Edit is on their contact card.
  expect(screen.getByRole("button", { name: "Draft a message" }).getAttribute("data-variant")).toBe("primary");
  expect(screen.getByRole("button", { name: "Add a to-do" }).getAttribute("data-variant")).not.toBe("primary");
  const card = document.querySelector<HTMLElement>("[data-contact-card]")!;
  expect(within(card).getByRole("button", { name: "Edit" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Edit details" })).toBeNull();
  // The page's menu is at the end of the title's row, apart from the actions that wrap under it on a phone.
  const header = document.querySelector<HTMLElement>("[data-page-header]")!;
  const menu = within(header).getByRole("button", { name: /^More actions for / });
  expect(menu.closest("[role=group]")).toBeNull();
  expect(header.querySelector("h1")!.compareDocumentPosition(menu) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test("the details panel says each fact once: how to reach them, who they are, the sides, the last contact, dates and what matters", async () => {
  serve({ ...friend, sides: ["PRJ-personal", "PRJ-shop"], side: "both" });
  const details = await loaded();
  await within(details).findByText("Prefers short notes");
  const terms = within(details).getAllByRole("term").map((x) => x.textContent);
  expect(terms).toEqual(["Email", "Contact", "Sides", "Dates", "What matters to them"]);
  const value = (term: string) => within(details).getByText(term).closest("[data-definition]")!.querySelector("dd")!.textContent;
  expect(value("Email")).toContain("ana@example.com");
  // A kind with nothing yet is not a row with its own Add: one Add… menu offers the kinds still missing.
  expect(value("Contact")).toBe("Add…");
  expect(within(details).queryByRole("button", { name: "Add phone" })).toBeNull();
  expect(value("Sides")).toBe("PersonalShopChange");
  // How you were last in touch is the head of the card, with their initials, not a row of it.
  const head = document.querySelector<HTMLElement>("[data-contact-card] .contact-head")!;
  expect(head).toHaveTextContent("Last contact");
  expect(head).toHaveTextContent(day("2026-10-19"));
  expect(within(head).getByText("AE")).toBeInTheDocument();
  expect(value("Dates")).toContain("Birthday is March 3");
  // The internal bookkeeping is nowhere, and the way to reach them is not said a second time anywhere on the page.
  expect(screen.queryByText("Name checked")).toBeNull();
  expect(screen.queryByText("How to reach them")).toBeNull();
  expect(screen.getAllByText(address("ana@example.com"))).toHaveLength(1);
});

test("someone who works for the person's own business has it among their details, unless the line under their name says it", async () => {
  serve({ side: "business", sides: ["PRJ-shop"], org: "ORG-1", org_name: "Shop" });
  const details = await loaded();
  expect((await within(details).findByText("Organization")).closest("[data-definition]")!.querySelector("dd")).toHaveTextContent("Shop");
  cleanup();
  serve(colleague);
  const said = await loaded();
  expect((await screen.findAllByText("customer at Shop")).length).toBeGreaterThan(0);
  expect(within(said).queryByText("Organization")).toBeNull();
});

test("Add… lists the kinds of contact detail still missing, and choosing one opens its box in the card, not the form", async () => {
  const user = userEvent.setup();
  serve(friend);
  const details = await loaded();
  expect(within(details).queryByRole("button", { name: /^Add (email|phone)$/ })).toBeNull();
  await user.click(await within(details).findByRole("button", { name: "Add…" }));
  expect((await screen.findAllByRole("menuitem")).map((i) => i.textContent)).toEqual(["Phone"]);
  await user.click(screen.getByRole("menuitem", { name: "Phone" }));
  expect(await within(details).findByRole("textbox", { name: "New phone for Ana Example" })).toHaveFocus();
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("with no address on file the one primary action is Add an email to write to them, and it opens the email box in the card", async () => {
  const user = userEvent.setup();
  serve(friend, { "GET record?kind=person&id=PER-2": () => ({ kind: "person", id: "PER-2", version: 3, fields: { id: "PER-2", full_name: ANA, how_to_reach: {}, aliases: [], name_verified: true, stance: null }, long_text: [] }) });
  const details = await loaded();
  expect(screen.queryByRole("button", { name: "Draft a message" })).toBeNull();
  const primary = await screen.findByRole("button", { name: "Add an email to write to Ana" });
  expect(primary.getAttribute("data-variant")).toBe("primary");
  await user.click(primary);
  expect(await within(details).findByRole("textbox", { name: "New email for Ana Example" })).toHaveFocus();
});

test("every address or number they have is listed, a second one is added beside the first, and Remove takes one away with Undo", async () => {
  const user = userEvent.setup();
  const two = { "GET record?kind=person&id=PER-2": () => ({ kind: "person", id: "PER-2", version: 3, fields: { id: "PER-2", full_name: ANA, how_to_reach: { email: ["ana@example.com", "ana.home@example.net"] }, aliases: [], name_verified: true, stance: null, relation: "my sister" }, long_text: [] }) };
  const calls = serve(friend, { ...two, "POST people/PER-2": () => ({ ok: "PER-2" }) });
  const details = await loaded();
  expect(await within(details).findByText(address("ana@example.com"))).toBeInTheDocument();
  expect(within(details).getByText(address("ana.home@example.net"))).toBeInTheDocument();
  // Adding another keeps the two it has.
  await user.click(within(details).getByRole("button", { name: "Add another email" }));
  await user.type(within(details).getByLabelText("New email for Ana Example"), "ana.work@example.org");
  await user.click(within(details).getByRole("button", { name: "Add" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/PER-2")).toBe(true));
  expect(calls.find((c) => c.route === "POST people/PER-2")!.body).toEqual({ reach_add: { email: ["ana.work@example.org"] } });
  // Remove takes only that one, and Undo puts it back; neither sends the rest, so a change the page has not caught up with stays.
  await user.click(within(details).getByRole("button", { name: "Remove ana.home@example.net" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST people/PER-2")).toHaveLength(2));
  expect(calls.filter((c) => c.route === "POST people/PER-2")[1].body).toEqual({ reach_remove: { email: ["ana.home@example.net"] } });
  expect(await screen.findByText(wholeText("Removed ana.home@example.net from Ana Example."))).toBeInTheDocument();
  await user.click(screen.getAllByRole("button", { name: "Undo" }).at(-1)!);
  await waitFor(() => expect(calls.filter((c) => c.route === "POST people/PER-2")).toHaveLength(3));
  expect(calls.filter((c) => c.route === "POST people/PER-2")[2].body).toEqual({ reach_add: { email: ["ana.home@example.net"] } });
});

test("how you work with them is asked only of someone from a side of work, never of a sister", async () => {
  serve(friend);
  await loaded();
  await screen.findByText("Prefers short notes");
  expect(screen.queryByText("How you work with them")).toBeNull();
  expect(screen.queryByText(/I manage them/)).toBeNull();
});

test("someone from a side of work is asked how you work with them, and can be marked as left; a friend can't", async () => {
  const user = userEvent.setup();
  serve(colleague);
  await loaded();
  expect(await screen.findByText("How you work with them")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: `More actions for ${ANA}` }));
  expect(await screen.findByRole("menuitem", { name: "Mark as left" })).toBeInTheDocument();
});

test("a to-do only asked for says whom it is for or that they have it to do, never that it was promised (S-3235)", async () => {
  const user = userEvent.setup();
  const asked = memory({ promised_to: [item({ kind: "promised_to", id: "ACT-1", text: "Send the cover", promised: false })], promised_by: [item({ kind: "promised_by", id: "ACT-2", text: "Return the contract", promised: false })] });
  serve(friend, { "GET people/PER-2/memory": () => asked });
  await loaded();
  await user.click(await screen.findByRole("button", { name: /^Open items/ }));
  const open = await screen.findByRole("region", { name: `Open with ${ANA}` });
  expect(within(open).getByRole("link", { name: "Send the cover" }).closest("li")).toHaveTextContent("for Ana");
  expect(within(open).getByRole("link", { name: "Return the contract" }).closest("li")).toHaveTextContent("Ana has this to do");
  expect(open).not.toHaveTextContent(/promised/i);
});

test("a to-do they were handed says it is theirs to do, and a promise says who promised it; each is listed once", async () => {
  const user = userEvent.setup();
  serve(friend);
  await loaded();
  await user.click(await screen.findByRole("button", { name: /^Open items/ }));
  const open = await screen.findByRole("region", { name: `Open with ${ANA}` });
  expect(within(open).getAllByRole("link", { name: "Send the cover" })).toHaveLength(1);
  expect(within(open).getByRole("link", { name: "Send the cover" }).closest("li")).toHaveTextContent("you promised Ana");
  expect(within(open).getByRole("link", { name: "Return the contract" }).closest("li")).toHaveTextContent("Ana promised you");
  expect(within(open).getByRole("link", { name: "Pick the paper" }).closest("li")).not.toHaveTextContent("promised");
  // There is no second list of the same promises.
  expect(screen.queryByText("Ana promised you", { selector: "h4" })).toBeNull();
});

test("the overview says how many are open and links to the tab, which has all of them and what finished; the list is not shown twice (S-1391)", async () => {
  const user = userEvent.setup();
  serve(friend);
  await loaded();
  const count = await screen.findByRole("button", { name: `4 things open with Ana: see them` });
  expect(screen.queryByRole("region", { name: `Open with ${ANA}` })).toBeNull();
  expect(screen.queryByRole("region", { name: "Completed" })).toBeNull();
  await user.click(count);
  await waitFor(() => expect(screen.getByRole("button", { name: /^Open items/ })).toHaveAttribute("aria-pressed", "true"));
  const all = screen.getByRole("region", { name: `Open with ${ANA}` });
  expect(within(all).getAllByRole("link")).toHaveLength(4);
  expect(screen.getByRole("region", { name: "Completed" })).toBeInTheDocument();
});

test("the activity tab has the whole history, and the box to ask about them is one line on the overview", async () => {
  const user = userEvent.setup();
  serve(friend);
  await loaded();
  expect(await screen.findByRole("textbox", { name: "What do you want to know, or have done?" })).toBeInTheDocument();
  expect(screen.queryByText("Nothing has been said about this yet.")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Activity" }));
  expect(await screen.findByRole("region", { name: "Activity" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: `Open with ${ANA}` })).toBeNull();
});

test("the person's own page lists every job and business they keep, not only the organization their record names", async () => {
  serve(
    { ...friend, org: "ORG-1", org_name: "Studio" },
    {
      "GET me": () => ({ full_name: ANA, person: "PER-2" }),
      "GET setup/business": () => ({
        business: true,
        name: "Shop",
        personal: "PRJ-personal",
        sides: [
          { project: "PRJ-shop", name: "Shop", kind: "business", removable: false, filed: 0 },
          { project: "PRJ-job", name: "Studio", kind: "job", removable: false, filed: 0 },
        ],
        chosen: "work",
      }),
      "GET projects": () => [project("PRJ-personal", "Personal"), project("PRJ-shop", "Shop"), project("PRJ-job", "Studio")],
    },
  );
  renderApp(<RecordPage kind="person" id="PER-2" onBack={() => {}} />);
  const row = await screen.findByText("Your jobs and businesses");
  expect(row.closest("[data-definition]")!.querySelector("dd")!.textContent).toBe("ShopStudio");
});

// ---- the page to the 4.6 mockups: the primary, the contact card, the timeline and the box to ask --------------------------

test("the one filled button adds a to-do for them: the form opens with the cursor in its words and them as the one who does it", async () => {
  const user = userEvent.setup();
  serve(friend);
  await loaded();
  await user.click(screen.getByRole("button", { name: "Add a to-do" }));
  const dialog = await screen.findByRole("dialog", { name: "Add a to-do" });
  expect(within(dialog).getByRole("combobox", { name: "Who does it" })).toHaveValue("PER-2");
  expect(document.activeElement).toBe(within(dialog).getByRole("textbox", { name: /^What/ }));
});

test("the contact card has their initials on the color of their side, how you were last in touch and Edit, and the page marks the order of its parts", async () => {
  serve({ ...friend, sides: ["PRJ-personal", "PRJ-shop"], side: "both" });
  await loaded();
  const card = document.querySelector<HTMLElement>("[data-contact-card]")!;
  expect(within(card).getByText("AE")).toHaveAttribute("data-avatar", "");
  expect(within(card).getByText("AE")).toHaveAttribute("aria-hidden", "true");
  // The parts a narrow window puts in order: what is open, then the card, then the history, then the box to ask.
  const grid = document.querySelector<HTMLElement>("[data-person-page]")!;
  expect(grid.querySelector('[data-slot="open"]')).not.toBeNull();
  expect(grid.querySelector('[data-slot="rest"]')).not.toBeNull();
  expect(grid.querySelector('[data-slot="ask"]')).not.toBeNull();
  expect(card.closest(".record-rail")).not.toBeNull();
});

test("the box to ask is a card of the rail, titled with their first name, with a send button inside it", async () => {
  serve(friend);
  await loaded();
  expect(await screen.findByRole("heading", { name: "Ask about Ana" })).toBeInTheDocument();
  const ask = document.querySelector<HTMLElement>('[data-slot="ask"]')!;
  expect(within(ask).getByPlaceholderText("Ask anything about Ana")).toBeInTheDocument();
  expect(within(ask).getByRole("button", { name: "Send" })).toBeInTheDocument();
});

test("each line of the timeline has an icon for who did it", async () => {
  serve(friend, {}, pageOf({ activity: [
    { at: "2026-10-12T09:00:00Z", kind: "action", id: "ACT-9", name: "Choose the font", op: "action.add#0", fields: [], actor: "pm", by_assistant: false, made: "added" },
    { at: "2026-10-12T10:00:00Z", kind: "action", id: "ACT-8", name: "Pick the paper", op: "action.add#0", fields: [], actor: "assistant", by_assistant: true, made: "added" },
  ] }));
  await loaded();
  const entries = await screen.findAllByRole("listitem").then((all) => all.filter((li) => li.hasAttribute("data-activity-entry")));
  expect(entries).toHaveLength(2);
  for (const entry of entries) expect(entry.querySelector("svg")).not.toBeNull();
});

test("with nothing open with them the page says so in one plain line with the first useful step, and has no second add button beside the one filled one", async () => {
  serve(friend, {}, pageOf({ open_actions: [], open_questions: [], completed_actions: [] }));
  await loaded();
  const line = await screen.findByText("Nothing open with Ana yet. Add a first to-do.");
  expect(line.closest("[data-person-nothing]")).not.toBeNull();
  expect(line.closest("[data-empty]")).toBeNull();
  expect(screen.getAllByRole("button", { name: "Add a to-do" })).toHaveLength(1);
});

test("with no address on file the empty line also asks for one", async () => {
  serve(friend, { "GET record?kind=person&id=PER-2": () => ({ kind: "person", id: "PER-2", version: 3, fields: { id: "PER-2", full_name: ANA, how_to_reach: {}, aliases: [], name_verified: true, stance: null }, long_text: [] }) }, pageOf({ open_actions: [], open_questions: [], completed_actions: [] }));
  await loaded();
  expect(await screen.findByText("Nothing open with Ana yet. Add their email, or a first to-do.")).toBeInTheDocument();
});

test("the person's name is said once in the page's own places: no button or tab repeats it", async () => {
  serve(friend);
  await loaded();
  expect(screen.queryByRole("button", { name: /Add a to-do for/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /^Open with / })).toBeNull();
  // The kind of page is not a tag beside the name: the crumb says it is a person.
  expect(document.querySelector("[data-page-header] [data-pill]")).toBeNull();
});

// The parts the person mockup has beyond the overview: drafting a message, the files from them, and the tabs that hold them.
const fileFrom = (id: string, name: string, person: string | null): S["FileView"] => ({
  id,
  version: 1,
  name,
  media_type: "application/pdf",
  size: 2048,
  file_kind: "attachment",
  kind_label: "Document",
  project: null,
  meta: {},
  origin: "upload",
  replaces: null,
  from_person: person,
  added_at: "2026-10-09T14:00:00Z",
  data_level: "internal",
});
const waitingOn = { person: "PER-2", name: ANA, is_pm: false, questions: [{ id: "Q-1" }], actions: [], later: [] };

/** The page with a run that drafts a message: the ops wait for the person until the draft is read. */
function drafting(extra: Routes = {}, op: Partial<S["OpView"]> | null = { op: "act.draft" }) {
  let kept = false;
  const act = actFixture({ id: "XACT-9", status: "draft", channel: "copy" });
  const calls = serve(colleague, {
    "GET followups": () => [],
    "GET ai/accounts": () => [],
    "GET today/queue": () => [],
    "POST handin/sheet": (body) => ({ ...handedSheet(body), request: "REQ-9" }),
    "GET changes/REQ-9": () => ({
      id: "REQ-9", version: 1, dismissed: false, state: "review", waiting: null, created_at: "2026-10-09T14:00:00Z", note: null, source: null, source_title: null,
      changeset: {
        id: "CS-9", summary: "", status: "applied", reviewed: false, trust: "trusted",
        ops: op ? [{ index: 0, title: "", meta: {}, ...op, status: kept ? "applied" : "held" }] : [],
        made: kept ? [{ kind: "message", id: "XACT-9", label: "The cover", record: { kind: "act", id: "XACT-9" } }] : [],
      },
    }),
    "POST changesets/CS-9/ops/0/release": () => {
      kept = true;
      return { ok: true };
    },
    "GET acts?status=draft&status=approved&status=sending&status=stale&status=failed&status=uncertain": () => ({ acts: kept ? [act] : [] }),
    ...extra,
  });
  return calls;
}

test("Draft a message asks what to say in one box, on the side they are on, and shows the draft there to copy, change and review (S-2841)", async () => {
  const user = userEvent.setup();
  window.location.hash = "";
  const calls = drafting();
  await loaded();
  await user.click(await screen.findByRole("button", { name: "Draft a message" }));
  const form = await screen.findByRole("region", { name: "Draft a message" });
  const box = within(form).getByLabelText(`What do you want to say to ${ANA}?`);
  await waitFor(() => expect(box).toHaveFocus());
  expect(within(form).getByRole("button", { name: "Draft it" })).toBeDisabled();
  await user.type(box, "the cover is a day late");
  await user.click(within(form).getByRole("button", { name: "Draft it" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST handin/sheet")).toBe(true));
  expect(calls.find((c) => c.route === "POST handin/sheet")!.body).toMatchObject({ note: `Draft a message to ${ANA}: the cover is a day late`, pasted: "", project: "PRJ-shop" });
  expect(await within(form).findByText("The draft is ready. Nothing is sent until you say so.")).toBeInTheDocument();
  await user.click(within(form).getByRole("button", { name: "Read the draft" }));
  expect(await within(form).findByRole("button", { name: "Copy" })).toBeInTheDocument();
  expect(within(form).getByRole("button", { name: "Edit draft" })).toBeInTheDocument();
  expect(window.location.hash).toBe("");
  expect(calls.some((c) => /approve|send|sent/.test(c.route) && c.route.startsWith("POST"))).toBe(false);
});

test("Draft a message says so when no message was drafted, with the way to what came of it (S-2841)", async () => {
  const user = userEvent.setup();
  drafting({}, null);
  await loaded();
  await user.click(await screen.findByRole("button", { name: "Draft a message" }));
  await user.type(await screen.findByLabelText(/^What do you want to say/), "hello");
  await user.click(screen.getByRole("button", { name: "Draft it" }));
  expect(await screen.findByText("Helper didn't draft a message this time.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "See what came of it" }));
  expect(window.location.hash).toBe("#work/changed");
});

test("Draft a message that waits for an AI account says so, never that it is being written (S-2841)", async () => {
  const user = userEvent.setup();
  drafting({
    "GET today/queue": () => [{ key: "no_account", group: "setup", kind: "no_account", names: ["routine"] }],
    "GET changes/REQ-9": () => ({ id: "REQ-9", version: 1, dismissed: false, state: "queued", waiting: null, created_at: "2026-10-09T14:00:00Z", note: null, source: null, source_title: null, changeset: null }),
  });
  await loaded();
  await user.click(await screen.findByRole("button", { name: "Draft a message" }));
  const form = await screen.findByRole("region", { name: "Draft a message" });
  await user.type(within(form).getByLabelText(/^What do you want to say/), "hello");
  await user.click(within(form).getByRole("button", { name: "Draft it" }));
  expect(await within(form).findByText("Handed in. It waits until you add an AI account.")).toBeInTheDocument();
  expect(within(form).queryByText(/is writing it/)).toBeNull();
});

test("Draft a message offers what already waits for them first, and opens Follow-ups only from that; with nothing waiting it never leads there (S-2841)", async () => {
  const user = userEvent.setup();
  window.location.hash = "";
  serve(friend, { "GET followups": () => [waitingOn] });
  await loaded();
  await user.click(await screen.findByRole("button", { name: "Draft a message" }));
  expect(window.location.hash).toBe("");
  expect(await screen.findByText(/^1 thing already waits for/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Open it in Follow-ups" }));
  expect(window.location.hash).toBe("#work/followups");
});

test("somebody on two sides: which side the message is for is a pick before it can be drafted (S-2841)", async () => {
  const user = userEvent.setup();
  serve({ ...friend, sides: ["PRJ-personal", "PRJ-shop"], side: "both" }, { "GET followups": () => [] });
  await loaded();
  await user.click(await screen.findByRole("button", { name: "Draft a message" }));
  await user.type(await screen.findByLabelText(/^What do you want to say/), "hello");
  expect(screen.getByText("Pick which side it is for first.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Open it in Follow-ups" })).toBeNull();
  await user.selectOptions(screen.getByLabelText("Which side is it for?"), "Shop");
  expect(screen.getByRole("button", { name: "Draft it" })).toBeEnabled();
});

test("Draft a message is the page's one primary action whenever they have an address, even with nothing waiting", async () => {
  serve(friend, { "GET followups": () => [] });
  await loaded();
  expect(await screen.findByRole("button", { name: "Draft a message" })).toBeInTheDocument();
  expect(screen.getAllByRole("button").filter((b) => b.getAttribute("data-variant") === "primary").map((b) => b.textContent)).toEqual(["Draft a message"]);
});

test("the files from them are a card with See all, and a Files tab with every one; files of anyone else are not there", async () => {
  const user = userEvent.setup();
  const files = [fileFrom("FILE-1", "Venue floor plan.pdf", "PER-2"), fileFrom("FILE-2", "Fabric swatches.jpg", "PER-2"), fileFrom("FILE-3", "Someone else's.pdf", "PER-9"), fileFrom("FILE-4", "No person.pdf", null)];
  serve(friend, { "GET files": () => files });
  await loaded();
  const card = await screen.findByRole("region", { name: "Files from Ana" });
  expect(within(card).getAllByRole("link").map((a) => a.textContent)).toEqual(["Venue floor plan.pdf", "Fabric swatches.jpg"]);
  expect(screen.queryByText("Someone else's.pdf")).toBeNull();
  await user.click(screen.getByRole("button", { name: /^Files/ }));
  const tab = await screen.findByRole("region", { name: "Files from Ana" });
  expect(within(tab).getAllByRole("link")).toHaveLength(2);
  expect(screen.queryByRole("region", { name: `Open with ${ANA}` })).toBeNull();
});

test("with no file from them there is no card and no Files tab, and History holds what is open, what finished and the history", async () => {
  const user = userEvent.setup();
  serve(friend, { "GET files": () => [fileFrom("FILE-3", "Someone else's.pdf", "PER-9")] });
  await loaded();
  await screen.findByRole("button", { name: /^Open items/ });
  expect(screen.queryByRole("button", { name: /^Files/ })).toBeNull();
  expect(screen.queryByRole("region", { name: "Files from Ana" })).toBeNull();
  await user.click(screen.getByRole("button", { name: /^History/ }));
  expect(await screen.findByRole("region", { name: `Open with ${ANA}` })).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Completed" })).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Activity" })).toBeInTheDocument();
});

test("Forget this person asks first with the cursor on Cancel, names what goes and what stays, and calls nothing on Cancel", async () => {
  const user = userEvent.setup();
  const calls = serve(friend, { "POST records/person/PER-2/forget": () => ({ changeset: "CS-9", refused: null, reason: null }) });
  await loaded();
  await user.click(screen.getByRole("button", { name: `More actions for ${ANA}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Forget this person" }));
  const dialog = await screen.findByRole("dialog", { name: `Forget ${ANA}?` });
  expect(within(dialog).getByText(/Every earlier value of theirs is wiped from the history/)).toBeInTheDocument();
  expect(within(dialog).getByText(/Mail they sent and the files kept from it are deleted/)).toBeInTheDocument();
  // It says what still holds them, and never that it reaches everything (S-1678 item 4).
  expect(within(dialog).getByText(/Some things still hold them afterwards: mail from other people that quotes them, your own mail to them, files you stored, and their surname written on its own\./)).toBeInTheDocument();
  expect(dialog).not.toHaveTextContent(/reaches everything/);
  expect(within(dialog).getByText("This can't be undone.")).toBeInTheDocument();
  await waitFor(() => expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus());
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(calls.map((c) => c.route)).not.toContain("POST records/person/PER-2/forget");

  await user.click(screen.getByRole("button", { name: `More actions for ${ANA}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Forget this person" }));
  await user.click(await screen.findByRole("button", { name: "Forget them" }));
  expect(await screen.findByText(`Forgot ${ANA}.`)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  expect(calls.filter((c) => c.route === "POST records/person/PER-2/forget").map((c) => c.body)).toEqual([{ read_version: 3, with_named_mail: false, renew_copies: false }]);
});

test("the forget dialog counts what goes, names the other people it changes, and sends mail showing only the name when ticked", async () => {
  const user = userEvent.setup();
  const preview = { mail: 4, named_only: 2, named_records: 0, files: 1, records: 7, people: [{ id: "PER-7", name: "Rook Albany" }] };
  const calls = serve(friend, {
    "GET records/person/PER-2/forget": () => preview,
    "POST records/person/PER-2/forget": () => ({ changeset: "CS-9", refused: null, reason: null }),
  });
  await loaded();
  await user.click(screen.getByRole("button", { name: `More actions for ${ANA}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Forget this person" }));
  const dialog = await screen.findByRole("dialog", { name: `Forget ${ANA}?` });
  expect(await within(dialog).findByText("Mail from their addresses to delete: 4")).toBeInTheDocument();
  expect(within(dialog).getByText("Other records that lose their name or details: 7")).toBeInTheDocument();
  expect(within(dialog).getByText(/Rook Albany\. Their own names stay\./)).toBeInTheDocument();
  await user.click(within(dialog).getByRole("checkbox", { name: /Also delete 2 mail that shows their name/ }));
  await user.click(within(dialog).getByRole("button", { name: "Forget them" }));
  await screen.findByText(`Forgot ${ANA}.`);
  expect(calls.filter((c) => c.route === "POST records/person/PER-2/forget").map((c) => c.body)).toEqual([{ read_version: 3, with_named_mail: true, renew_copies: false }]);
});

test("the forget dialog counts the other records that show only their first name, and replaces it there only when ticked", async () => {
  const user = userEvent.setup();
  const calls = serve(friend, {
    "GET records/person/PER-2/forget": () => ({ mail: 0, named_only: 0, named_records: 5, files: 0, records: 1, people: [] }),
    "POST records/person/PER-2/forget": () => ({ changeset: "CS-9", refused: null, reason: null }),
  });
  await loaded();
  await user.click(screen.getByRole("button", { name: `More actions for ${ANA}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Forget this person" }));
  const dialog = await screen.findByRole("dialog", { name: `Forget ${ANA}?` });
  expect(await within(dialog).findByText("Other records that lose their name or details: 1")).toBeInTheDocument();
  const tick = within(dialog).getByRole("checkbox", { name: /Also replace their first name or other names in 5 other records that are not about them\./ });
  expect(tick).not.toBeChecked();
  await user.click(tick);
  await user.click(within(dialog).getByRole("button", { name: "Forget them" }));
  await screen.findByText(`Forgot ${ANA}.`);
  expect(calls.filter((c) => c.route === "POST records/person/PER-2/forget").map((c) => c.body)).toEqual([{ read_version: 3, with_named_mail: true, renew_copies: false }]);
});

test("with mail and other records that show only their name, one tick counts both", async () => {
  const user = userEvent.setup();
  serve(friend, { "GET records/person/PER-2/forget": () => ({ mail: 0, named_only: 2, named_records: 1, files: 0, records: 0, people: [] }) });
  await loaded();
  await user.click(screen.getByRole("button", { name: `More actions for ${ANA}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Forget this person" }));
  const dialog = await screen.findByRole("dialog", { name: `Forget ${ANA}?` });
  expect(await within(dialog).findByRole("checkbox", { name: /Also delete 2 mail that shows their name but none of their addresses, and replace their first name or other names in 1 other record that is not about them\./ })).toBeInTheDocument();
  expect(within(dialog).getAllByRole("checkbox")).toHaveLength(1);
});

test("a refused forget says why in words, and a forgotten person's page says when and offers no edit or forget", async () => {
  const user = userEvent.setup();
  serve(friend, { "POST records/person/PER-2/forget": () => ({ changeset: null, refused: "history", reason: "internal text" }) });
  await loaded();
  await user.click(screen.getByRole("button", { name: `More actions for ${ANA}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Forget this person" }));
  await user.click(await screen.findByRole("button", { name: "Forget them" }));
  expect(await screen.findByText(/Nothing was forgotten\./)).toBeInTheDocument();
  expect(screen.queryByText("internal text")).toBeNull();
});

test("the forget dialog says backups made before today keep the person, until the day the last of them goes", async () => {
  const user = userEvent.setup();
  const backups = (extra: Record<string, unknown>) => ({
    fingerprint: "fp",
    items: Object.entries({ "storage.backups.automatic": true, "storage.backups.every_hours": 24, "storage.backups.keep": 14, "storage.backups.local_keep": 7, "storage.backups.before_keep": 4, ...extra }).map(([key, value]) => ({ key, value })),
  });
  serve(friend, { "GET settings": () => backups({}) });
  await loaded();
  await user.click(screen.getByRole("button", { name: `More actions for ${ANA}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Forget this person" }));
  const dialog = await screen.findByRole("dialog", { name: `Forget ${ANA}?` });
  const day = longDay(new Date(Date.now() + 14 * 24 * 3600 * 1000));
  const said = await within(dialog).findByText(/Backups made before today still hold them/);
  expect(said).toHaveTextContent(`the last of them goes on ${day}.`);
  // Copies made just before a change have no age limit, so the date is not said of them (S-1678 item 5); the number is the setting's.
  expect(said).toHaveTextContent("Copies made just before a change stay until 4 newer ones made before a change replace them.");
});

const kept: S["KeptCopies"][] = [
  { kind: "daily", place: "The drive", made: ["2026-12-01T09:00:00Z", "2026-12-02T09:00:00Z", "2026-12-03T09:00:00Z"], until: "2026-12-17T09:00:00Z" },
  { kind: "before", place: "", made: ["2026-12-02T09:00:00Z"], until: null },
  { kind: "restore", place: "", made: ["2026-11-03T09:00:00Z"], until: null },
  { kind: "handover", place: "", made: ["2026-11-04T09:00:00Z"], until: null },
  { kind: "away", place: "Old drive", made: [], until: null },
];

/** Opens the forget dialog with those copies kept, and answers the forget with what stayed. */
async function forgetWith(copies: S["KeptCopies"][], stayed: S["KeptCopies"][] | null) {
  const user = userEvent.setup();
  const calls = serve(friend, {
    "GET records/person/PER-2/forget": () => ({ mail: 0, named_only: 0, named_records: 0, files: 0, records: 0, people: [], copies }),
    "POST records/person/PER-2/forget": () => ({ changeset: "CS-9", refused: null, reason: null, copies: stayed }),
    "GET settings": () => ({ fingerprint: "fp", items: Object.entries({ "storage.backups.automatic": true, "storage.backups.every_hours": 24, "storage.backups.keep": 14, "storage.backups.local_keep": 7, "storage.backups.before_keep": 4 }).map(([key, value]) => ({ key, value })) }),
  });
  await loaded();
  await user.click(screen.getByRole("button", { name: `More actions for ${ANA}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Forget this person" }));
  return { user, calls, dialog: await screen.findByRole("dialog", { name: `Forget ${ANA}?` }) };
}

test("the forget dialog names every kept copy, its days and when it goes, and offers to replace them, off unless ticked", async () => {
  const { user, calls, dialog } = await forgetWith(kept, null);
  const list = await within(dialog).findByRole("list", { name: "The copies there are now:" });
  expect(within(list).getAllByRole("listitem").map((row) => row.textContent)).toEqual([
    `Daily copies on The drive, made ${day("2026-12-01T09:00:00Z")} to ${day("2026-12-03T09:00:00Z")}. The last of them goes on ${longDay(new Date("2026-12-17T09:00:00Z"))}.`,
    `Copies made before a change on this computer, made ${day("2026-12-02T09:00:00Z")}. They stay until newer ones replace them.`,
    `What a restore set aside on this computer, ${day("2026-11-03T09:00:00Z")}. It stays until newer ones replace it.`,
    `What was set aside on this computer when the synced folder was used, ${day("2026-11-04T09:00:00Z")}. It stays until newer ones replace it.`,
    "Copies on Old drive, which isn't connected now. What it holds can't be checked.",
  ]);
  // The list says it, so the line drawn from the settings alone isn't said beside it.
  expect(within(dialog).queryByText(/Backups made before today still hold them/)).toBeNull();
  const tick = within(dialog).getByRole("checkbox", { name: "Also make a fresh backup and delete the older copies. You can't go back to any of those afterwards." });
  expect(tick).not.toBeChecked();
  await user.click(within(dialog).getByRole("button", { name: "Forget them" }));
  expect(await screen.findByText(`Forgot ${ANA}.`)).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST records/person/PER-2/forget").map((c) => c.body)).toEqual([{ read_version: 3, with_named_mail: false, renew_copies: false }]);
});

test.each([
  ["every older copy gone", [], `Forgot ${ANA}, and deleted the older copies.`],
  ["one place left as it was", [kept[4]!], `Forgot ${ANA}. Some older copies still hold them: Old drive.`],
])("a forget that replaces the copies says how it ended: %s", async (_name, stayed, said) => {
  const { user, calls, dialog } = await forgetWith(kept, stayed);
  await user.click(await within(dialog).findByRole("checkbox"));
  await user.click(within(dialog).getByRole("button", { name: "Forget them" }));
  expect(await screen.findByText(said)).toBeInTheDocument();
  expect(calls.filter((c) => c.route === "POST records/person/PER-2/forget").map((c) => c.body)).toEqual([{ read_version: 3, with_named_mail: false, renew_copies: true }]);
});

test("with no backups on a schedule the forget dialog says until the last of the backups made before today is replaced", async () => {
  const user = userEvent.setup();
  serve(friend, {
    "GET settings": () => ({ fingerprint: "fp", items: [{ key: "storage.backups.automatic", value: false }, { key: "storage.backups.every_hours", value: 24 }, { key: "storage.backups.keep", value: 14 }, { key: "storage.backups.local_keep", value: 14 }] }),
  });
  await loaded();
  await user.click(screen.getByRole("button", { name: `More actions for ${ANA}` }));
  await user.click(await screen.findByRole("menuitem", { name: "Forget this person" }));
  const dialog = await screen.findByRole("dialog", { name: `Forget ${ANA}?` });
  expect(await within(dialog).findByText(/Backups made before today still hold them, until the last of your 14 backups made before today is replaced\./)).toBeInTheDocument();
});

test("a forgotten person's page shows the marker, says when they were forgotten, and offers neither Edit nor Forget", async () => {
  const user = userEvent.setup();
  serve({ ...friend, forgotten_on: "2026-11-13" }, {}, pageOf({ name: "Forgotten person" }));
  renderApp(<RecordPage kind="person" id="PER-2" onBack={() => {}} />);
  expect(await screen.findByText(`Forgotten on ${day("2026-11-13")}. Their details are gone and can't be changed.`)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  await user.click(await screen.findByRole("button", { name: /More actions for/ }));
  expect(await screen.findByRole("menuitem", { name: "Remove" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Forget this person" })).toBeNull();
  expect(screen.queryByRole("menuitem", { name: "Edit" })).toBeNull();
});

test("the sides are changed on the card where they are said: a tick saves at once with Undo, and the last side can't be taken off (S-1391)", async () => {
  const user = userEvent.setup();
  const calls = serve({ ...friend, sides: ["PRJ-personal", "PRJ-shop"], side: "both" }, { "POST people/PER-2": () => ({ ok: "PER-2", changeset: "CS-1" }) });
  const details = await loaded();
  await user.click(await within(details).findByRole("button", { name: `Change the sides ${ANA} is known from` }));
  await user.click(within(details).getByRole("checkbox", { name: "Shop" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST people/PER-2")).toBe(true));
  expect(calls.find((c) => c.route === "POST people/PER-2")!.body).toEqual({ sides: ["PRJ-personal"], read_version: 1 });
  expect(await screen.findByRole("button", { name: "Undo" })).toBeInTheDocument();
});

test("a person on one side is never taken off it: the tick says why and sends nothing", async () => {
  const user = userEvent.setup();
  const calls = serve(friend, { "POST people/PER-2": () => ({ ok: "PER-2" }) });
  const details = await loaded();
  await user.click(await within(details).findByRole("button", { name: `Change the sides ${ANA} is known from` }));
  await user.click(within(details).getByRole("checkbox", { name: "Personal" }));
  expect(await within(details).findByText("Choose where they belong first.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST people/PER-2")).toBe(false);
});
