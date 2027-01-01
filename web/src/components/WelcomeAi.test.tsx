import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { Refuse, fakeApi, renderApp, snapshotOf } from "../test-utils";
import { ContinueSlotProvider } from "../lib/walkthrough-continue";
import { WelcomeAi } from "./WelcomeAi";

/** Made-up addresses are built from this, so no address is written out whole. */
const WEB = "https" + "://";

// The names and adapters are made up here: the screen must send whatever the chosen entry says, never a name of its own.
const KINDS: S["EndpointView"][] = ([
  {
    id: "service-a",
    data_path: "remote",
    data_path_detail: "service",
    data_path_host: "api.service-a.example.com",
    name: "Service A",
    adapter: "adapter-one",
    base_url: `${WEB}api.service-a.example.com/v1`,
    key_url: `${WEB}console.service-a.example.com/keys`,
    signup_url: `${WEB}console.service-a.example.com/signup`,
    credit_url: `${WEB}console.service-a.example.com/billing`,
    recommended: true,
    needs_key: true,
    local: false,
    note: "Pay as you go.",
    allowed_data: ["open", "internal"],
  },
  {
    id: "service-b",
    data_path: "remote",
    data_path_detail: "service",
    data_path_host: "api.service-b.example.com",
    name: "Service B",
    adapter: "adapter-one",
    base_url: `${WEB}api.service-b.example.com/v1`,
    key_url: `${WEB}console.service-b.example.com/keys`,
    signup_url: "",
    credit_url: "",
    alternative: true,
    needs_key: true,
    local: false,
    note: "Many models.",
    allowed_data: ["open"],
  },
  {
    id: "service-c",
    data_path: "remote",
    data_path_detail: "service",
    data_path_host: "api.service-c.example.com",
    name: "Service C",
    adapter: "adapter-one",
    base_url: `${WEB}api.service-c.example.com/v1`,
    key_url: "",
    needs_key: true,
    local: false,
    note: "Low prices.",
    allowed_data: ["open"],
  },
  {
    id: "local-box",
    data_path: "local",
    data_path_detail: null,
    data_path_host: "localhost",
    name: "A server on this computer",
    adapter: "adapter-one",
    base_url: "http://localhost:1234/v1",
    key_url: "",
    needs_key: false,
    local: true,
    note: "Nothing leaves this computer.",
    allowed_data: ["open", "internal", "restricted"],
  },
  { id: "other", data_path: "unknown", data_path_detail: "address", name: "Another service", adapter: "adapter-one", base_url: "", key_url: "", needs_key: false, local: false, note: "Enter its address." },
  { id: "runner", data_path: "unknown", data_path_detail: "program", name: "A command-line program", adapter: "adapter-two", base_url: "", key_url: "", needs_key: false, local: false, note: "Give the command that starts it." },
  {
    id: "app-a",
    data_path: "unknown",
    data_path_detail: "program",
    name: "App A",
    adapter: "adapter-two",
    base_url: "",
    key_url: "",
    needs_key: false,
    local: false,
    note: "Uses the app you are signed in to. A longer account of what it does and does not do, which a card has no room for.",
    summary: "Uses the app you are signed in to.",
    program: "app-a-cli",
    installed: true,
    model_examples: ["alpha", "beta"],
    model_roles: { alpha: "recommended", beta: "stronger" },
    model_optional: true,
    allowed_data: ["open"],
  },
  {
    id: "app-b",
    data_path: "unknown",
    data_path_detail: "program",
    name: "App B",
    adapter: "adapter-two",
    base_url: "",
    key_url: "",
    needs_key: false,
    local: false,
    note: "Another signed-in app.",
    program: "app-b-cli",
    installed: false,
    // Listed with the fast one first: the choices are offered by role, and the recommended one is where the app starts.
    model_examples: ["delta", "gamma"],
    model_roles: { delta: "faster", gamma: "recommended" },
    model_optional: false,
    allowed_data: ["open", "internal"],
  },
] as Omit<S["EndpointView"], "program" | "model_optional" | "model_examples" | "model_roles" | "installed">[]).map((k) => ({
  program: "",
  model_optional: false,
  model_examples: [],
  model_roles: {},
  installed: null,
  ...k,
}));

const MODELS: S["AiModelView"][] = [
  { id: "model-a", context_tokens: 200000, input_per_million: 3, output_per_million: 15 },
  { id: "model-b" },
  { id: "model-c", input_per_million: 0.25 },
];

const spendItem = (key: string, value: number): S["SettingItem"] =>
  ({
    key,
    file: "ai",
    group: "ai.budgets",
    description: key,
    type: "number",
    options: [],
    value,
    default: value,
    source: "default",
    locked: false,
    basic: true,
    editable: true,
    money: true,
  }) as S["SettingItem"];

const SPENDING = [spendItem("ai.budgets.confirm_above_usd", 0.1), spendItem("ai.budgets.per_day_usd", 2)];

const WORKS: S["AiAccountChecked"] = {
  ok: true,
  reason: "works",
  message: "",
  identity: null,
  identity_unknown: "the service doesn't say whose account the key belongs to",
};

function api(extra: Record<string, (body: unknown) => unknown> = {}) {
  return fakeApi({
    "GET ai/endpoints": () => KINDS,
    "GET ai/accounts": () => [],
    "GET ai/local": () => [],
    "GET settings": () => ({ fingerprint: "fp-1", items: SPENDING }),
    "POST ai/models": () => ({ models: MODELS, suggested: MODELS[0].id }),
    "POST ai/account-check": () => WORKS,
    "POST ai/accounts": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }),
    "POST ai/test": () => [{ tier: "routine", account: "service-a", main: true, ok: true, detail: "answered" }],
    "POST settings": () => ({ changes: [], fingerprint: "fp-3", needs_restart: false }),
    ...extra,
  });
}

const open = (props: { local?: boolean; done?: boolean } = {}) =>
  renderApp(<WelcomeAi local={props.local ?? true} done={props.done ?? false} />);

type User = ReturnType<typeof userEvent.setup>;
const body = (calls: ReturnType<typeof fakeApi>) => calls.find((c) => c.route === "POST ai/accounts")?.body as S["AiAccountAdd"];
const modelsAsked = (calls: ReturnType<typeof fakeApi>) => calls.filter((c) => c.route === "POST ai/models");
const checks = (calls: ReturnType<typeof fakeApi>) => calls.filter((c) => c.route === "POST ai/account-check");
const save = () => screen.getByRole("button", { name: "Save" });

/** Step two replaces the list of services: a test that chooses again goes back to the list first, as a person does. */
async function backToList(user: User) {
  const back = screen.queryByRole("button", { name: "Choose a different service" });
  if (back) await user.click(back);
}

async function pick(user: User, name: string) {
  await backToList(user);
  await user.click(await screen.findByRole("radio", { name: new RegExp(`^(Most people pick this\\s*)?${name}`) }));
}

/** The line under Something else that holds each kind: the other services and a typed address, the apps, and what runs here. */
const LINE_OF: Record<string, string> = {
  "Service C": "Another service",
  "Another service": "Another service",
  "App A": "An app or program",
  "App B": "An app or program",
  "A server on this computer": "One on this computer",
  "A command-line program": "An app or program",
};

/** Choose something under "Something else": open it first when it isn't open, then the line that holds it. */
async function pickElse(user: User, name: string) {
  await backToList(user);
  if (!screen.queryByRole("radio", { name: new RegExp(`^${name}`) })) {
    if (!screen.queryByRole("button", { name: new RegExp(`^${LINE_OF[name]}`) })) await user.click(await screen.findByRole("radio", { name: /Something else/ }));
    const line = await screen.findByRole("button", { name: new RegExp(`^${LINE_OF[name]}`) });
    if (line.getAttribute("aria-expanded") !== "true") await user.click(line);
  }
  await pick(user, name);
}

/** Choose a service and paste its key into the empty box: the check runs at once. */
async function pasted(user: User, service = "Service A", key = "secret-value") {
  if (service === "Service A" || service === "Service B") await pick(user, service);
  else await pickElse(user, service);
  await user.click(screen.getByLabelText("Access key"));
  await user.paste(key);
  await screen.findByText("Works. The check passed.");
}

/** The whole way to a Save that can be pressed: a checked key and the answer to the question about what it may read. */
async function ready(user: User, answer: "Yes" | "No" = "Yes", service = "Service A") {
  await pasted(user, service);
  await user.click(screen.getByRole("radio", { name: new RegExp(`^${answer}`) }));
}

test("when this tab is signed out the hint says so, never that something above needs filling in", async () => {
  const user = userEvent.setup();
  api({ "GET settings": () => new Refuse(401, "Not signed in") });
  open();
  await ready(user);
  await waitFor(() => expect(screen.getByText(/You're signed out/)).toBeInTheDocument());
  expect(screen.queryByText("Something above still needs filling in.")).toBeNull();
});

// ---- the choice: one recommended service, one alternative, something else ---------------------------------------------

test("an assistant with no name of its own is called your assistant in the heading, never Assistant", async () => {
  api();
  renderApp(<WelcomeAi local done={false} />, {}, { unnamed: true });
  expect(await screen.findByRole("group", { name: "Which AI should your assistant use?" })).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: /Which AI should Helper use/ })).toBeNull();
});

test("a workspace's own wording for the heading wins over the unnamed variant", async () => {
  api();
  renderApp(<WelcomeAi local done={false} />, { "welcome.ai.kind": "Pick the AI for {assistant}" }, { unnamed: true });
  expect(await screen.findByRole("group", { name: "Pick the AI for Helper" })).toBeInTheDocument();
});

test("with no key yet the step leads with the ways that cost nothing, each with its limits and one click from its own steps (S-1854)", async () => {
  const user = userEvent.setup();
  const free = KINDS.map((k) => (k.id === "service-c" ? { ...k, free_way: "A free key, up to a limit each day." } : k.id === "local-box" ? { ...k, free_way: "Runs here, but slower." } : k));
  api({ "GET ai/endpoints": () => free });
  open();
  const group = await screen.findByRole("group", { name: "No key yet? 2 ways that cost nothing" });
  const ways = within(group).getAllByRole("button");
  expect(ways.map((b) => b.textContent)).toEqual(["Service CA free key, up to a limit each day.", "A server on this computerRuns here, but slower."]);
  // They come before the services that cost money.
  expect(group.compareDocumentPosition(screen.getByRole("radio", { name: /Service A/ })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await user.click(ways[0]!);
  expect(await screen.findByLabelText("Access key")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Service C" })).toBeInTheDocument();
  await backToList(user);
  await user.click(within(screen.getByRole("group", { name: "No key yet? 2 ways that cost nothing" })).getByRole("button", { name: /^A server on this computer/ }));
  expect(await screen.findByText("Start it on this computer first, then press Check.")).toBeInTheDocument();
});

test("a free server already running on this computer is used at once, and with nothing free in the data the step says nothing of it (S-1854)", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/endpoints": () => KINDS.map((k) => (k.id === "local-box" ? { ...k, free_way: "Runs here, but slower." } : k)),
    "GET ai/local": () => [{ endpoint: "local-box", name: "A server on this computer", models: ["small-1"] }],
  });
  const { unmount } = open();
  await waitFor(() => expect(calls.some((c) => c.route === "GET ai/local")).toBe(true));
  const group = await screen.findByRole("group", { name: "No key yet? One way that costs nothing" });
  await user.click(within(group).getByRole("button"));
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(checks(calls)[0]!.body).toMatchObject({ endpoint: "local-box", models: { everyday: "small-1" } });
  unmount();
  window.sessionStorage.clear(); // a fresh start: nothing chosen before
  api();
  open();
  await screen.findByRole("radio", { name: /Service A/ });
  expect(screen.queryByText(/No key yet/)).toBeNull();
});

test("the service the data recommends has the tag, the alternative is beside it, and everything else is under Something else", async () => {
  api();
  open();
  const first = await screen.findByRole("radio", { name: /Service A/ });
  expect(first.closest("label")).toHaveTextContent("Most people pick this");
  // The step's one introduction is the explanation under its title; the choice carries no second paragraph of its own (G5c).
  expect(screen.queryByText(/You pay the service directly/)).toBeNull();
  // The tag is a plain neutral one, never the success color (a status color is not a promotion tag).
  expect(first.closest("label")!.querySelector("[data-pill]")).toHaveAttribute("data-tone", "neutral");
  const second = screen.getByRole("radio", { name: /Service B/ });
  expect(second.closest("label")).not.toHaveTextContent("Most people pick this");
  expect(screen.getByText("Pay as you go.")).toBeInTheDocument();
  // The rest waits until Something else is chosen, with a note that it needs a technical setup.
  const more = screen.getByRole("radio", { name: /Something else/ });
  expect(more).not.toBeChecked();
  for (const value of ["service-c", "local-box", "runner", "app-a", "other"]) {
    expect(document.querySelector(`input[name^="ai-kind"][value="${value}"]`)).toBeNull();
  }
  expect(screen.queryByText(/need a technical setup/)).toBeNull();
});

test("choosing a different service after one lets that service go: its guide leaves and only the list shows (S-1333)", async () => {
  const user = userEvent.setup();
  api();
  open();
  const first = await screen.findByRole("radio", { name: /Service A/ });
  await user.click(first);
  expect(await screen.findByText(/^Connect Service A/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Choose a different service" }));
  await waitFor(() => expect(screen.queryByText(/^Connect Service A/)).toBeNull());
  expect(screen.getByRole("radio", { name: /Something else/ })).not.toBeChecked();
  expect(screen.getByRole("radio", { name: /Service A/ })).not.toBeChecked();
  // The line that opens a list of kinds shows no guide either, until a kind is chosen.
  await user.click(screen.getByRole("radio", { name: /Something else/ }));
  await user.click(await screen.findByRole("button", { name: /^Another service/ }));
  expect(screen.queryByText(/^Connect Service/)).toBeNull();
});

test("arrow keys move between the service cards without choosing; Enter or Space chooses, the cursor goes to the form's heading, and back to the card on Choose a different service (S-1802)", async () => {
  const user = userEvent.setup();
  api();
  open();
  const first = await screen.findByRole("radio", { name: /Service A/ });
  first.focus();
  await user.keyboard("{ArrowRight}");
  const second = screen.getByRole("radio", { name: /Service B/ });
  expect(second).toHaveFocus();
  // Moving is not choosing: no guide opens while the person looks along the cards.
  expect(screen.queryByText(/^Connect Service/)).toBeNull();
  expect(first).not.toBeChecked();
  expect(second).not.toBeChecked();
  await user.keyboard("{ArrowLeft}");
  expect(first).toHaveFocus();
  await user.keyboard("{ArrowRight}{Enter}");
  expect(await screen.findByText(/^Connect Service B/)).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("heading", { name: "Service B" })).toHaveFocus());
  await user.click(screen.getByRole("button", { name: "Choose a different service" }));
  await waitFor(() => expect(screen.getByRole("radio", { name: /Service B/ })).toHaveFocus());
  await user.keyboard(" ");
  expect(await screen.findByText(/^Connect Service B/)).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("heading", { name: "Service B" })).toHaveFocus());
});

test("a card shows an entry's short summary, and the full note appears once the kind is chosen", async () => {
  const user = userEvent.setup();
  api();
  open();
  await user.click(await screen.findByRole("radio", { name: /Something else/ }));
  await user.click(await screen.findByRole("button", { name: /^An app or program/ }));
  const card = (await screen.findByRole("radio", { name: /^App A/ })).closest("label") as HTMLElement;
  expect(card).toHaveTextContent("Uses the app you are signed in to.");
  expect(card).not.toHaveTextContent(/which a card has no room for/);
  expect(document.querySelector("[data-kind-note]")).toBeNull();
  await pick(user, "App A");
  expect(await screen.findByText(/which a card has no room for/)).toBeInTheDocument();
  expect(document.querySelector("[data-kind-note]")).not.toBeNull();
  // An entry with no summary shows its note on the card, and says nothing twice once chosen.
  await backToList(user);
  await user.click(await screen.findByRole("radio", { name: /Something else/ }));
  const appsLine = await screen.findByRole("button", { name: /^An app or program/ });
  if (appsLine.getAttribute("aria-expanded") !== "true") await user.click(appsLine);
  const bCard = screen.getByRole("radio", { name: /^App B/ }).closest("label");
  expect(bCard).toHaveTextContent("Another signed-in app.");
});

test("choosing Something else opens three lines, one note each, and each opens its own short list", async () => {
  const user = userEvent.setup();
  api();
  open();
  await user.click(await screen.findByRole("radio", { name: /Something else/ }));
  expect(screen.getByRole("radio", { name: /Something else/ })).toBeChecked();
  expect(screen.getByText(/These need a little know-how/)).toBeInTheDocument();
  // The note leads with an icon and a word, so it never reads as plain small print (G5c).
  const note = document.querySelector("[data-technical-note]")!;
  expect(note.querySelector("svg")).not.toBeNull();
  expect(note).toHaveTextContent(/^Technical setup\./);
  const lines = screen.getAllByRole("button", { expanded: false }).filter((b) => b.classList.contains("else-line"));
  expect(lines.map((b) => b.querySelector("strong")?.textContent)).toEqual(["Another service", "An app or program", "One on this computer"]);
  expect(lines.map((b) => b.querySelector(".hint")?.textContent)).toEqual([
    "Another company's AI, with a key you make.",
    "Already on this computer, but where its AI runs isn't known: it may send what it reads to its own service.",
    "Runs here, so nothing leaves this computer.",
  ]);
  // Nothing is listed until a line is opened, and opening one closes the others.
  expect(document.querySelector('input[name="ai-kind-else"]')).toBeNull();
  await user.click(lines[0]);
  const services = document.querySelector("#ai-else-service") as HTMLElement;
  expect(within(services).getAllByRole("radio").map((r) => r.getAttribute("value"))).toEqual(["service-c", "other"]);
  await user.click(lines[1]);
  expect(document.querySelector("#ai-else-service")).toBeNull();
  const apps = document.querySelector("#ai-else-app") as HTMLElement;
  expect(within(apps).getAllByRole("radio").map((r) => r.getAttribute("value"))).toEqual(["app-a", "app-b", "runner"]);
  await user.click(lines[2]);
  const here = document.querySelector("#ai-else-computer") as HTMLElement;
  // Only a verified local option sits under the line that says nothing leaves this computer.
  expect(within(here).getAllByRole("radio").map((r) => r.getAttribute("value"))).toEqual(["local-box"]);
  // Choosing a card above closes it all again.
  await user.click(screen.getByRole("radio", { name: /Service A/ }));
  expect(document.querySelector(".else-line")).toBeNull();
});

test("every option says where its data goes before it is chosen, and only a local one says it stays on this computer", async () => {
  const user = userEvent.setup();
  api();
  open();
  await user.click(await screen.findByRole("radio", { name: /Something else/ }));
  const path = (id: string) => document.querySelector(`input[value="${id}"]`)!.closest("[data-radio-wrap]")!.querySelector("[data-data-path]") as HTMLElement;
  // The services under the first line name where they go.
  await user.click(screen.getByRole("button", { name: /^Another service/ }));
  expect(path("service-c")).toHaveTextContent("Goes to api.service-c.example.com.");
  expect(path("other")).toHaveTextContent("Where it goes depends on the address you give it.");
  // A command-line program and a signed-in app: not known, so never "stays on this computer".
  await user.click(screen.getByRole("button", { name: /^An app or program/ }));
  for (const id of ["app-a", "app-b", "runner"]) {
    expect(path(id)).toHaveTextContent("Where its model runs isn't known: it may send what it reads to its own service.");
    expect(path(id).textContent).not.toMatch(/Stays on this computer/);
  }
  await user.click(screen.getByRole("button", { name: /^One on this computer/ }));
  expect(path("local-box")).toHaveTextContent("Stays on this computer.");
  // The words "nothing leaves this computer" sit only above that line.
  const notes = [...document.querySelectorAll(".else-line .hint")].filter((n) => /nothing leaves this computer/.test(n.textContent ?? ""));
  expect(notes).toHaveLength(1);
  expect(notes[0].closest(".else-group")).toHaveAttribute("data-group", "computer");
});

test("a service on the person's own network says so, and is never under the line for this computer", async () => {
  const user = userEvent.setup();
  const lan = { ...KINDS.find((k) => k.id === "local-box")!, id: "lan-box", name: "A server on my network", base_url: "http://192.168.1.20:1234/v1", data_path: "remote", data_path_detail: "network", data_path_host: "192.168.1.20" };
  api({ "GET ai/endpoints": () => [...KINDS, lan] });
  open();
  await user.click(await screen.findByRole("radio", { name: /Something else/ }));
  await user.click(screen.getByRole("button", { name: /^One on this computer/ }));
  expect(within(document.querySelector("#ai-else-computer") as HTMLElement).queryByRole("radio", { name: /A server on my network/ })).toBeNull();
  await user.click(screen.getByRole("button", { name: /^Another service/ }));
  const card = within(document.querySelector("#ai-else-service") as HTMLElement).getByRole("radio", { name: /A server on my network/ }).closest("[data-radio-wrap]")!;
  expect(card).toHaveTextContent("Goes to another computer on your network.");
});

test("a note is shown whole, once, on its card: never cut off with dots and never repeated under the choices", async () => {
  const user = userEvent.setup();
  const long = "Uses your Google account through its command-line tool. It refuses personal free accounts, so a key or a paid plan is needed. Its documentation says it asks before writing files or running commands; it names no option that stops it reading files.";
  api({ "GET ai/endpoints": () => KINDS.map((k) => (k.id === "app-b" ? { ...k, note: long } : k)) });
  open();
  await user.click(await screen.findByRole("radio", { name: /Something else/ }));
  await user.click(await screen.findByRole("button", { name: /^An app or program/ }));
  const card = screen.getByRole("radio", { name: /App B/ }).closest("[data-radio-wrap]") as HTMLElement;
  // The note is whole; where its data goes and what counts toward the spending limit are folded behind Details.
  const description = card.querySelector("[data-radio-description]") as HTMLElement;
  expect(description.textContent).toBe(long);
  expect(description.querySelector("[data-data-path]")).toBeNull();
  const details = card.querySelector("[data-radio-details]") as HTMLDetailsElement;
  expect(details.open).toBe(false);
  expect(details.querySelector("summary")).toHaveTextContent("Details");
  expect(details.querySelector("[data-data-path]")).not.toBeNull();
  expect(details).toHaveTextContent("These count money charged.");
  // The radio's own name is the card's words, not the folded ones.
  expect(screen.getByRole("radio", { name: /App B/ })).not.toHaveAccessibleName(/Goes to|Details/);
  await user.click(screen.getByRole("radio", { name: /App B/ }));
  expect(document.querySelector("[data-full-note]")).toBeNull();
  expect(screen.getAllByText(long)).toHaveLength(1);
  expect(document.body.textContent).not.toContain("…");
});

test("the step shows no empty AI accounts block, and lists the accounts once there are some", async () => {
  api();
  const { unmount } = open();
  await screen.findByRole("radio", { name: /Service A/ });
  expect(screen.queryByRole("heading", { name: /AI accounts/ })).toBeNull();
  expect(screen.queryByText("No AI account is set up yet.")).toBeNull();
  unmount();
  api({ "GET ai/accounts": () => [{ name: "service-a", label: "Service A account", kind: "service-a", adapter: "adapter-one", models: {}, used_for: ["routine"], backup_for: [], has_key: true, key_state: "saved", key_ending: false, spent_today_usd: 0, equivalent_today_usd: 0 }] });
  open();
  expect(await screen.findByRole("heading", { name: /AI accounts/ })).toBeInTheDocument();
});

test("with nothing flagged in the data every service is offered directly, as before", async () => {
  api({ "GET ai/endpoints": () => KINDS.map((k) => ({ ...k, recommended: false, alternative: false })) });
  open();
  expect(await screen.findByRole("radio", { name: /Service A/ })).toBeInTheDocument();
  expect(screen.getByRole("radio", { name: /Service C/ })).toBeInTheDocument();
  expect(screen.queryByRole("radio", { name: /Something else/ })).toBeNull();
  expect(screen.queryByText("Most people pick this")).toBeNull();
});

// ---- the numbered steps ------------------------------------------------------------------------------------------------

test("the chosen service has four numbered steps, each with a button to its page and its real domain", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pick(user, "Service A");
  expect(screen.getByRole("heading", { name: "Connect Service A" })).toBeInTheDocument();
  const steps = screen.getAllByRole("listitem").filter((li) => li.classList.contains("numbered-step"));
  expect(steps.map((li) => li.querySelector("strong")?.textContent)).toEqual(["Make an account", "Add credit if it asks for it", "Make a key and copy it", "Paste it here"]);
  const signup = screen.getByRole("link", { name: /Open the sign-up page/ });
  expect(signup).toHaveAttribute("href", `${WEB}console.service-a.example.com/signup`);
  expect(signup).toHaveAttribute("target", "_blank");
  expect(signup).toHaveAttribute("rel", "noopener noreferrer");
  expect(signup).toHaveAccessibleName(/console\.service-a\.example\.com/);
  expect(screen.getByRole("link", { name: /Open the billing page/ })).toHaveAttribute("href", `${WEB}console.service-a.example.com/billing`);
  expect(screen.getByRole("link", { name: /Open the keys page/ })).toHaveAttribute("href", `${WEB}console.service-a.example.com/keys`);
  expect(screen.getByText(/shows it only once, so copy it/)).toBeInTheDocument();
});

test("the credit step says about what to add, from the day limit the app starts with", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pick(user, "Service A");
  expect(await screen.findByText(/if yours asks for credit, add about \$10\. The app stops for the day at \$2 whatever you add\./)).toBeInTheDocument();
  // It never says a key with no credit won't work: some services have a free tier.
  expect(document.body.textContent).not.toMatch(/no credit won/);
});

test("a step with no page to open has no button", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pick(user, "Service B");
  expect(screen.queryByRole("link", { name: /sign-up page/ })).toBeNull();
  expect(screen.queryByRole("link", { name: /billing page/ })).toBeNull();
  expect(screen.getByRole("link", { name: /Open the keys page/ })).toBeInTheDocument();
  expect(screen.getByText("Make an account")).toBeInTheDocument();
});

test("the key hint says in plain words where the key is kept and that it isn't in settings or backups", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pick(user, "Service A");
  const hint = await screen.findByText(/^Saved only in a private folder on this computer/);
  expect(hint).toHaveTextContent("Saved only in a private folder on this computer, outside your settings and backups.");
  // A key is never kept before the account is added, so the page says to paste it again after a reload (Y07-1).
  expect(hint).toHaveTextContent("paste the key again");
  expect(hint.textContent ?? "").not.toMatch(/settings file/i);
});

test("the key box is hidden text that can be shown", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pick(user, "Service A");
  const key = screen.getByLabelText("Access key");
  expect(key).toHaveAttribute("type", "password");
  expect(key).toHaveAttribute("autocomplete", "off");
  await user.click(screen.getByRole("button", { name: "Show" }));
  expect(key).toHaveAttribute("type", "text");
  await user.click(screen.getByRole("button", { name: "Hide" }));
  expect(key).toHaveAttribute("type", "password");
});

// ---- the check on paste ------------------------------------------------------------------------------------------------

test("there is no Check button for a key: pasting it checks it at once, and says it works", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await pick(user, "Service A");
  expect(screen.queryByRole("button", { name: "Check" })).toBeNull();
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("pasted-key");
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(modelsAsked(calls)).toHaveLength(1);
  expect(modelsAsked(calls)[0].body).toEqual({ endpoint: "service-a", key: "pasted-key" });
  // Every kind of work is tried with the model it will use, before anything is saved.
  expect(checks(calls)).toHaveLength(1);
  expect(checks(calls)[0].body).toEqual({
    endpoint: "service-a",
    key: "pasted-key",
    models: { everyday: "model-a" },
    use: { routine: "everyday", deep: "everyday" },
  });
  expect(calls.some((c) => c.route === "POST ai/accounts")).toBe(false);
});

test("with no suggestion from the app, the list's first model is never chosen: the person picks, then it is checked", async () => {
  // A service lists its newest and dearest model first; choosing it for every kind of work by its place in the list
  // once ran everything on the dearest model for days.
  const user = userEvent.setup();
  const calls = api({ "POST ai/models": () => ({ models: MODELS }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("pasted-key");
  const picker = await screen.findByLabelText("AI model for everyday work");
  expect(picker).toHaveValue("");
  // The list shows its placeholder, not the first model it offers.
  expect(picker).toHaveTextContent("Pick a model");
  expect(checks(calls)).toHaveLength(0);
  // Until then the step says what it waits for.
  expect(screen.getByText("Pick a model above to go on.")).toBeInTheDocument();
  // The pick is all it takes: nothing else is pressed, and no box is left or entered again.
  await user.selectOptions(picker, "model-c");
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(checks(calls)).toHaveLength(1);
  expect(checks(calls)[0].body).toMatchObject({ key: "pasted-key", models: { everyday: "model-c" } });
  // The choice was theirs, so it stays on screen to change, and nothing says the app picked one.
  expect(screen.getByLabelText("AI model for everyday work")).toHaveValue("model-c");
  expect(screen.queryByText(/A fitting model is picked/)).toBeNull();
  // The harder work's model starts a check of its own, with both.
  await user.selectOptions(screen.getByLabelText("AI model for harder work (optional)"), "model-a");
  await waitFor(() => expect(checks(calls)).toHaveLength(2));
  expect(checks(calls)[1].body).toMatchObject({ models: { everyday: "model-c", harder: "model-a" } });
  await user.click(await screen.findByRole("radio", { name: /^Yes/ }));
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).models).toEqual({ everyday: "model-c", harder: "model-a" });
});

test("the search among a service's models chooses none, keeps the person's own choice, and checks nothing (S-2401)", async () => {
  const user = userEvent.setup();
  const many = Array.from({ length: 20 }, (_, i) => ({ id: `model-${String(i).padStart(2, "0")}` }));
  const calls = api({ "POST ai/models": () => ({ models: many }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("pasted-key");
  await user.type(await screen.findByLabelText("Find a model"), "model-1");
  const everyday = () => screen.getByLabelText("AI model for everyday work");
  expect(everyday()).toHaveValue("");
  expect(checks(calls)).toHaveLength(0);
  await user.selectOptions(everyday(), "model-12");
  await screen.findByText("Works. The check passed.");
  // A search that hides the choice leaves it chosen and listed, so looking for the harder work's model costs the person nothing.
  await user.clear(screen.getByLabelText("Find a model"));
  await user.type(screen.getByLabelText("Find a model"), "model-07");
  expect(everyday()).toHaveValue("model-12");
  expect(screen.getByLabelText("AI model for harder work (optional)")).toHaveValue("");
  expect(checks(calls)).toHaveLength(1);
});

test("a model picked before the key is there waits for the key, and one the app picked is still said to be (S-2401)", async () => {
  const user = userEvent.setup();
  let suggest = false;
  const calls = api({ "POST ai/models": () => ({ models: MODELS, ...(suggest ? { suggested: "model-a" } : {}) }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("pasted-key");
  const picker = await screen.findByLabelText("AI model for everyday work");
  await user.clear(screen.getByLabelText("Access key"));
  await user.selectOptions(picker, "model-c");
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(checks(calls)).toHaveLength(0);
  expect(screen.getByText("Paste your key to go on.")).toBeInTheDocument();
  // Another service chosen after it starts clean: what the app picks there is the app's.
  suggest = true;
  await pasted(user, "Service B");
  expect(screen.getByText(/A fitting model is picked/)).toBeInTheDocument();
  expect(screen.queryByLabelText("AI model for everyday work")).toBeNull();
});

test("clicking the model list after a paste does not check the same key a second time, which would replace the list under the click", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/models": () => ({ models: MODELS }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("pasted-key");
  const picker = await screen.findByLabelText("AI model for everyday work");
  expect(modelsAsked(calls)).toHaveLength(1);
  // The click leaves the key box; its text has not changed since the check, so nothing is asked again.
  await user.click(picker);
  await user.keyboard("{Escape}");
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(modelsAsked(calls)).toHaveLength(1);
  expect(checks(calls)).toHaveLength(0);
  expect(screen.getByLabelText("AI model for everyday work")).toBe(picker);
});

test("a key that was changed since the last check is checked once when the cursor leaves the box", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("pasted-key");
  await screen.findByText("Works. The check passed.");
  expect(checks(calls)).toHaveLength(1);
  await user.type(screen.getByLabelText("Access key"), "x");
  await user.tab();
  await waitFor(() => expect(checks(calls)).toHaveLength(2));
  expect(checks(calls)[1].body).toMatchObject({ key: "pasted-keyx" });
  // Leaving it again with the same text checks nothing more.
  await user.click(screen.getByLabelText("Access key"));
  await user.tab();
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(checks(calls)).toHaveLength(2);
});

test("a typed key is checked when the cursor leaves the box, or on Enter, never on every letter", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await pick(user, "Service A");
  await user.type(screen.getByLabelText("Access key"), "secret-value");
  expect(checks(calls)).toHaveLength(0);
  await user.tab();
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(checks(calls)).toHaveLength(1);
  // Enter checks too, and never adds the account.
  await user.type(screen.getByLabelText("Access key"), "x{Enter}");
  await waitFor(() => expect(checks(calls)).toHaveLength(2));
  expect(calls.some((c) => c.route === "POST ai/accounts")).toBe(false);
});

test("changing the key takes the answer back until the new key has been checked", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pasted(user);
  await user.type(screen.getByLabelText("Access key"), "x");
  expect(screen.queryByText("Works. The check passed.")).toBeNull();
  expect(screen.queryByRole("group", { name: /AI service read your private mail, notes and calendar\?/ })).toBeNull();
});

test.each([
  ["a key the service didn't accept", "That key wasn't recognized. Check that it was copied whole and is still active."],
  ["an account with no credit", "That account has no credit left. Add credit on the service's billing page, then paste the key again."],
  ["a service that can't be reached", "Couldn't reach the service. Check your internet connection and try again."],
])("%s is said in its own words, and Save says what is wrong", async (_, message) => {
  const user = userEvent.setup();
  api({ "POST ai/account-check": () => ({ ok: false, reason: "failed", message }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("a-key");
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.queryByText("Works. The check passed.")).toBeNull();
  expect(save()).toBeDisabled();
  expect(screen.getByText("That didn't work yet. See above, then try again.")).toBeInTheDocument();
  // A hosted service never gets the advice for a service on this computer.
  expect(document.body.textContent ?? "").not.toMatch(/start it if it runs on this computer/);
});

test("a problem listing the models is the reason, and the check isn't run", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/models": () => ({ models: [], problem: "That key wasn't recognized. Check that it was copied whole and is still active.", problem_kind: "auth" }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("wrong");
  expect(await screen.findByRole("alert")).toHaveTextContent("That key wasn't recognized");
  // A refused key marks its box; a service that can't be reached marks nothing (S-1333).
  expect(screen.getByLabelText("Access key")).toHaveAttribute("aria-invalid", "true");
  expect(checks(calls)).toHaveLength(0);
  expect(screen.queryByLabelText("AI model name")).toBeNull();
  expect(save()).toBeDisabled();
});

test("a service that lists no models asks for the model's name, and the check waits for it", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/models": () => ({ models: [] }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("secret-value");
  const model = await screen.findByLabelText("AI model name");
  expect(checks(calls)).toHaveLength(0);
  expect(screen.getByText("Name the AI model to go on.")).toBeInTheDocument();
  await user.type(model, "typed-model");
  await user.tab();
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(checks(calls)).toHaveLength(1);
  expect(checks(calls)[0].body).toMatchObject({ models: { everyday: "typed-model" } });
});

// ---- the model: chosen for each kind of work, its picker in Advanced ---------------------------------------------------

test("the model is picked for each kind of work and never shown in the guide: its picker is in Settings", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pasted(user);
  expect(screen.getByText("A fitting model is picked for each kind of work. You can change it later in Settings.")).toBeInTheDocument();
  expect(screen.queryByLabelText("AI model for everyday work")).toBeNull();
  expect(visibleText(document.body)).not.toMatch(/model-a|model-b|model-c/);
  expect(document.body.textContent).not.toMatch(/model-a|model-b|model-c/);
});

// ---- the question about what the account may read ----------------------------------------------------------------------------

test("the question is a plain yes or no and says exactly what Yes covers, names the account and its sign-in, and has nothing chosen", async () => {
  const user = userEvent.setup();
  api({ "POST ai/account-check": () => ({ ...WORKS, identity: "sam@example.com", identity_unknown: null }) });
  open();
  await pasted(user);
  const question = await screen.findByRole("group", { name: "Can Helper's AI service read your private mail, notes and calendar? It needs to, to find what you promised." });
  // Private mail is covered and said so; the words "work mail" never appear on the step, whoever it is for.
  expect(within(question).getByText("Your personal mail is private. Only accounts you allow can read it.")).toBeInTheDocument();
  expect(within(question).getByText("Chosen: Service A, signed in as sam@example.com.")).toBeInTheDocument();
  // Which account it is waits behind one line, folded closed.
  const fold = question.querySelector<HTMLDetailsElement>("[data-allow-account]")!;
  expect(fold.open).toBe(false);
  expect(within(fold).getByText("Which account does it use?")).toBeInTheDocument();
  expect(document.body.textContent).not.toMatch(/work mail/i);
  const allow = within(question).getByRole("radio", { name: /^Yes/ });
  const notPrivate = within(question).getByRole("radio", { name: /^No\b/ });
  expect(notPrivate).toHaveAccessibleName(/It reads only open material/);
  expect(allow).not.toBeChecked();
  expect(notPrivate).not.toBeChecked();
  expect(save()).toBeDisabled();
  expect(screen.getByText("Choose Yes or No above.")).toBeInTheDocument();
  await user.click(allow);
  expect(save()).toBeEnabled();
});

test("an assistant never named is 'Your assistant' in the question, not a name", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<WelcomeAi local done={false} />, {}, { unnamed: true });
  await pasted(user);
  expect(
    await screen.findByRole("group", {
      name: "Can your assistant's AI service read your private mail, notes and calendar? It needs to, to find what you promised.",
    }),
  ).toBeInTheDocument();
});

test("a pasted key is never told that an app doesn't say which account it is signed in to (S-0371)", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pasted(user);
  expect(await screen.findByRole("group", { name: "Can Helper's AI service read your private mail, notes and calendar? It needs to, to find what you promised." })).toBeInTheDocument();
  expect(screen.getByText("Chosen: Service A.")).toBeInTheDocument();
  // A key for a service is not an app that is signed in: that sentence is only for an app (a program on this computer).
  expect(screen.queryByText("That app doesn't say which account it is signed in to. Open it and check it is the one you mean.")).toBeNull();
  // What the server found about the program's answer is never put on the screen.
  expect(document.body.textContent).not.toMatch(/the service doesn't say whose account/);
});

test("the question isn't asked before the key works", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pick(user, "Service A");
  expect(screen.queryByRole("group", { name: /AI service read your private mail, notes and calendar\?/ })).toBeNull();
});

test("Allow lets the account read open, internal and private material; Not now leaves it at open material only", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await ready(user, "Yes");
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).allowed_data).toEqual(["open", "internal", "restricted"]);
  expect(body(calls).work_data ?? "").toBe("");

  const again = api();
  document.body.innerHTML = "";
  open();
  await ready(user, "No");
  await user.click(save());
  await waitFor(() => expect(body(again)).toBeDefined());
  expect(body(again).allowed_data).toEqual(["open"]);
  // Not now is kept with the account, so Today can offer the yes again.
  expect(body(again).work_data).toBe("not_now");
});

test("privacy is asked once in the guide, as Yes or No: Advanced holds no levels, no model list and no environment name", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pasted(user);
  const advanced = screen.getByText("Advanced").closest("details")!;
  expect(within(advanced).queryByRole("group", { name: "What it may see" })).toBeNull();
  expect(within(advanced).queryByLabelText("AI model for everyday work")).toBeNull();
  expect(within(advanced).queryByLabelText("Use a saved access key instead")).toBeNull();
  expect(within(advanced).queryByLabelText("Use it for my work")).toBeNull();
  expect(advanced.textContent).not.toMatch(/environment variable|text units|Open|Confidential|Private/);
  expect(within(advanced).getByLabelText("Account name")).toBeInTheDocument();
  // The one question is the whole answer: Allow reads every level, the other reads open material only.
  expect(screen.getAllByRole("radio", { name: /^(Yes|No)\b/ })).toHaveLength(2);
});

// ---- spending as a sentence --------------------------------------------------------------------------------------------

test("spending is one sentence with the amounts in the workspace's currency, and Change opens money fields", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pick(user, "Service A");
  const line = await screen.findByText(/It asks you before anything over/);
  expect(line).toHaveTextContent("It asks you before anything over $0.10, and stops for the day at $2. Change");
  expect(within(line).getByText("$0.10").tagName).toBe("STRONG");
  expect(screen.queryByLabelText("Ask me before anything over")).toBeNull();
  await user.click(within(line).getByRole("button", { name: "Change" }));
  const ask = screen.getByLabelText("Ask me before anything over");
  const day = screen.getByLabelText("Stop for the day at");
  // The amounts are written as amounts, with the sign and two decimals, never as the bare number "0.1".
  expect(ask).toHaveValue("$0.10");
  expect(day).toHaveValue("$2.00");
  expect(document.body.textContent ?? "").not.toMatch(/\(USD\)/);
});

test("the currency symbol comes from the workspace's own wording", async () => {
  const user = userEvent.setup();
  api();
  renderApp(<WelcomeAi local done={false} />, { "money.symbol": "€", "money.usd": "€{amount}" });
  await pick(user, "Service A");
  expect(await screen.findByText(/It asks you before anything over/)).toHaveTextContent("€0.10");
});

test("a changed amount is saved with Save, together with the account, and a bad one stops Save", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await ready(user);
  await user.click(screen.getByRole("button", { name: "Change" }));
  // The cursor goes to the first amount in the next frame; typing starts once it is there.
  await waitFor(() => expect(screen.getByLabelText("Ask me before anything over")).toHaveFocus());
  const day = screen.getByLabelText("Stop for the day at");
  await user.clear(day);
  await user.type(day, "abc");
  expect(screen.getByRole("alert")).toHaveTextContent("Use a number, such as 0.10.");
  expect(save()).toBeDisabled();
  await user.clear(day);
  await user.type(day, "5");
  await user.click(save());
  await waitFor(() => expect(calls.some((c) => c.route === "POST settings")).toBe(true));
  expect(calls.find((c) => c.route === "POST settings")?.body).toEqual({ changes: { "ai.budgets.per_day_usd": 5 }, reset: [], fingerprint: "fp-1", by_setup: true });
  expect(body(calls)).toBeDefined();
});

test("a changed amount saves with the fingerprint the account's own save left, so one press does both", async () => {
  const user = userEvent.setup();
  // The files change when the account is added; a save made on the fingerprint from before it is refused.
  let current = "fp-1";
  const calls = api({
    "GET settings": () => ({ fingerprint: current, items: SPENDING }),
    "POST ai/accounts": () => {
      current = "fp-2";
      return { changes: [], fingerprint: current, needs_restart: false };
    },
    "POST settings": (body) => {
      if ((body as { fingerprint: string }).fingerprint !== current) return new Refuse(409, "The settings changed since you looked.");
      return { changes: [], fingerprint: "fp-3", needs_restart: false };
    },
  });
  open();
  await ready(user);
  await user.click(screen.getByRole("button", { name: "Change" }));
  // The cursor goes to the first amount in the next frame; typing starts once it is there.
  await waitFor(() => expect(screen.getByLabelText("Ask me before anything over")).toHaveFocus());
  const day = screen.getByLabelText("Stop for the day at");
  await user.clear(day);
  await user.type(day, "5");
  await user.click(save());
  await waitFor(() => expect(calls.some((c) => c.route === "POST settings")).toBe(true));
  expect(calls.find((c) => c.route === "POST settings")?.body).toMatchObject({ fingerprint: "fp-2" });
  expect(screen.queryByText("The settings changed since you looked.")).toBeNull();
});

test("an amount typed with the dollar sign is the same amount as the number", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await ready(user);
  await user.click(screen.getByRole("button", { name: "Change" }));
  // The cursor goes to the first amount in the next frame; typing starts once it is there.
  await waitFor(() => expect(screen.getByLabelText("Ask me before anything over")).toHaveFocus());
  const day = screen.getByLabelText("Stop for the day at");
  await user.clear(day);
  await user.type(day, "$5.00");
  expect(screen.queryByRole("alert")).toBeNull();
  await user.click(save());
  await waitFor(() => expect(calls.some((c) => c.route === "POST settings")).toBe(true));
  expect(calls.find((c) => c.route === "POST settings")?.body).toEqual({ changes: { "ai.budgets.per_day_usd": 5 }, reset: [], fingerprint: "fp-1", by_setup: true });
});

// ---- saving ------------------------------------------------------------------------------------------------------------

test("Save adds the account with the model chosen, tests it, and lists one plain line per kind of work", async () => {
  const user = userEvent.setup();
  const calls = api({
    "POST ai/test": () => [
      { tier: "routine", account: "service-a", main: true, ok: true, detail: "answered" },
      { tier: "deep", account: "service-a", main: true, ok: true, detail: "answered" },
    ],
  });
  open();
  await ready(user);
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls)).toEqual({
    name: "service-a",
    label: "Service A account",
    adapter: "adapter-one",
    endpoint: "service-a",
    base_url: `${WEB}api.service-a.example.com/v1`,
    key: "secret-value",
    models: { everyday: "model-a" },
    allowed_data: ["open", "internal", "restricted"],
    use: { routine: "everyday", deep: "everyday" },
    fingerprint: "fp-1",
  });
  await waitFor(() => expect(calls.filter((c) => c.route === "POST ai/test")).toHaveLength(1));
  const results = (await screen.findAllByRole("listitem")).filter((r) => r.closest(".test-results"));
  expect(results.map((r) => r.textContent?.trim())).toEqual(["Everyday work: service-a — answered", "Harder work: service-a — answered"]);
  // The mark is a line icon beside the words, never a text glyph.
  expect(results.every((r) => r.querySelector("[data-icon='check']"))).toBe(true);
  expect(document.body.textContent ?? "").not.toMatch(/temperature|max output|stub|routine|deep|restart/i);
});

test("a key account starts the harder work (learning) on the stronger model the app suggests, and the same model for everything stays a choice", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/models": () => ({ models: MODELS, suggested: "model-a", suggested_harder: "model-b" }) });
  open();
  await ready(user);
  expect(checks(calls)[0].body).toMatchObject({ models: { everyday: "model-a", harder: "model-b" }, use: { routine: "everyday", deep: "harder" } });
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).models).toEqual({ everyday: "model-a", harder: "model-b" });
  expect(body(calls).use).toEqual({ routine: "everyday", deep: "harder" });
});

test("a key account whose app suggests one model for both starts with the same model for everything", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST ai/models": () => ({ models: MODELS, suggested: "model-a", suggested_harder: "model-a" }) });
  open();
  await ready(user);
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).models).toEqual({ everyday: "model-a" });
  expect(body(calls).use).toEqual({ routine: "everyday", deep: "everyday" });
});

const STRONGER_APP = (k: S["EndpointView"]) =>
  k.id === "app-b" ? { ...k, installed: true, model_examples: ["gamma", "omega"], model_roles: { gamma: "recommended", omega: "stronger" }, model_deep: "omega" } : k;

test("an app account sends both models and puts harder work on the stronger one by default", async () => {
  const user = userEvent.setup();
  const calls = api({ "GET ai/endpoints": () => KINDS.map(STRONGER_APP) });
  open();
  await pickElse(user, "App B");
  await screen.findByText("Works. The check passed.");
  expect(screen.getByLabelText("AI model for harder work (optional)")).toHaveValue("omega");
  expect(checks(calls)[0].body).toMatchObject({ models: { everyday: "gamma", harder: "omega" }, use: { routine: "everyday", deep: "harder" } });
  await user.click(screen.getByRole("radio", { name: /^No\b/ }));
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).models).toEqual({ everyday: "gamma", harder: "omega" });
  expect(body(calls).use).toEqual({ routine: "everyday", deep: "harder" });
});

test("an app account can still use the same model for everything", async () => {
  const user = userEvent.setup();
  const calls = api({ "GET ai/endpoints": () => KINDS.map(STRONGER_APP) });
  open();
  await pickElse(user, "App B");
  await screen.findByText("Works. The check passed.");
  await user.selectOptions(screen.getByLabelText("AI model for harder work (optional)"), "Same as the everyday model");
  await user.click(screen.getByRole("radio", { name: /^No\b/ }));
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).models).toEqual({ everyday: "gamma" });
  expect(body(calls).use).toEqual({ routine: "everyday", deep: "everyday" });
});

test("a test that fails after saving shows its reason with a word and a cross, and saving again tests again without adding twice", async () => {
  const user = userEvent.setup();
  let first = true;
  const calls = api({
    "POST ai/test": () => {
      const bad = first;
      first = false;
      return [{ tier: "routine", account: "service-a", main: true, ok: !bad, detail: bad ? "The key was refused." : "answered" }];
    },
  });
  open();
  await ready(user);
  await user.click(save());
  const line = await screen.findByText(/didn't answer/);
  expect(line).toHaveTextContent("Everyday work: service-a — didn't answer: The key was refused.");
  expect(line.querySelector("[data-icon='close']")).not.toBeNull();
  await user.click(save());
  await waitFor(() => expect(calls.filter((c) => c.route === "POST ai/test")).toHaveLength(2));
  expect(calls.filter((c) => c.route === "POST ai/accounts")).toHaveLength(1);
});

test("a refusal shows the server's words and keeps what was typed", async () => {
  const user = userEvent.setup();
  api({ "POST ai/accounts": () => new Refuse(409, "There is already an account called service-a.") });
  open();
  await ready(user);
  await user.click(save());
  expect(await screen.findByRole("alert")).toHaveTextContent("There is already an account called service-a.");
  expect(screen.getByLabelText("Access key")).toHaveValue("secret-value");
});

test("Save says what is missing until a service is chosen, and when one already works it only asks nothing", async () => {
  const user = userEvent.setup();
  api();
  open();
  await screen.findByRole("radio", { name: /Service A/ });
  expect(save()).toBeDisabled();
  expect(screen.getByText("Choose an AI service to go on.")).toBeInTheDocument();
  await pick(user, "Service A");
  expect(screen.getByText("Paste your key to go on.")).toBeInTheDocument();
  document.body.innerHTML = "";
  window.sessionStorage.clear(); // a fresh start: nothing typed before
  api();
  open({ done: true });
  await screen.findByRole("radio", { name: /Service A/ });
  expect(save()).toBeEnabled();
});

test("when the guide step was already done, the new account is added without taking the work over", async () => {
  const user = userEvent.setup();
  const calls = api();
  open({ done: true });
  await ready(user);
  expect(screen.queryByLabelText("Use it for my work")).toBeNull();
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).use).toBeUndefined();
});

test("after saving, the next suggested name looks at the accounts as they are now", async () => {
  const user = userEvent.setup();
  let existing: S["AiAccountView"][] = [];
  api({
    "GET ai/accounts": () => existing,
    "POST ai/accounts": () => {
      existing = [{ name: "service-a", label: "Service A account", kind: "service-a", adapter: "adapter-one", models: { everyday: "model-a" }, used_for: [], has_key: true, key_state: "saved", key_ending: false, spent_today_usd: 0, equivalent_today_usd: 0, accepted_unchecked: false }];
      return { changes: [], fingerprint: "fp-2", needs_restart: false };
    },
  });
  open();
  await ready(user);
  await user.click(save());
  // The account just made is listed by the name the person sees (never its id), with a way to fix or remove it.
  const row = (await screen.findByText("Service A account", { selector: "li[data-row] span[id$=title]" })).closest("li")!;
  expect(within(row).getByRole("button", { name: "More actions for Service A account" })).toBeInTheDocument();
});

test("the suggested name is the service's name, numbered when taken, and the id in the settings follows it", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET settings": () => ({
      fingerprint: "fp-1",
      items: [...SPENDING, { key: "ai.providers.service-a.adapter" }, { key: "ai.providers.service-a-2.adapter" }, { key: "ai.tiers.routine.use" }],
    }),
  });
  open();
  await ready(user);
  const advanced = screen.getByText("Advanced").closest("details")!;
  expect(within(advanced).getByLabelText("Account name", { selector: "input" })).toHaveValue("Service A account");
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).name).toBe("service-a-3");
  expect(body(calls).label).toBe("Service A account");
});

test("a name the person typed under Advanced makes its own id", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await ready(user);
  const name = within(screen.getByText("Advanced").closest("details")!).getByLabelText("Account name", { selector: "input" });
  await user.clear(name);
  await user.type(name, "My AI");
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).name).toBe("my-ai");
  expect(body(calls).label).toBe("My AI");
});

test("Advanced holds only the account's name: the address, the saved key and the rest are in Settings", async () => {
  const user = userEvent.setup();
  api();
  open();
  await ready(user);
  const advanced = screen.getByText("Advanced").closest("details")!;
  expect(advanced).not.toHaveAttribute("open");
  expect(within(advanced).queryByLabelText("Service address")).toBeNull();
  expect(within(advanced).queryByLabelText("Use a saved access key instead")).toBeNull();
  expect(save()).toBeEnabled();
  await user.clear(within(advanced).getByLabelText("Account name", { selector: "input" }));
  expect(save()).toBeDisabled();
});

// ---- something else: servers, programs and other services --------------------------------------------------------------

test("a server found on this computer is offered first, checked at once with no key, and asked about like any account", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET ai/local": () => [{ endpoint: "local-box", name: "A server on this computer", models: ["small-1", "small-2"] }],
  });
  open();
  await user.click(await screen.findByRole("radio", { name: /Something else/ }));
  await user.click(await screen.findByRole("button", { name: /^One on this computer/ }));
  expect(await screen.findByText("Found A server on this computer on this computer with 2 models.")).toBeInTheDocument();
  expect(document.querySelector('input[name^="ai-kind"][value="local-box"]')).toBeNull();
  const use = screen.getByRole("button", { name: "Use it" });
  expect(use).toHaveAttribute("aria-pressed", "false");
  await user.click(use);
  // The server chosen, step two shows it alone: the list of cards (and its Use it button) is gone.
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Use it" })).toBeNull();
  expect(screen.getByRole("button", { name: "Choose a different service" })).toBeInTheDocument();
  expect(modelsAsked(calls)).toHaveLength(0);
  expect(checks(calls)[0].body).toEqual({ endpoint: "local-box", models: { everyday: "small-1" }, use: { routine: "everyday", deep: "everyday" } });
  expect(screen.queryByLabelText("Access key")).toBeNull();
  await user.click(screen.getByRole("radio", { name: /^No\b/ }));
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls)).toEqual({
    name: "local-box",
    label: "A server on this computer account",
    adapter: "adapter-one",
    endpoint: "local-box",
    base_url: "http://localhost:1234/v1",
    models: { everyday: "small-1" },
    allowed_data: ["open"],
    work_data: "not_now",
    use: { routine: "everyday", deep: "everyday" },
    fingerprint: "fp-1",
  });
});

test("a server found with no models says so, never \"0 models\"", async () => {
  const user = userEvent.setup();
  api({ "GET ai/local": () => [{ endpoint: "local-box", name: "A server on this computer", models: [] }] });
  open();
  await user.click(await screen.findByRole("radio", { name: /Something else/ }));
  await user.click(await screen.findByRole("button", { name: /^One on this computer/ }));
  expect(await screen.findByText(/Found A server on this computer on this computer, but it has no models yet\./)).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent(/\b0 models?\b/);
});

test("a kind on this computer that isn't running says to start it and press Check, with no error before the first check", async () => {
  const user = userEvent.setup();
  let answer: unknown = { models: [], problem: "The service couldn't be reached. Check the address, or start it if it runs on this computer." };
  const calls = api({ "POST ai/models": () => answer, "GET ai/endpoints": () => KINDS.map((k) => (k.id === "local-box" ? { ...k, install_url: `${WEB}download.example.com/box` } : k)) });
  open();
  await pickElse(user, "A server on this computer");
  // Nothing is asked of the service, and nothing is red, until the person presses Check.
  expect(await screen.findByText("Start it on this computer first, then press Check.")).toBeInTheDocument();
  expect(modelsAsked(calls)).toHaveLength(0);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByText("Start it on this computer, then press Check to go on.")).toBeInTheDocument();
  expect(save()).toBeDisabled();
  expect(screen.getByRole("link", { name: /Open the download page/ })).toHaveAttribute("href", `${WEB}download.example.com/box`);
  await user.click(screen.getByRole("button", { name: "Check" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("couldn't be reached");
  // Once it runs, the same button finds it.
  answer = { models: [{ id: "small-1" }], problem: null, suggested: "small-1" };
  await user.click(screen.getByRole("button", { name: "Check" }));
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(modelsAsked(calls)[0].body).toEqual({ endpoint: "local-box" });
  expect(screen.queryByLabelText("Access key")).toBeNull();
});

test("another service asks for its address, checks it on Enter as the key box does, and takes an optional key (S-1805)", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await pickElse(user, "Another service");
  expect(save()).toBeDisabled();
  expect(screen.getByText("Enter the service's address to go on.")).toBeInTheDocument();
  // Enter in the address box checks the address at once, with the cursor still in the box, and never adds the account.
  await user.type(screen.getByLabelText("Service address"), "http://model-host:8080/v1{Enter}");
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(screen.getByLabelText("Service address")).toHaveFocus();
  expect(calls.some((c) => c.route === "POST ai/accounts")).toBe(false);
  expect(modelsAsked(calls)[0].body).toEqual({ endpoint: "other", base_url: "http://model-host:8080/v1" });
  await user.tab();
  expect(modelsAsked(calls)).toHaveLength(1);
  await user.click(screen.getByRole("radio", { name: /^No\b/ }));
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls)).toMatchObject({ name: "other", endpoint: "other", base_url: "http://model-host:8080/v1" });
  expect(body(calls).key).toBeUndefined();
});

test("an http address on the person's own network is used only once they accept it (S-1489)", async () => {
  const user = userEvent.setup();
  const plain = { models: [], problem: "Anyone on your network could read the key and what is sent.", problem_kind: "own_network" };
  const calls = api({ "POST ai/models": (sent) => ((sent as { accept_unencrypted?: boolean }).accept_unencrypted ? { models: [{ id: "small-1" }], problem: null, suggested: "small-1" } : plain) });
  open();
  await pickElse(user, "Another service");
  const field = screen.getByLabelText("Service address");
  await user.type(field, "http://model-host:8080/v1{Enter}");
  expect(await screen.findByText(plain.problem)).toBeInTheDocument();
  expect(save()).toBeDisabled();
  await user.click(screen.getByRole("checkbox", { name: "I trust everyone on this network, so use this address anyway" }));
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  await user.click(screen.getByRole("radio", { name: /^No\b/ }));
  await user.click(save());
  await waitFor(() => expect(body(calls)).toMatchObject({ base_url: "http://model-host:8080/v1", accept_unencrypted: true }));
});

test("a yes to one address on the network is never taken for another (S-1489)", async () => {
  const user = userEvent.setup();
  const plain = { models: [], problem: "Anyone on your network could read it.", problem_kind: "own_network" };
  const calls = api({ "POST ai/models": () => plain });
  open();
  await pickElse(user, "Another service");
  const field = screen.getByLabelText("Service address");
  await user.type(field, "http://one:1/v1{Enter}");
  await user.click(await screen.findByRole("checkbox", { name: /I trust everyone/ }));
  await waitFor(() => expect(modelsAsked(calls)).toHaveLength(2));
  await user.clear(field);
  expect(screen.queryByRole("checkbox", { name: /I trust everyone/ })).toBeNull();
  await user.type(field, "http://two:1/v1{Enter}");
  expect(await screen.findByRole("checkbox", { name: /I trust everyone/ })).not.toBeChecked();
  expect(modelsAsked(calls).map((c) => (c.body as { accept_unencrypted?: boolean }).accept_unencrypted ?? false)).toEqual([false, true, false]);
});

test("a reload keeps the service, its address and the key's reference, says so, and never keeps a pasted key", async () => {
  const user = userEvent.setup();
  api();
  const first = open();
  await pickElse(user, "Another service");
  await user.type(screen.getByLabelText("Service address"), "http://model-host:8080/v1");
  await user.type(screen.getByLabelText("Access key"), "secret-value");
  first.unmount();
  // The page is loaded again: the screen starts from the server and what this tab kept.
  api();
  open();
  expect(await screen.findByLabelText("Service address")).toHaveValue("http://model-host:8080/v1");
  expect(document.querySelector("[data-draft-restored]")).toHaveTextContent("Picked up where you left off");
  expect(screen.getByLabelText("Access key")).toHaveValue("");
  expect(JSON.stringify(window.sessionStorage)).not.toContain("secret-value");
});

test("a check says it costs a little even when it fails", async () => {
  const user = userEvent.setup();
  api({ "POST ai/account-check": () => ({ ok: false, reason: "refused", message: "The service refused the key.", identity: null, identity_unknown: null }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("secret-value");
  expect(await screen.findByText(/Each check uses a little of the service, even when it fails/)).toBeInTheDocument();
  expect(screen.getByText(/counts in today's AI spending/)).toBeInTheDocument();
});

test("a restored draft of an app names the app that was picked, beside Check, without opening any list", async () => {
  const user = userEvent.setup();
  api();
  const first = open();
  await pickElse(user, "App A");
  first.unmount();
  api();
  open();
  expect(await screen.findByText("App A: installed on this computer")).toBeInTheDocument();
  expect(document.querySelector("[data-draft-restored]")).toHaveTextContent("Picked up where you left off");
});

/** App B as it is once its program is on this computer: it needs a model named, and the recommended one is where it starts. */
const APP_B_HERE = () => KINDS.map((k) => (k.id === "app-b" ? { ...k, installed: true } : k));

test("a restored draft of a program has its models set and is checked as choosing it does, so it can be finished (S-2401)", async () => {
  const user = userEvent.setup();
  const before = api({ "GET ai/endpoints": APP_B_HERE });
  const first = open();
  await pickElse(user, "App B");
  await screen.findByText("Works. The check passed.");
  const chosen = checks(before)[0].body;
  expect(chosen).toMatchObject({ models: { everyday: "gamma" } });
  first.unmount();
  const calls = api({ "GET ai/endpoints": APP_B_HERE });
  open();
  // Nothing is pressed: the same check runs, on the model the form shows.
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(checks(calls)).toHaveLength(1);
  expect(checks(calls)[0].body).toEqual(chosen);
  expect(screen.getByLabelText("AI model")).toHaveValue("gamma");
  // Check, the answer and Save finish it.
  await user.click(screen.getByRole("button", { name: "Check" }));
  await waitFor(() => expect(checks(calls)).toHaveLength(2));
  await user.click(await screen.findByRole("radio", { name: /^Yes/ }));
  await waitFor(() => expect(save()).toBeEnabled());
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).models).toMatchObject({ everyday: "gamma" });
});

test("Check on a program checks the model the person picked, never another than the one shown (S-2401)", async () => {
  const user = userEvent.setup();
  const calls = api({ "GET ai/endpoints": APP_B_HERE });
  open();
  await pickElse(user, "App B");
  await screen.findByText("Works. The check passed.");
  await user.selectOptions(screen.getByLabelText("AI model"), "delta");
  await waitFor(() => expect(checks(calls)).toHaveLength(2));
  await user.click(screen.getByRole("button", { name: "Check" }));
  await waitFor(() => expect(checks(calls)).toHaveLength(3));
  expect(checks(calls)[2].body).toMatchObject({ models: { everyday: "delta" } });
  expect(screen.getByLabelText("AI model")).toHaveValue("delta");
});

test("a kind chosen under Something else is shown alone in step two, and going back leaves nothing chosen", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pickElse(user, "Another service");
  expect(screen.getByRole("heading", { level: 3, name: "Another service" })).toBeInTheDocument();
  expect(screen.queryByRole("radio", { name: /Something else/ })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Choose a different service" }));
  expect(await screen.findByRole("radio", { name: /Something else/ })).not.toBeChecked();
  expect(screen.queryByRole("heading", { level: 3, name: "Another service" })).toBeNull();
});

test("a program started by a command asks for it and how it is fed, checks it with the command, and sends its own adapter", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await pickElse(user, "A command-line program");
  expect(screen.queryByLabelText("Service address")).toBeNull();
  expect(screen.queryByLabelText("Access key")).toBeNull();
  expect(screen.getByRole("radio", { name: "Directly to the app" })).toBeChecked();
  expect(screen.getByRole("radio", { name: "Directly from the app" })).toBeChecked();
  await user.type(screen.getByLabelText("How to start the AI app"), "runner --locked  --model {{model}");
  await user.click(screen.getByRole("radio", { name: "As a file" }));
  await user.click(screen.getByRole("radio", { name: "As a file in a folder" }));
  await user.type(screen.getByLabelText("AI model name"), "std");
  await user.tab();
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(checks(calls)[0].body).toEqual({
    endpoint: "runner",
    models: { everyday: "std" },
    use: { routine: "everyday", deep: "everyday" },
    agent: { command: ["runner", "--locked", "--model", "{model}"], packet_via: "file", output_via: "outbox" },
  });
  await user.click(screen.getByRole("radio", { name: /^No\b/ }));
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls)).toEqual({
    name: "runner",
    label: "A command-line program account",
    adapter: "adapter-two",
    endpoint: "runner",
    models: { everyday: "std" },
    allowed_data: ["open"],
    work_data: "not_now",
    agent: { command: ["runner", "--locked", "--model", "{model}"], packet_via: "file", output_via: "outbox" },
    use: { routine: "everyday", deep: "everyday" },
    fingerprint: "fp-1",
  });
  expect(modelsAsked(calls)).toHaveLength(0);
});

test("an app that isn't on this computer or can't be asked for a key sends a reference, never a key", async () => {
  const user = userEvent.setup();
  const calls = api();
  open({ local: false });
  await pick(user, "Service A");
  expect(screen.queryByLabelText("Access key")).toBeNull();
  expect(screen.queryByRole("button", { name: "Show" })).toBeNull();
  const where = screen.getByLabelText("Where the access key is kept");
  expect(screen.getByText("Say where the key is kept")).toBeInTheDocument();
  expect(save()).toBeDisabled();
  await user.type(where, "MODEL_KEY");
  await user.tab();
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(modelsAsked(calls)[0].body).toEqual({ endpoint: "service-a", key_ref: "env:MODEL_KEY" });
  await user.click(screen.getByRole("radio", { name: /^No\b/ }));
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).key_ref).toBe("env:MODEL_KEY");
  expect(body(calls).key).toBeUndefined();
});

// ---- apps the person is signed in to -----------------------------------------------------------------------------------

test("an installed app asks for no key and no command, is checked at once, and says it is installed", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await pickElse(user, "App A");
  expect(screen.queryByLabelText("Access key")).toBeNull();
  expect(screen.queryByLabelText("How to start the AI app")).toBeNull();
  expect(screen.getByText("App A: installed on this computer")).toBeInTheDocument();
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  // An app left to choose its own model is checked on its own first one.
  expect(checks(calls)[0].body).toEqual({ endpoint: "app-a", models: { default: "default" }, use: {} });
});

test("an app left to choose its own model is added with no models and works through its first one", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await pickElse(user, "App A");
  const model = screen.getByLabelText("AI model");
  expect(within(await snapshotOf(model)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Let the app choose", "Recommended: alpha", "Stronger: beta", "Another AI model"]);
  expect(model).toHaveValue("");
  await screen.findByText("Works. The check passed.");
  await user.click(screen.getByRole("radio", { name: /^No\b/ }));
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls)).toEqual({
    name: "app-a",
    label: "App A account",
    adapter: "adapter-two",
    endpoint: "app-a",
    models: {},
    allowed_data: ["open"],
    work_data: "not_now",
    use_for: ["routine", "deep"],
    fingerprint: "fp-1",
  });
  expect(modelsAsked(calls)).toHaveLength(0);
});

test("an app that picks its own model and names no examples asks for no model", async () => {
  const user = userEvent.setup();
  api({ "GET ai/endpoints": () => KINDS.map((k) => (k.id === "app-a" ? { ...k, model_examples: [] } : k)) });
  open();
  await pickElse(user, "App A");
  expect(screen.queryByLabelText("AI model")).toBeNull();
  expect(screen.getByText("Change the model in that app's settings.")).toBeInTheDocument();
});

/** The page's text with the model list taken out: the one place a model's own name is shown. */
const textOutsideTheModelList = () => {
  const copy = document.body.cloneNode(true) as HTMLElement;
  copy.querySelector("#ai-model")?.remove();
  return copy.textContent ?? "";
};

test("an app's example models are offered as Recommended, Stronger and Faster, each with its own name, and the name shows nowhere else", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pickElse(user, "App A");
  const model = screen.getByLabelText("AI model");
  expect(within(await snapshotOf(model)).getAllByRole("option").map((o) => o.textContent)).toEqual([
    "Let the app choose",
    "Recommended: alpha",
    "Stronger: beta",
    "Another AI model",
  ]);
  await user.selectOptions(model, "beta");
  expect(screen.queryByText(/The app calls this one/)).toBeNull();
  expect(model).not.toHaveAccessibleDescription(/beta/);
  expect(textOutsideTheModelList()).not.toMatch(/alpha|beta/);
  await user.selectOptions(model, "alpha");
  expect(textOutsideTheModelList()).not.toMatch(/alpha|beta/);
});

test("two examples with the same purpose are told apart by their names, never numbered", async () => {
  const user = userEvent.setup();
  api({
    "GET ai/endpoints": () =>
      KINDS.map((k) =>
        k.id === "app-a"
          ? { ...k, model_examples: ["alpha", "beta", "gamma", "delta"], model_roles: { alpha: "recommended", beta: "stronger", gamma: "stronger", delta: "faster" }, model_labels: { alpha: "Alpha", beta: "Beta", gamma: "Gamma", delta: "Delta" } }
          : k,
      ),
  });
  open();
  await pickElse(user, "App A");
  const labels = within(await snapshotOf(screen.getByLabelText("AI model"))).getAllByRole("option").map((o) => o.textContent ?? "");
  // The choices read as the models' own display names, and none reads the same as another.
  expect(labels).toEqual(["Let the app choose", "Recommended: Alpha", "Stronger: Beta", "Stronger: Gamma", "Faster: Delta", "Another AI model"]);
  expect(new Set(labels).size).toBe(labels.length);
  for (const label of labels) expect(label).not.toMatch(/\d/);
});

test("an example the catalog gives no role is offered by its name, never by a number", async () => {
  const user = userEvent.setup();
  api({ "GET ai/endpoints": () => KINDS.map((k) => (k.id === "app-b" ? { ...k, model_examples: ["delta", "gamma", "omega"] } : k)) });
  open();
  await pickElse(user, "App B");
  const model = screen.getByLabelText("AI model");
  expect(within(await snapshotOf(model)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Recommended: gamma", "Faster: delta", "omega", "Another AI model"]);
  expect(model).toHaveValue("gamma");
});

test("an app's example models can be chosen, checked again, and another model can be typed", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await pickElse(user, "App A");
  await screen.findByText("Works. The check passed.");
  await user.selectOptions(screen.getByLabelText("AI model"), "beta");
  await waitFor(() => expect(checks(calls)).toHaveLength(2));
  expect(checks(calls)[1].body).toMatchObject({ models: { everyday: "beta" } });
  await user.click(screen.getByRole("radio", { name: /^No\b/ }));
  await user.click(save());
  await waitFor(() => expect(body(calls)).toBeDefined());
  expect(body(calls).models).toEqual({ everyday: "beta" });
  expect(body(calls).agent).toBeUndefined();
});

test("choosing another model asks for its name, and Save waits for it", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pickElse(user, "App A");
  await screen.findByText("Works. The check passed.");
  await user.selectOptions(screen.getByLabelText("AI model"), "Another AI model");
  await user.type(screen.getByLabelText("AI model name"), "typed-model");
  await user.tab();
  await screen.findByText("Works. The check passed.");
  await user.click(screen.getByRole("radio", { name: /^No\b/ }));
  expect(save()).toBeEnabled();
});

test("an app whose model must be named starts on its recommended example, whatever order the catalog lists them in", async () => {
  const user = userEvent.setup();
  const calls = api();
  open();
  await pickElse(user, "App B");
  const model = screen.getByLabelText("AI model");
  expect(within(await snapshotOf(model)).getAllByRole("option").map((o) => o.textContent)).toEqual(["Recommended: gamma", "Faster: delta", "Another AI model"]);
  expect(model).toHaveValue("gamma");
  expect(checks(calls)).toHaveLength(0); // not installed yet: nothing to check
});

test("an app that is not found says what to do, and Check looks again and then checks it", async () => {
  const user = userEvent.setup();
  let installed = false;
  const calls = api({ "GET ai/endpoints": () => KINDS.map((k) => (k.id === "app-b" ? { ...k, installed } : k)) });
  open();
  await pickElse(user, "App B");
  expect(screen.getByText("App B isn't on this computer yet. Install it and sign in to it, then choose Check.")).toBeInTheDocument();
  expect(save()).toBeDisabled();
  installed = true;
  await user.click(screen.getByRole("button", { name: "Check" }));
  expect(await screen.findByText("App B: installed on this computer")).toBeInTheDocument();
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  // Check asks for the look to be made again; the first read used the look made when the app started.
  expect(calls.filter((c) => c.route === "GET ai/endpoints")).toHaveLength(1);
  expect(calls.filter((c) => c.route === "GET ai/endpoints?recheck=true")).toHaveLength(1);
  expect(checks(calls)[0].body).toMatchObject({ endpoint: "app-b", models: { everyday: "gamma" } });
});

test("when it can't be told whether a program is installed, nothing is claimed", async () => {
  const user = userEvent.setup();
  api({ "GET ai/endpoints": () => KINDS.map((k) => (k.id === "app-b" ? { ...k, installed: null } : k)) });
  open();
  await pickElse(user, "App B");
  expect(screen.queryByText(/^Installed on this computer/)).toBeNull();
  expect(screen.queryByText(/isn't on this computer yet/)).toBeNull();
  expect(screen.queryByRole("button", { name: "Check" })).toBeNull();
});

test("after saving an app, a sign-in failure shows the hint from its test", async () => {
  const user = userEvent.setup();
  api({
    "POST ai/test": () => [{ tier: "routine", account: "app-a", main: true, ok: false, detail: "Sign in once in a terminal." }],
  });
  open();
  await pickElse(user, "App A");
  await screen.findByText("Works. The check passed.");
  await user.click(screen.getByRole("radio", { name: /^No\b/ }));
  await user.click(save());
  const line = await screen.findByText(/didn't answer/);
  expect(line).toHaveTextContent("Everyday work: app-a — didn't answer: Sign in once in a terminal.");
  expect(line.querySelector("[data-icon='close']")).not.toBeNull();
});

test("an account whose sign-in the app can read is asked about by that sign-in", async () => {
  const user = userEvent.setup();
  api({ "POST ai/account-check": () => ({ ...WORKS, identity: "pat@example.com", identity_unknown: null }) });
  open();
  await pickElse(user, "App A");
  expect(await screen.findByRole("group", { name: "Can Helper's AI service read your private mail, notes and calendar? It needs to, to find what you promised." })).toBeInTheDocument();
  expect(screen.getByText("Chosen: App A, signed in as pat@example.com.")).toBeInTheDocument();
});

test("a model the service retired is described by its work, offered its replacement with one button, and leaves the list", async () => {
  const user = userEvent.setup();
  let asked = 0;
  const calls = api({
    "POST ai/account-check": (b) => {
      asked += 1;
      const first = (b as S["AiAccountCheck"]).models.everyday;
      return first === "model-a"
        ? { ok: false, reason: "model_retired", message: "The model this account was using for everyday work is no longer offered by this service", model: "model-a", next_model: "model-b" }
        : WORKS;
    },
  });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("a-key");
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("The model this account was using for everyday work is no longer offered by this service");
  // The line and its button say the work, never the model's name.
  expect(alert).not.toHaveTextContent(/model-[ab]/);
  await user.click(screen.getByRole("button", { name: "Use the next available model instead" }));
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(asked).toBe(2);
  expect((checks(calls)[1].body as S["AiAccountCheck"]).models.everyday).toBe("model-b");
  expect(screen.queryByRole("option", { name: /model-a/ })).toBeNull();
});

// ---- no model's name on screen --------------------------------------------------------------------------------------

/** What a person can read: the text of the page without what a closed "more" line holds (its summary stays). */
function visibleText(root: HTMLElement): string {
  let out = "";
  const walk = (node: Node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      out += `${node.textContent} `;
      return;
    }
    if (!(node instanceof HTMLElement)) return;
    // An app's model list is the one place setup names its models ("Stronger: <name>"); nowhere else does a model show.
    if (node.id === "ai-model") return;
    if (node instanceof HTMLDetailsElement && !node.open) {
      for (const child of Array.from(node.children)) if (child.tagName === "SUMMARY") walk(child);
      return;
    }
    node.childNodes.forEach(walk);
  };
  walk(root);
  return out;
}

/** Every model name the fixtures give: what the services list and the examples a program accepts. */
const MODEL_NAMES = [...MODELS.map((m) => m.id), ...KINDS.flatMap((k) => k.model_examples ?? [])];

const ACCOUNT_ROW = {
  name: "service-a",
  label: "",
  kind: "service-a",
  adapter: "adapter-one",
  models: { everyday: "model-a", harder: "model-b" },
  used_for: ["routine", "deep"],
  backup_for: [],
  has_key: true,
  key_state: "saved",
  key_ending: false,
  spent_today_usd: 0, equivalent_today_usd: 0,
} as unknown as S["AiAccountView"];

test("no model's name is on the setup step for any service, once it is chosen and checked", async () => {
  for (const kind of KINDS) {
    const user = userEvent.setup();
    api({ "GET ai/accounts": () => [], "GET ai/local": () => [] });
    window.sessionStorage.clear(); // a fresh start: nothing chosen before
    const { unmount } = open();
    if (kind.id === "service-a" || kind.id === "service-b") await pick(user, kind.name);
    else await pickElse(user, kind.name);
    if (kind.needs_key) {
      await user.click(await screen.findByLabelText("Access key"));
      await user.paste("secret-value");
      await screen.findByText("Works. The check passed.");
    } else if (kind.local) {
      await user.click(await screen.findByRole("button", { name: "Check" }));
    }
    await screen.findByRole("heading", { level: 3, name: kind.name });
    const text = visibleText(document.body);
    for (const name of MODEL_NAMES) expect(text, `${kind.name} shows ${name}`).not.toContain(name);
    unmount();
  }
}, 90000);

test("no model's name is on the account rows, nor in the line that offers to change the models", async () => {
  api({ "GET ai/accounts": () => [ACCOUNT_ROW] });
  open();
  await screen.findByRole("heading", { name: /AI accounts/ });
  const text = visibleText(document.body);
  for (const name of MODEL_NAMES) expect(text).not.toContain(name);
});

// ---- the key's four states, to the 4.6 mockups: empty, checking, accepted, rejected ----

test("the key box is empty at first, with no line under it and nothing marked", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pick(user, "Service A");
  const box = screen.getByLabelText("Access key");
  expect(box).toHaveValue("");
  expect(box).not.toHaveAttribute("aria-invalid");
  expect(document.querySelector("[data-key-state]")).toBeNull();
});

test("while the key is checked a spinner and a word say so, and the box is not marked yet", async () => {
  const user = userEvent.setup();
  api({ "POST ai/account-check": () => new Promise(() => undefined) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("a-key");
  const line = await waitFor(() => {
    const found = document.querySelector<HTMLElement>('[data-key-state="checking"]');
    expect(found).not.toBeNull();
    return found!;
  });
  expect(line).toHaveTextContent("Checking it with a small request…");
  expect(line.querySelector(".key-spinner")).toHaveAttribute("aria-hidden", "true");
  expect(screen.getByLabelText("Access key")).toHaveAttribute("data-key-field-state", "checking");
});

test("an accepted key shows a check, the account's own label and Works, and a rejected one a mark and the reason the check gave", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pasted(user);
  const accepted = document.querySelector<HTMLElement>('[data-key-state="accepted"]')!;
  expect(within(accepted).getByText("Service A")).toHaveClass("key-label");
  expect(within(accepted).getByText("Works. The check passed.")).toBeInTheDocument();
  expect(accepted.querySelector("svg")).not.toBeNull();
  expect(screen.getByLabelText("Access key")).toHaveAttribute("data-key-field-state", "works");
});

test("a rejected key is marked with an icon and says the reason the check gave, in plain words, with the box marked invalid", async () => {
  const user = userEvent.setup();
  const message = "Service A didn't accept this key. Check it was copied whole, or make a new one.";
  api({ "POST ai/account-check": () => ({ ok: false, reason: "key_refused", message }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("a-key");
  const rejected = await waitFor(() => {
    const found = document.querySelector<HTMLElement>('[data-key-state="rejected"]');
    expect(found).not.toBeNull();
    return found!;
  });
  expect(rejected).toHaveAttribute("role", "alert");
  expect(rejected).toHaveTextContent(message);
  expect(rejected.querySelector("svg")).not.toBeNull();
  expect(screen.getByLabelText("Access key")).toHaveAttribute("aria-invalid", "true");
});

test("a failed check keeps what was typed, says the service's reason and offers Check again, which passes on the retry (S-0918)", async () => {
  const user = userEvent.setup();
  const message = "Service A didn't accept this key. Check it was copied whole, or make a new one.";
  let asked = 0;
  api({ "POST ai/account-check": () => (++asked === 1 ? { ok: false, reason: "failed", message } : { ok: true, reason: "ok", message: "", models: [] }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("a-key");
  const rejected = await waitFor(() => {
    const found = document.querySelector<HTMLElement>('[data-key-state="rejected"]');
    expect(found).not.toBeNull();
    return found!;
  });
  expect(rejected).toHaveTextContent(message);
  expect(screen.getByLabelText("Access key")).toHaveValue("a-key");
  expect(screen.queryByText("Works. The check passed.")).toBeNull();
  await user.click(within(rejected).getByRole("button", { name: "Check again" }));
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(asked).toBe(2);
});

test("every Open link on the step is one style: a quiet small link with the page's domain said for a screen reader", async () => {
  const user = userEvent.setup();
  api();
  open();
  await pick(user, "Service A");
  const links = screen.getAllByRole("link", { name: /^Open the / });
  expect(links.length).toBeGreaterThan(0);
  for (const link of links) {
    expect(link).toHaveAttribute("data-variant", "quiet");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  }
});

// ---- the step leads with the accounts once there is one ----

const SECOND_ROW = { ...ACCOUNT_ROW, name: "service-b", kind: "service-b", label: "Backup service", used_for: [], backup_for: ["routine", "deep"] } as unknown as S["AiAccountView"];
const THIRD_ROW = { ...ACCOUNT_ROW, name: "other", kind: "other", label: "", used_for: [], backup_for: [] } as unknown as S["AiAccountView"];

test("with no account the three provider cards lead and no account list or add button is on the step", async () => {
  api({ "GET ai/accounts": () => [] });
  open();
  expect(await screen.findByRole("group", { name: /Which AI should/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Add another AI account" })).toBeNull();
  expect(document.querySelector("[data-ai-accounts-lead]")).toBeNull();
});

const leadsWith = async (n: number) => {
  const rows = [ACCOUNT_ROW, SECOND_ROW, THIRD_ROW].slice(0, n);
  api({ "GET ai/accounts": () => rows });
  open({ done: true });
  await screen.findByRole("heading", { name: /AI accounts/ });
  const lead = document.querySelector("[data-ai-accounts-lead]") as HTMLElement;
  expect(lead).not.toBeNull();
  expect(screen.queryByRole("group", { name: /Which AI should/ })).toBeNull();
  expect(screen.queryByRole("radio")).toBeNull();
  expect(lead.querySelectorAll("li[data-row]")).toHaveLength(n);
  const add = screen.getByRole("button", { name: "Add another AI account" });
  const order = [lead.querySelector("ul")!, add, lead.querySelector("[data-spend-line]")].filter(Boolean) as Element[];
  expect(order).toHaveLength(3);
  for (let i = 1; i < order.length; i += 1) expect(order[i - 1].compareDocumentPosition(order[i]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // Each row says in plain words what it does for the assistant and whether it works, with none of the internal words.
  const text = visibleText(lead);
  for (const word of [/Does the work/, /Another service/, /everyday and harder work/, /Checked for every kind of work/]) expect(text).not.toMatch(word);
  expect(text).toMatch(/Does all of your assistant's work/);
  if (n > 1) expect(text).toMatch(/Takes over if the account doing the work can't answer/);
};

test("with one account the accounts lead, one row, then Add another AI account, then the spending limits, and no provider card", () => leadsWith(1));
test("with three accounts the accounts lead, one row each, then Add another AI account, then the spending limits, and no provider card", () => leadsWith(3));

test("Add another AI account opens the provider choice in a panel and closes back to the accounts", async () => {
  const user = userEvent.setup();
  api({ "GET ai/accounts": () => [ACCOUNT_ROW] });
  open({ done: true });
  await user.click(await screen.findByRole("button", { name: "Add another AI account" }));
  const panel = await screen.findByRole("dialog", { name: "Add an account" });
  expect(within(panel).getAllByRole("radio").length).toBeGreaterThan(0);
  await user.click(within(panel).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add an account" })).toBeNull());
  expect(screen.getByRole("button", { name: "Add another AI account" })).toBeInTheDocument();
});

test("an account the person addressed themselves is never called by the menu's own name", async () => {
  api({ "GET ai/accounts": () => [THIRD_ROW] });
  open({ done: true });
  await screen.findByRole("heading", { name: /AI accounts/ });
  expect(visibleText(document.body)).toContain("Your own AI service");
  expect(visibleText(document.body)).not.toContain("Another service account");
});

// ---- an agent program older than the tested versions ---------------------------------------------------------------------

const OLDER = "Service A 1.0.1 is older than the tested 1.0.5: update it with the package manager's upgrade, or its own update for a native install.";

test("a check that works on an older program passes and shows the advice line under it", async () => {
  const user = userEvent.setup();
  api({ "POST ai/account-check": () => ({ ...WORKS, program_note: OLDER }) });
  open();
  await pasted(user);
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(document.querySelector("[data-program-note]")).toHaveTextContent(OLDER);
});

test("a check on a tested program shows no advice line", async () => {
  const user = userEvent.setup();
  api({ "POST ai/account-check": () => ({ ...WORKS, program_note: null }) });
  open();
  await pasted(user);
  expect(await screen.findByText("Works. The check passed.")).toBeInTheDocument();
  expect(document.querySelector("[data-program-note]")).toBeNull();
});

test("the setup test lists the advice beside the account's line, and the line still passes", async () => {
  const user = userEvent.setup();
  api({ "POST ai/test": () => [{ tier: "routine", account: "service-a", main: true, ok: true, detail: "answered", program_note: OLDER }] });
  open();
  await ready(user);
  await user.click(save());
  const note = await waitFor(() => {
    const el = document.querySelector(".test-results [data-program-note]");
    expect(el).not.toBeNull();
    return el!;
  });
  expect(note).toHaveTextContent(OLDER);
  expect(note.closest("li")).toHaveClass("result-ok");
});

test("a service that can't be reached says so and does not mark the key box as the fault", async () => {
  const user = userEvent.setup();
  const message = "Couldn't reach the service. Check your internet connection and try again.";
  api({ "POST ai/account-check": () => ({ ok: false, reason: "unreachable", message }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("a-key");
  const note = await waitFor(() => {
    const found = document.querySelector<HTMLElement>('[data-key-state="rejected"]');
    expect(found).not.toBeNull();
    return found!;
  });
  expect(note).toHaveTextContent(message);
  expect(screen.getByLabelText("Access key")).not.toHaveAttribute("aria-invalid");
});


test("choosing a service leaves only that service's fields, with a way back to the list (S-1333)", async () => {
  const user = userEvent.setup();
  api({});
  open();
  await pick(user, "Service A");
  expect(await screen.findByLabelText("Access key")).toBeInTheDocument();
  // Step two: the list of services is gone, and so is every other service's card.
  expect(screen.queryByRole("radio", { name: /Service B/ })).toBeNull();
  expect(screen.getByRole("heading", { level: 3, name: "Service A" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Choose a different service" }));
  expect(await screen.findByRole("radio", { name: /Service B/ })).toBeInTheDocument();
  expect(screen.queryByLabelText("Access key")).toBeNull();
  expect(screen.queryByRole("button", { name: "Choose a different service" })).toBeNull();
});

test("the cost of a check that is under a cent is said as less than a cent, never as a fraction of one (S-3108)", async () => {
  const user = userEvent.setup();
  api({ "GET ai/check-size": () => ({ input_tokens: 400, output_tokens: 60 }) });
  open();
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("pasted-key");
  await screen.findByText("Works. The check passed.");
  // The suggested model costs $3 a million in and $15 out: 400 in and 60 out is $0.0021.
  const line = await waitFor(() => {
    const p = document.querySelector("[data-check-cost]");
    expect(p).toHaveTextContent(/Each check costs less than a cent, even when it fails\./);
    return p as HTMLElement;
  });
  expect(line).not.toHaveTextContent(/\$|about/);
});

test("where Continue saves the account the lines under the key and the check name Continue; the drawer's name its own button (S-3108)", async () => {
  const user = userEvent.setup();
  api({ "GET ai/check-size": () => ({ input_tokens: 400, output_tokens: 60 }) });
  const step = renderApp(
    <ContinueSlotProvider value={() => undefined}>
      <WelcomeAi local done={false} />
    </ContinueSlotProvider>,
  );
  await pick(user, "Service A");
  await user.click(screen.getByLabelText("Access key"));
  await user.paste("pasted-key");
  await screen.findByText("Works. The check passed.");
  expect(document.querySelector("[data-check-cost]")).toHaveTextContent("Nothing is saved until you press Continue.");
  expect(document.getElementById("ai-key-hint")).toHaveTextContent(/^Saved when you press Continue/);
  expect(document.body).not.toHaveTextContent(/add(ing)? the account/);
  step.unmount();
  window.sessionStorage.clear();
  open();
  await pick(user, "Service A");
  expect(document.getElementById("ai-key-hint")).toHaveTextContent("If you reload this page before adding the account, paste the key again.");
  expect(document.body).not.toHaveTextContent("press Continue");
});
