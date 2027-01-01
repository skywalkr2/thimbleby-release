import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { S } from "../lib/api";
import { RestartProvider } from "../lib/restart";
import { Refuse, fakeApi, renderApp, statusFixture, type Routes } from "../test-utils";
import { Handover } from "./Handover";

const view = (over: Partial<S["HandoverView"]> = {}): S["HandoverView"] => ({
  state: "diverged",
  here: { computer: "Desk", changes: 7, latest: "2026-10-12T16:10:00-05:00", newer: true, recent: ["Added 'Harbor visit'", "Changed the to-do"] },
  folder: { computer: "Laptop", changes: 1, latest: "2026-10-11T09:05:00-05:00", newer: false, recent: ["Added 'Boat insurance'"] },
  computer: "",
  last_seen: null,
  minutes_left: 0,
  chosen: null,
  folder_set: false,
  last_checked: null,
  problem: "",
  ...over,
});

function show(first: S["HandoverView"], routes: (set: (page: S["HandoverView"]) => S["HandoverView"]) => Routes = () => ({}), canRestart = true, onBack?: () => void) {
  // What the server would answer next: a choice or taking it back changes it.
  let page = first;
  const set = (next: S["HandoverView"]) => (page = next);
  const calls = fakeApi({
    "GET sync/handover": () => page,
    "GET status": () => statusFixture({ can_restart: canRestart }),
    "GET runtime-config": () => ({ instance: null }),
    ...routes(set),
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Handover onBack={onBack} />
    </RestartProvider>,
  );
  return calls;
}

test("both sides are said in plain words, each with its count, its computer and its latest change", async () => {
  show(view());
  expect(await screen.findByRole("heading", { name: "Which copy to keep" })).toBeInTheDocument();
  expect(await screen.findByText(/No changes have been combined/)).toBeInTheDocument();
  const sides = screen.getAllByRole("listitem").filter((li) => /change/.test(li.textContent ?? ""));
  expect(sides[0]).toHaveTextContent("This computer");
  expect(sides[0]).toHaveTextContent("Made on Desk");
  expect(sides[0]).toHaveTextContent("7 changes the other copy doesn't have");
  expect(sides[0]).toHaveTextContent(/The latest was made \w{3}, \w{3} 12, 4:10\s?PM\./);
  expect(sides[1]).toHaveTextContent("The synced folder");
  expect(sides[1]).toHaveTextContent("1 change the other copy doesn't have");
  expect(document.body.textContent).not.toMatch(/cockpit|keep --|--here|--folder/);
  // Each card lists its newest changes in words, and the newer copy is marked.
  expect(within(sides[0]).getByRole("list", { name: "Latest changes on This computer" })).toHaveTextContent("Added 'Harbor visit'");
  expect(within(sides[0]).getByText("and 5 more")).toBeInTheDocument();
  expect(within(sides[0]).getByText("Newer")).toBeInTheDocument();
  expect(within(sides[1]).queryByText("Newer")).toBeNull();
});

test("each choice says what it does, and the cursor starts on the first", async () => {
  show(view());
  const here = await screen.findByRole("button", { name: /^Keep this computer's 7 changes; set the other 1 change aside$/ });
  expect(here).toHaveFocus();
  expect(screen.getByText(/that copy is backed up first, then replaced with this computer's/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Keep the folder's 1 change; set this computer's 7 changes aside$/ })).toBeInTheDocument();
  expect(screen.getByText(/This computer's copy is backed up, then replaced with the folder's/)).toBeInTheDocument();
});

test("choosing notes the choice and then asks for the restart, which only the click starts", async () => {
  const user = userEvent.setup();
  const calls = show(view(), (set) => ({
    "POST sync/handover": () => set(view({ state: "chosen", chosen: "folder" })),
    "POST restart": () => ({ restarting: true }),
  }));
  await user.click(await screen.findByRole("button", { name: /^Keep the folder's 1 change; set this computer's 7 changes aside$/ }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST sync/handover")!.body).toEqual({ which: "folder" }));
  expect(await screen.findByText("You chose to keep the synced folder's copy.")).toBeInTheDocument();
  expect(screen.getByText(/You can change it until then/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Keep this computer's 7 changes; set the other 1 change aside$/ })).toBeNull();
  expect(calls.some((c) => c.route === "POST restart")).toBe(false);
  await user.click(await screen.findByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST restart")).toHaveLength(1));
});

test("a choice already noted shows as chosen, and Change my mind takes it back", async () => {
  const user = userEvent.setup();
  const calls = show(view({ state: "chosen", chosen: "here" }), (set) => ({ "DELETE sync/handover": () => set(view()) }));
  expect(await screen.findByText("You chose to keep this computer's copy.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Change my mind" }));
  await waitFor(() => expect(calls.some((c) => c.route === "DELETE sync/handover")).toBe(true));
  expect(await screen.findByRole("button", { name: /^Keep this computer's 7 changes; set the other 1 change aside$/ })).toBeInTheDocument();
});

test("when the app can't restart itself the page says to close and start it, with no restart button", async () => {
  show(view({ state: "chosen", chosen: "folder" }), () => ({}), false);
  expect(await screen.findByText(/Close and reopen the app to keep your chosen copy/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Restart now" })).toBeNull();
});

test("a refusal, such as the other computer being open, is shown in the server's words", async () => {
  const user = userEvent.setup();
  show(view(), () => ({
    "POST sync/handover": () => new Refuse(409, "The workspace is open on the other computer. Close it there first."),
  }));
  await user.click(await screen.findByRole("button", { name: /^Keep this computer's 7 changes; set the other 1 change aside$/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("The workspace is open on the other computer. Close it there first.");
  expect(screen.getByRole("button", { name: /^Keep this computer's 7 changes; set the other 1 change aside$/ })).toBeInTheDocument();
});

test("a workspace open on another computer shows who, since when and the wait, and offers no choice", async () => {
  show(view({ state: "elsewhere", here: null, folder: null, computer: "Laptop", last_seen: "2026-10-12T16:10:00-05:00", minutes_left: 6 }));
  expect(await screen.findByText(/Laptop opened your work, so this computer stopped saving to the synced folder/)).toBeInTheDocument();
  expect(screen.getByText(/Last connected \w{3}, \w{3} 12, 4:10\s?PM\./)).toBeInTheDocument();
  expect(screen.getByText("If it is off or asleep, the workspace can be opened here in about 6 minutes.")).toBeInTheDocument();
  expect(screen.getByText(/You may need to choose one to keep/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Keep/ })).toBeNull();
});

test("with nothing to settle it says so", async () => {
  show(view({ state: "clear", here: null, folder: null, folder_set: true }));
  expect(await screen.findByRole("heading", { name: "Both copies match" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Keep/ })).toBeNull();
});

test("a page that doesn't load can be tried again", async () => {
  const user = userEvent.setup();
  let ok = false;
  show(view(), () => ({ "GET sync/handover": () => (ok ? view() : new Refuse(500, "no")) }));
  const retry = await screen.findByRole("button", { name: "Try again" });
  ok = true;
  await user.click(retry);
  expect(await within(document.body).findByRole("button", { name: /^Keep this computer's 7 changes; set the other 1 change aside$/ })).toBeInTheDocument();
});

test("a side with no changes of its own says nothing about a count, never \"0 changes\"", async () => {
  show(view({ folder: { computer: "Laptop", changes: 0, latest: null, newer: false, recent: [] } }));
  expect(await screen.findByRole("heading", { name: "Which copy to keep" })).toBeInTheDocument();
  expect(await screen.findByText(/7 changes the other copy doesn't have/)).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent(/\b0 changes?\b/);
});

test("when both copies match the card says it once, and the page has a way back", async () => {
  const user = userEvent.setup();
  const back = vi.fn();
  show(view({ state: "clear", here: null, folder: null, folder_set: true }), () => ({}), true, back);
  expect(await screen.findByText("Both copies match")).toBeInTheDocument();
  // With nothing to settle the card says it once; there is no second line under the title.
  expect(screen.queryByText(/Your work is kept on this computer and in the folder it syncs to/)).toBeNull();
  await user.click(screen.getByRole("link", { name: "Back to Today" }));
  expect(back).toHaveBeenCalledTimes(1);
});

test("when the copies match it says In sync, when it last looked, and offers Check now", async () => {
  const user = userEvent.setup();
  const clear = view({ state: "clear", here: null, folder: null, folder_set: true, last_checked: null });
  const checked = { ...clear, last_checked: "2026-10-12T16:10:00-05:00" };
  const calls = show(clear, (set) => ({ "POST sync/check": () => set(checked) }));
  expect(await screen.findByText("In sync")).toBeInTheDocument();
  expect(screen.getByText("Not checked yet since the app started.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Check now" }));
  expect(await screen.findByText(/^Last checked /)).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST sync/check")).toBe(true);
});

test("with no folder it says the work is saved on this computer only, with no pill and no Check now", async () => {
  show(view({ state: "clear", here: null, folder: null, folder_set: false }));
  expect(await screen.findByRole("heading", { name: "Your work is saved on this computer only" })).toBeInTheDocument();
  expect(screen.queryByText("In sync")).toBeNull();
  expect(screen.queryByRole("button", { name: "Check now" })).toBeNull();
});

test("with no synced folder chosen the page speaks only of this computer, and says nothing of a folder it syncs to", async () => {
  show(view({ state: "clear", here: null, folder: null, folder_set: false }));
  expect(await screen.findByRole("heading", { name: "Your work is saved on this computer only" })).toBeInTheDocument();
  expect(screen.queryByText(/the folder it syncs to/)).toBeNull();
  // The folder is chosen right here, with no trip to Settings.
  expect(screen.getByText(/like Dropbox or OneDrive/)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /Settings/ })).toBeNull();
});

test("a folder whose history can't be read says why in the refusal's words, what to do, and links to the folder's settings", async () => {
  const user = userEvent.setup();
  const words = "The synced folder's history can't be read: entry 3 isn't whole. Nothing was loaded.";
  const calls = show(view({ state: "unreadable", here: null, folder: null, folder_set: true, problem: words }), () => ({ "POST restart": () => ({ restarting: true }) }));
  expect(await screen.findByRole("heading", { name: "Where your work is kept" })).toBeInTheDocument();
  expect(await screen.findByText(/the app opened on this computer's own copy/)).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent(`What the app found: ${words}`);
  expect(screen.getByText(/Put a good copy of the folder back/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Keep the folder's copy" })).toBeNull();
  const link = screen.getByRole("link", { name: "Open the synced folder's settings" });
  expect(link.getAttribute("href")).toMatch(/#settings\/backups$/);
  await user.click(await screen.findByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST restart")).toHaveLength(1));
});

test("a folder whose copy is lost for good can be replaced with this computer's: the button says what is set aside, and only the restart does it (S-2979)", async () => {
  const user = userEvent.setup();
  const lost = view({ state: "unreadable", here: null, folder: null, folder_set: true, problem: "The synced folder is still bringing in changes." });
  const calls = show(lost, (set) => ({
    "POST sync/handover": () => set({ ...lost, chosen: "here" }),
    "DELETE sync/handover": () => set(lost),
    "POST restart": () => ({ restarting: true }),
  }));
  await user.click(await screen.findByRole("button", { name: "Keep this computer's copy" }));
  expect(calls.find((c) => c.route === "POST sync/handover")?.body).toEqual({ which: "here" });
  expect(await screen.findByText("You chose to keep this computer's copy.")).toBeInTheDocument();
  expect(calls.some((c) => c.route === "POST restart")).toBe(false);
  await user.click(screen.getByRole("button", { name: "Change my mind" }));
  expect(await screen.findByText(/set aside on this computer first and then replaced/)).toBeInTheDocument();
});

test("what another computer changed while this copy was open is loaded by one press of Restart now (S-2979)", async () => {
  const user = userEvent.setup();
  const calls = show(view({ state: "newer", here: null, folder: null, folder_set: true, computer: "Laptop" }), () => ({ "POST restart": () => ({ restarting: true }) }));
  expect(await screen.findByText("Laptop changed your work while this copy was open. Its changes are in the synced folder.")).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Restart now" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST restart")).toHaveLength(1));
});

test("before the choice, a Restart now button is promised only where the app can restart itself (S-2123)", async () => {
  show(view());
  expect(await screen.findByText(/a Restart now button appears/)).toBeInTheDocument();
  document.body.innerHTML = "";
  show(view(), () => ({}), false);
  expect(await screen.findByText("Choosing changes nothing yet. Your choice takes effect when you close and reopen the app, and you can change your mind until then.")).toBeInTheDocument();
  expect(screen.queryByText(/Restart now/)).toBeNull();
});
