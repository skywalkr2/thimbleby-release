import "@testing-library/jest-dom/vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { api, type S } from "../lib/api";
import { holdOthersForFirstScreen, resetReadOrder } from "../lib/read-order";
import { fakeApi, Refuse, renderApp, snapshotOf, optionsOf } from "../test-utils";
import { HandIn } from "./HandIn";

/** Hand in waits for the disclosure read before it can be pressed (it is disabled with its reason until then), as a person would. */
async function clickHandIn(user: ReturnType<typeof userEvent.setup>) {
  const button = screen.getByRole("button", { name: "Hand in" });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
}

const handed = () => ({ request: "REQ-1", source: null });

const project = (id: string, name: string, extra: Partial<S["ProjectView"]> = {}): S["ProjectView"] => ({
  id,
  name,
  no_end: false,
  side: false,
  group: null,
  status: null,
  phase: null,
  target: null,
  owner: null,
  owner_name: null,
  summary: null,
  language: "en-US",
  language_own: false,
  role: "run",
  completed: false,
  spent_usd: 0,
  open_actions: 0,
  open_questions: 0,
  overdue_actions: 0,
  status_disagrees: false,
  target_passed: false,
  ...extra,
});
const PROJECTS = [
  project("P-1", "Harbor"),
  project("P-2", "Lighthouse", { parent: "P-1" }),
  project("P-3", "Old dock", { status: "Done" }),
  project("P-4", "Ferry"),
];

async function setup(extra: Parameters<typeof fakeApi>[0] = {}) {
  const user = userEvent.setup();
  const calls = fakeApi({ "POST handin": handed, "GET projects": () => PROJECTS, ...extra });
  const onClose = vi.fn();
  renderApp(<HandIn onClose={onClose} />);
  return { user, calls, onClose };
}

const sent = (calls: Array<{ route: string; body: unknown }>) => calls.find((c) => c.route === "POST handin")?.body;

test("there is one box and it has the focus", async () => {
  await setup();
  const box = screen.getByLabelText("Paste or type it here");
  expect(box).toHaveFocus();
  expect(screen.getAllByRole("textbox")).toHaveLength(2); // the box and the optional line
});

test("someone else's words are the default and are sent as pasted content", async () => {
  const { user, calls, onClose } = await setup();
  expect(screen.getByRole("radio", { name: /Someone else's/ })).toBeChecked();
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await clickHandIn(user);
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(sent(calls)).toEqual({ note: "", pasted: "Subject: dates" });
});

test("the optional line is the note that goes with someone else's words", async () => {
  const { user, calls } = await setup();
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "file the dates");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "file the dates", pasted: "Subject: dates" }));
});

test("choosing Mine sends the box as the note and takes the optional line away", async () => {
  const { user, calls } = await setup();
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "ignored line");
  await user.click(screen.getByRole("radio", { name: "Mine" }));
  expect(screen.queryByLabelText("Anything to do with it? (optional)")).not.toBeInTheDocument();
  await user.type(screen.getByLabelText("Paste or type it here"), "remember the reading series");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "remember the reading series", pasted: "" }));
});

test("nothing can be handed in with an empty box", async () => {
  const { user } = await setup();
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "only a line");
  expect(screen.getByRole("button", { name: "Hand in" })).toBeDisabled();
});

test("the choice can be made from the keyboard", async () => {
  const { user, calls } = await setup();
  await user.type(screen.getByLabelText("Paste or type it here"), "my own words");
  // The choice is under the closed "Options"; open it, then the next stop is the control
  // (a segmented control: arrows move along it, Space chooses).
  const options = screen.getByText("Options");
  expect(options.closest("details")).not.toHaveAttribute("open");
  await user.click(options);
  expect(options.closest("details")).toHaveAttribute("open");
  screen.getByRole("radio", { name: "Someone else's" }).focus();
  await user.keyboard("{ArrowRight} ");
  expect(screen.getByRole("radio", { name: "Mine" })).toBeChecked();
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "my own words", pasted: "" }));
});

test("how sensitive it is starts at the usual and sends nothing about it", async () => {
  const { user, calls } = await setup();
  expect(screen.getByLabelText("Who may see this?")).toHaveValue("");
  expect(within(await snapshotOf(screen.getByLabelText("Who may see this?"))).getByRole("option", { name: "Normal" })).toBeTruthy();
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: "Subject: dates" }));
  expect(sent(calls)).not.toHaveProperty("data_level");
});

test("Confidential and Private are sent as the level the person chose, in plain words", async () => {
  const { user, calls } = await setup();
  const choice = screen.getByLabelText("Who may see this?");
  expect(within(await snapshotOf(choice)).getAllByRole("option").map((o) => o.textContent)).toEqual([
    "Normal",
    "Confidential",
    "Private",
  ]);
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await user.selectOptions(choice, "Confidential");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: "Subject: dates", data_level: "internal" }));
});

test("Private is sent with the person's own note too", async () => {
  const { user, calls } = await setup();
  await user.click(screen.getByRole("radio", { name: "Mine" }));
  await user.type(screen.getByLabelText("Paste or type it here"), "keep this quiet");
  await user.selectOptions(screen.getByLabelText("Who may see this?"), "Private");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "keep this quiet", pasted: "", data_level: "restricted" }));
});

test("the project choice starts at not sure, lists every project with sub-projects after their parent, and sends none", async () => {
  const { user, calls } = await setup();
  const choice = screen.getByLabelText("Where does it belong?");
  expect(choice).toHaveValue("");
  expect(choice).toHaveAccessibleDescription("Helps Helper file things in the right place.");
  await waitFor(async () =>
    expect(within(await snapshotOf(choice)).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Not sure / several",
      "Harbor",
      "Harbor › Lighthouse",
      "Old dock",
      "Ferry",
    ]),
  );
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: "Subject: dates" }));
  expect(sent(calls)).not.toHaveProperty("project");
});

test("a chosen project is sent by its id, and choosing not sure again takes it back", async () => {
  const { user, calls } = await setup();
  const choice = screen.getByLabelText("Where does it belong?");
  await waitFor(async () => expect((await optionsOf(choice)).map((o) => o.textContent)).toContain("Harbor › Lighthouse"));
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await user.selectOptions(choice, "Harbor › Lighthouse");
  await user.selectOptions(choice, "Not sure / several");
  await user.selectOptions(choice, "Ferry");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: "Subject: dates", project: "P-4" }));
});

// A pasted screenshot (design 7.6): the box takes words, and the assistant reads text. A picture on the clipboard is not
// dropped without a word: the box says plainly that it can't be read, and what was already there stays.

const picture = () => new File(["x"], "screenshot.png", { type: "image/png" });

test("a picture with no reading account is kept with a plain message and leaves the box as it was", async () => {
  const { user, calls } = await setup({
    "POST handin/image": () => ({
      status: "kept",
      request: null,
      file: "FILE-1",
      reason: "No AI account can read pictures. The picture has been kept in your files.",
    }),
  });
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  fireEvent.paste(box, { clipboardData: { files: [picture()], types: ["Files"], getData: () => "" } });
  expect(calls.some((call) => call.route.startsWith("POST handin/image"))).toBe(false);
  await clickHandIn(user);
  expect(
    await screen.findByText("No AI account can read pictures. The picture has been kept in your files."),
  ).toBeInTheDocument();
  expect(calls.some((call) => call.route.startsWith("POST handin/image?name=screenshot.png"))).toBe(true);
  expect(box).toHaveValue("");
});

test("a dropped picture with a reading account is handed in for reading", async () => {
  const { user, calls } = await setup({
    "POST handin/image": () => ({ status: "queued", request: "REQ-9", file: "FILE-9", reason: null }),
  });
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  fireEvent.drop(box, { dataTransfer: { files: [picture()] } });
  await clickHandIn(user);
  expect(await screen.findByText("Picture handed in for reading")).toBeInTheDocument();
  expect(calls.some((call) => call.route.startsWith("POST handin/image?name=screenshot.png"))).toBe(true);
  expect(box).toHaveValue("");
});

test("a picture pasted along with its words keeps the words and says nothing about the picture", async () => {
  const { user } = await setup();
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  await user.click(box);
  await user.paste("The words from the page");
  fireEvent.paste(box, { clipboardData: { files: [picture()], types: ["Files", "text/plain"], getData: () => "The words from the page" } });
  expect(screen.queryByText(/A picture can't be read yet/)).toBeNull();
});

test("a kept picture's message stays beside it when words are typed", async () => {
  const { user } = await setup({
    "POST handin/image": () => ({
      status: "kept",
      request: null,
      file: "FILE-1",
      reason: "No AI account can read pictures. The picture has been kept in your files.",
    }),
  });
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  fireEvent.paste(box, { clipboardData: { files: [picture()], types: ["Files"], getData: () => "" } });
  await clickHandIn(user);
  await screen.findByText("No AI account can read pictures. The picture has been kept in your files.");
  await user.type(box, "What it said");
  expect(
    screen.getByText("No AI account can read pictures. The picture has been kept in your files."),
  ).toBeInTheDocument();
});

// A voice note dropped on the box (design 6.32): it is handed in at once as its own request, to be turned into text, and
// the words in the box stay as they were; a file that is neither text nor sound is still left out, and says so.

const voice = () => new File(["sound"], "walk.m4a", { type: "audio/mp4" });

test("a voice note dropped on the box is handed in as sound, and the box keeps its words", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "POST handin": handed, "POST handin/audio?name=walk.m4a": () => ({ request: "REQ-7", source: null }), "GET projects": () => PROJECTS });
  renderApp(<HandIn onClose={vi.fn()} />);
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  fireEvent.drop(box, { dataTransfer: { files: [voice()] } });
  expect(screen.getByText(/Voice note · Waits for Hand in/)).toBeInTheDocument();
  await clickHandIn(user);
  expect(await screen.findByText("Voice note walk.m4a handed in. It is turned into text first.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST handin/audio?name=walk.m4a" && c.headers && (c.headers as Record<string, string>)["content-type"] === "audio/mp4")).toBe(true);
  expect(calls.filter((c) => c.route === "POST handin")).toHaveLength(0);
  expect(screen.queryByText(/Only text files/)).toBeNull();
});

test("a dropped file that is neither text nor sound is left out and the box says so", async () => {
  const user = userEvent.setup();
  fakeApi({
    "POST handin": handed,
    "POST handin/file": () => ({
      name: "plan.epub",
      status: "kept",
      request: null,
      source: null,
      file: "FILE-1",
      reason: "files of this kind can't be read yet",
    }),
    "GET projects": () => PROJECTS,
  });
  renderApp(<HandIn onClose={vi.fn()} />);
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  await user.click(box);
  fireEvent.drop(box, { dataTransfer: { files: [new File(["x"], "plan.epub", { type: "application/epub+zip" })] } });
  await clickHandIn(user);
  expect(await screen.findByText("Kept; can't be read yet")).toBeInTheDocument();
});

test("dropped, pasted, and picked files each get a row with their outcome", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET projects": () => PROJECTS,
    "POST handin": handed,
    "POST handin/file": (_body, query) => {
      switch (query?.get("name")) {
        case "plan.pdf":
          return { name: "plan.pdf", status: "read", request: "REQ-8", source: "SRC-8", file: null, reason: null };
        case "archive.epub":
          return { name: "archive.epub", status: "kept", request: null, source: null, file: "FILE-8", reason: null };
        default:
          return new Refuse(413, "large.txt is larger than 50 MB");
      }
    },
  });
  renderApp(<HandIn onClose={vi.fn()} />);
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  await user.type(box, "Notes so far");
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "File these words");
  fireEvent.drop(box, { dataTransfer: { files: [new File(["pdf"], "plan.pdf", { type: "application/pdf" })] } });
  fireEvent.paste(box, {
    clipboardData: { files: [new File(["archive"], "archive.epub", { type: "application/epub+zip" })], types: ["Files"], getData: () => "" },
  });
  await user.upload(screen.getByLabelText("Choose a file"), new File(["large"], "large.txt", { type: "text/plain" }));
  expect(screen.getAllByRole("listitem")).toHaveLength(3);
  expect(screen.getAllByText(/Waits for Hand in/)).toHaveLength(3);
  expect(calls.some((call) => call.route.startsWith("POST handin"))).toBe(false);
  await clickHandIn(user);
  expect(await screen.findByText("Read and handed in")).toBeInTheDocument();
  expect(await screen.findByText("Kept; can't be read yet")).toBeInTheDocument();
  expect(await screen.findByText(/Refused: large\.txt is larger than 50 MB/)).toBeInTheDocument();
  expect(calls.filter((call) => call.route.startsWith("POST handin/file")).every((call) => call.body instanceof File)).toBe(true);
  expect(calls.filter((call) => call.route.startsWith("POST handin/file"))).toHaveLength(3);
});

test("a dropped file is posted only when Hand in is pressed, and Cancel posts nothing", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET projects": () => PROJECTS,
    "POST handin/file": () => ({ name: "note.txt", status: "read", request: "REQ-9", source: "SRC-9", file: null, reason: null }),
  });
  const onClose = vi.fn();
  renderApp(<HandIn onClose={onClose} />);
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  fireEvent.drop(box, { dataTransfer: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] } });
  expect(screen.getByText(/File · Waits for Hand in/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Remove note.txt" }));
  expect(screen.queryByRole("listitem")).toBeNull();
  fireEvent.drop(box, { dataTransfer: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] } });
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(calls.some((call) => call.route.startsWith("POST handin"))).toBe(false);
});

test("a staged file that cannot be read is named and the others go", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET projects": () => PROJECTS,
    "POST handin/file": (_body, query) =>
      query?.get("name") === "bad.bin"
        ? new Refuse(409, "bad.bin can't be used")
        : { name: "good.txt", status: "read", request: "REQ-3", source: "SRC-3", file: null, reason: null },
  });
  renderApp(<HandIn onClose={vi.fn()} />);
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  fireEvent.drop(box, {
    dataTransfer: { files: [new File(["x"], "bad.bin"), new File([""], "empty.txt"), new File(["y"], "good.txt", { type: "text/plain" })] },
  });
  expect(screen.getAllByRole("listitem")[1]).toHaveTextContent("empty.txt · Refused: The file is empty.");
  await clickHandIn(user);
  expect(await screen.findByText(/Refused: bad\.bin can't be used/)).toBeInTheDocument();
  expect(await screen.findByText("Read and handed in")).toBeInTheDocument();
  expect(calls.filter((call) => call.route.startsWith("POST handin/file")).map((call) => call.route)).toEqual([
    "POST handin/file?name=bad.bin",
    "POST handin/file?name=good.txt",
  ]);
});

test("a page paste opens Hand in with the text as a read-only source and the cursor in the instruction box", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "POST handin": handed, "GET projects": () => PROJECTS });
  const onClose = vi.fn();
  renderApp(<HandIn onClose={onClose} paste={{ text: "Alex Rivers: ship it on Friday", files: [] }} />);
  const source = screen.getByLabelText("Paste or type it here");
  expect(source).toHaveValue("Alex Rivers: ship it on Friday");
  expect(source).toHaveAttribute("readonly");
  expect(screen.getByLabelText("Anything to do with it? (optional)")).toHaveFocus();
  expect(screen.queryByRole("radio", { name: "Mine" })).toBeNull();
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "add it to my list");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "add it to my list", pasted: "Alex Rivers: ship it on Friday" }));
});

test("a page paste of text with Cancel discards both boxes and posts nothing", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "POST handin": handed, "GET projects": () => PROJECTS });
  const onClose = vi.fn();
  renderApp(<HandIn onClose={onClose} paste={{ text: "some words", files: [] }} />);
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(calls.some((call) => call.route.startsWith("POST handin"))).toBe(false);
});

test("someone else's pasted words are shown as a source with the speaker and are sent as pasted, the instruction as the note", async () => {
  const { user, calls } = await setup();
  await user.type(screen.getByLabelText("Paste or type it here"), "Priya Nair: please move the review");
  expect(screen.getByText(/Said by Priya Nair\. Pasted words are kept as a source, never as instructions\./)).toBeInTheDocument();
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "put it on Monday");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "put it on Monday", pasted: "Priya Nair: please move the review" }));
});

test("handing in while Today waits for Start says it waits for Start, with a way to Today, and does not say the assistant is on it", async () => {
  const user = userEvent.setup();
  const firstGo = { key: "first_go", group: "decide", kind: "first_go", count: 2, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  fakeApi({ "POST handin": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [firstGo] });
  renderApp(<HandIn onClose={vi.fn()} />);
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText(/waits until you choose Start/)).toBeInTheDocument();
  expect(screen.queryByText(/is on it/)).toBeNull();
  expect(screen.getByRole("button", { name: "Go to Today" })).toBeInTheDocument();
});

test("a hand-in the assistant is working on says where its result will appear, with a way there (S-1137)", async () => {
  const user = userEvent.setup();
  fakeApi({ "POST handin": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [] });
  renderApp(<HandIn onClose={vi.fn()} />);
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText(/is on it\. What it finds will be in What changed\./)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "See What changed" }));
  expect(window.location.hash).toBe("#work/changed");
});

test("handing in while work is held for a restart says it waits for the restart, never that the assistant is on it", async () => {
  const user = userEvent.setup();
  const restart = { key: "restart", group: "decide", kind: "restart", count: 3, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  fakeApi({ "POST handin": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [restart] });
  renderApp(<HandIn onClose={vi.fn()} />);
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText(/waits until you restart the app/)).toBeInTheDocument();
  expect(screen.queryByText(/is on it/)).toBeNull();
  expect(screen.getByRole("button", { name: "Go to Today" })).toBeInTheDocument();
});

test("handing in with no AI account for everyday work says it waits for an account, never that the assistant is on it", async () => {
  const user = userEvent.setup();
  const noAccount = { key: "no_account", group: "setup", kind: "no_account", count: 2, names: ["routine", "deep"], untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  fakeApi({ "POST handin": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [noAccount] });
  renderApp(<HandIn onClose={vi.fn()} />);
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText(/waits until you add an AI account/)).toBeInTheDocument();
  expect(screen.queryByText(/is on it/)).toBeNull();
});

test("handing in with only the harder work lacking an account still says the assistant is on it", async () => {
  const user = userEvent.setup();
  const noAccount = { key: "no_account", group: "setup", kind: "no_account", count: 1, names: ["deep"], untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  fakeApi({ "POST handin": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [noAccount] });
  renderApp(<HandIn onClose={vi.fn()} />);
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText(/is on it/)).toBeInTheDocument();
});

test("handing in when nothing waits for Start still says the assistant is on it", async () => {
  const user = userEvent.setup();
  fakeApi({ "POST handin": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [] });
  renderApp(<HandIn onClose={vi.fn()} />);
  await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText(/is on it/)).toBeInTheDocument();
});

test("Hand in is off until something is written, and says why beside itself; the choices are under a closed Options", async () => {
  const { user } = await setup();
  const go = screen.getByRole("button", { name: "Hand in" });
  expect(go).toBeDisabled();
  expect(go).toHaveAccessibleDescription("Paste or type something first.");
  expect(screen.getByText("Options").closest("details")).not.toHaveAttribute("open");
  await user.type(screen.getByLabelText("Paste or type it here"), "words");
  await waitFor(() => expect(screen.getByRole("button", { name: "Hand in" })).toBeEnabled());
});

test("with a side chosen on the page, Where does it belong? starts on that side, and a pick of the person's own stays", async () => {
  const side = { project: "P-4", kind: "business", name: "Ferry" };
  window.localStorage.setItem("cockpit:side-filter", side.project);
  try {
    const { user, calls } = await setup({
      "GET setup/business": () => ({ business: true, name: side.name, personal: "P-1", sides: [side], chosen: "work" }),
      "GET views": () => [],
    });
    const choice = screen.getByLabelText("Where does it belong?");
    await waitFor(() => expect(choice).toHaveValue(side.project));
    await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
    await clickHandIn(user);
    await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: "Subject: dates", project: side.project }));
  } finally {
    window.localStorage.removeItem("cockpit:side-filter");
  }
});

// H1-09: a file handed in is done; the dialog says so and offers Done, and the name and its status do not run together.
test("a file handed in with nothing typed offers Done, says why Hand in waits, and sets the status apart from the name", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET projects": () => PROJECTS,
    "POST handin/file": () => ({ name: "note.txt", status: "read", request: "REQ-9", source: "SRC-9", file: null, reason: null }),
  });
  renderApp(<HandIn onClose={vi.fn()} />);
  expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
  await user.upload(screen.getByLabelText("Choose a file"), new File(["hello"], "note.txt", { type: "text/plain" }));
  await clickHandIn(user);
  expect(await screen.findByText("Read and handed in")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Done" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
  expect(screen.getByText(/The files are handed in/)).toBeInTheDocument();
  expect(screen.getByRole("listitem").textContent).toBe("note.txt · Read and handed in");
});

test("a note that points at a part nobody saved says so after the hand-in, and Paste it asks for that part's words", async () => {
  const gone = `${"https://"}example.com/pages/never-saved`;
  const { user, calls, onClose } = await setup({
    "POST handin": () => ({
      request: "REQ-1",
      source: null,
      pointed: { read: [], unread: [{ words: gone, reason: "unreadable", limit: null, choices: [] }], side: null, project: "P-2" },
    }),
  });
  await user.click(screen.getByRole("radio", { name: /Mine/ }));
  await user.type(screen.getByLabelText("Paste or type it here"), `Please judge ${gone}`);
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: `Please judge ${gone}`, pasted: "" }));
  const receipt = await screen.findByRole("status");
  expect(within(receipt).getByText(`“${gone}”`)).toBeInTheDocument();
  expect(within(receipt).getByText("couldn't be read here")).toBeInTheDocument();
  expect(onClose).not.toHaveBeenCalled();
  await user.click(within(receipt).getByRole("button", { name: /Paste it/ }));
  expect(screen.getByText(/couldn't be read, so nothing is known about what it holds/)).toBeInTheDocument();
  expect(screen.getByLabelText("Paste or type it here")).toHaveFocus();
});

test("the line before Hand in names where it goes, and choosing a level or a project asks the server again", async () => {
  const user = userEvent.setup();
  const asked: string[] = [];
  const { calls } = await setup({
    "GET disclosure": (_b, q) => {
      asked.push(q?.toString() ?? "");
      return {
        kind: "hand_in",
        side: null,
        side_name: null,
        spans_every_side: false,
        record: null,
        account: "main",
        data_path: "unknown",
        price_state: "unknown",
        confirm_above_usd: 0.25,
        go_needed: true,
        history_results: 0,
      };
    },
  });
  const line = await screen.findByRole("region", { name: "Before you send" });
  expect(within(line).getByText("What you paste, type or add")).toBeInTheDocument();
  expect(within(line).getByText(/where it goes is not known/)).toBeInTheDocument();
  expect(within(line).getByText("Not known.")).toBeInTheDocument();
  expect(within(line).getByText("You are asked first above $0.25.")).toBeInTheDocument();
  await user.click(screen.getByText("Options"));
  await user.selectOptions(screen.getByRole("combobox", { name: "Who may see this?" }), "restricted");
  await waitFor(() => expect(asked.some((q) => q.includes("level=restricted"))).toBe(true));
  // Reading the line handed nothing in.
  expect(calls.some((c) => c.route === "POST handin")).toBe(false);
});

// A line carried over from other choices is not the line for these: Hand in stays off until the right one is shown.
describe("the line before Hand in is the one for the current choices", () => {
  const view = (name: string) => ({
    kind: "hand_in",
    side: null,
    side_name: name,
    spans_every_side: false,
    record: null,
    account: "main",
    data_path: "unknown",
    price_state: "unknown",
    confirm_above_usd: 0.25,
    go_needed: true,
    history_results: 0,
  });
  async function deferred(nameFor: (q: URLSearchParams | undefined) => string) {
    const held: Array<() => void> = [];
    const user = userEvent.setup();
    const { calls } = await setup({
      "GET disclosure": (_b, q) => {
        const name = nameFor(q);
        if (name.startsWith("late:")) return new Promise((resolve) => held.push(() => resolve(view(name.slice(5)))));
        return view(name);
      },
    });
    await screen.findByText("Usual");
    return { user, calls, held };
  }
  const posts = (calls: Array<{ route: string }>) => calls.filter((c) => c.route === "POST handin").length;

  test("a change of level holds Hand in off until the new line is shown", async () => {
    const { user, calls, held } = await deferred((q) => (q?.get("level") === "restricted" ? "late:Restricted" : "Usual"));
    await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
    await user.click(screen.getByText("Options"));
    await user.selectOptions(screen.getByRole("combobox", { name: "Who may see this?" }), "restricted");
    await waitFor(() => expect(held).toHaveLength(1));
    const start = screen.getByRole("button", { name: "Hand in" });
    expect(start).toBeDisabled();
    expect(screen.queryByText("Usual")).not.toBeInTheDocument();
    await user.click(start);
    expect(posts(calls)).toBe(0);
    held[0]();
    expect(await screen.findByText("Restricted")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Hand in" })).toBeEnabled());
    await clickHandIn(user);
    await waitFor(() => expect(posts(calls)).toBe(1));
  });

  test("a change of project holds Hand in off until the new line is shown", async () => {
    const { user, calls, held } = await deferred((q) => (q?.get("project") === "P-4" ? "late:Ferry line" : "Usual"));
    await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
    await user.click(screen.getByText("Options"));
    await user.selectOptions(screen.getByRole("combobox", { name: "Where does it belong?" }), "P-4");
    await waitFor(() => expect(held).toHaveLength(1));
    const start = screen.getByRole("button", { name: "Hand in" });
    expect(start).toBeDisabled();
    await user.click(start);
    expect(posts(calls)).toBe(0);
    held[0]();
    expect(await screen.findByText("Ferry line")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Hand in" })).toBeEnabled());
  });

  test("typing alone keeps the line up and Hand in on", async () => {
    const { user, held } = await deferred(() => "Usual");
    await user.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
    expect(held).toHaveLength(0);
    expect(screen.getByText("Usual")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hand in" })).toBeEnabled();
  });
});

test("Hand in opened while Today's first screen is still pending asks where it goes at once, and can be pressed when that answers", async () => {
  holdOthersForFirstScreen();
  try {
    // Today's first screen is on its way and has not answered.
    const calls = fakeApi({ "GET today/queue": () => new Promise(() => undefined), "POST handin": handed, "GET projects": () => PROJECTS });
    void api.todayQueue().catch(() => null);
    renderApp(<HandIn onClose={vi.fn()} />);
    await waitFor(() => expect(calls.map((c) => c.route.split("?")[0])).toContain("GET disclosure"));
    await userEvent.type(screen.getByLabelText("Paste or type it here"), "Subject: dates");
    await waitFor(() => expect(screen.getByRole("button", { name: "Hand in" })).toBeEnabled());
    // The first screen never answered: nothing else waited for it to be asked.
    expect(calls.map((c) => c.route)).toContain("GET today/queue");
  } finally {
    resetReadOrder();
  }
});
