import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { person, project } from "../lib/records-fixtures";
import { setSideChoice } from "../lib/sides";
import type { ReactNode } from "react";
import { SideControl } from "../shell/SideControl";
import { besidePane, fakeApi, findSideControl, pickSide, renderApp as renderScreen, type Routes } from "../test-utils";
import { Files } from "./Files";
import { Handled } from "./Handled";
import { OpenItems } from "./OpenItems";
import { People } from "./People";
import { WhatChanged } from "./WhatChanged";

// The one side choice, the header's "Filter by side", narrows every list that can hold both sides (design 6.32, 7.8): To-dos,
// People, Files, Handled for you and What changed, none of which draws a side control of its own. It is drawn only for a person
// with a side beside Personal, and what is on no side shows under every choice.

beforeEach(() => {
  besidePane();
  setSideChoice("all");
});

const PERSONAL = "PRJ-personal";
const SHOP = "PRJ-shop";
const SHOP_NAME = "Hale Upholstery";
const withSide: Routes = {
  "GET setup/business": () => ({ business: true, name: SHOP_NAME, personal: PERSONAL, sides: [{ project: SHOP, kind: "business", name: SHOP_NAME, removable: false }], chosen: "work" }),
  "GET projects": () => [project(PERSONAL, "Personal"), project(SHOP, SHOP_NAME), project("PRJ-garden", "Garden", { parent: PERSONAL }), project("PRJ-quotes", "Quotes", { parent: SHOP })],
};
const justMe: Routes = {
  "GET setup/business": () => ({ business: false, name: null, personal: PERSONAL, sides: [], chosen: "me" }),
  "GET projects": () => [project(PERSONAL, "Personal"), project("PRJ-garden", "Garden", { parent: PERSONAL })],
};

/** The screen as the app draws it, with "Filter by side" in the header above it. */
const renderApp = (screenUi: ReactNode) =>
  renderScreen(
    <>
      <SideControl />
      {screenUi}
    </>,
  );
const group = () => screen.queryByRole("button", { name: /^Filter by side/ });
const choose = async (name: string) => pickSide(userEvent.setup(), name);
/** No list draws a side control of its own beside its heading: the side is the header's, for every screen. */
const noOwnControl = (heading: HTMLElement) => expect(within(heading.closest("[data-page-header]") as HTMLElement).queryByRole("button", { name: /side/i })).toBeNull();

// ---- To-dos ------------------------------------------------------------------------------------------------------------

const action = (id: string, text: string, projectId: string | null, name: string | null, side: string | null = null): S["OpenActionView"] => ({
  id,
  version: 1,
  text,
  state: "open",
  owners: [{ person: "P-1", name: "Quinn Sample" }],
  due: null,
  project: projectId,
  project_name: name ?? "",
  parent_name: null,
  // The server says which side each is on (the side of its project), or none.
  side,
  notes: null,
  since: "2026-10-01",
  on_hold: null,
  blocker: null,
  duplicate: null,
  origin: null,
  untouched_days: null,
  owner_question: null,
  to_send: false,
});
const todos: Routes = {
  "GET open-items": () => ({
    actions: [action("A-1", "Water the beans", "PRJ-garden", "Garden", PERSONAL), action("A-2", "Quote the sofa", "PRJ-quotes", "Quotes", SHOP), action("A-3", "Renew the licence", null, null)],
    questions: [],
    stale_days: 21,
  }),
  "GET people": () => [person("P-1", "Quinn Sample")],
};

test("To-dos follows Filter by side with no side control of its own, and a side shows its own to-dos and those on no side", async () => {
  fakeApi({ ...todos, ...withSide });
  renderApp(<OpenItems />);
  expect(await screen.findByText("Water the beans")).toBeInTheDocument();
  noOwnControl(screen.getByRole("heading", { name: "To-dos and questions" }));
  await choose("Personal");
  await waitFor(() => expect(screen.queryByText("Quote the sofa")).toBeNull());
  expect(screen.getByText("Water the beans")).toBeInTheDocument();
  expect(screen.getByText("Renew the licence")).toBeInTheDocument();
  await choose(SHOP_NAME);
  expect(await screen.findByText("Quote the sofa")).toBeInTheDocument();
  expect(screen.queryByText("Water the beans")).toBeNull();
});

test("with nothing beside Personal To-dos has no filter", async () => {
  fakeApi({ ...todos, ...justMe });
  renderApp(<OpenItems />);
  expect(await screen.findByText("Water the beans")).toBeInTheDocument();
  await waitFor(() => expect(group()).toBeNull());
});

// ---- People ------------------------------------------------------------------------------------------------------------

const folks = [
  person("P-1", "Ana Person", { sides: [PERSONAL], side: "personal", relation: "my sister" }),
  person("P-2", "Ben Person", { sides: [SHOP], side: "business", role: "Supplier" }),
  person("P-3", "Cy Person", { sides: [], side: null }),
];
const people: Routes = { "GET people": () => folks, "GET organizations": () => [] };

test("People follows Filter by side, and a side shows its people and those on no known side", async () => {
  fakeApi({ ...people, ...withSide });
  renderApp(<People />);
  expect(await screen.findByRole("link", { name: "Ben Person" })).toBeInTheDocument();
  await findSideControl();
  await choose("Personal");
  await waitFor(() => expect(screen.queryByRole("link", { name: "Ben Person" })).toBeNull());
  expect(screen.getByRole("link", { name: "Ana Person" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Cy Person" })).toBeInTheDocument();
});

test("with nothing beside Personal People has no filter", async () => {
  fakeApi({ ...people, ...justMe });
  renderApp(<People />);
  expect(await screen.findByRole("link", { name: "Ana Person" })).toBeInTheDocument();
  await waitFor(() => expect(group()).toBeNull());
});

// ---- Files -------------------------------------------------------------------------------------------------------------

const file = (id: string, name: string, projectId: string | null): S["FileView"] => ({
  id,
  version: 1,
  name,
  media_type: "application/pdf",
  size: 2048,
  file_kind: "attachment",
  kind_label: "Attachment",
  project: projectId,
  meta: {},
  origin: "upload",
  replaces: null,
  added_at: "2026-10-09T14:00:00Z",
  data_level: "internal",
});
const files: Routes = {
  "GET files": () => [file("FILE-1", "seeds.pdf", "PRJ-garden"), file("FILE-2", "fabric.pdf", "PRJ-quotes"), file("FILE-3", "licence.pdf", null)],
  "GET plugin-actions": () => [],
  "GET plugin-actions?kind=file&id=FILE-1": () => [],
  "GET plugin-actions?kind=file&id=FILE-2": () => [],
  "GET plugin-actions?kind=file&id=FILE-3": () => [],
};

test("Files follows Filter by side, and a side shows the files in its projects and those in none", async () => {
  fakeApi({ ...files, ...withSide });
  renderApp(<Files />);
  expect(await screen.findByRole("listitem", { name: "fabric.pdf" })).toBeInTheDocument();
  await choose(SHOP_NAME);
  await waitFor(() => expect(screen.queryByRole("listitem", { name: "seeds.pdf" })).toBeNull());
  expect(screen.getByRole("listitem", { name: "fabric.pdf" })).toBeInTheDocument();
  expect(screen.getByRole("listitem", { name: "licence.pdf" })).toBeInTheDocument();
});

test("with nothing beside Personal Files has no filter", async () => {
  fakeApi({ ...files, ...justMe });
  renderApp(<Files />);
  expect(await screen.findByRole("listitem", { name: "seeds.pdf" })).toBeInTheDocument();
  await waitFor(() => expect(group()).toBeNull());
});

// ---- Handled for you ---------------------------------------------------------------------------------------------------

const handledView = (side: string | null): S["HandledView"] => ({
  tab: "set_aside",
  group: "kind",
  query: "",
  item: null,
  kept_days: 30,
  page_rows: 25,
  more_groups: 0,
  counts: { set_aside: side ? 0 : 1, read: 0, work: 0 },
  kinds: [],
  groups: [],
});

test("Handled for you follows Filter by side, and a side is asked of the server so its counts follow", async () => {
  const calls = fakeApi({
    "GET handled?tab=set_aside&q=": () => handledView(null),
    [`GET handled?tab=set_aside&q=&side=${SHOP}`]: () => handledView(SHOP),
    "GET silent-closes": () => ({ count: 0, closes: [], measure: { days: 14, since: "", until: "", total: 0, silent: 0, by_person: 0, approved: 0, rate: null, kinds: [] } }),
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    ...withSide,
  });
  renderApp(<Handled start="set_aside" />);
  await choose(SHOP_NAME);
  await waitFor(() => expect(calls.some((c) => c.route === `GET handled?tab=set_aside&q=&side=${SHOP}`)).toBe(true));
  expect(await screen.findByText(`Nothing handled on the ${SHOP_NAME} side.`)).toBeInTheDocument();
});

test("Closed without you seeing lists and counts only the side picked, and names the mail each close rests on", async () => {
  const close = (ref: string, title: string, side: string): S["SilentCloseView"] => ({
    ref, kind: "assistant", how: "dropped", title, when: "2026-10-11T09:30:00+00:00", why: "the order was refunded", item: "question",
    source: `SRC-${ref}`, source_title: `Your refund for ${title}`, side,
  });
  fakeApi({
    "GET handled?tab=read&q=": () => ({ ...handledView(null), tab: "read" }),
    [`GET handled?tab=read&q=&side=${SHOP}`]: () => ({ ...handledView(SHOP), tab: "read" }),
    "GET silent-closes": () => ({
      count: 2,
      closes: [close("a", "Pay the fabric order", SHOP), close("b", "Pick a paint colour", PERSONAL)],
      measure: { days: 14, since: "", until: "", total: 9, silent: 5, by_person: 0, approved: 0, rate: null, kinds: [{ kind: "assistant", total: 4, silent: 2 }] },
    }),
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    ...withSide,
  });
  renderApp(<Handled start="read" />);
  const heading = await screen.findByRole("heading", { name: "Closed without you seeing" });
  const section = heading.closest("section") as HTMLElement;
  expect(await within(section).findByText("2 of 4 closed without you seeing them")).toBeInTheDocument();
  await choose(SHOP_NAME);
  await waitFor(() => expect(within(section).getAllByRole("listitem")).toHaveLength(1));
  expect(within(section).getByText(`1 on ${SHOP_NAME} closed without you seeing it`)).toBeInTheDocument();
  const row = within(section).getByRole("listitem");
  expect(row).toHaveTextContent("Pay the fabric order");
  expect(row).toHaveTextContent("From: Your refund for Pay the fabric order.");
  expect(within(row).getByRole("button", { name: "Open it" })).toBeInTheDocument();
  expect(within(section).queryByText("Pick a paint colour")).toBeNull();
});

test("Handled for you with nothing beside Personal has no filter", async () => {
  fakeApi({
    "GET handled?tab=set_aside&q=": () => handledView(null),
    "GET silent-closes": () => ({ count: 0, closes: [], measure: { days: 14, since: "", until: "", total: 0, silent: 0, by_person: 0, approved: 0, rate: null, kinds: [] } }),
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    ...justMe,
  });
  renderApp(<Handled start="set_aside" />);
  await screen.findByRole("heading", { name: "Taken care of" });
  await waitFor(() => expect(group()).toBeNull());
});

// ---- What changed (the control only) ----------------------------------------------------------------------------------

const changesRoutes: Routes = {
  "GET changes": () => [],
  "GET plugin-today": () => [],
  "GET stages/records": () => [],
  "GET stages/ready": () => [],
  "GET stages/requests": () => [],
  "GET runs/first-go": () => ({ items: 0, estimate_usd: 0, ready: false }),
  "GET status": () => ({}),
};

test("What changed draws no side control of its own: the side is Filter by side's, drawn for a person with a side and not otherwise", async () => {
  fakeApi({ ...changesRoutes, ...withSide });
  const first = renderApp(<WhatChanged />);
  const heading = await screen.findByRole("heading", { name: "What changed" });
  await findSideControl();
  noOwnControl(heading);
  first.unmount();
  fakeApi({ ...changesRoutes, ...justMe });
  renderApp(<WhatChanged />);
  await screen.findByRole("heading", { name: "What changed" });
  await waitFor(() => expect(group()).toBeNull());
});

const changeOn = (id: string, title: string, projectId: string | null): S["ChangeItem"] => ({
  id,
  version: 1,
  dismissed: false,
  stage_task: false,
  first_go: false,
  refused: false,
  state: "done",
  waiting: null,
  created_at: "2026-10-09T14:00:00Z",
  note: null,
  source: null,
  source_title: title,
  changeset: null,
  project: projectId,
});

test("What changed shows a side's own changes and those on no side, and an empty side says so", async () => {
  const user = userEvent.setup();
  // The chosen change also shows in the detail pane, so a title may be on screen twice.
  const shown = (text: string) => screen.queryAllByText(text).length > 0;
  fakeApi({
    ...changesRoutes,
    ...withSide,
    "GET changes": () => [changeOn("REQ-1", "Water the beans", "PRJ-garden"), changeOn("REQ-2", "Quote the sofa", "PRJ-quotes"), changeOn("REQ-3", "Renew the licence", null)],
  });
  renderApp(<WhatChanged />);
  await waitFor(() => expect(shown("Water the beans")).toBe(true));
  expect(shown("Quote the sofa")).toBe(true);
  await pickSide(user, "Personal");
  await waitFor(() => expect(shown("Quote the sofa")).toBe(false));
  expect(shown("Water the beans")).toBe(true);
  expect(shown("Renew the licence")).toBe(true);
  await pickSide(user, SHOP_NAME);
  await waitFor(() => expect(shown("Quote the sofa")).toBe(true));
  expect(shown("Water the beans")).toBe(false);
  expect(shown("Renew the licence")).toBe(true);
});
