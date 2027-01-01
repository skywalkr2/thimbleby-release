import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { Refuse, fakeApi, renderApp, statusFixture } from "../test-utils";
import { joinPath } from "./FolderPicker";
import { WelcomeBackup } from "./WelcomeBackup";

const enc = encodeURIComponent;
const ME = { name: "me", path: "/home/me", home: true };
const DRIVE = { name: "Drive", path: "/home/me/Drive", home: false };
const TARGETS = {
  key: "storage.backups.targets",
  file: "storage",
  group: "storage.backups",
  description: "Where full backups go.",
  type: "other",
  options: [],
  value: [{ path: "/mnt/first", label: "Old drive" }],
  default: [],
  source: "file",
  locked: false,
  basic: false,
  editable: false,
};

/** The folder the list answers with when the person opens it, and uses as shown. */
let listing = "";

function api(extra: Record<string, (body: unknown, query?: URLSearchParams) => unknown> = {}) {
  return fakeApi({
    "GET settings": () => ({ fingerprint: "fp-1", items: [TARGETS] }),
    "GET setup/folders": () => ({ path: listing, parent: null, folders: [], trail: [{ name: listing, path: listing, home: false }] }),
    "GET setup/folder-check": (_body, query) => ({ path: query?.get("path"), ok: true, problem: null, free_mb: null }),
    ...extra,
  });
}

const open = (local = true) => renderApp(<WelcomeBackup local={local} />);

type User = ReturnType<typeof userEvent.setup>;
/** The folder box: with a folder already chosen it is behind "Choose another folder…". On the person's own computer it
 * shows the folder and takes no typing; the folder is picked from the list. */
async function folderBox(user: User) {
  const other = (await screen.findByRole("radio", { name: /Choose another folder/ })) as HTMLInputElement;
  if (!other.checked) await user.click(other);
  return screen.findByLabelText("Folder");
}

/** Picks a folder the way a person does: opens the list, which shows `path`, and uses it. */
async function chooseFolder(user: User, path: string) {
  await folderBox(user);
  listing = path;
  await user.click(screen.getByRole("button", { name: "Choose a folder" }));
  const dialog = await screen.findByRole("dialog", { name: "Choose a folder" });
  const use = await within(dialog).findByRole("button", { name: "Use this folder" });
  await waitFor(() => expect(use).toBeEnabled());
  await user.click(use);
  await waitFor(() => expect(screen.getByLabelText("Folder")).toHaveValue(path));
}

test("Check says in words whether the folder will do, and how much room it has", async () => {
  const user = userEvent.setup();
  api({
    [`GET setup/folder-check?path=${enc("/mnt/good")}`]: () => ({ path: "/mnt/good", ok: true, problem: null, free_mb: 12288 }),
    [`GET setup/folder-check?path=${enc("/mnt/bad")}`]: () => ({ path: "/mnt/bad", ok: false, problem: "It is inside the workspace.", free_mb: null }),
  });
  open();
  await chooseFolder(user, "/mnt/good");
  expect(await screen.findByText("That folder works. 12.0 GB free.")).toBeInTheDocument();
  await chooseFolder(user, "/mnt/bad");
  expect(await screen.findByText("That folder won't work: It is inside the workspace.")).toBeInTheDocument();
  expect(screen.queryByText(/That folder works/)).toBeNull();
  // The reason is said once, and Continue waits for a folder that works instead of finding it out again on the press.
  expect(screen.getAllByText(/inside the workspace/)).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Back up now" })).toBeDisabled();
  expect(screen.getByText("Choose a folder that works to go on.")).toBeInTheDocument();
});

test("the folder box takes no typing on the person's own computer", async () => {
  const user = userEvent.setup();
  api();
  open();
  expect(await folderBox(user)).toHaveAttribute("readonly");
  await user.type(screen.getByLabelText("Folder"), "/mnt/typed");
  expect(screen.getByLabelText("Folder")).toHaveValue("");
});

test("an app that is not on this computer takes the folder as a typed address", async () => {
  const user = userEvent.setup();
  api();
  open(false);
  await user.type(await folderBox(user), "/mnt/typed");
  expect(screen.getByLabelText("Folder")).toHaveValue("/mnt/typed");
});

test("the folders backups already go to are listed", async () => {
  api();
  open();
  expect(await screen.findByText("Old drive: /mnt/first")).toBeInTheDocument();
});

test("the folder step has no name field, and its hint names the cloud drives from the app's own list", async () => {
  const user = userEvent.setup();
  api({ "GET setup/backup-folders": () => ({ folders: [{ name: "Drive A", recommended: true, account: "", work: false }], names: ["Drive A", "Drive B"], shown: "Backups" }) });
  open();
  await folderBox(user);
  expect(screen.queryByLabelText(/Name for this folder/)).toBeNull();
  expect(await screen.findByText("Pick a folder in a cloud drive (Drive A, Drive B), on a USB drive or on a network drive.")).toBeInTheDocument();
});

test("Save sends the path and the fingerprint, and says where backups will go", async () => {
  const user = userEvent.setup();
  const calls = api({ "POST setup/backup-folder": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }) });
  open();
  await chooseFolder(user, "/mnt/new");
  await user.click(screen.getByRole("button", { name: "Back up now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST setup/backup-folder")).toBe(true));
  expect(calls.find((c) => c.route === "POST setup/backup-folder")!.body).toEqual({
    path: "/mnt/new",
    label: "",
    fingerprint: "fp-1",
  });
  expect(await screen.findByText("Backups will go to new.")).toBeInTheDocument();
  // The folder is saved and the raw box goes away again.
  await waitFor(() => expect(screen.queryByLabelText("Folder")).toBeNull());
});

test("the step is done when the server has answered, whatever the screens' own reads still take", async () => {
  const user = userEvent.setup();
  let saved = false;
  api({
    "POST setup/backup-folder": () => {
      saved = true;
      return { changes: [], fingerprint: "fp-2", needs_restart: false };
    },
    // The read after the save (and every one behind it) never answers within the test.
    "GET settings": () => (saved ? new Promise(() => undefined) : { fingerprint: "fp-1", items: [TARGETS] }),
  });
  open();
  await chooseFolder(user, "/mnt/new");
  await user.click(screen.getByRole("button", { name: "Back up now" }));
  await waitFor(() => expect(screen.queryByLabelText("Folder")).toBeNull());
});

test("a refused folder shows the server's words and keeps what was chosen", async () => {
  const user = userEvent.setup();
  api({ "POST setup/backup-folder": () => new Refuse(409, "Backups already go to that folder.") });
  open();
  await chooseFolder(user, "/mnt/first");
  await user.click(screen.getByRole("button", { name: "Back up now" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Backups already go to that folder.");
  expect(screen.getByLabelText("Folder")).toHaveValue("/mnt/first");
});

test("an app that is not on this computer has no folder list to choose from", async () => {
  const user = userEvent.setup();
  api();
  open(false);
  await folderBox(user);
  expect(screen.queryByRole("button", { name: "Choose a folder" })).toBeNull();
});

test("choosing a folder: open folders, go up, use the one shown, and it is checked", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET setup/folders": () => ({ path: "/home/me", parent: null, folders: ["Documents", "Drive"], home: true, trail: [ME] }),
    [`GET setup/folders?path=${enc("/home/me/Drive")}`]: () => ({ path: "/home/me/Drive", parent: "/home/me", folders: ["Backups"], trail: [ME, DRIVE] }),
    [`GET setup/folders?path=${enc("/home/me")}`]: () => ({ path: "/home/me", parent: null, folders: ["Documents", "Drive"], home: true, trail: [ME] }),
    [`GET setup/folders?path=${enc("/home/me/Drive/Backups")}`]: () => ({
      path: "/home/me/Drive/Backups",
      parent: "/home/me/Drive",
      folders: [],
      trail: [ME, DRIVE, { name: "Backups", path: "/home/me/Drive/Backups", home: false }],
    }),
    [`GET setup/folder-check?path=${enc("/home/me/Drive/Backups")}`]: () => ({ path: "/home/me/Drive/Backups", ok: true, problem: null, free_mb: 500 }),
  });
  open();
  await folderBox(user);
  const choose = await screen.findByRole("button", { name: "Choose a folder" });
  await user.click(choose);
  const dialog = await screen.findByRole("dialog", { name: "Choose a folder" });
  // The chooser opens at the home folder, named in words rather than by its address.
  expect(await within(dialog).findByText("Your home folder")).toBeInTheDocument();
  expect(within(dialog).queryByText(/\/home\/me$/)).toBeNull();
  await user.click(within(dialog).getByRole("button", { name: "Drive" }));
  const crumbs = await within(dialog).findByRole("navigation", { name: "Where you are" });
  // The way down is a breadcrumb: the home folder named in words, then each folder, the last one plain.
  expect(within(crumbs).getByRole("button", { name: "Your home folder" })).toBeInTheDocument();
  expect(within(crumbs).getByText("Drive")).toHaveAttribute("aria-current", "location");
  await waitFor(() => expect(dialog.querySelector("[data-folder-here]")).toHaveFocus());
  await user.click(within(dialog).getByRole("button", { name: "Go up one folder" }));
  expect(await within(dialog).findByText("Your home folder")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Drive" }));
  // A step of the breadcrumb goes back to that folder at once.
  await user.click(await within(await within(dialog).findByRole("navigation", { name: "Where you are" })).findByRole("button", { name: "Your home folder" }));
  expect(await within(dialog).findByRole("button", { name: "Drive" })).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Drive" }));
  await user.click(await within(dialog).findByRole("button", { name: "Backups" }));
  expect(await within(dialog).findByText("There are no folders here.")).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: "Use this folder" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(screen.getByLabelText("Folder")).toHaveValue("/home/me/Drive/Backups");
  expect(await screen.findByText("That folder works. 500 MB free.")).toBeInTheDocument();
  await waitFor(() => expect(choose).toHaveFocus());
  expect(calls.filter((c) => c.route.startsWith("GET setup/folders?path=")).map((c) => c.route.split("=")[1])).toEqual(
    ["/home/me/Drive", "/home/me", "/home/me/Drive", "/home/me", "/home/me/Drive", "/home/me/Drive/Backups"].map(enc),
  );
});

test("a folder that did not check out is not where the list starts", async () => {
  const user = userEvent.setup();
  api({
    [`GET setup/folder-check?path=${enc("/nowhere")}`]: () => ({ path: "/nowhere", ok: false, problem: "No such folder.", free_mb: null }),
    [`GET setup/folders?path=${enc("/nowhere")}`]: () => new Refuse(400, "That folder doesn't exist."),
    "GET setup/folders": (_body, query) =>
      query?.get("path") ? new Refuse(400, "That folder doesn't exist.") : { path: listing, parent: null, folders: [], home: true, trail: [{ ...ME, path: listing }] },
  });
  open();
  await chooseFolder(user, "/nowhere");
  await screen.findByText(/That folder won't work/);
  await user.click(screen.getByRole("button", { name: "Choose a folder" }));
  // A folder that isn't a good one is not where the list starts: it starts at home.
  expect(await screen.findByText("Your home folder")).toHaveAttribute("aria-current", "location");
});

test("up from the home folder is This computer, which lists the other drives; one opens and a folder on it is used, and the same disk is said (S-1800)", async () => {
  const user = userEvent.setup();
  const USB = { name: "USB STICK", path: "/media/me/USB STICK", home: false };
  const calls = api({
    "GET setup/folders": () => ({ path: "/home/me", parent: null, folders: ["Documents"], home: true, trail: [ME] }),
    "GET setup/folders?top=true": () => ({ path: "", parent: null, folders: [], top: true, places: [ME, USB], trail: [] }),
    [`GET setup/folders?path=${enc(USB.path)}`]: () => ({ path: USB.path, parent: null, folders: ["Backups"], trail: [USB] }),
    [`GET setup/folders?path=${enc(`${USB.path}/Backups`)}`]: () => ({ path: `${USB.path}/Backups`, parent: USB.path, folders: [], trail: [USB, { name: "Backups", path: `${USB.path}/Backups`, home: false }] }),
    [`GET setup/folders?path=${enc("/home/me/Documents")}`]: () => ({ path: "/home/me/Documents", parent: "/home/me", folders: [], trail: [ME, { name: "Documents", path: "/home/me/Documents", home: false }] }),
    [`GET setup/folder-check?path=${enc(`${USB.path}/Backups`)}`]: () => ({ path: `${USB.path}/Backups`, ok: true, problem: null, free_mb: 500, same_disk: false }),
    [`GET setup/folder-check?path=${enc("/home/me/Documents")}`]: () => ({ path: "/home/me/Documents", ok: true, problem: null, free_mb: 500, same_disk: true }),
  });
  open();
  await folderBox(user);
  const choose = await screen.findByRole("button", { name: "Choose a folder" });
  await user.click(choose);
  let dialog = await screen.findByRole("dialog", { name: "Choose a folder" });
  await within(dialog).findByText("Your home folder");
  // Up from home is the computer's top level: the home folder and the drive plugged in. Nothing there is used as a folder.
  await user.click(within(dialog).getByRole("button", { name: "Go up one folder" }));
  const places = await within(dialog).findByRole("list", { name: "Your home folder and other drives" });
  expect(within(places).getByRole("button", { name: "Your home folder" })).toBeInTheDocument();
  expect(within(dialog).getByText("This computer")).toHaveAttribute("aria-current", "location");
  expect(within(dialog).getByRole("button", { name: "Use this folder" })).toBeDisabled();
  expect(within(dialog).getByRole("button", { name: "Go up one folder" })).toBeDisabled();
  await user.click(within(places).getByRole("button", { name: "USB STICK" }));
  await user.click(await within(dialog).findByRole("button", { name: "Backups" }));
  await within(dialog).findByText("There are no folders here.");
  await user.click(within(dialog).getByRole("button", { name: "Use this folder" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(screen.getByLabelText("Folder")).toHaveValue(`${USB.path}/Backups`);
  expect(await screen.findByText("That folder works. 500 MB free.")).toBeInTheDocument();
  expect(screen.queryByText(/same disk/)).toBeNull();
  // A folder on the same disk as the work is allowed, and said plainly.
  await user.click(choose);
  dialog = await screen.findByRole("dialog", { name: "Choose a folder" });
  await user.click(await within(dialog).findByRole("button", { name: "This computer" }));
  await user.click(await within(await within(dialog).findByRole("list", { name: "Your home folder and other drives" })).findByRole("button", { name: "Your home folder" }));
  await user.click(await within(dialog).findByRole("button", { name: "Documents" }));
  await within(dialog).findByText("There are no folders here.");
  await user.click(within(dialog).getByRole("button", { name: "Use this folder" }));
  expect(await screen.findByText(/That folder works\. 500 MB free\. It is on the same disk as your work/)).toBeInTheDocument();
  expect(calls.some((c) => c.route === "GET setup/folders?top=true")).toBe(true);
});

test("when a folder can't be listed the reason shows, and Start from the beginning recovers", async () => {
  const user = userEvent.setup();
  api({
    [`GET setup/folder-check?path=${enc("/gone")}`]: () => ({ path: "/gone", ok: true, problem: null, free_mb: 10 }),
    [`GET setup/folders?path=${enc("/gone")}`]: () => new Refuse(400, "That folder doesn't exist."),
    "GET setup/folders": (_body, query) =>
      query?.get("path") ? new Refuse(400, "That folder doesn't exist.") : { path: listing, parent: null, folders: [], home: true, trail: [{ ...ME, path: listing }] },
  });
  open();
  await chooseFolder(user, "/gone");
  await screen.findByText(/That folder works/);
  await user.click(screen.getByRole("button", { name: "Choose a folder" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("That folder doesn't exist.");
  await user.click(screen.getByRole("button", { name: "Start from the beginning" }));
  expect(await screen.findByText("Your home folder")).toBeInTheDocument();
});

test("folder addresses are joined with the separator the address already uses", () => {
  expect(joinPath("/a/b", "c")).toBe("/a/b/c");
  expect(joinPath("/", "c")).toBe("/c");
  expect(joinPath("C:\\Users", "me")).toBe("C:\\Users\\me");
  expect(joinPath("C:\\", "me")).toBe("C:\\me");
});

describe("the first backup", () => {
  const statusWith = (backup: Partial<S["BackupStatus"]>) => ({
    "GET status": () => statusFixture({}, { backup: { configured: true, folder: "/mnt/drive", ...backup } }),
  });

  test("while the first backup is being made the screen says so, and it asks for nothing", async () => {
    api(statusWith({}));
    open();
    expect(await screen.findByText("Making the first backup…")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  // S-1130: the key made at setup was never said to be saved and the app was closed: the screen says so and offers both ways on.
  test("a key still waiting to be saved after a restart is shown again on request, or replaced, before the first copy", async () => {
    const user = userEvent.setup();
    const calls = api({
      ...statusWith({ configured: true, key_pending: true, needs_attention: true, last_error: "waiting" }),
      "POST setup/backup-key/show": () => ({ made: "waiting-key-for-the-test" }),
      "POST setup/backup-key/replace": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false, made: "new-key-for-the-test" }),
      "POST setup/backup-first": () => ({ started: true }),
    });
    renderApp(<WelcomeBackup local settings saveLabel="Use this folder for backups" />);
    expect(await screen.findByText(/hasn't been saved yet, so nothing is copied/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Show my key" }));
    expect(await screen.findByDisplayValue("waiting-key-for-the-test")).toHaveAttribute("readonly");
    expect(calls.some((c) => c.route === "POST setup/backup-first")).toBe(false);
    await user.click(screen.getByRole("button", { name: "I've saved it" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/backup-first")).toBe(true));
  });

  test("a waiting key can be replaced, and the new one is what is shown", async () => {
    const user = userEvent.setup();
    const calls = api({
      ...statusWith({ configured: true, key_pending: true, needs_attention: true, last_error: "waiting" }),
      "POST setup/backup-key/replace": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false, made: "new-key-for-the-test" }),
    });
    renderApp(<WelcomeBackup local settings saveLabel="Use this folder for backups" />);
    await user.click(await screen.findByRole("button", { name: "Make a new key" }));
    expect(await screen.findByDisplayValue("new-key-for-the-test")).toBeInTheDocument();
    expect(calls.find((c) => c.route === "POST setup/backup-key/replace")?.body).toEqual({ fingerprint: "fp-1" });
  });

  test("once it is made the screen says: First backup made", async () => {
    api(statusWith({ last_success: "2026-10-12T10:00:00Z", age_hours: 0.1 }));
    open();
    expect(await screen.findByText("First backup made.")).toBeInTheDocument();
  });

  test("a first backup that failed shows why, in words, as an alert", async () => {
    api(statusWith({ last_error: "The drive isn't connected." }));
    open();
    expect(await screen.findByRole("alert")).toHaveTextContent("The first backup didn't work: The drive isn't connected.");
  });

  test("with no folder chosen there is no backup line", async () => {
    api({ "GET settings": () => ({ fingerprint: "fp-1", items: [] }), "GET status": () => statusFixture() });
    open();
    await screen.findByLabelText("Folder");
    expect(document.querySelector("[data-first-backup]")).toBeNull();
  });
});

describe("the cloud drives found on this computer", () => {
  const NONE = { "GET settings": () => ({ fingerprint: "fp-1", items: [] }) };
  const drives = (...names: string[]) => ({
    "GET setup/backup-folders": () => ({ folders: names.map((name, n) => ({ name, recommended: n === 0, account: "", work: false })), shown: "Backups › Example App" }),
  });

  test("a work account's drive names its account, is never recommended or chosen for the person, and has no button until picked", async () => {
    const user = userEvent.setup();
    const calls = api({
      ...NONE,
      "GET setup/backup-folders": () => ({
        folders: [{ name: "Drive One", recommended: false, account: "Acme", work: true }],
        shown: "Backups › Example App",
      }),
      "POST setup/backup-folder/cloud": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }),
    });
    renderApp(<WelcomeBackup local settings saveLabel="Use this folder for backups" />);
    const work = await screen.findByRole("radio", { name: /Drive One · work \(Acme\)/ });
    expect(work).not.toBeChecked();
    expect(work.closest("label")).not.toHaveTextContent("Recommended");
    expect(screen.getByText(/A work account's drive isn't chosen for you/)).toBeInTheDocument();
    // In Settings there is no disabled save button before a choice; choosing the drive brings it.
    expect(screen.queryByRole("button", { name: "Use this folder for backups" })).toBeNull();
    await user.click(work);
    await user.click(await screen.findByRole("button", { name: "Use this folder for backups" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST setup/backup-folder/cloud")?.body).toEqual({ name: "Drive One", account: "Acme", fingerprint: "fp-1" }));
  });

  test("they are offered by name with the path as plain names, the first recommended, and nothing raw", async () => {
    api({ ...NONE, ...drives("Drive One", "Drive Two") });
    open();
    const first = await screen.findByRole("radio", { name: /Drive One/ });
    expect(first).toBeChecked();
    expect(first.closest("label")).toHaveTextContent("Backups › Example App");
    expect(first.closest("label")).toHaveTextContent("Recommended");
    const second = screen.getByRole("radio", { name: /Drive Two/ });
    expect(second).not.toBeChecked();
    expect(second.closest("label")).not.toHaveTextContent("Recommended");
    expect(screen.getByRole("radio", { name: /Choose another folder/ }).closest("label")).toHaveTextContent("in a cloud drive, on a USB drive or on a network drive");
    // The raw folder box and its buttons wait behind "Choose another folder".
    expect(screen.queryByLabelText("Folder")).toBeNull();
    expect(screen.queryByRole("button", { name: "Choose a folder" })).toBeNull();
  });

  // S-1140: left out in setup, then Settings: a drive found is a suggestion, never a chosen destination.
  test("in Settings a drive found is offered but not chosen, and nothing can be saved until the person picks it", async () => {
    const user = userEvent.setup();
    const calls = api({
      ...NONE,
      ...drives("Drive One", "Drive Two"),
      "POST setup/backup-folder/cloud": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }),
    });
    renderApp(<WelcomeBackup local settings saveLabel="Use this folder for backups" />);
    const first = await screen.findByRole("radio", { name: /Drive One/ });
    expect(first).not.toBeChecked();
    expect(screen.getByRole("radio", { name: /Drive Two/ })).not.toBeChecked();
    expect(screen.queryByRole("button", { name: "Use this folder for backups" })).toBeNull();
    expect(calls.some((c) => c.route.startsWith("POST"))).toBe(false);
    await user.click(first);
    await user.click(await screen.findByRole("button", { name: "Use this folder for backups" }));
    await waitFor(() => expect(calls.find((c) => c.route === "POST setup/backup-folder/cloud")?.body).toEqual({ name: "Drive One", account: "", fingerprint: "fp-1" }));
  });

  test("Back up now makes the drive's folder, saves it and says where backups will go", async () => {
    const user = userEvent.setup();
    const calls = api({
      ...NONE,
      ...drives("Drive One", "Drive Two"),
      "POST setup/backup-folder/cloud": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }),
    });
    open();
    await user.click(await screen.findByRole("radio", { name: /Drive Two/ }));
    await user.click(screen.getByRole("button", { name: "Back up now" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/backup-folder/cloud")).toBe(true));
    expect(calls.find((c) => c.route === "POST setup/backup-folder/cloud")!.body).toEqual({ name: "Drive Two", account: "", fingerprint: "fp-1" });
    expect(calls.some((c) => c.route === "POST setup/backup-folder")).toBe(false);
    expect(await screen.findByText("Backups will go to Drive Two · personal.")).toBeInTheDocument();
  });

  test("a drive chosen with no key shows the key made once, makes no copy until it is saved, and then asks for the first one", async () => {
    const user = userEvent.setup();
    const calls = api({
      ...NONE,
      ...drives("Drive One"),
      "POST setup/backup-folder/cloud": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false, made: "made-key-for-the-test" }),
      "POST setup/backup-first": () => ({ started: true }),
    });
    renderApp(<WelcomeBackup local settings saveLabel="Use this folder for backups" />);
    await user.click(await screen.findByRole("radio", { name: /Drive One/ }));
    await user.click(await screen.findByRole("button", { name: "Use this folder for backups" }));
    const key = await screen.findByDisplayValue("made-key-for-the-test");
    expect(key).toHaveAttribute("readonly");
    expect(screen.getByText(/Save this key in a password manager/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy key" })).toBeInTheDocument();
    // The first copy waits for the person's yes: nothing asked for it yet.
    expect(calls.some((c) => c.route === "POST setup/backup-first")).toBe(false);
    await user.click(screen.getByRole("button", { name: "I've saved it" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/backup-first")).toBe(true));
    await waitFor(() => expect(screen.queryByDisplayValue("made-key-for-the-test")).toBeNull());
  });

  test("a key already set is not shown and asks for nothing more", async () => {
    const user = userEvent.setup();
    const calls = api({
      ...NONE,
      ...drives("Drive One"),
      "POST setup/backup-folder/cloud": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false, made: null }),
    });
    renderApp(<WelcomeBackup local settings saveLabel="Use this folder for backups" />);
    await user.click(await screen.findByRole("radio", { name: /Drive One/ }));
    await user.click(await screen.findByRole("button", { name: "Use this folder for backups" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/backup-folder/cloud")).toBe(true));
    expect(screen.queryByRole("button", { name: "I've saved it" })).toBeNull();
    expect(calls.some((c) => c.route === "POST setup/backup-first")).toBe(false);
  });

  test("another folder shows the box and sends the path, never the drive route", async () => {
    const user = userEvent.setup();
    const calls = api({ ...NONE, ...drives("Drive One"), "POST setup/backup-folder": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }) });
    open();
    await user.click(await screen.findByRole("radio", { name: /Choose another folder/ }));
    expect(screen.getByRole("button", { name: "Back up now" })).toBeDisabled();
    expect(screen.getByText("Choose a folder to go on.")).toBeInTheDocument();
    await chooseFolder(user, "/mnt/usb");
    await user.click(screen.getByRole("button", { name: "Back up now" }));
    await waitFor(() => expect(calls.some((c) => c.route === "POST setup/backup-folder")).toBe(true));
    expect(calls.some((c) => c.route === "POST setup/backup-folder/cloud")).toBe(false);
  });

  test("with none found it says so and asks for a folder", async () => {
    api({ ...NONE, ...drives() });
    open();
    expect(await screen.findByText(/No cloud drive found\? Use a USB drive, or skip for now/)).toBeInTheDocument();
    expect(screen.getByLabelText("Folder")).toBeInTheDocument();
    // It never says none was found and then tells the person to pick a folder in their cloud drive.
    expect(screen.queryByText(/in a cloud drive/)).toBeNull();
  });

  test("a refused drive shows the server's words", async () => {
    const user = userEvent.setup();
    api({ ...NONE, ...drives("Drive One"), "POST setup/backup-folder/cloud": () => new Refuse(400, "That drive isn't on this computer. Choose another folder.") });
    open();
    await screen.findByRole("radio", { name: /Drive One/ });
    await user.click(screen.getByRole("button", { name: "Back up now" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That drive isn't on this computer.");
  });
});

test("New folder makes a folder inside the one shown and goes into it", async () => {
  const user = userEvent.setup();
  const calls = api({
    "GET setup/folders": () => ({ path: "/home/me", parent: null, folders: [], home: true, trail: [ME] }),
    [`GET setup/folders?path=${enc("/home/me/Backups")}`]: () => ({
      path: "/home/me/Backups",
      parent: "/home/me",
      folders: [],
      trail: [ME, { name: "Backups", path: "/home/me/Backups", home: false }],
    }),
    "POST setup/folders/new": () => ({ path: "/home/me/Backups" }),
  });
  open();
  await folderBox(user);
  await user.click(await screen.findByRole("button", { name: "Choose a folder" }));
  const dialog = await screen.findByRole("dialog", { name: "Choose a folder" });
  await user.click(await within(dialog).findByRole("button", { name: "New folder" }));
  // The form the person opened has the cursor in its first field.
  const name = await within(dialog).findByLabelText("Folder name");
  await waitFor(() => expect(name).toHaveFocus());
  await user.type(name, "Backups");
  await user.click(within(dialog).getByRole("button", { name: "Make folder" }));
  const crumbs = await within(dialog).findByRole("navigation", { name: "Where you are" });
  expect(within(crumbs).getByText("Backups")).toHaveAttribute("aria-current", "location");
  expect(calls.find((c) => c.route === "POST setup/folders/new")?.body).toEqual({ inside: "/home/me", name: "Backups" });
});

test("a refused folder (a system one) says why in the dialog", async () => {
  const user = userEvent.setup();
  api({
    "GET setup/folders": () => ({ path: "/home/me", parent: null, folders: ["etc"], home: true, trail: [ME] }),
    [`GET setup/folders?path=${enc("/home/me/etc")}`]: () => new Refuse(400, "That folder belongs to the computer itself. Choose one of your own folders."),
  });
  open();
  await folderBox(user);
  await user.click(await screen.findByRole("button", { name: "Choose a folder" }));
  const dialog = await screen.findByRole("dialog", { name: "Choose a folder" });
  await user.click(await within(dialog).findByRole("button", { name: "etc" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("belongs to the computer itself");
});

test("each folder backups go to is listed once with Remove, which asks first and says the copies stay", async () => {
  const user = userEvent.setup();
  const calls = api({ "DELETE setup/backup-folder": () => ({ changes: [], fingerprint: "fp-2", needs_restart: false }) });
  open();
  const list = await screen.findByText(/Old drive/);
  expect(list).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Remove Old drive" }));
  const dialog = await screen.findByRole("dialog", { name: "Stop backing up to Old drive?" });
  expect(dialog).toHaveTextContent("Copies already there stay where they are.");
  expect(calls.some((c) => c.route === "DELETE setup/backup-folder")).toBe(false);
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(calls.some((c) => c.route === "DELETE setup/backup-folder")).toBe(false);
  await user.click(screen.getByRole("button", { name: "Remove Old drive" }));
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Stop backing up here" }));
  await waitFor(() => expect(calls.find((c) => c.route === "DELETE setup/backup-folder")?.body).toEqual({ path: "/mnt/first", fingerprint: "fp-1" }));
});

test("a save goes out with the settings as the server holds them now, not as this step first read them", async () => {
  const user = userEvent.setup();
  let held = "fp-1";
  const calls = api({
    // Accounts signed in while the step was open changed the settings: every read after the first sees the newer one.
    "GET settings": () => {
      const now = { fingerprint: held, items: [TARGETS] };
      held = "fp-3";
      return now;
    },
    "POST setup/backup-folder": (sent) =>
      (sent as { fingerprint: string }).fingerprint === "fp-3"
        ? { changes: [], fingerprint: "fp-4", needs_restart: false }
        : new Refuse(409, "The settings changed since you opened them. Look again, then save."),
  });
  open();
  await chooseFolder(user, "/mnt/new");
  await user.click(screen.getByRole("button", { name: "Back up now" }));
  expect(await screen.findByText("Backups will go to new.")).toBeInTheDocument();
  expect(screen.queryByText(/settings changed since/)).toBeNull();
  expect(calls.find((c) => c.route === "POST setup/backup-folder")!.body).toMatchObject({ fingerprint: "fp-3" });
});

test("in Settings one Choose a folder button picks the folder and keeps it, with no box to type a path in (S-1344)", async () => {
  const user = userEvent.setup();
  listing = "/mnt/usb";
  const calls = api({
    "GET settings": () => ({ fingerprint: "fp-1", items: [] }),
    "POST setup/backup-folder": () => ({ fingerprint: "fp-2", made: null }),
  });
  renderApp(<WelcomeBackup local settings saveLabel="Use this folder for backups" />);
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.queryByRole("radio", { name: /Choose another folder/ })).toBeNull();
  await user.click(await screen.findByRole("button", { name: "Choose a folder" }));
  const dialog = await screen.findByRole("dialog", { name: "Choose a folder" });
  const use = await within(dialog).findByRole("button", { name: "Use this folder" });
  await waitFor(() => expect(use).toBeEnabled());
  await user.click(use);
  await waitFor(() => expect(calls.find((c) => c.route === "POST setup/backup-folder")?.body).toMatchObject({ path: "/mnt/usb" }));
});

test("on first run, copies another workspace left in the folder just chosen are offered for restore, and none are offered in Settings' own chooser", async () => {
  const user = userEvent.setup();
  const other = { target: "Old drive", path: "/mnt/first/old-20261001-090000", name: "old-20261001-090000", made_at: "2026-10-01T09:00:00+00:00", encrypted: false, local: false, owner_unchecked: false };
  const calls = api({
    "GET backups": () => ({ other_copies: [other], copies: [], targets: [], state: {}, message: "", schedule: true, switch: true, pending: null, restore_blocked: null }),
    "POST backups/restore": () => ({ pending: { made_at: other.made_at, kind: "backup", records: 3, note: "Sign-ins aren't kept in a backup, so enter them again after the restore." }, can_restart: true }),
  });
  open();
  const heading = await screen.findByRole("heading", { name: "Copies made by another copy of the app" });
  expect(heading.closest("[data-other-copies]")).toHaveTextContent("you enter them again afterwards");
  await user.click(screen.getByRole("button", { name: /^Restore the copy from / }));
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Restore this copy" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST backups/restore")?.body).toEqual({ path: other.path, key: null }));
  expect(await screen.findByText(/Sign-ins aren't kept in a backup, so enter them again after the restore\./)).toBeInTheDocument();
});

test("a first run with no copy of another workspace in the folder offers no restore", async () => {
  api({ "GET backups": () => ({ other_copies: [], copies: [], targets: [], state: {}, message: "", schedule: true, switch: true, pending: null, restore_blocked: null }) });
  open();
  await screen.findByRole("radio", { name: /Choose another folder/ });
  expect(screen.queryByRole("heading", { name: "Copies made by another copy of the app" })).toBeNull();
});
