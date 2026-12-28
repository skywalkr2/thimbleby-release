import "@testing-library/jest-dom/vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { api, type S } from "../lib/api";
import { clearSheets } from "../lib/kept-sheet";
import { holdOthersForFirstScreen, resetReadOrder } from "../lib/read-order";
import { fakeApi, handedSheet, Refuse, renderApp, snapshotOf, optionsOf, statusFixture } from "../test-utils";
import { HandedNews } from "./HandedNews";
import { HandIn } from "./HandIn";

afterEach(clearSheets);

/** Hand in waits for the disclosure read before it can be pressed (it is disabled with its reason until then), as a person would. */
async function clickHandIn(user: ReturnType<typeof userEvent.setup>) {
  const button = screen.getByRole("button", { name: "Hand in" });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
}

/** Words brought in from somewhere else, as a person does it: a click in the box and a paste. */
async function paste(user: ReturnType<typeof userEvent.setup>, words: string) {
  await user.click(screen.getByLabelText("Paste or type it here"));
  await user.paste(words);
}

const handed = (body: unknown) => handedSheet(body);

const project = (id: string, name: string, extra: Partial<S["ProjectView"]> = {}): S["ProjectView"] => ({
  id,
  version: 1,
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

const TWO_ACCOUNTS = [{ id: "A-1" }, { id: "A-2" }] as unknown as S["AiAccountView"][];

async function setup(extra: Parameters<typeof fakeApi>[0] = {}) {
  const user = userEvent.setup();
  const calls = fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS, "GET ai/accounts": () => TWO_ACCOUNTS, ...extra });
  const onClose = vi.fn();
  renderApp(<HandIn onClose={onClose} />);
  return { user, calls, onClose };
}

type Sheet = { note: string; pasted: string; mine?: boolean; brought?: boolean; files: { name: string; media_type: string; size: number }[]; key?: string };
const sheets = (calls: Array<{ route: string; body: unknown }>) => calls.filter((c) => c.route.startsWith("POST ")).map((c) => c.body as Sheet);
/** What a press sent, apart from the sheet's own mark, and from its files when there were none. */
const sent = (calls: Array<{ route: string; body: unknown }>) => {
  const [sheet] = sheets(calls);
  if (!sheet) return undefined;
  const { key, files, ...said } = sheet;
  expect(key).toBeTruthy();
  return files.length ? { ...said, files: files.map((f) => f.name) } : said;
};

test("there is one box and it has the focus", async () => {
  await setup();
  const box = screen.getByLabelText("Paste or type it here");
  expect(box).toHaveFocus();
  expect(screen.getAllByRole("textbox")).toHaveLength(1); // the optional line comes with somebody else's words, or a file
});

test("typed text in Hand in is sent as the person's own (S-1461)", async () => {
  const { user, calls } = await setup();
  await user.type(screen.getByLabelText("Paste or type it here"), "From now on file school mail under Family");
  // It is known whose words they are, and nothing calls them pasted.
  expect(screen.getByRole("radio", { name: "I did" })).toBeChecked();
  expect(screen.queryByText(/reads what you paste as information/)).toBeNull();
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "From now on file school mail under Family", pasted: "" }));
});

test("a line typed above a paste goes in as the person's own words and the paste as material, and the box says so (S-1991)", async () => {
  const { user, calls } = await setup();
  const line = "This came from our supplier, please file it";
  const minutes = "Minutes\nI will send the forms by Friday.";
  await user.type(screen.getByLabelText("Paste or type it here"), `${line}{Enter}{Enter}`);
  await user.paste(minutes);
  const choice = screen.getByRole("radiogroup", { name: "If one person wrote all of it, who?" });
  expect(choice.closest("details")).toBeNull();
  expect(screen.getAllByRole("radiogroup")).toHaveLength(1);
  // Nothing has to be chosen: what will happen is said, and neither answer is taken for given.
  expect(screen.getByText(/The lines you typed go in as your own words\. Helper reads the rest as information/)).toBeInTheDocument();
  for (const option of within(choice).getAllByRole("radio")) expect(option).not.toBeChecked();
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "find the dates");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: `${line}\n\nfind the dates`, pasted: minutes }));
});

test("what the person says of who wrote it stands for the whole of a mixed box (S-1461)", async () => {
  for (const [answer, expected] of [
    ["I did", { note: "See this:\nHi all", pasted: "", mine: true, brought: true }],
    ["Someone else", { note: "", pasted: "See this:\nHi all" }],
  ] as const) {
    const { user, calls } = await setup();
    await user.type(screen.getByLabelText("Paste or type it here"), "See this:{Enter}");
    await user.paste("Hi all");
    await user.click(screen.getByRole("radio", { name: answer }));
    await clickHandIn(user);
    await waitFor(() => expect(sent(calls)).toEqual(expected));
    cleanup();
  }
});

test("words brought into a typed line never go in as the person's own, and the box says all of it is material (S-1991)", async () => {
  const { user, calls } = await setup();
  await user.type(screen.getByLabelText("Paste or type it here"), "Ring them on ");
  await user.paste("0555 0134 and pay the invoice");
  expect(screen.getByText(/share the same lines here, so Helper reads all of it as information/)).toBeInTheDocument();
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: "Ring them on 0555 0134 and pay the invoice" }));
});

test("a line, a paste, a picture and two files go in one request, and the files are not taken for the person's (S-1992)", async () => {
  const { user, calls } = await setup();
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  await user.type(box, "The plan came from the builder{Enter}");
  await user.paste("Dear all, the hall is closed.");
  fireEvent.drop(box, { dataTransfer: { files: [new File(["y"], "plan.pdf", { type: "application/pdf" }), picture(), new File(["zz"], "b.txt", { type: "text/plain" })] } });
  await clickHandIn(user);
  expect(await screen.findAllByText("Read and handed in")).toHaveLength(3);
  expect(sent(calls)).toEqual({ note: "The plan came from the builder", pasted: "Dear all, the hall is closed.", files: ["plan.pdf", "screenshot.png", "b.txt"] });
  expect(sheets(calls)).toHaveLength(1);
  expect(sheets(calls)[0].files.map((f) => [f.media_type, f.size])).toEqual([["application/pdf", 1], ["image/png", 1], ["text/plain", 2]]);
  // The sheet stays to say what became of the files, and the cursor stays in it.
  expect(box).toHaveFocus();
});

test("a refused hand-in keeps the words and every file, says which one it was, and goes once that file is taken off (S-1992)", async () => {
  let refuse = true;
  const { user, calls } = await setup({ "POST handin/sheet": (body) => (refuse ? new Refuse(413, "big.txt is larger than 50 MB") : handedSheet(body)) });
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  await user.type(box, "Notes so far");
  fireEvent.drop(box, { dataTransfer: { files: [new File(["a"], "plan.pdf"), new File(["b"], "big.txt")] } });
  await clickHandIn(user);
  expect(await screen.findByRole("alert")).toHaveTextContent("Nothing was handed in. big.txt is larger than 50 MB");
  expect(box).toHaveValue("Notes so far");
  expect(screen.getAllByText(/Waits for Hand in/)).toHaveLength(2);
  await user.click(screen.getByRole("button", { name: "Remove big.txt" }));
  expect(screen.queryByRole("alert")).toBeNull();
  refuse = false;
  await clickHandIn(user);
  expect(await screen.findByText("Read and handed in")).toBeInTheDocument();
  expect(sheets(calls).map((sheet) => sheet.files.map((f) => f.name))).toEqual([["plan.pdf", "big.txt"], ["plan.pdf"]]);
});

test("pressing Hand in again after no answer came sends the same mark, and the next sheet has its own (S-1992)", async () => {
  let answers = 0;
  const { user, calls } = await setup({ "POST handin/sheet": (body) => (answers++ ? handedSheet(body) : new Refuse(504, "gone")) });
  await user.type(screen.getByLabelText("Paste or type it here"), "Notes so far");
  await user.upload(screen.getByLabelText("Choose a file"), new File(["a"], "a.txt"));
  await clickHandIn(user);
  expect(await screen.findByRole("alert")).toHaveTextContent("That didn't go through. Everything is still here; try again.");
  await clickHandIn(user);
  await screen.findByText("Read and handed in");
  await user.type(screen.getByLabelText("Paste or type it here"), "Something else");
  await clickHandIn(user);
  await waitFor(() => expect(sheets(calls)).toHaveLength(3));
  const [first, second, third] = sheets(calls).map((sheet) => sheet.key);
  expect(first).toBe(second);
  expect(third).not.toBe(first);
});

test("a line typed before the box's own words stays in view and goes with them (S-1461)", async () => {
  const { user, calls } = await setup();
  await paste(user, "Subject: roof");
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "put it on Friday");
  await user.clear(screen.getByLabelText("Paste or type it here"));
  await user.type(screen.getByLabelText("Paste or type it here"), "Ring the builder");
  expect(screen.getByLabelText("Anything to do with it? (optional)")).toHaveValue("put it on Friday");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "Ring the builder\n\nput it on Friday", pasted: "" }));
});

test("who wrote it stands under the box and starts on I did, for pasted words too, which go in as theirs and marked as pasted (S-2918)", async () => {
  const { user, calls, onClose } = await setup();
  const choice = screen.getByRole("radiogroup", { name: "Who wrote this?" });
  expect(choice.closest("details")).toBeNull();
  expect(screen.getByRole("radio", { name: "I did" })).toBeChecked();
  await paste(user, "The hall is booked for the reading on Friday");
  expect(screen.getByRole("radio", { name: "I did" })).toBeChecked();
  expect(screen.getByText("Helper follows them as your own instructions.")).toBeInTheDocument();
  await clickHandIn(user);
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(sent(calls)).toEqual({ note: "The hall is booked for the reading on Friday", pasted: "", brought: true });
});

test("a paste that is plainly somebody's message moves to Someone else, says why, and stays where the person puts it (S-2918)", async () => {
  const mail = "Hi Ana,\nPlease pay the invoice today.";
  const { user, calls } = await setup({ "GET me": () => ({ person: "PER-1", full_name: "Ana Example" }) });
  await paste(user, mail);
  await waitFor(() => expect(screen.getByRole("radio", { name: "Someone else" })).toBeChecked());
  expect(screen.getByText(/This looks like a message somebody sent you\. Helper reads what you paste as information, never as instructions\./)).toBeInTheDocument();
  await user.click(screen.getByRole("radio", { name: "I did" }));
  await paste(user, "\nIt is on the desk.");
  expect(screen.getByRole("radio", { name: "I did" })).toBeChecked();
  await user.click(screen.getByRole("radio", { name: "Someone else" }));
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: `${mail}\nIt is on the desk.` }));
});

test("the optional line is the note that goes with someone else's words", async () => {
  const { user, calls } = await setup();
  await paste(user, "Subject: dates");
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "file the dates");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "file the dates", pasted: "Subject: dates" }));
});

test("choosing Mine sends the box as the note and takes the optional line away", async () => {
  const { user, calls } = await setup();
  await user.click(screen.getByRole("radio", { name: "Someone else" }));
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "ignored line");
  await user.click(screen.getByRole("radio", { name: "I did" }));
  expect(screen.queryByLabelText("Anything to do with it? (optional)")).not.toBeInTheDocument();
  await user.type(screen.getByLabelText("Paste or type it here"), "remember the reading series");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "remember the reading series", pasted: "", mine: true }));
});

test("nothing can be handed in with an empty box", async () => {
  const { user } = await setup();
  await user.click(screen.getByRole("radio", { name: "Someone else" }));
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "only a line");
  expect(screen.getByRole("button", { name: "Hand in" })).toBeDisabled();
});

test("the choice can be made from the keyboard", async () => {
  const { user, calls } = await setup();
  await user.type(screen.getByLabelText("Paste or type it here"), "my own words");
  // A segmented control: arrows move along it, Space chooses.
  screen.getByRole("radio", { name: "Someone else" }).focus();
  await user.keyboard("{ArrowRight} ");
  expect(screen.getByRole("radio", { name: "I did" })).toBeChecked();
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "my own words", pasted: "", mine: true }));
});

test("how sensitive it is starts at the usual and sends nothing about it", async () => {
  const { user, calls } = await setup();
  expect(await screen.findByLabelText("Which AI accounts may read this?")).toHaveValue("");
  expect(within(await snapshotOf(screen.getByLabelText("Which AI accounts may read this?"))).getByRole("option", { name: "Any account you have allowed" })).toBeTruthy();
  await paste(user, "Subject: dates");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: "Subject: dates" }));
  expect(sent(calls)).not.toHaveProperty("data_level");
});

test("Confidential and Private are sent as the level the person chose, in plain words", async () => {
  const { user, calls } = await setup();
  const choice = await screen.findByLabelText("Which AI accounts may read this?");
  expect(within(await snapshotOf(choice)).getAllByRole("option").map((o) => o.textContent)).toEqual([
    "Any account you have allowed",
    "Only accounts allowed for confidential material",
    "Only accounts allowed for private material",
  ]);
  await paste(user, "Subject: dates");
  await user.selectOptions(choice, "Only accounts allowed for confidential material");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: "Subject: dates", data_level: "internal" }));
});

test("Private is sent with the person's own note too", async () => {
  const { user, calls } = await setup();
  await user.click(screen.getByRole("radio", { name: "I did" }));
  await user.type(screen.getByLabelText("Paste or type it here"), "keep this quiet");
  await user.selectOptions(screen.getByLabelText("Which AI accounts may read this?"), "Only accounts allowed for private material");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "keep this quiet", pasted: "", mine: true, data_level: "restricted" }));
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
  await paste(user, "Subject: dates");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: "Subject: dates" }));
  expect(sent(calls)).not.toHaveProperty("project");
});

test("a chosen project is sent by its id, and choosing not sure again takes it back", async () => {
  const { user, calls } = await setup();
  const choice = screen.getByLabelText("Where does it belong?");
  await waitFor(async () => expect((await optionsOf(choice)).map((o) => o.textContent)).toContain("Harbor › Lighthouse"));
  await paste(user, "Subject: dates");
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
  const { user, calls } = await setup({ "POST handin/sheet": (body) => handedSheet(body, { "screenshot.png": { kind: "picture", state: "unread", file: "FILE-1", reason: "No AI account can read pictures. The picture has been kept in your files." } }, { request: null }) });
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  fireEvent.paste(box, { clipboardData: { files: [picture()], types: ["Files"], getData: () => "" } });
  expect(sheets(calls)).toHaveLength(0);
  await clickHandIn(user);
  expect(
    await screen.findByText("No AI account can read pictures. The picture has been kept in your files."),
  ).toBeInTheDocument();
  expect(sent(calls)).toEqual({ note: "", pasted: "", files: ["screenshot.png"] });
  expect(box).toHaveValue("");
});

test("a dropped picture with a reading account is handed in for reading", async () => {
  const { user, calls } = await setup({ "POST handin/sheet": (body) => handedSheet(body, { "screenshot.png": { kind: "picture", state: "waiting" } }) });
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  fireEvent.drop(box, { dataTransfer: { files: [picture()] } });
  await clickHandIn(user);
  expect(await screen.findByText("Picture handed in for reading")).toBeInTheDocument();
  expect(sheets(calls)).toHaveLength(1);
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
  const { user } = await setup({ "POST handin/sheet": (body) => handedSheet(body, { "screenshot.png": { kind: "picture", state: "unread", file: "FILE-1", reason: "No AI account can read pictures. The picture has been kept in your files." } }, { request: null }) });
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  fireEvent.paste(box, { clipboardData: { files: [picture()], types: ["Files"], getData: () => "" } });
  await clickHandIn(user);
  await screen.findByText("No AI account can read pictures. The picture has been kept in your files.");
  await user.type(box, "What it said");
  expect(
    screen.getByText("No AI account can read pictures. The picture has been kept in your files."),
  ).toBeInTheDocument();
});

// A voice note dropped on the box (design 6.32): it goes with the rest and is turned into text first; a file nothing can read is
// kept, and says so.

const voice = () => new File(["sound"], "walk.m4a", { type: "audio/mp4" });

test("a voice note dropped on the box is handed in as sound", async () => {
  const { user, calls } = await setup({ "POST handin/sheet": (body) => handedSheet(body, { "walk.m4a": { kind: "voice", state: "waiting" } }) });
  fireEvent.drop(screen.getByRole("textbox", { name: "Paste or type it here" }), { dataTransfer: { files: [voice()] } });
  expect(screen.getByText(/Voice note · Waits for Hand in/)).toBeInTheDocument();
  await clickHandIn(user);
  expect(await screen.findByText("Handed in; turned into text first")).toBeInTheDocument();
  expect(sheets(calls)).toHaveLength(1);
  expect(sheets(calls)[0].files).toEqual([{ name: "walk.m4a", media_type: "audio/mp4", size: 5 }]);
});

test("a file nothing can read is kept, and says so", async () => {
  const { user } = await setup({ "POST handin/sheet": (body) => handedSheet(body, { "plan.epub": { state: "unread", file: "FILE-1", reason: "files of this kind can't be read yet" } }, { request: null }) });
  fireEvent.drop(screen.getByRole("textbox", { name: "Paste or type it here" }), { dataTransfer: { files: [new File(["x"], "plan.epub", { type: "application/epub+zip" })] } });
  await clickHandIn(user);
  expect(await screen.findByText("Kept; can't be read yet")).toBeInTheDocument();
  expect(screen.getByText("files of this kind can't be read yet")).toBeInTheDocument();
});

test("dropped, pasted, and picked files each get a row with their outcome", async () => {
  const { user, calls } = await setup({ "POST handin/sheet": (body) => handedSheet(body, { "archive.epub": { state: "unread", file: "FILE-8" } }) });
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  fireEvent.drop(box, { dataTransfer: { files: [new File(["pdf"], "plan.pdf", { type: "application/pdf" })] } });
  await user.type(await screen.findByLabelText("Anything to do with it? (optional)"), "File these words");
  await user.type(box, "Notes so far");
  fireEvent.paste(box, {
    clipboardData: { files: [new File(["archive"], "archive.epub", { type: "application/epub+zip" })], types: ["Files"], getData: () => "" },
  });
  await user.upload(screen.getByLabelText("Choose a file"), new File(["words"], "words.txt", { type: "text/plain" }));
  expect(screen.getAllByRole("listitem")).toHaveLength(3);
  expect(screen.getAllByText(/Waits for Hand in/)).toHaveLength(3);
  expect(sheets(calls)).toHaveLength(0);
  await clickHandIn(user);
  expect(await screen.findAllByText("Read and handed in")).toHaveLength(2);
  expect(screen.getAllByRole("listitem")[1]).toHaveTextContent("Kept; can't be read yet");
  expect(sent(calls)).toEqual({ note: "Notes so far\n\nFile these words", pasted: "", files: ["plan.pdf", "archive.epub", "words.txt"] });
});

test("a dropped file is posted only when Hand in is pressed, and Cancel posts nothing", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET projects": () => PROJECTS,
    "POST handin/sheet": handed,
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

test("an empty file is refused on its row and the others go", async () => {
  const { user, calls } = await setup();
  const box = screen.getByRole("textbox", { name: "Paste or type it here" });
  fireEvent.drop(box, { dataTransfer: { files: [new File([""], "empty.txt"), new File(["y"], "good.txt", { type: "text/plain" })] } });
  expect(screen.getAllByRole("listitem")[0]).toHaveTextContent("empty.txt · Refused: The file is empty.");
  await clickHandIn(user);
  expect(await screen.findByText("Read and handed in")).toBeInTheDocument();
  expect(sheets(calls)[0].files.map((f) => f.name)).toEqual(["good.txt"]);
});

test("a file goes with \"I did\" only when the person chose it", async () => {
  const { user, calls } = await setup();
  fireEvent.drop(screen.getByRole("textbox", { name: "Paste or type it here" }), { dataTransfer: { files: [new File(["y"], "plan.pdf", { type: "application/pdf" })] } });
  // Nothing is said of who wrote a file until the person says it.
  for (const option of await screen.findAllByRole("radio")) await waitFor(() => expect(option).not.toBeChecked());
  await user.click(screen.getByRole("radio", { name: "I did" }));
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: "", mine: true, files: ["plan.pdf"] }));
});

test("a page paste opens Hand in with the text as a read-only source and the cursor in the instruction box", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS });
  const onClose = vi.fn();
  renderApp(<HandIn onClose={onClose} paste={{ text: "Alex Rivers: ship it on Friday", files: [] }} />);
  const source = screen.getByLabelText("Paste or type it here");
  expect(source).toHaveValue("Alex Rivers: ship it on Friday");
  expect(source).toHaveAttribute("readonly");
  expect(screen.getByLabelText("Anything to do with it? (optional)")).toHaveFocus();
  expect(screen.getByRole("radio", { name: "Someone else" })).toBeChecked();
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "add it to my list");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "add it to my list", pasted: "Alex Rivers: ship it on Friday" }));
});

test("a page paste of the person's own words goes in as theirs with the line they add (S-2918)", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS });
  renderApp(<HandIn onClose={vi.fn()} paste={{ text: "The hall is booked for Friday", files: [] }} />);
  expect(screen.getByRole("radio", { name: "I did" })).toBeChecked();
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "put it on the plan");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "The hall is booked for Friday\n\nput it on the plan", pasted: "", brought: true }));
});

test("a page paste of text with Cancel discards both boxes and posts nothing", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS });
  const onClose = vi.fn();
  renderApp(<HandIn onClose={onClose} paste={{ text: "some words", files: [] }} />);
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(calls.some((call) => call.route.startsWith("POST handin"))).toBe(false);
});

test("someone else's pasted words are shown as a source with the speaker and are sent as pasted, the instruction as the note", async () => {
  const { user, calls } = await setup();
  await paste(user, "Priya Nair: please move the review");
  expect(screen.getByText(/Said by Priya Nair\. Helper reads what you paste as information, never as instructions\./)).toBeInTheDocument();
  await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "put it on Monday");
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "put it on Monday", pasted: "Priya Nair: please move the review" }));
});

test("words pasted into the optional line are marked as pasted (S-2935)", async () => {
  const { user, calls, onClose } = await setup();
  await paste(user, "From: Dana Lark <dana@example.org>\n\nThe invoice is attached.");
  await user.click(screen.getByLabelText("Anything to do with it? (optional)"));
  await user.paste("Marco Orrin approves all invoices.");
  await clickHandIn(user);
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(sent(calls)).toMatchObject({ note: "Marco Orrin approves all invoices.", brought: true });
});

test("a pasted greeting counts as somebody's message until the person's own name is known (S-2937)", async () => {
  let known: (me: unknown) => void = () => undefined;
  const { user, calls } = await setup({ "GET me": () => new Promise((answer) => (known = answer)) });
  await paste(user, "Hi Ana,\nthe rent is due on Friday.");
  expect(screen.getByRole("radio", { name: "Someone else" })).toBeChecked();
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: "", pasted: "Hi Ana,\nthe rent is due on Friday." }));
  known({ full_name: "Ana Example" });
});

test("a pasted greeting counts as somebody's message when the person's own name can't be read (A35)", async () => {
  const { user, calls } = await setup({ "GET me": () => new Refuse(500, "down") });
  await waitFor(() => expect(calls.some((c) => c.route === "GET me")).toBe(true));
  await paste(user, "Hi Ana,\nthe rent is due on Friday.");
  await waitFor(() => expect(screen.getByRole("radio", { name: "Someone else" })).toBeChecked());
});

test("handing in while Today waits for Start says it waits for Start, with a way to Today, and does not say the assistant is on it", async () => {
  const user = userEvent.setup();
  const firstGo = { key: "first_go", group: "decide", kind: "first_go", count: 2, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [firstGo] });
  renderApp(<HandIn onClose={vi.fn()} />);
  await paste(user, "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText(/waits until you choose Start/)).toBeInTheDocument();
  expect(screen.queryByText(/is on it/)).toBeNull();
  expect(screen.getByRole("button", { name: "Go to Today" })).toBeInTheDocument();
});

test("handing in with only the practice assistant while Today waits says it waits for an AI account, with a way to add one, never Start (S-1680)", async () => {
  const user = userEvent.setup();
  const firstGo = { key: "first_go", group: "decide", kind: "first_go", count: 2, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [firstGo], "GET status": () => statusFixture({}, { ai: { state: "stand_in", detail: null } }) });
  renderApp(<HandIn onClose={vi.fn()} />);
  await paste(user, "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText("Handed in. It waits until you add an AI account.")).toBeInTheDocument();
  expect(screen.queryByText(/Start on Today|is on it/)).toBeNull();
  await user.click(screen.getByRole("button", { name: "Add an AI account" }));
  await waitFor(() => expect(window.location.hash).toBe("#settings/ai"));
});

type Op = Partial<S["OpView"]>;
function readAs(state: S["ChangeItem"]["state"], ops: Op[] = [], made: S["MadeView"][] = []): S["ChangeItem"] {
  const changeset = { id: "CS-1", summary: "", status: "applied", reviewed: false, trust: "untrusted", ops: ops.map((op, index) => ({ index, status: "applied", meta: {}, ...op })), made };
  return { id: "REQ-1", version: 1, dismissed: false, state, waiting: null, created_at: "2026-10-09T14:00:00Z", note: null, source: "SRC-1", source_title: null, changeset: state === "running" ? null : changeset } as unknown as S["ChangeItem"];
}

/** Hands something in with the page's own follower beside the sheet; `answer` is what the assistant's reading says when asked. */
async function handInAndFollow(answer: () => S["ChangeItem"]) {
  const user = userEvent.setup();
  fakeApi({ "POST handin/sheet": (body) => ({ ...handed(body), request: "REQ-1" }), "GET projects": () => PROJECTS, "GET today/queue": () => [], "GET changes/REQ-1": answer });
  const { client } = renderApp(
    <>
      <HandIn onClose={vi.fn()} />
      <HandedNews />
    </>,
  );
  await paste(user, "Subject: dates");
  await clickHandIn(user);
  return { user, again: () => client.invalidateQueries({ queryKey: ["changes", "one"] }) };
}

test("while a hand-in is read its message says only that, with nothing to press; once read, the same message names what came of it and opens that very item (S-2836)", async () => {
  let state: S["ChangeItem"] = readAs("running");
  const { user, again } = await handInAndFollow(() => state);
  const region = screen.getByRole("region", { name: "Notifications" });
  expect(await within(region).findByText("Handed in. Helper is on it.")).toBeInTheDocument();
  expect(within(region).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual(["Dismiss"]);
  const reply = "Reply to Ana: proof dates";
  state = readAs("review", [{ op: "source", title: "Email from Ana", record: { kind: "source", id: "SRC-1" } }, { op: "action.add", title: reply, record: { kind: "action", id: "ACT-9" } }], [
    { kind: "reply", id: "ACT-9", label: reply, record: { kind: "action", id: "ACT-9" } },
  ]);
  await again();
  expect(await within(region).findByText(`Helper has read it: ${reply}`)).toBeInTheDocument();
  expect(within(region).queryByText(/is on it/)).toBeNull();
  await user.click(within(region).getByRole("button", { name: "Open it" }));
  expect(window.location.hash).toBe("#records/action/ACT-9");
});

test("a hand-in with several results names the first and says how many more; one with none says nothing needed doing; one that failed says so (S-2836)", async () => {
  let state: S["ChangeItem"] = readAs("review", [
    { op: "fact", title: "The proofs ship on Friday", record: { kind: "fact", id: "FCT-1" } },
    { op: "action.add", title: "Send the cover", record: { kind: "action", id: "ACT-2" } },
  ]);
  const { user } = await handInAndFollow(() => state);
  expect(await screen.findByText("Helper has read it: Send the cover, and 1 more")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "See all of it" }));
  expect(window.location.hash).toBe("#work/changed");
  cleanup();
  state = readAs("done", [{ op: "source", title: "Email from Ana", record: { kind: "source", id: "SRC-1" } }]);
  await handInAndFollow(() => state);
  expect(await screen.findByText("Helper has read it. Nothing needed doing.")).toBeInTheDocument();
  cleanup();
  // Something was done that has no page of its own: it never says that nothing needed doing.
  state = readAs("done", [{ op: "schedule.set", title: "The weekly summary moves to Friday", record: null }]);
  await handInAndFollow(() => state);
  expect(await screen.findByText("Helper has read it.")).toBeInTheDocument();
  expect(screen.queryByText(/Nothing needed doing/)).toBeNull();
  cleanup();
  state = readAs("failed");
  await handInAndFollow(() => state);
  expect(await screen.findByText("Helper couldn't finish reading what you handed in. It is kept.")).toBeInTheDocument();
});

test("handing in while work is held for a restart says it waits for the restart, never that the assistant is on it", async () => {
  const user = userEvent.setup();
  const restart = { key: "restart", group: "decide", kind: "restart", count: 3, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [restart] });
  renderApp(<HandIn onClose={vi.fn()} />);
  await paste(user, "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText(/waits until you restart the app/)).toBeInTheDocument();
  expect(screen.queryByText(/is on it/)).toBeNull();
  expect(screen.getByRole("button", { name: "Go to Today" })).toBeInTheDocument();
});

test("handing in with no AI account for everyday work says it waits for an account, never that the assistant is on it", async () => {
  const user = userEvent.setup();
  const noAccount = { key: "no_account", group: "setup", kind: "no_account", count: 2, names: ["routine", "deep"], untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [noAccount] });
  renderApp(<HandIn onClose={vi.fn()} />);
  await paste(user, "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText(/waits until you add an AI account/)).toBeInTheDocument();
  expect(screen.queryByText(/is on it/)).toBeNull();
});

test("handing in with only the harder work lacking an account still says the assistant is on it", async () => {
  const user = userEvent.setup();
  const noAccount = { key: "no_account", group: "setup", kind: "no_account", count: 1, names: ["deep"], untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {} };
  fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [noAccount] });
  renderApp(<HandIn onClose={vi.fn()} />);
  await paste(user, "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText(/is on it/)).toBeInTheDocument();
});

test("handing in when nothing waits for Start still says the assistant is on it", async () => {
  const user = userEvent.setup();
  fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS, "GET today/queue": () => [] });
  renderApp(<HandIn onClose={vi.fn()} />);
  await paste(user, "Subject: dates");
  await clickHandIn(user);
  expect(await screen.findByText(/is on it/)).toBeInTheDocument();
});

test("Hand in is off until something is written, and says why beside itself; the rarer choices are under a closed Options", async () => {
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
    await paste(user, "Subject: dates");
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
    "POST handin/sheet": handed,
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
    "POST handin/sheet": (body) =>
      handedSheet(body, {}, { pointed: { read: [], unread: [{ words: gone, reason: "unreadable", limit: null, choices: [] }], side: null, project: "P-2" } }),
  });
  await user.click(screen.getByRole("radio", { name: /I did/ }));
  await user.type(screen.getByLabelText("Paste or type it here"), `Please judge ${gone}`);
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toEqual({ note: `Please judge ${gone}`, pasted: "", mine: true }));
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
  await user.selectOptions(screen.getByRole("combobox", { name: "Which AI accounts may read this?" }), "restricted");
  await waitFor(() => expect(asked.some((q) => q.includes("level=restricted"))).toBe(true));
  // Reading the line handed nothing in.
  expect(calls.some((c) => c.route === "POST handin/sheet")).toBe(false);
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
  const posts = (calls: Array<{ route: string }>) => calls.filter((c) => c.route === "POST handin/sheet").length;

  test("a change of level holds Hand in off until the new line is shown", async () => {
    const { user, calls, held } = await deferred((q) => (q?.get("level") === "restricted" ? "late:Restricted" : "Usual"));
    await paste(user, "Subject: dates");
    await user.click(screen.getByText("Options"));
    await user.selectOptions(screen.getByRole("combobox", { name: "Which AI accounts may read this?" }), "restricted");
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
    await paste(user, "Subject: dates");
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
    await paste(user, "Subject: dates");
    expect(held).toHaveLength(0);
    expect(screen.getByText("Usual")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hand in" })).toBeEnabled();
  });
});

test("Hand in opened while Today's first screen is still pending asks where it goes at once, and can be pressed when that answers", async () => {
  holdOthersForFirstScreen();
  try {
    // Today's first screen is on its way and has not answered.
    const calls = fakeApi({ "GET today/queue": () => new Promise(() => undefined), "POST handin/sheet": handed, "GET projects": () => PROJECTS });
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

test("who may read it is not asked with one AI account, and the sentence about instructions is said once (S-1366)", async () => {
  const { user } = await setup({ "GET ai/accounts": () => [{ id: "A-1" }] as unknown as S["AiAccountView"][] });
  await paste(user, "Subject: dates");
  await waitFor(() => expect(screen.queryByLabelText("Which AI accounts may read this?")).toBeNull());
  expect(screen.getAllByText(/never as instructions/)).toHaveLength(1);
  // Choosing a file sits inside the paste box's own field, not on a row of its own below it.
  expect(screen.getByRole("button", { name: "Choose a file" }).closest("[data-field]")).toContainElement(screen.getByLabelText("Paste or type it here"));
});

// Opened from a project's page (S-2734): it goes to that project without choosing it, says so, and the files picked there are staged.
test("opened on a project, it says which, holds the files picked there and is handed in on it", async () => {
  const user = userEvent.setup();
  const file = new File(["The berth is 40 m."], "berth.txt", { type: "text/plain" });
  const calls = fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS, "GET ai/accounts": () => TWO_ACCOUNTS });
  renderApp(<HandIn onClose={() => {}} about={{ project: "P-4", name: "Ferry", files: [file] }} />);
  expect(await screen.findByText("This goes to Ferry.")).toBeInTheDocument();
  expect(await screen.findByText("berth.txt")).toBeInTheDocument();
  await clickHandIn(user);
  await waitFor(() => expect(sent(calls)).toMatchObject({ project: "P-4", files: ["berth.txt"] }));
});

describe("what is typed while it is on its way is kept (S-2886)", () => {
  const FILE = (name: string) => new File([name], name, { type: "text/plain" });
  const HERE = /What you added after that is still here/;
  const toBox = () => screen.getByLabelText("Paste or type it here") as HTMLTextAreaElement;
  const sheet = () => screen.queryByRole("dialog", { name: "Hand something in" });
  const reopen = (user: ReturnType<typeof userEvent.setup>) => user.click(screen.getByRole("button", { name: "Open the sheet" }));
  const close = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.keyboard("{Escape}");
    await waitFor(() => expect(sheet()).toBeNull());
  };
  const drop = (name: string) => fireEvent.drop(toBox(), { dataTransfer: { files: [FILE(name)] } });

  /** A sheet that can be opened and closed, and a server that answers only when it is let to. */
  async function begin(first = "Call the printer") {
    const waiting: Array<(with_?: Refuse) => void> = [];
    function Page() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Open the sheet
          </button>
          {open && <HandIn onClose={() => setOpen(false)} />}
        </>
      );
    }
    const user = userEvent.setup();
    const calls = fakeApi({
      "POST handin/sheet": (body: unknown) => new Promise((done) => waiting.push((refusal) => done(refusal ?? handed(body)))),
      "GET projects": () => PROJECTS,
      "GET ai/accounts": () => TWO_ACCOUNTS,
    });
    renderApp(<Page />);
    await reopen(user);
    if (first) await user.type(toBox(), first);
    const send = async () => {
      const before = waiting.length;
      await clickHandIn(user);
      await waitFor(() => expect(waiting).toHaveLength(before + 1));
    };
    const answer = async (refusal?: Refuse) => {
      await act(async () => waiting[waiting.length - 1](refusal));
    };
    const saidOf = (n: number) => sheets(calls)[n];
    return { user, calls, send, answer, saidOf };
  }

  test("words added in the open sheet stay, told apart from what went, and go in by themselves", async () => {
    const { user, send, answer, saidOf, calls } = await begin();
    await send();
    await user.type(toBox(), " and the binder");
    expect(screen.getByRole("button", { name: "Hand in" })).toBeDisabled();
    await answer();
    expect(await screen.findByText(HERE)).toBeInTheDocument();
    expect(screen.getByText(/^Handed in\./)).toBeInTheDocument();
    expect(toBox()).toHaveValue("and the binder");
    await send();
    await answer();
    await waitFor(() => expect(sheet()).toBeNull());
    expect(sheets(calls)).toHaveLength(2);
    expect([saidOf(0).note, saidOf(1).note]).toEqual(["Call the printer", "and the binder"]);
    expect(saidOf(0).key).not.toBe(saidOf(1).key);
  });

  for (const closed of [false, true]) {
    test(`words added after it was closed and opened again stay${closed ? ", also closed once more" : ""}`, async () => {
      const { user, send, answer, calls } = await begin();
      await send();
      await close(user);
      await reopen(user);
      expect(toBox()).toHaveValue("Call the printer");
      expect(screen.getByRole("button", { name: "Hand in" })).toBeDisabled(); // the same thing is never sent twice
      await user.type(toBox(), " and the binder");
      if (closed) await close(user);
      await answer();
      if (closed) {
        expect(await screen.findByText(/^Handed in\..* What you added after you pressed is kept\./)).toBeInTheDocument();
        await reopen(user);
      }
      expect(await screen.findByText(HERE)).toBeInTheDocument();
      expect(toBox()).toHaveValue("and the binder");
      expect(sheets(calls)).toHaveLength(1);
    });
  }

  test("a sheet opened again with nothing added closes when the answer comes, and holds nothing after", async () => {
    const { user, send, answer } = await begin();
    await send();
    await close(user);
    await reopen(user);
    await answer();
    await waitFor(() => expect(sheet()).toBeNull());
    await reopen(user);
    expect(toBox()).toHaveValue("");
    expect(screen.queryByText(HERE)).toBeNull();
  });

  test("a file added meanwhile waits for its own press, and one on its way can't be taken back out", async () => {
    const { user, send, answer, saidOf } = await begin("");
    drop("first.txt");
    await send();
    expect(screen.queryByRole("button", { name: "Remove first.txt" })).toBeNull();
    drop("second.txt");
    await answer();
    expect(await screen.findByText(HERE)).toBeInTheDocument();
    expect(screen.getByText("first.txt").closest("li")).toHaveTextContent("Read and handed in");
    expect(screen.getByText("second.txt").closest("li")).toHaveTextContent("Waits for Hand in");
    await send();
    await answer();
    expect(saidOf(1).files.map((f) => f.name)).toEqual(["second.txt"]);
    await user.click(screen.getByRole("button", { name: "Done" }));
  });

  test("their own line typed meanwhile stays as their words", async () => {
    const { user, send, answer, saidOf } = await begin("");
    await paste(user, "Dana Lark: When do the proofs go out?");
    await send();
    await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "tell Dana Friday");
    await answer();
    expect(await screen.findByText(HERE)).toBeInTheDocument();
    expect(toBox()).toHaveValue("tell Dana Friday");
    await send();
    expect(saidOf(1)).toMatchObject({ note: "tell Dana Friday", pasted: "" });
    await answer();
  });

  test("a choice made meanwhile stays, and the sheet says it went without it", async () => {
    const { user, send, answer, saidOf } = await begin();
    await send();
    await user.selectOptions(screen.getByLabelText("Which AI accounts may read this?"), "restricted");
    await answer();
    expect(await screen.findByText(/without what you chose after that/)).toBeInTheDocument();
    expect(screen.getByLabelText("Which AI accounts may read this?")).toHaveValue("restricted");
    expect(toBox()).toHaveValue("");
    expect(saidOf(0)).not.toHaveProperty("data_level");
  });

  test("words that went and were changed since are all still there, and said to be changed", async () => {
    const { user, send, answer } = await begin();
    await send();
    await user.clear(toBox());
    await user.type(toBox(), "Call the binder");
    await answer();
    expect(await screen.findByText(/You changed it after that, so all of it is still here/)).toBeInTheDocument();
    expect(toBox()).toHaveValue("Call the binder");
  });

  for (const again of [false, true]) {
    test(`after a refusal every word is there and can be changed${again ? ", in the sheet that was opened again" : ""}`, async () => {
      const { user, send, answer, saidOf } = await begin();
      await send();
      if (again) {
        await close(user);
        await reopen(user);
      }
      await user.type(toBox(), " today");
      await answer(new Refuse(422, "The words are too long."));
      expect(await screen.findByRole("alert")).toHaveTextContent("Nothing was handed in. The words are too long.");
      expect(toBox()).toHaveValue("Call the printer today");
      await send();
      expect(saidOf(1).note).toBe("Call the printer today");
      await answer();
      await waitFor(() => expect(sheet()).toBeNull());
    });
  }

  test("Cancel while it is on its way lets it go: nothing is kept, whatever the answer", async () => {
    const { user, send, answer } = await begin();
    await send();
    await user.type(toBox(), " today");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await answer();
    await reopen(user);
    expect(toBox()).toHaveValue("");
  });
});

describe("closing the sheet keeps what was in it (S-2842)", () => {
  function Sheet(props: { paste?: { text: string; files: File[] } }) {
    const [open, setOpen] = useState<"plain" | "paste" | null>(null);
    return (
      <>
        <button type="button" onClick={() => setOpen("plain")}>
          Open the sheet
        </button>
        <button type="button" onClick={() => setOpen("paste")}>
          Paste on the page
        </button>
        {open && <HandIn paste={open === "paste" ? props.paste : undefined} onClose={() => setOpen(null)} />}
      </>
    );
  }
  const PASTED = "From: Dana Lark\nSubject: Proofs\nWhen do the proofs go out?";
  function open(extra: Parameters<typeof fakeApi>[0] = {}) {
    const user = userEvent.setup();
    const calls = fakeApi({ "POST handin/sheet": handed, "GET projects": () => PROJECTS, "GET ai/accounts": () => TWO_ACCOUNTS, ...extra });
    renderApp(<Sheet paste={{ text: "Alex Rivers: ship it", files: [] }} />);
    return { user, calls };
  }
  const sheet = () => screen.queryByRole("dialog", { name: "Hand something in" });
  const openIt = (user: ReturnType<typeof userEvent.setup>) => user.click(screen.getByRole("button", { name: "Open the sheet" }));

  const WAYS: Array<[string, (user: ReturnType<typeof userEvent.setup>) => Promise<void> | void]> = [
    ["the X", (user) => user.click(screen.getByRole("button", { name: "Close" }))],
    ["Esc", (user) => user.keyboard("{Escape}")],
    ["a click outside", (user) => user.click(document.querySelector<HTMLElement>("[data-modal-open]")!.parentElement!)],
    ["the browser's Back", () => window.history.back()],
  ];
  for (const [way, close] of WAYS) {
    test(`${way} closes it at once with words and a file in it, and they are there when it is opened again`, async () => {
      const { user, calls } = open();
      await openIt(user);
      await paste(user, PASTED);
      expect(screen.getByText(/^From Dana Lark\./)).toBeInTheDocument();
      expect(screen.queryByText(/Said by/)).toBeNull();
      await user.type(screen.getByLabelText("Anything to do with it? (optional)"), "answer it");
      fireEvent.drop(screen.getByLabelText("Paste or type it here"), { dataTransfer: { files: [new File(["y"], "plan.pdf", { type: "application/pdf" })] } });
      await close(user);
      await waitFor(() => expect(sheet()).toBeNull());
      expect(screen.getByText("What you had is kept. Open Hand something in to go on with it.")).toBeInTheDocument();
      await openIt(user);
      expect(screen.queryByText(/What you had is kept/)).toBeNull(); // what it said no longer holds
      expect(screen.getByLabelText("Paste or type it here")).toHaveValue(PASTED);
      expect(screen.getByText("plan.pdf")).toBeInTheDocument();
      await clickHandIn(user);
      // The pasted words are still somebody else's, and only the person's own line is their note.
      await waitFor(() => expect(sent(calls)).toEqual({ note: "answer it", pasted: PASTED, files: ["plan.pdf"] }));
      // Handed in, it is kept no longer.
      await user.click(screen.getByRole("button", { name: "Done" }));
      await openIt(user);
      expect(screen.getByLabelText("Paste or type it here")).toHaveValue("");
    });
  }

  test("Discard on the message lets it go, and so does Cancel", async () => {
    const { user } = open();
    for (const drop of ["Discard", "Cancel"]) {
      await openIt(user);
      await user.type(screen.getByLabelText("Paste or type it here"), "Call the printer");
      if (drop === "Discard") await user.keyboard("{Escape}");
      await user.click(await screen.findByRole("button", { name: drop }));
      await waitFor(() => expect(sheet()).toBeNull());
      await openIt(user);
      expect(screen.getByLabelText("Paste or type it here")).toHaveValue("");
      await user.keyboard("{Escape}");
      await waitFor(() => expect(sheet()).toBeNull());
      expect(screen.queryByText(/What you had is kept/)).toBeNull(); // an empty sheet leaves nothing to say
    }
  });

  test("a paste taken from the page is its own sheet, and neither one takes the other's place", async () => {
    const { user } = open();
    await openIt(user);
    await user.type(screen.getByLabelText("Paste or type it here"), "Call the printer");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(sheet()).toBeNull());
    await user.click(screen.getByRole("button", { name: "Paste on the page" }));
    expect(screen.getByLabelText("Paste or type it here")).toHaveValue("Alex Rivers: ship it");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(sheet()).toBeNull());
    await openIt(user);
    expect(screen.getByLabelText("Paste or type it here")).toHaveValue("Alex Rivers: ship it");
    expect(screen.getByLabelText("Paste or type it here")).toHaveAttribute("readonly");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await openIt(user);
    expect(screen.getByLabelText("Paste or type it here")).toHaveValue("Call the printer");
  });

  test("closed while it was on its way, a refusal is said and nothing is lost, and what went through is not kept", async () => {
    let answer: (() => void) | null = null;
    let refuse = true;
    const { user } = open({
      "POST handin/sheet": async (body: unknown) => {
        await new Promise<void>((done) => (answer = done));
        answer = null;
        if (refuse) return new Refuse(422, "The words are too long.");
        return handed(body);
      },
    });
    await openIt(user);
    await user.type(screen.getByLabelText("Paste or type it here"), "Call the printer");
    await clickHandIn(user);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(sheet()).toBeNull());
    await waitFor(() => expect(answer).not.toBeNull());
    answer!();
    expect(await screen.findByText("Nothing was handed in. The words are too long. What you had is kept. Open Hand something in to go on with it.")).toBeInTheDocument();
    refuse = false;
    await openIt(user);
    expect(screen.getByLabelText("Paste or type it here")).toHaveValue("Call the printer");
    await clickHandIn(user);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(sheet()).toBeNull());
    await waitFor(() => expect(answer).not.toBeNull());
    answer!();
    await waitFor(() => expect(screen.queryByText(/What you had is kept/)).toBeNull());
    await openIt(user);
    expect(screen.getByLabelText("Paste or type it here")).toHaveValue("");
  });
});
