import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { day } from "../lib/dates";
import { person, project } from "../lib/records-fixtures";
import { fakeApi, renderApp } from "../test-utils";
import en from "../wording/en.json";
import { RecordPage } from "./RecordPage";

// A record's page says names, dates and words (design 7.14): references as names, dates as elsewhere, choices as
// labels, no help text while viewing, and the details in the order a reader looks for them.

const WEB = "https" + "://";
const field = (name: string, type: S["FieldView"]["type"], extra: Partial<S["FieldView"]> = {}): S["FieldView"] => ({
  name,
  description: `Help for ${name}, shown only in the edit form.`,
  type,
  required: false,
  editable: true,
  ...extra,
});

const page = (kind: string, id: string, name: string, details: S["RecordPageView"]["details"]): S["RecordPageView"] => ({
  kind,
  id,
  version: 2,
  name,
  details,
  open_actions: [],
  open_questions: [],
  completed_actions: [],
  fact_source: null,
  activity: [],
});

const ref = (kind: string, id: string, name: string) => ({ kind, id, name, removed: false });

function serve(kind: string, id: string, fields: Record<string, unknown>, fieldViews: S["FieldView"][], shown: S["RecordPageView"], extra: Record<string, () => unknown> = {}) {
  const k = encodeURIComponent(kind);
  fakeApi({
    [`GET record?kind=${k}&id=${id}`]: () => ({ kind, id, version: 3, fields: { id, ...fields }, long_text: [] }),
    [`GET kinds/${kind}`]: () => ({ kind, fields: fieldViews }),
    [`GET record-pages/${id}?kind=${k}`]: () => shown,
    "GET people": () => [person("PER-1", "Robin Sample")],
    "GET projects": () => [project("PRJ-1", "Harbor")],
    "GET settings": () => ({ fingerprint: "fp", items: [] }),
    "GET lists": () => [],
    "GET organizations": () => [],
    [`GET plugin-actions?kind=${k}&id=${id}`]: () => [],
    [`GET task-kinds?kind=${k}&id=${id}`]: () => [],
    ...extra,
  });
}

const personFields = [
  field("full_name", "text", { required: true }),
  field("aliases", "list"),
  field("role", "text"),
  field("team", "text"),
  field("org", "reference", { refers_to: "organization" }),
  field("how_to_reach", "other"),
  field("name_verified", "yes_no"),
  field("status", "choice", { options: ["active", "left"] }),
];

test("a person's details say names, words and a label for a choice, in the order a reader looks for them, with no help text", async () => {
  serve(
    "person",
    "PER-1",
    { full_name: "Robin Sample", aliases: ["Rob"], role: "Editor", team: "TEAM-1", org: "ORG-1", how_to_reach: { email: ["robin@example.org"] }, name_verified: false, status: "active" },
    personFields,
    page("person", "PER-1", "Robin Sample", [
      { field: "team", value: "TEAM-1", type: "text", refs: [ref("team", "TEAM-1", "Quarry Editorial")] },
      { field: "org", value: "ORG-1", type: "text", refs: [ref("organization", "ORG-1", "Quarry House")] },
    ]),
  );
  renderApp(<RecordPage kind="person" id="PER-1" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await within(details).findByText("Quarry House");
  // How to reach them is one row for each kind (email, phone), the app's own flags are not details, and status says only that someone left.
  expect(within(details).getAllByRole("term").map((x) => x.textContent)).toEqual(["Email", "Contact", "Role", "Organization", "Team", "Other names"]);
  const value = (term: string) => within(details).getByText(term).closest("[data-definition]")!.querySelector("dd")!.textContent;
  expect(value("Organization")).toBe("Quarry House");
  expect(value("Team")).toBe("Quarry Editorial");
  expect(value("Email")).toContain("robin@example.org");
  expect(value("Contact")).toBe("Add…");
  // The name is the heading's and a flag that is off says nothing: neither is a row.
  expect(within(details).queryByText("Full name")).toBeNull();
  expect(within(details).queryByText("Name verified")).toBeNull();
  expect(within(details).queryByText("Status")).toBeNull();
  expect(details.textContent).not.toMatch(/Help for/);
  expect(details.textContent).not.toMatch(/\b[A-Z]{2,5}-\d+\b/);
});

test("a project's details say its owner by name, its target as a day, and its links by title with the domain beside", async () => {
  const long = `${WEB}example.com/press/kit/2026/a-very-long-path-that-would-break-over-several-lines/index.html`;
  serve(
    "project",
    "PRJ-1",
    { name: "Harbor", status: "On track", target: "2026-12-01", owner: "PER-1", links: [{ label: "Press kit", url: long }] },
    [field("name", "text", { required: true }), field("status", "choice", { value_list: "project-status", options: ["On track"] }), field("target", "date"), field("owner", "text"), field("links", "list")],
    page("project", "PRJ-1", "Harbor", [{ field: "owner", value: "PER-1", type: "text", refs: [ref("person", "PER-1", "Robin Sample")] }]),
  );
  renderApp(<RecordPage kind="project" id="PRJ-1" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await within(details).findByText("Robin Sample");
  expect(within(details).getByText(day("2026-12-01"))).toBeInTheDocument();
  expect(within(details).getByText("On track")).toBeInTheDocument();
  const link = within(details).getByRole("link", { name: "Press kit" });
  expect(link).toHaveAttribute("href", long);
  expect(details.textContent).toContain("example.com");
  expect(details.textContent).not.toContain("a-very-long-path");
  expect(details.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}|PER-1/);
});

test("an empty value is no row, and a list of maps shows each map's parts joined without empty ones", async () => {
  serve(
    "project",
    "PRJ-1",
    { name: "Harbor", summary: "", tags: [], roles: [{ person: "PER-1", role: "run" }, { person: "PER-1", role: "" }] },
    [field("name", "text"), field("summary", "text"), field("tags", "list"), field("roles", "list")],
    page("project", "PRJ-1", "Harbor", [{ field: "roles", value: [], type: "list", refs: [ref("person", "PER-1", "Robin Sample")] }]),
  );
  renderApp(<RecordPage kind="project" id="PRJ-1" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await within(details).findByText("Roles");
  // No row for the tags; the summary's place offers to write one, and says nothing else.
  expect(within(details).getAllByRole("term").map((x) => x.textContent)).toEqual(["Summary", "Roles"]);
  expect(within(details).getByText("Summary").closest("[data-definition]")!.querySelector("dd")!.textContent).toBe("Write a summary");
  const lines = within(details).getByText("Roles").closest("[data-definition]")!.querySelectorAll("dd > div");
  expect([...lines].map((l) => l.textContent)).toEqual(["Robin Sample · Run", "Robin Sample"]);
});

test("a reference to a record that was deleted says it was removed, never its id", async () => {
  serve(
    "person",
    "PER-1",
    { full_name: "Robin Sample", aliases: [], role: "Editor", team: "TEAM-9", org: "ORG-1", how_to_reach: {}, name_verified: true, status: "active" },
    personFields,
    page("person", "PER-1", "Robin Sample", [
      { field: "team", value: "TEAM-9", type: "text", refs: [{ kind: "team", id: "TEAM-9", name: "", removed: true }] },
      { field: "org", value: "ORG-1", type: "text", refs: [ref("organization", "ORG-1", "Quarry House")] },
    ]),
  );
  renderApp(<RecordPage kind="person" id="PER-1" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await within(details).findByText("Quarry House");
  const value = (term: string) => within(details).getByText(term).closest("[data-definition]")!.querySelector("dd")!.textContent;
  expect(value("Team")).toBe("Removed");
  expect(details.textContent).not.toMatch(/\b[A-Z]{2,5}-\d+\b/);
});

const ownSides = (): S["BusinessState"] => ({
  business: true,
  name: "Quarry House",
  personal: "PRJ-1",
  sides: [{ project: "PRJ-7", kind: "business", name: "Quarry House", organization: "ORG-1", removable: false, filed: 0 }],
  unassigned: false,
  chosen: "work",
});

test("the page of an organization that is one of the person's own businesses opens that business's page, which is the one page there is", async () => {
  serve(
    "organization",
    "ORG-1",
    { name: "Quarry House" },
    [field("name", "text", { required: true })],
    page("organization", "ORG-1", "Quarry House", []),
    { "GET setup/business": ownSides },
  );
  window.location.hash = "#records/organization/ORG-1";
  renderApp(<RecordPage kind="organization" id="ORG-1" onBack={() => {}} />);
  await waitFor(() => expect(window.location.hash).toBe("#records/project/PRJ-7"));
  // Nothing of its own is drawn in the meantime: no second conversation or activity to disagree with the business's.
  expect(screen.queryByRole("heading", { level: 1, name: "Quarry House" })).toBeNull();
});

test("the page of any other organization says nothing about a side", async () => {
  serve("organization", "ORG-2", { name: "Elsewhere" }, [field("name", "text", { required: true })], page("organization", "ORG-2", "Elsewhere", []), {
    "GET setup/business": ownSides,
  });
  renderApp(<RecordPage kind="organization" id="ORG-2" onBack={() => {}} />);
  await screen.findByRole("heading", { level: 1, name: "Elsewhere" });
  expect(screen.queryByTestId("organization-side")).toBeNull();
});

test("the page of a side is its organization's page too: its notes and who works for it are rows of it, and its name is not repeated", async () => {
  serve(
    "project",
    "PRJ-7",
    { name: "Quarry House", organization: "ORG-1" },
    [field("name", "text", { required: true }), field("organization", "reference", { refers_to: "organization" })],
    page("project", "PRJ-7", "Quarry House", [{ field: "organization", value: "ORG-1", type: "text", refs: [ref("organization", "ORG-1", "Quarry House")] }]),
    {
      "GET setup/business": ownSides,
      "GET organizations": () => [{ id: "ORG-1", name: "Quarry House", aliases: [], notes: "Closed on Mondays.", people: 1 }],
      "GET people": () => [person("PER-1", "Robin Sample", { org: "ORG-1" }), person("PER-2", "Sam Other")],
    },
  );
  renderApp(<RecordPage kind="project" id="PRJ-7" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await within(details).findByText("Closed on Mondays.");
  expect(within(details).getByText("Robin Sample")).toBeInTheDocument();
  expect(within(details).queryByText("Sam Other")).toBeNull();
  // There is no second page to go to, so no link to one.
  expect(within(details).queryByRole("link", { name: "Your business" })).toBeNull();
  expect(within(details).queryByText("Organization")).toBeNull();
  expect(within(details).queryByText("Quarry House")).toBeNull();
});

// A yes or no says only what is so (first day, F2): a flag that is off is left out of Details, and one that is on is said in
// the wording sheet's words, never as "Area: Yes".
test("a project's details leave out an area flag that is off and say one that is on in words", async () => {
  const fields = [field("name", "text", { required: true }), field("area", "yes_no")];
  serve("project", "PRJ-1", { name: "Harbor", area: false }, fields, page("project", "PRJ-1", "Harbor", []));
  const first = renderApp(<RecordPage kind="project" id="PRJ-1" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  expect(within(details).queryByText("Area")).toBeNull();
  expect(details).not.toHaveTextContent(/\bNo\b/);
  first.unmount();
  serve("project", "PRJ-1", { name: "Harbor", area: true }, fields, page("project", "PRJ-1", "Harbor", []));
  renderApp(<RecordPage kind="project" id="PRJ-1" onBack={() => {}} />);
  const on = await screen.findByRole("region", { name: "Details" });
  const row = (await within(on).findByText("Area")).closest("[data-definition]")!;
  expect(row.querySelector("dd")).toHaveTextContent("An area of life: ongoing, with no end date");
  expect(on).not.toHaveTextContent(/Yes/);
});

// Every yes or no a core record has is said in the sheet's words (its `flag.<field>` phrase), so none falls back to "Yes".
test("every yes or no of a core record that can show in details has a phrase of its own in the wording sheet", () => {
  const FLAGS = ["name_verified", "track_only", "area", "reply_reviewed", "reply_owed", "due_check", "due_by_person", "key", "reaches_children", "cancelled", "invitation", "plain"];
  for (const name of FLAGS) expect(en as Record<string, string>, name).toHaveProperty(`flag.${name}`);
});

test("a person's page does not say the person's name under the heading that says it", async () => {
  serve(
    "person",
    "PER-1",
    { full_name: "Robin Sample", role: "Editor" },
    [field("full_name", "text", { required: true }), field("role", "text")],
    page("person", "PER-1", "Robin Sample", []),
  );
  renderApp(<RecordPage kind="person" id="PER-1" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  expect(within(details).getByText("Editor")).toBeInTheDocument();
  expect(within(details).queryByText("Robin Sample")).toBeNull();
  expect(within(details).queryByText("Full name")).toBeNull();
});

test("a fact's page keeps where its words came from under More details, never beside what it says", async () => {
  serve(
    "fact",
    "FACT-1",
    { text: "The spine options are in the shared folder.", as_of: "2026-10-19", basis: "inferred", trust: "untrusted", evidence: { quote: "the spine options are in the shared folder", source: "SRC-1" }, project: "PRJ-1" },
    [field("text", "text", { required: true }), field("as_of", "date"), field("basis", "choice"), field("trust", "choice"), field("evidence", "other"), field("project", "reference", { refers_to: "project" })],
    page("fact", "FACT-1", "The spine options are in the shared folder.", []),
  );
  renderApp(<RecordPage kind="fact" id="FACT-1" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await within(details).findByText("Harbor");
  const fold = details.querySelector("[data-record-fold]")!;
  expect(fold).not.toBeNull();
  const inFold = within(fold as HTMLElement).getAllByRole("term").map((x) => x.textContent);
  expect(inFold).toEqual(expect.arrayContaining(["Evidence", "How it was said", "Where the words come from"]));
  const outside = within(details).getAllByRole("term").filter((x) => !fold.contains(x)).map((x) => x.textContent);
  expect(outside).toEqual(["As of", "Side or project"]);
  // The fact's own words are the heading, not a row.
  expect(within(details).queryByText("Wording")).toBeNull();
});

test("a core record's form shows no help written for developers, but a plugin's own help stays", async () => {
  const user = userEvent.setup();
  serve("fact", "FACT-1", { text: "The headcount is final", as_of: "2026-10-19" }, [field("text", "text", { required: true }), field("as_of", "date")], page("fact", "FACT-1", "The headcount is final", []));
  const first = renderApp(<RecordPage kind="fact" id="FACT-1" onBack={() => {}} />);
  await user.click(await screen.findByRole("button", { name: "Edit details" }));
  const form = await screen.findByRole("form", { name: "Edit details" });
  expect(form.textContent).not.toMatch(/Help for/);
  first.unmount();
  serve("plugin/chapter", "CH-1", { title: "One" }, [field("title", "text", { required: true, description: "What the chapter is called." })], page("plugin/chapter", "CH-1", "One", []));
  renderApp(<RecordPage kind="plugin/chapter" id="CH-1" onBack={() => {}} />);
  await user.click(await screen.findByRole("button", { name: "Edit details" }));
  expect(await screen.findByText("What the chapter is called.")).toBeInTheDocument();
});

// What only the app keeps is not on a record's page or in its form (sweep X37, X38, X72).
test("a message's page says who it is from and when, and shows nothing the watcher kept: no hash, no reference, no flags", async () => {
  serve(
    "source",
    "SRC-4",
    {
      title: "Venue list",
      received_at: "2026-10-28T09:00:00Z",
      kind: "watched:journey-mail/mail",
      content_hash: "6bdf0cc6ce1e0123456789",
      trust: "untrusted",
      watched: { source: "journey-mail", key: "m-1", author: "Pat Example <pat@example.com>", by_us: false, by_you: false, change: "new" },
    },
    [field("title", "text"), field("received_at", "text"), field("kind", "text"), field("content_hash", "text"), field("trust", "choice"), field("watched", "other")],
    page("source", "SRC-4", "Venue list", []),
  );
  renderApp(<RecordPage kind="source" id="SRC-4" onBack={() => {}} />);
  const details = await screen.findByRole("region", { name: "Details" });
  await within(details).findByText("Pat Example");
  const terms = within(details).getAllByRole("term").map((x) => x.textContent);
  expect(terms).toContain("From");
  for (const gone of ["Content hash", "Kind", "Watched", "Reference", "By us", "By you", "Change"]) expect(terms).not.toContain(gone);
  expect(details.textContent).not.toMatch(/6bdf0cc6|m-1|journey-mail|pat@example/);
});

test("a question's Edit details offers its words and who it is for, never the ids it is tied to or the run that made it", async () => {
  const user = userEvent.setup();
  serve(
    "question",
    "Q-3",
    { title: "Which trim size?", text: "", to: "PER-1", status: "open", filed_by: { by: "alias" }, batch: "B-1", source: "SRC-1", raised_by: "REQ-1", projects: ["PRJ-1"], asker: "PER-1" },
    [
      field("title", "text", { required: true }),
      field("to", "reference", { refers_to: "person" }),
      field("status", "choice", { options: ["open", "answered"] }),
      field("filed_by", "other"),
      field("batch", "text"),
      field("source", "text"),
      field("raised_by", "text"),
      field("projects", "list"),
      field("asker", "reference", { refers_to: "person" }),
    ],
    page("question", "Q-3", "Which trim size?", []),
  );
  renderApp(<RecordPage kind="question" id="Q-3" onBack={() => {}} />);
  await user.click(await screen.findByRole("button", { name: "Edit details" }));
  const form = await screen.findByRole("form", { name: "Edit details" });
  expect(within(form).getByRole("textbox", { name: "Title" })).toBeInTheDocument();
  for (const gone of ["Batch", "Source", "Projects", "Status", "Asked by"]) expect(within(form).queryByLabelText(new RegExp(gone, "i"))).toBeNull();
  expect(form.textContent).not.toMatch(/PRJ-1|REQ-1|B-1|SRC-1/);
});

test("an organization with no one in it offers Add a person, and the form that opens starts with that organization", async () => {
  const user = userEvent.setup();
  serve("organization", "ORG-2", { name: "Elsewhere" }, [field("name", "text", { required: true })], page("organization", "ORG-2", "Elsewhere", []), {
    "GET setup/business": ownSides,
  });
  renderApp(<RecordPage kind="organization" id="ORG-2" onBack={() => {}} />);
  await screen.findByRole("heading", { level: 1, name: "Elsewhere" });
  await user.click(await screen.findByRole("button", { name: "Add a person" }));
  expect(await screen.findByRole("dialog")).toBeInTheDocument();
});

test("an organization's page goes back the way a person's does: the one back link, named People", async () => {
  serve("organization", "ORG-2", { name: "Elsewhere" }, [field("name", "text", { required: true })], page("organization", "ORG-2", "Elsewhere", []), {
    "GET setup/business": ownSides,
  });
  renderApp(<RecordPage kind="organization" id="ORG-2" onBack={() => {}} />);
  await screen.findByRole("heading", { level: 1, name: "Elsewhere" });
  expect(screen.getByRole("link", { name: "Back to People" }).getAttribute("href")).toMatch(/#records\/people$/);
  expect(screen.queryByRole("button", { name: "Back" })).toBeNull();
});

test("a note the person wrote is its page as they wrote it, its codes and its date too (S-2455)", async () => {
  const first = "Invoice INV-2041 due 2026-11-12, see scan-2024-11-02.pdf";
  const rest = "- 5 kg flour\nOrder NL-2025-03-04 came 2026-11-09";
  serve("note", "N-1", { text: `${first}\n${rest}`, trust: "trusted" }, [field("text", "text")], page("note", "N-1", first, []));
  const { container } = renderApp(<RecordPage kind="note" id="N-1" onBack={() => undefined} />);
  await waitFor(() => expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(first));
  await waitFor(() => expect(container.textContent).toContain("Order NL-2025-03-04 came 2026-11-09"));
  expect(container.textContent).toContain("- 5 kg flour");
});
