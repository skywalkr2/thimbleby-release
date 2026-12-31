import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { fakeApi, Refuse, renderApp, statusFixture } from "../test-utils";
import { BackupsPanel } from "./BackupsPanel";

const TARGETS = (value: unknown[]): S["SettingItem"] => ({
  key: "storage.backups.targets",
  file: "storage",
  group: "storage.backups",
  description: "Where full backups go.",
  type: "other",
  options: [],
  value,
  default: [],
  source: "file",
  locked: false,
  basic: false,
  editable: false,
});

const state = (over: Partial<S["BackupStatus"]> = {}): S["BackupStatus"] => ({
  configured: true,
  last_success: "2026-10-28T09:00:00+00:00",
  age_hours: 1,
  needs_attention: false,
  last_error: null,
  encrypted: false,
  folder: "Drive",
  newest_hours: 1,
  newest_at: "2026-10-28T09:00:00+00:00",
  problem: null,
  key_pending: false,
  place_asked: false,
  ...over,
});

const view = (over: Partial<S["BackupsView"]> = {}): S["BackupsView"] => ({
  state: state(),
  message: "Backed up 1 h ago.",
  targets: [{ path: "/mnt/drive", label: "Drive", reachable: true, last_success: "2026-10-28T09:00:00+00:00", last_error: null }],
  copies: [{ target: "Drive", path: "/mnt/drive/ws-20261028-090000", name: "ws-20261028-090000", made_at: "2026-10-28T09:00:00+00:00", encrypted: false, local: false, owner_unchecked: false }],
  other_copies: [],
  schedule: true,
  switch: true,
  local_path: "/home/person/ws-backups",
  pending: null,
  restore_blocked: null,
  ...over,
});

function api(backups: () => S["BackupsView"], targets: unknown[] = [{ path: "/mnt/drive", label: "Drive" }], extra: Record<string, (body: unknown) => unknown> = {}) {
  return fakeApi({
    "GET backups": backups,
    "GET settings": () => ({ fingerprint: "fp-1", items: [TARGETS(targets)] }),
    "GET status": () => statusFixture(),
    "GET setup/backup-folders": () => ({ folders: [], names: [], shown: "" }),
    ...extra,
  });
}

const open = () => renderApp(<BackupsPanel local />);

test("it shows where backups go, the last backup and the copies, each with Restore, and no command", async () => {
  api(() => view());
  open();
  const where = await screen.findByRole("region", { name: "Your backups" });
  // A folder is shown by its name; the whole path is only behind Details (S-0796).
  const place = await within(where).findByText("Drive");
  expect(place).not.toHaveAttribute("title");
  const details = where.querySelector("details[data-backup-details]") as HTMLElement;
  expect(details).toHaveTextContent("/mnt/drive");
  expect(details).toHaveTextContent("/home/person/ws-backups");
  details.remove();
  expect(where).not.toHaveTextContent("/mnt/drive");
  expect(where).not.toHaveTextContent("/home/person");
  expect(await within(where).findByText(/Backed up/)).toBeInTheDocument();
  expect(within(where).getByRole("button", { name: "Back up now" })).toBeEnabled();
  const copies = within(where).getByRole("list", { name: "Copies you can restore from" });
  expect(copies).toHaveTextContent("Drive");
  expect(within(copies).getByRole("button", { name: /^Restore the copy from / })).toBeEnabled();
  const restore = within(where).getByRole("group", { name: "Restore" });
  // The words say what restoring does; nothing says it isn't a button, and no command shows on screen.
  expect(restore).toHaveTextContent("set aside, not deleted");
  expect(restore).not.toHaveTextContent(/isn't a button|cockpit|--backup/);
  expect(restore.querySelector("details")).toBeNull();
  expect(restore).not.toHaveTextContent("isn't available yet");
});

test("Restore this copy asks first, in plain words, and a plain copy has no key field", async () => {
  const user = userEvent.setup();
  const calls = api(() => view(), [{ path: "/mnt/drive", label: "Drive" }], {
    "POST backups/restore": () => ({ pending: { made_at: "2026-10-28T09:00:00+00:00", kind: "backup", records: 3, note: "" }, can_restart: true }),
  });
  open();
  await user.click(await screen.findByRole("button", { name: /^Restore the copy from / }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByRole("heading", { name: /^Restore everything from .+\?$/ })).toBeInTheDocument();
  expect(dialog).toHaveTextContent(/Everything goes back to how it was on .+\./);
  expect(dialog).toHaveTextContent("Changes made since then are set aside, not deleted.");
  expect(dialog).toHaveTextContent("Thimbleby needs to restart to do this, and you choose when. Nothing changes until then.");
  expect(within(dialog).queryByLabelText("Key for this copy")).toBeNull();
  // Nothing was asked of the app until the person confirms.
  expect(calls.some((c) => c.route === "POST backups/restore")).toBe(false);
  await user.click(within(dialog).getByRole("button", { name: "Restore this copy" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST backups/restore")?.body).toEqual({ path: "/mnt/drive/ws-20261028-090000", key: null }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(await screen.findByText("Ready. Restart Thimbleby to finish the restore.")).toBeInTheDocument();
  // The restart is asked for, never made: only the person's own Restart now sends it.
  expect(calls.some((c) => c.route === "POST restart")).toBe(false);
});

test("an encrypted copy asks for its key in the same dialog, with the cursor in that field, and a refused key is said there", async () => {
  const user = userEvent.setup();
  const copy = { target: "Drive", path: "/mnt/drive/ws-20261028-090000", name: "ws-20261028-090000", made_at: "2026-10-28T09:00:00+00:00", encrypted: true, local: false, owner_unchecked: false };
  let refuse = true;
  const calls = api(() => view({ copies: [copy] }), [{ path: "/mnt/drive", label: "Drive" }], {
    "POST backups/restore": () =>
      refuse
        ? new Refuse(409, "That key doesn't open this backup. Use the key the backup was made with; nothing was restored.")
        : { pending: { made_at: copy.made_at, kind: "backup", records: 3, note: "" }, can_restart: true },
  });
  open();
  await user.click(await screen.findByRole("button", { name: /^Restore the copy from / }));
  const dialog = await screen.findByRole("dialog");
  const field = within(dialog).getByLabelText("Key for this copy");
  await waitFor(() => expect(field).toHaveFocus());
  // Nothing goes on without a key.
  const go = within(dialog).getByRole("button", { name: "Restore this copy" });
  expect(go).toBeDisabled();
  await user.type(field, "a wrong key");
  await user.click(go);
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("This copy can't be restored: That key doesn't open this backup.");
  expect(calls.filter((c) => c.route === "POST backups/restore")[0].body).toEqual({ path: copy.path, key: "a wrong key" });
  // The dialog stays open, and a right key goes through.
  refuse = false;
  await user.clear(field);
  await user.type(field, "the right key");
  await user.click(within(dialog).getByRole("button", { name: "Restore this copy" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("a restore waiting for the restart shows on the page with Restart now and Cancel, which cancels it", async () => {
  const user = userEvent.setup();
  let pending: S["BackupsView"]["pending"] = { made_at: "2026-10-28T09:00:00+00:00", kind: "backup", records: 3, note: "" };
  const calls = fakeApi({
    "GET backups": () => view({ pending }),
    "GET settings": () => ({ fingerprint: "fp-1", items: [TARGETS([{ path: "/mnt/drive", label: "Drive" }])] }),
    "GET status": () => statusFixture({ can_restart: true }),
    "GET setup/backup-folders": () => ({ folders: [], names: [], shown: "" }),
    "POST backups/restore/cancel": () => {
      pending = null;
      return { ok: "restore" };
    },
  });
  open();
  const line = await screen.findByText(/^Restores .+ at the next restart$/);
  const box = line.closest("[data-restore-pending]") as HTMLElement;
  expect(within(box).getByRole("button", { name: "Restart now" })).toBeEnabled();
  await user.click(within(box).getByRole("button", { name: "Cancel the restore" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST backups/restore/cancel")).toBe(true));
  expect(await screen.findByText("Okay. Nothing will be restored.")).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByText(/at the next restart$/)).toBeNull());
});

const UNCHECKED = "This copy was made before copies listed their files, so it can't be checked that every file is there.";

test("a waiting restore of an older copy shows the note that it can't be checked for every file", async () => {
  api(() => view({ pending: { made_at: "2026-10-28T09:00:00+00:00", kind: "backup", records: 3, note: UNCHECKED } }));
  open();
  const line = await screen.findByText(/^Restores .+ at the next restart$/);
  const box = line.closest("[data-restore-pending]") as HTMLElement;
  expect(within(box).getByText(UNCHECKED)).toBeInTheDocument();
});

test("choosing an older copy says, beside the restore that is waiting, that it can't be checked for every file", async () => {
  const user = userEvent.setup();
  let pending: S["BackupsView"]["pending"] = null;
  const staged = { made_at: "2026-10-28T09:00:00+00:00", kind: "backup" as const, records: 3, note: UNCHECKED };
  api(() => view({ pending }), [{ path: "/mnt/drive", label: "Drive" }], {
    "POST backups/restore": () => ((pending = staged), { pending: staged, can_restart: true }),
  });
  open();
  await user.click(await screen.findByRole("button", { name: /^Restore the copy from / }));
  const dialog = await screen.findByRole("dialog");
  await user.click(within(dialog).getByRole("button", { name: "Restore this copy" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(await screen.findByText(UNCHECKED)).toBeInTheDocument();
});

test("a copy can't be restored while something stops it, and the page says why", async () => {
  api(() => view({ restore_blocked: "This workspace is kept in a synced folder, which would bring back the newer copy." }));
  open();
  const button = await screen.findByRole("button", { name: /^Restore the copy from / });
  expect(button).toBeDisabled();
  expect(await screen.findByText(/kept in a synced folder/)).toBeInTheDocument();
});

test("with no folder Back up now still works (it makes the copy kept here), and nothing is disabled or red before a choice", async () => {
  const user = userEvent.setup();
  const calls = api(() => view({ state: state({ configured: false, last_success: null, age_hours: null, needs_attention: false, folder: "" }), targets: [], copies: [], local_last_success: "2026-10-28T09:00:00+00:00" }), [], {
    "POST backup": () => statusFixture(),
  });
  open();
  const where = await screen.findByRole("region", { name: "Your backups" });
  const now = within(where).getByRole("button", { name: "Back up now" });
  expect(now).toBeEnabled();
  expect(where).not.toHaveTextContent("Choose where backups go first");
  // No "Use this folder" button before a folder is chosen, and no red error.
  expect(within(where).queryByRole("button", { name: "Use this folder for backups" })).toBeNull();
  expect(where.querySelector(".problem-note")).toBeNull();
  await user.click(now);
  expect(await screen.findByText("Backed up on this computer.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST backup")).toBe(true);
});

test("Back up now says what it did on the page: the places it reached, or why it didn't", async () => {
  const user = userEvent.setup();
  let result = view();
  const calls = api(() => result, [{ path: "/mnt/drive", label: "Drive" }], { "POST backup": () => statusFixture() });
  open();
  await user.click(await screen.findByRole("button", { name: "Back up now" }));
  expect(await screen.findByText("Backed up to Drive.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST backup")).toBe(true);
  result = view({ targets: [{ path: "/mnt/drive", label: "Drive", reachable: false, last_success: null, last_error: "/mnt/drive isn't there; connect the drive or check the folder" }] });
  await user.click(await screen.findByRole("button", { name: "Back up now" }));
  expect(await screen.findByText(/The backup didn't work: \/mnt\/drive isn't there/)).toBeInTheDocument();
  await waitFor(() => expect(screen.getByText(/Not there right now: Drive/)).toBeInTheDocument());
});

test("with no folder chosen it says backups are local only, lists the copy kept on this computer and restores from it", async () => {
  const user = userEvent.setup();
  const calls = api(
    () =>
      view({
        state: state({ configured: false, last_success: null, age_hours: null, needs_attention: true }),
        targets: [],
        copies: [{ target: "", path: "/data/ws-backups/ws-20261028-090000", name: "ws-20261028-090000", made_at: "2026-10-28T09:00:00+00:00", encrypted: false, local: true, owner_unchecked: false }],
        local_last_success: "2026-10-28T09:00:00+00:00",
      }),
    [],
    { "POST backups/restore": () => ({ pending: { made_at: "2026-10-28T09:00:00+00:00", kind: "backup", records: 3, note: "" }, can_restart: true }) },
  );
  open();
  const where = await screen.findByRole("region", { name: "Your backups" });
  expect(await within(where).findByText(/Copies stay on this computer only/)).toBeInTheDocument();
  expect(where).toHaveTextContent(/Copy kept on this computer/);
  const copies = within(where).getByRole("list", { name: "Copies you can restore from" });
  expect(copies).toHaveTextContent("This computer");
  await user.click(within(copies).getByRole("button", { name: /^Restore the copy from / }));
  await user.click(await screen.findByRole("button", { name: "Restore this copy" }));
  await waitFor(() =>
    expect(calls.find((c) => c.route === "POST backups/restore")?.body).toEqual({ path: "/data/ws-backups/ws-20261028-090000", key: null }),
  );
});

test("the answer comes first, with Choose a folder and Back up now, and one Restore block (S-1344)", async () => {
  api(() => view());
  open();
  const where = await screen.findByRole("region", { name: "Your backups" });
  expect(await within(where).findByText(/Backed up/)).toBeInTheDocument();
  // The status is above both buttons and above Restore; Choose a folder is the primary, with no path box to type in.
  const status = where.querySelector("[data-last-backup]") as HTMLElement;
  const choose = within(where).getByRole("button", { name: "Choose a folder" });
  const now = within(where).getByRole("button", { name: "Back up now" });
  const restore = within(where).getByRole("heading", { name: "Restore" });
  expect(status.compareDocumentPosition(choose) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(choose.compareDocumentPosition(restore) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(now.compareDocumentPosition(restore) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(where).queryByRole("textbox")).toBeNull();
  // One heading for restoring: the copies and the explanation sit inside it.
  expect(within(where).getAllByRole("heading").map((h) => h.textContent)).toEqual(["Restore"]);
  expect(within(where).getByRole("group", { name: "Restore" })).toContainElement(within(where).getByRole("list", { name: "Copies you can restore from" }));
});

test("copies another workspace left in the folder are listed apart, restored through the same confirmation, and sign-ins are said to be entered again", async () => {
  const user = userEvent.setup();
  const other = { target: "Drive", path: "/mnt/drive/old-20261001-090000", name: "old-20261001-090000", made_at: "2026-10-01T09:00:00+00:00", encrypted: true, local: false, owner_unchecked: false };
  const calls = api(() => view({ copies: [], other_copies: [other] }), [{ path: "/mnt/drive", label: "Drive" }], {
    "POST backups/restore": () => ({
      pending: { made_at: other.made_at, kind: "backup", records: 3, note: "Sign-ins aren't kept in a backup, so enter them again after the restore." },
      can_restart: true,
    }),
  });
  open();
  const where = await screen.findByRole("region", { name: "Your backups" });
  // The page's own list says none were made here, and points to the other workspace's copies.
  expect(await within(where).findByText(/This app hasn't made a copy yet\. Copies made by another copy of the app are in your backup folder/)).toBeInTheDocument();
  expect(within(where).queryByText("No copy has been made yet.")).toBeNull();
  const group = await within(where).findByRole("heading", { name: "Copies made by another copy of the app" });
  expect(group.closest("[data-other-copies]")).toHaveTextContent("Sign-ins aren't kept in a backup, so you enter them again afterwards.");
  await user.click(within(where).getByRole("button", { name: /^Restore the copy from / }));
  const dialog = await screen.findByRole("dialog");
  await user.type(within(dialog).getByLabelText("Key for this copy"), "the old key");
  await user.click(within(dialog).getByRole("button", { name: "Restore this copy" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST backups/restore")?.body).toEqual({ path: other.path, key: "the old key" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(await screen.findByText(/Ready\. Restart Thimbleby to finish the restore\. Sign-ins aren't kept in a backup/)).toBeInTheDocument();
});

test("with no copy of another workspace in the folder the page shows no such list", async () => {
  api(() => view());
  open();
  await screen.findByRole("region", { name: "Your backups" });
  expect(screen.queryByRole("heading", { name: "Copies made by another copy of the app" })).toBeNull();
});

test("it shows how many copies each place holds and how much room they take", async () => {
  api(() =>
    view({
      targets: [{ path: "/mnt/drive", label: "Drive", reachable: true, last_success: "2026-10-28T09:00:00+00:00", last_error: null, held_copies: 7, held_bytes: 2_400_000_000 }],
      local_held_copies: 3,
      local_held_bytes: 340_000_000,
    }),
  );
  open();
  const sizes = await screen.findByRole("list", { name: "How much room the copies take" });
  expect(sizes).toHaveTextContent("On this computer: 3 copies, 340.0 MB");
  expect(sizes).toHaveTextContent("Drive: 7 copies, 2.4 GB");
});
