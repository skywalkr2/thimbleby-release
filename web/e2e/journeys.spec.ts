// Journey tests: a real person's path through the screens, from a workspace made by the init command with no template,
// started by the serve command, with fakes only at the outside services (tests/fake_services.py). The point is the joins
// between steps that a test of one step misses. Each journey is a numbered test saying what the person does.
// Names come from the fictional workspace the fake services serve, never written out here.
// The first journey goes through the walkthrough and finishes it, as a person's first visit does; the later ones run on
// that same workspace afterwards, so they start from Today with the walkthrough finished, as a person's later days do.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, type Locator } from "@playwright/test";
import { test } from "./test";
import { screenReady } from "./open-screen";
import { momentAt } from "./clock";
import { choose } from "./choose";
import { collectProblems, connectedAgain, dismissToasts, fakeAddress, openView, nothingToApprove, openWork, pressStart, visit, type Info, type Requests, FIRST_SCREEN, pickFolder, leaveOut, continueBackups } from "./journey-helpers";
import { pasteIn } from "./paste-in";

const FAKE = fakeAddress("JOURNEY_FAKE_PORT", 8790);

let info: Info;
const problems: string[] = [];

const requests = async (): Promise<Requests> => (await fetch(`${FAKE}/__e2e/ai-requests`)).json();

test.describe.serial("journeys", () => {
  // The journey changes its server's state (a fresh workspace, signed-in accounts, a restart), and a re-run would start from
  // that used server and fail on its first line for that reason: a re-run proves nothing, so it takes none and shows its failure as it is.
  test.describe.configure({ retries: 0 });
  test.beforeAll(async () => {
    info = await (await fetch(`${FAKE}/__e2e/info`)).json();
  });

  test.afterAll(() => {
    expect(problems.filter((p) => !p.includes("Failed to load resource"))).toEqual([]);
  });

  test("J1. A new workspace: I name myself, add an AI account, hand in a note, press Go and see the result on Today", async ({
    page,
  }) => {
    // One journey through setup, a note, a run and Today, with the accessibility checks on every screen it visits: a busy
    // computer needs more than the default minute.
    test.setTimeout(240_000);
    collectProblems(page, problems);

    // I open the link the start command printed. The walkthrough opens by itself, full screen, and says nothing is
    // spent until I press Go at the end. Nothing else is on the page: no header, no sidebar.
    await page.goto(`?token=${info.token}`);
    await expect(page.getByRole("heading", { level: 1, name: "Getting started" })).toBeVisible(FIRST_SCREEN);
    await expect(page.getByText("About 10–20 minutes. You can stop and come back.")).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Views" })).toHaveCount(0);
    // It opens on one first screen: a short welcome, then my name and time zone, with the list of steps beside it.
    await expect(page.getByRole("heading", { level: 2, name: "You", exact: true })).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Setup steps" })).toBeVisible();
    await visit(page);
    await pressStart(page);

    // You: my name and the time zone, one list that starts with this computer's. Saving makes my own person record. The
    // workspace's name and the assistant's are not asked here; the work question is the next screen.
    const main = page.locator("main#main");
    await expect(main.getByRole("heading", { level: 2, name: "You" })).toBeVisible();
    await main.getByLabel("Your full name").fill(info.people[0]);
    await expect(main.getByLabel("Your time zone")).toBeVisible();
    await expect(main.getByLabel("Name in the menu behind your initials")).toHaveCount(0);
    // The assistant is introduced by name, with Rename; the name isn't a box until I ask to change it.
    await expect(main.getByText("Your assistant is called Reginald.")).toBeVisible();
    await expect(main.getByLabel("Your assistant's name")).toHaveCount(0);
    // The step says where it is on the path above its title ("Step 1 of 6"); the rail lists the steps beside it.
    await expect(main.getByText("Step 1 of 6", { exact: true })).toBeVisible();
    await main.getByRole("button", { name: "Continue" }).click();
    await expect(page.locator('[data-screen="you"][data-state]')).toContainText("Done");
    // Continue on the first screen saves it and goes on to the next one (the same primary button on every screen).
    await visit(page);

    // What it's for: your own life is always included, and a job and an own business are ticked beside it; the job brings
    // the notice about work mail, and leaving both unticked is just me, which carries on.
    await expect(main.getByRole("heading", { level: 2, name: "What it's for" })).toBeVisible();
    await main.getByRole("checkbox", { name: "A job" }).check();
    await expect(main.getByRole("note")).toContainText("may need your employer's permission");
    await main.getByRole("checkbox", { name: "A job" }).uncheck();
    await main.getByRole("button", { name: "Continue" }).click();

    // Your AI account: a service of my own that speaks the common chat format, at the address the fake service
    // answers on. The screen also says what it may spend.
    await expect(main.getByRole("heading", { level: 2, name: "Your AI account" })).toBeVisible();
    await expect(main.getByText(/It asks you before anything over/)).toBeVisible();
    await main.getByRole("radio", { name: /Something else/ }).check();
    await main.getByRole("button", { name: /^Another service/ }).click();
    await main.getByLabel(/^Another service/).click();
    await main.locator("#ai-key").fill("a-made-up-key");
    await main.getByRole("textbox", { name: "Service address" }).fill(info.ai_base_url);
    await main.getByRole("textbox", { name: "Service address" }).blur();
    // The check runs by itself, for every kind of work, before anything is saved.
    await expect(main.getByText("Works. The check passed.")).toBeVisible();
    // One explicit yes lets this account read my mail and notes (the usual hand-in is internal material).
    await main.getByRole("radio", { name: /^Yes/ }).check();
    await main.getByRole("button", { name: "Continue" }).click();
    // Continue saved the account and tested it, and stays on the step: turning the assistant on (the first go) is given here.
    await expect(main.getByRole("heading", { level: 3, name: /^Turn .* on$/ })).toBeVisible({ timeout: 30_000 });
    await expect(page.locator('[data-screen="ai"][data-state]')).toContainText("Done");
    await expect(main.getByRole("button", { name: "Continue" })).toBeDisabled();
    expect((await requests()).work).toBe(0); // nothing is read by the AI before it is turned on
    await main.getByRole("button", { name: "Turn on" }).click();
    await expect(main.getByText(/ is on\.$/)).toBeVisible(FIRST_SCREEN);
    // The Continue that saved the account may still be reading the screen again (its button is busy and ignores a press).
    await expect(main.getByRole("button", { name: "Continue" })).not.toHaveAttribute("aria-busy", "true", FIRST_SCREEN);
    await main.getByRole("button", { name: "Continue" }).click();
    await expect(main.getByRole("heading", { level: 2, name: "Mail and calendar" })).toBeVisible({ timeout: 30_000 });
    // Changing an account needs no restart, and nothing on the page is waiting for one.
    await expect(main.getByText(/Restart/)).toHaveCount(0);
    await visit(page);
    const afterTest = await requests();
    expect(afterTest.work).toBe(0);
    expect(afterTest.smoke).toBeGreaterThan(0);

    // Mail and calendar: no add-on is listed here, so the core's own forms are offered. I skip it.
    await expect(main.getByRole("heading", { level: 2, name: "Mail and calendar" })).toBeVisible();
    await expect(main.getByRole("button", { name: "Connect one" })).toBeVisible();
    await visit(page);
    await leaveOut(page, main);

    // With mail left out there is no wait for a first reading, and People offers adding by hand only. Leaving it out is one press.
    await expect(main.getByRole("heading", { level: 2, name: "People" })).toBeVisible();
    await expect(main.locator("[data-people-by-hand]")).toBeVisible();
    await expect(main.locator("[data-people-suggestions]")).toHaveCount(0);
    await visit(page);
    await leaveOut(page, main);

    // Backups: a folder outside the workspace, which is checked before it is saved.
    await expect(main.getByRole("heading", { level: 2, name: "Backups" })).toBeVisible();
    await pickFolder(page, main, ["offsite"]);
    await continueBackups(main);
    await expect(page.locator('[data-screen="backup"][data-state]')).toContainText("Done", { timeout: 30_000 });
    await expect(main.getByRole("heading", { level: 2, name: "Where things stand" })).toBeVisible();
    await visit(page);

    // Done: what was set up and what was skipped, then Today.
    // Something was passed by, so the last screen says where things stand and is not headed Done.
    await expect(main.getByRole("heading", { level: 2, name: "Where things stand" })).toBeVisible();
    const recap = main.getByRole("list", { name: "What was set up" });
    await expect(recap.locator('[data-step="ai"]')).toContainText("Done");
    await expect(recap.locator('[data-step="mail"]')).toContainText("Skipped");
    // Done lists all six, and a step is Done only when its own thing happened.
    await expect(recap.locator("li")).toHaveCount(6);
    await expect(recap.locator('[data-step="work"]')).toContainText("Done");
    // Moving on from People with nobody added passes it, and says so.
    await expect(recap.locator('[data-step="people"]')).toContainText("No one added");
    await visit(page);
    await main.getByRole("button", { name: "Go to Today" }).click();
    await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeVisible();
    // It is finished for good: a reload doesn't open it again, however often, and the address that names Today stays on Today.
    await page.reload();
    await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Getting started" })).toHaveCount(0);
    await page.reload();
    await page.goto("#today");
    await page.reload();
    await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Getting started" })).toHaveCount(0);
    // What I left out, after its confirmation, is settled: Today has no setup line counting it as unfinished.
    await expect(page.getByRole("region", { name: /^Finish setting up/ })).toHaveCount(0);
    await visit(page);

    // I hand in a short note of my own.
    await page.getByRole("button", { name: "Hand something in" }).first().click();
    await page.getByLabel("Paste or type it here").fill(
      "I will send the venue list by 2026-11-02.\nDecided: the offsite is on a Friday.\nWe need a catering quote by 2026-11-04.",
    );
    await visit(page);
    await page.getByRole("button", { name: "Hand in", exact: true }).click();

    // The go was given where the AI account was added, so Today has no first-go line and the note is read at once.
    await page.getByRole("link", { name: /^Today/ }).first().click();
    await expect(page.locator('[data-queue-line="first_go"]')).toHaveCount(0);
    await visit(page);

    // The assistant's work waits behind "N new · Show" while the cursor is in the queue, so the list doesn't move under it.
    // What was done needs no decision, so it is not a line of Today: the line under the heading leads to it, with how much is new.
    await expect(page.locator('[data-queue-line="review"]')).toHaveCount(0);
    await expect(page.locator("[data-what-was-done]").getByRole("link", { name: /^Taken care of: 1 new$/ })).toBeVisible({ timeout: 20_000 });
    const work = await openWork(page);
    await expect(work).toHaveCount(1, { timeout: 20_000 });
    expect((await requests()).work).toBe(1);
    await visit(page);

    // My note's row opens in place into each step, with its own way back, and nothing in it asks to be kept. My own words filed
    // the action, and nothing asks who owns it.
    await work.getByRole("button", { name: /^What .+ did \(\d+\)/ }).click();
    await expect(page).toHaveURL(/#work\/handled\?tab=work$/);
    const steps = work.locator("[data-handled-result] [data-item]");
    await expect(steps.filter({ hasText: /Send the venue list/ }).first()).toBeVisible();
    await expect(steps.first().getByRole("button", { name: /^Undo/ })).toBeVisible();
    await nothingToApprove(page);
    await expect(page.getByText("Who owns this?")).toHaveCount(0);
    await visit(page);
    await expect(page.getByText(/stopped, see why below/)).toHaveCount(0);
    // My action from my own words is in To-dos and questions; the due day is on its line, not repeated in the title.
    await openView(page, "To-dos and questions");
    await expect(page.getByText("Send the venue list.").first()).toBeVisible();
  });

  test("J3. A folder I add on screen is read, a new file in it is handed in, and the assistant's result is on Today", async ({
    page,
  }) => {
    collectProblems(page, problems);
    await page.goto(`?token=${info.token}`);
    await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeVisible();

    // Connections: add a folder, pointing at the folder the test put the file in.
    await openView(page, "Connections");
    await expect(page.getByRole("heading", { level: 2, name: "Connections" })).toBeVisible();
    await page.getByRole("button", { name: /Add mail, calendar or folder/ }).first().click();
    await page.getByRole("radio", { name: /^A folder/ }).click();
    // Choosing a card is the step; Continue is only there for a kind that was already chosen.
    if ((await page.getByRole("button", { name: "Continue" }).count()) > 0) await page.getByRole("button", { name: "Continue" }).click();
    await page.getByLabel("Folder", { exact: true }).fill(info.source_folder);
    // With no name typed, the connection is named after what it reads: the folder's own name.
    const name = info.source_folder.split(/[\\/]/).filter(Boolean).pop() ?? "";
    await visit(page);
    await page.getByRole("button", { name: "Add connection", exact: true }).click();
    await screenReady(page);
    await expect(page.getByRole("listitem", { name })).toBeVisible();
    await visit(page);

    // The connection's own menu has Read now: Today's Came in card is drawn only when mail arrived, so an empty folder has no
    // Check now there. The first read only notes what is there, so nothing is handed in yet.
    const folder = page.getByRole("listitem", { name });
    const readNow = async () => {
      await folder.getByRole("button", { name: /^More actions for / }).click();
      await page.getByRole("menuitem", { name: "Read now" }).click();
    };
    // Reading the folder hands nothing in: no work, sorting or learning is asked for. The assistant's own background
    // readings (of areas, of the week) run on the worker's schedule whatever the test does, so they and the grand total
    // that includes them are left out of the comparison.
    const handedIn = async () => {
      const { total: _total, readings: _readings, ...rest } = await requests();
      return rest;
    };
    const before = await handedIn();
    await readNow();
    await expect(page.getByText(new RegExp(`^${name}: `)).last()).toBeVisible();
    await visit(page);
    expect(await handedIn()).toEqual(before);

    // A new file lands in the folder. Check now reads it, hands it in, and the assistant's result appears.
    const put = await fetch(`${FAKE}/__e2e/source-file`, {
      method: "POST",
      body: JSON.stringify({ text: "I will book the venue by 2026-11-05.\nWe need a printed agenda by 2026-11-06.\n" }),
    });
    expect(put.ok).toBe(true);
    await dismissToasts(page);
    await readNow();
    // The assistant reads it once; the action it filed is then in To-dos and questions, its one home.
    await expect.poll(async () => (await requests()).work, { timeout: 20_000 }).toBe(before.work + 1);
    // Its change is applied a moment after the run, so the list is opened once the server holds the to-do.
    await expect
      .poll(async () => JSON.stringify(await (await page.request.get("api/open-items")).json()), { timeout: 20_000 })
      .toContain("Book the venue by 2026-11-05.");
    await openView(page, "To-dos and questions");
    await expect(page.getByText(/^Book the venue\b/).first()).toBeVisible({ timeout: 20_000 });
    // The item that arrived is on What changed, named for the file.
    await page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: /^What .+ did/ }).click();
    await expect(page.getByRole("heading", { level: 2, name: "What changed" })).toBeVisible();
    await expect(page.getByText(/folder-note\.txt/).first()).toBeVisible();
    await visit(page);
  });

  test("J7. The obvious next steps from what came in: each button makes its record, and Undo takes it back", async ({
    page,
  }) => {
    test.setTimeout(240_000);
    collectProblems(page, problems);
    await page.goto(`?token=${info.token}`);
    await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeVisible();
    const toasts = page.getByRole("region", { name: "Notifications" });
    // Undo is done when the app says so ("Undone."), not when the button is pressed: the next press waits for it.
    const undo = async () => {
      await toasts.getByRole("button", { name: "Undo" }).last().click();
      await expect(toasts).toContainText("Undone.", { timeout: 20_000 });
    };
    // Undo and a correction start work of the assistant's own (a lesson from it); Today redraws its lines while that runs,
    // so a line is acted on only once nothing is queued or running.
    const settled = () =>
      expect
        .poll(async () => { const q = (await json<{ requests: { queued: number; running: number } }>("api/status")).requests; return q.queued + q.running === 0; }, { timeout: 60_000, message: "the assistant's own work settled" })
        .toBe(true);
    const json = async <T>(path: string): Promise<T> => {
      const response = await page.request.get(path);
      expect(response.status(), path).toBe(200);
      return (await response.json()) as T;
    };
    // What the fake AI service answers with when no stand-in rule makes the thing being tried: the next request that
    // holds these words.
    const script = async (when: string, ops: object[]) => {
      const sent = await fetch(`${FAKE}/__e2e/script`, {
        method: "POST",
        body: JSON.stringify({ when, answer: { summary: "Read by the journey's script.", ops } }),
      });
      expect(sent.ok).toBe(true);
    };
    // I hand in someone else's words; the result is a line on Today, and its card is read on What changed.
    const handIn = async (text: string) => {
      // Leaving Today first, so a line answered there (it stays until the person moves on) is gone when Today opens again.
      await page.getByRole("link", { name: /^What .+ did/ }).first().click();
      await expect(page.getByRole("heading", { level: 2, name: "What changed" })).toBeVisible();
      await expect(page.locator("main [data-skeleton]")).toHaveCount(0);
      // The changes already listed, so the one just handed in is found by what is new, whatever else (a lesson from a
      // correction) is listed above it.
      // Read from the server, not the page: the page's list may not yet show a change made a moment ago, which would then be taken for the new one.
      const known = (await json<{ id: string }[]>("api/changes")).map((c) => c.id);
      await page.getByRole("link", { name: /^Today/ }).first().click();
      await page.getByRole("button", { name: "Hand something in" }).first().click();
      // What came in from someone else, so it is brought in as a paste is, not typed.
      await pasteIn(page.getByLabel("Paste or type it here"), text);
      await page.getByRole("radio", { name: "Someone else" }).click();
      await page.getByRole("button", { name: "Hand in", exact: true }).click();
      // The change is Handled's when it needs no decision (design 7.7), so it is waited for by what the server lists.
      await expect
        .poll(async () => (await json<{ id: string }[]>("api/changes")).some((c) => !known.includes(c.id)), { timeout: 30_000 })
        .toBe(true);
      await page.getByRole("link", { name: /^What .+ did/ }).first().click();
      // The change just handed in is the one that was not listed before.
      // Choosing the line shows the whole change in the detail pane beside the list, which is what the steps read. It is finished,
      // or says it needs the person when something in it waits for them.
      const fresh = known.filter(Boolean).map((id) => `:not([data-choice="${id}"])`).join("");
      const line = page.getByRole("main").locator(`[data-row-list] > li[data-row]${fresh}`).filter({ has: page.locator("[data-state-mark]", { hasText: /^\s*(New|Done|Saved|Needs you)\s*$/ }) }).first();
      await expect(line).toBeVisible({ timeout: 30_000 });
      const expander = line.locator("[data-expander]").first();
      if ((await expander.getAttribute("aria-expanded")) !== "true") await expander.click();
      const detail = page.locator("aside[data-detail-pane] [data-detail-item]");
      await expect(detail).toBeVisible();
      return detail;
    };
    // A held item is decided in the detail of its change, with the answers its line on Today has and no link to it. This returns
    // the detail (or the one item of it that has `hasText`), where the item's answers are.
    const onToday = async (scope: Locator, hasText?: string) => {
      const item = hasText ? scope.locator("li[data-item]", { hasText }) : scope;
      await expect(item.getByRole("link", { name: "Answer on Today" })).toHaveCount(0);
      return item;
    };
    // The change's detail on What changed again (a line that comes back after Undo is a new line, so the newest changes are
    // looked at until one has the item).
    // The change that holds it is found from what the server lists (its held op naming `hasText`), then its own row is opened
    // and its detail waited for, since a detail read just before the Undo is redrawn a moment later.
    const backToToday = async (hasText: string) => {
      await openView(page, "What changed");
      const detail = page.locator("aside[data-detail-pane] [data-detail-item]");
      await expect(detail).toBeVisible();
      type Change = { id: string; changeset: { ops: { status: string; title?: string | null; label?: string | null }[] } | null };
      let holding: string | undefined;
      await expect
        .poll(async () => {
          const changes = await json<Change[]>("api/changes");
          holding = changes.find((c) => (c.changeset?.ops ?? []).some((o) => o.status === "held" && JSON.stringify(o).includes(hasText)))?.id;
          return holding;
        }, { timeout: 30_000, message: `a change holds an item naming ${hasText}` })
        .toBeTruthy();
      await page.getByRole("main").locator(`[data-row-list] > li[data-row][data-choice="${holding}"] [data-expander]`).first().click();
      const holder = detail.locator("li[data-item]", { hasText });
      await expect(holder.first()).toBeVisible({ timeout: 30_000 });
      return onToday(detail, hasText);
    };
    type Person = { id: string; name: string };
    const people = async () => (await json<Person[]>("api/people")).map((p) => p.name);
    const actionsOf = async () =>
      (await json<{ person: string; actions: { id: string; text: string; project_name: string | null }[] }[]>("api/followups")).flatMap(
        (s) => s.actions.map((a) => ({ ...a, person: s.person })),
      );
    const me = info.people[0];
    const [, first, newcomer] = info.people;
    const [base] = info.projects;
    const [festival, party, tour, retreat] = ["festival", "party", "tour", "retreat"].map((w) => `${base} ${w}`);

    // 1. Add a new person. A name nobody has on file is one question; the form starts from the name as written, with
    // the cursor in its first field. Adding sends the waiting action to them. Undo takes the person and the action
    // back (the question stays answered), so it is tried on one newcomer and the other is kept.
    let row = page.locator("[data-row-list] > li");
    const addNewcomer = async (name: string, keep: boolean) => {
      const sentence = `${name} will confirm the catering menu by 2026-11-20.`;
      row = await handIn(sentence);
      row = await onToday(row);
      await expect(row.getByRole("combobox", { name: `Who is “${name}”?` })).toBeVisible();
      // The last choice in the list opens the form in a drawer over the screen; nobody leaves it to add someone.
      await choose(row.getByRole("combobox", { name: `Who is “${name}”?` }), { label: "Add a person…" });
      const form = page.getByRole("dialog", { name: "New person" }).getByRole("form", { name: "New person" });
      await expect(form.getByLabel("Full name", { exact: true })).toBeFocused();
      await expect(form.getByLabel("Full name", { exact: true })).toHaveValue(name);
      await visit(page);
      await form.getByRole("button", { name: "Add and use" }).click();
      await expect(toasts).toContainText(`Added ${name}. Related work has resumed.`, { timeout: 20_000 });
      expect(await people()).toContain(name);
      const waiting = async () => (await actionsOf()).filter((a) => a.text.startsWith("Confirm the catering menu"));
      const owned = async () => (await json<Person[]>("api/people")).find((p) => p.name === name)?.id;
      expect((await waiting()).map((a) => a.person)).toContain(await owned());
      if (keep) return;
      const before = (await waiting()).length;
      await undo();
      await expect.poll(async () => (await people()).includes(name)).toBe(false);
      expect((await waiting()).length).toBe(before - 1);
    };
    await addNewcomer(first, false);
    await addNewcomer(newcomer, true);
    const added = (await json<Person[]>("api/people")).find((p) => p.name === newcomer)!;

    // 2. A contact detail found in what came in always waits; confirming it sets it on the person, and Undo takes it away.
    const reach = "555 0142";
    const direct = `Note from ${newcomer}: my direct line is ${reach}.`;
    await script("my direct line is", [
      { op: "person.contact", person: added.id, kind: "phone", value: reach, evidence: { quote: `my direct line is ${reach}` } },
    ]);
    row = await handIn(direct);
    row = await onToday(row);
    const reached = async () => JSON.stringify((await json<{ details: object }>(`api/record-pages/${added.id}?kind=person`)).details);
    expect(await reached()).not.toContain(reach);
    // A detail for someone saved is its own question, with the value and the person (S-1008).
    await expect(row).toContainText(newcomer);
    await expect(row).toContainText(reach);
    await row.getByRole("button", { name: "Add it", exact: true }).click();
    // The toast names what was done (who the detail was added to).
    await expect(toasts).toContainText(`Done: '${newcomer}'`);
    expect(await reached()).toContain(reach);
    await undo();
    await expect.poll(reached).not.toContain(reach);

    // 3. A project it hasn't heard of. Add makes the project and files what the same input made with no project under it;
    // Undo takes both back.
    const plans = `The ${festival} and the ${retreat} need plans. Remember to review each plan.`;
    await script("need plans", [
      { op: "note", text: "The plans are due soon." },
      { op: "action.add", text: "Review each plan", owners: [me], evidence: { quote: "Remember to review each plan" } },
      { op: "project.add", name: retreat, evidence: { quote: `the ${retreat} need plans` } },
      { op: "project.add", name: festival, evidence: { quote: `The ${festival}` } },
    ]);
    await handIn(plans);
    const projectNamed = async (name: string) => (await json<{ id: string; name: string }[]>("api/projects")).find((p) => p.name === name);
    const filed = async () => ({
      note: (await json<{ text: string; project_name: string | null }[]>("api/notes")).find((n) => n.text === "The plans are due soon.")?.project_name || null,
      action: (await actionsOf()).find((a) => a.text.startsWith("Review each plan"))?.project_name || null,
    });
    expect(await filed()).toEqual({ note: null, action: null });
    const proposal = (name: string) => page.getByRole("main").locator("li[data-item]", { hasText: `Add a project “${name}”?` });
    // Each proposal is its own line on Today, reached from its own link in the change's details on What changed.
    const toProposal = async (name: string) => {
      await backToToday(name);
      return proposal(name);
    };
    await (await toProposal(retreat)).getByRole("button", { name: "Add", exact: true }).click();
    await expect(toasts).toContainText(`Added the project ${retreat}.`, { timeout: 20_000 });
    expect(await filed()).toEqual({ note: retreat, action: retreat });
    await undo();
    await expect.poll(async () => await projectNamed(retreat)).toBeUndefined();
    expect(await filed()).toEqual({ note: null, action: null });
    // The Undo starts work of the assistant's own (a lesson from it), which Today redraws for; the next line is acted on after.
    await settled();
    await (await toProposal(festival)).getByRole("button", { name: "Add", exact: true }).click();
    await expect(toasts).toContainText(`Added the project ${festival}.`, { timeout: 20_000 });
    expect(await filed()).toEqual({ note: festival, action: festival });
    await visit(page);

    // 4. It's part of: the work of that input goes under the project I pick, the words are kept as a name for it, and Undo
    // brings the proposal back.
    const meeting = `Plans for the ${party} are due by Friday.`;
    await script("are due by Friday", [
      { op: "note", text: "The party plans are due Friday." },
      { op: "project.add", name: party, evidence: { quote: `Plans for the ${party}` } },
    ]);
    row = await handIn(meeting);
    row = await onToday(row, party);
    const partyNote = async () =>
      (await json<{ text: string; project_name: string | null }[]>("api/notes")).find((n) => n.text === "The party plans are due Friday.")?.project_name || null;
    for (const keep of [false, true]) {
      await row.getByRole("button", { name: `More actions for ${party}` }).click();
      await page.getByRole("menuitem", { name: "It's part of…" }).click();
      await choose(row.getByLabel(`“${party}” is part of`), { label: festival });
      await row.getByRole("button", { name: "File it there" }).click();
      await expect(toasts).toContainText(`Filed under ${festival}. “${party}” is kept as a name for it.`, { timeout: 20_000 });
      expect(await partyNote()).toBe(festival);
      expect(await projectNamed(party)).toBeUndefined();
      if (keep) break;
      await undo();
      await expect.poll(partyNote).toBeNull();
      row = await backToToday(party);
      await expect(row).toContainText(`Add a project “${party}”?`);
    }

    // 5. Not a project: nothing is filed anywhere and no project is made; the words are kept as not one; Undo brings it back.
    const trip = `Everyone is looking forward to the ${tour}.`;
    await script("is looking forward", [
      { op: "note", text: "Looking forward to it." },
      { op: "project.add", name: tour, evidence: { quote: `looking forward to the ${tour}` } },
    ]);
    row = await handIn(trip);
    await settled();
    row = await onToday(row, tour);
    let tourProposal = row;
    for (const keep of [false, true]) {
      await tourProposal.getByRole("button", { name: `More actions for ${tour}` }).click();
      await page.getByRole("menuitem", { name: "Not a project" }).click();
      await expect(toasts).toContainText(`“${tour}” is kept as not a project.`, { timeout: 20_000 });
      expect(await projectNamed(tour)).toBeUndefined();
      if (keep) break;
      await undo();
      await settled();
      tourProposal = await toProposal(tour);
      await expect(tourProposal).toBeVisible();
    }

    // 6. Drop, on an action that is no longer needed: it asks why, leaves the list at once, and Undo puts it back.
    // A to-do with no day, or with one its words don't say, is listed under Needs a date, so the note says the day. A day already past
    // is not taken from the assistant, so it is one ahead of the run's.
    const nextWeek = new Date(new Date(momentAt).getTime() + 7 * 86_400_000).toISOString().slice(0, 10);
    const inWords = new Date(`${nextWeek}T00:00:00Z`).toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric", timeZone: "UTC" });
    const agenda = `I will print the agenda by ${inWords}.`;
    await script("I will print the agenda", [{ op: "action.add", text: "Print the agenda.", owners: ["me"], due: nextWeek, due_words: `by ${inWords}`, evidence: { quote: agenda } }]);
    row = await handIn(agenda);
    // The to-do is in To-dos and questions, its one home.
    await openView(page, "To-dos and questions");
    const todo = page.getByRole("list", { name: "Open to-dos" }).getByRole("listitem").filter({ hasText: "Print the agenda." });
    await expect(todo).toHaveCount(1, { timeout: 20_000 });
    await todo.getByRole("button", { name: "More actions for Print the agenda." }).click();
    await page.getByRole("menuitem", { name: "Drop" }).click();
    await page.getByLabel("Why isn't it needed?").fill("The printer sends it.");
    await page.getByRole("button", { name: "Drop it" }).click();
    await expect(toasts).toContainText("Dropped as no longer needed.");
    expect((await actionsOf()).filter((a) => a.text === "Print the agenda.")).toHaveLength(0);
    await undo();
    await expect.poll(async () => (await actionsOf()).filter((a) => a.text === "Print the agenda.").length).toBe(1);

    // 7. Add to the nearest action: a new action with no owner that nearly repeats one I have is added to that one, and Undo
    // gives it back as a question about who owns it.
    // A copy of an open to-do goes back to the assistant naming that one (S-1040); this assistant keeps it each time, so
    // its answer is scripted for every round: the first, the two returns and the stronger model's (four in all).
    const again = "Somebody should print the agenda.";
    for (let round = 0; round < 4; round++) {
      await script("Somebody should print", [{ op: "action.add", text: "Print the agenda.", owners: [], evidence: { quote: again } }]);
    }
    row = await handIn(again);
    row = await onToday(row);
    await expect(row.getByText("Who owns this?")).toBeVisible();
    await row.getByRole("button", { name: "Add to “Print the agenda.”" }).click();
    await expect(toasts).toContainText("Added to Print the agenda.");
    expect((await actionsOf()).filter((a) => a.text === "Print the agenda.")).toHaveLength(1);
    await undo();
    // The question is back in the change's detail, already open to be answered there (a held item is decided in place).
    await expect(row.getByText("Who owns this?")).toBeVisible();
    await visit(page);
  });

  test("J4. An add-on from the list: I install it, turn it on, open its screen, then remove it, and the app takes in each change by itself", async ({
    page,
  }) => {
    test.setTimeout(240_000);
    collectProblems(page, problems);
    await page.goto(`?token=${info.token}`);
    await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)/ })).toBeVisible();

    // The app runs in a throwaway environment of its own, so an install from the screen can't reach the project's.
    expect(info.install_target).toBeTruthy();
    expect(info.install_target).not.toBe(info.project_site);

    // Add-ons lists what the catalog offers: what it adds and reaches, and an Install button.
    await openView(page, "Add-ons");
    await expect(page.getByRole("heading", { name: "Add-ons", exact: true })).toBeVisible();
    const row = page.locator("[data-row-list] > li", { hasText: "Example panel" });
    await expect(row).toHaveCount(1);
    await expect(row).toContainText("1 screen");
    await expect(row).toContainText("Free");
    await visit(page);
    expect(existsSync(join(String(info.install_target), "journey_panel"))).toBe(false);

    // Install puts it in place and the app takes it in by itself (the person's install is their word for it): the waiting
    // notice names the add-on, nothing asks for a restart, and it is not turned on.
    // Install first shows what the add-on will ask for; its own Install goes on.
    await row.getByRole("button", { name: "Add Example panel" }).click();
    await page.getByRole("dialog", { name: "Before you add Example panel" }).getByRole("button", { name: "Add" }).click();
    const notices = page.getByRole("region", { name: "Notifications" });
    await expect(notices.getByText("Example panel is ready.")).toBeVisible({ timeout: 90_000 });
    expect(existsSync(join(String(info.install_target), "journey_panel"))).toBe(true);
    // Nothing reaches the computer's own add-ons place.
    expect(existsSync(join(String(info.real_install_target), "journey_panel"))).toBe(false);
    await expect(page.getByRole("button", { name: "Restart now" })).toHaveCount(0);
    await connectedAgain(page);
    await visit(page);

    // It is listed as Installed, off; turning it on is taken in the same way, with no restart to choose.
    const onList = page.locator("[data-row-list] > li", { hasText: "Example panel" });
    await expect(onList.getByText("Installed · Off", { exact: true }).first()).toBeVisible();
    await onList.getByRole("button", { name: "Turn on Example panel" }).click();
    // Taken in when its screen reaches the sidebar, below.
    await expect(page.getByRole("button", { name: "Restart now" })).toHaveCount(0);
    await connectedAgain(page);

    // Its screen is in the sidebar (once the app has told the page about it) and opens. The page learns of it when it
    // reloads its data after reconnecting, which a busy machine can take longer than the default wait to do.
    await expect(page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: "Example overview" })).toBeVisible({
      timeout: 30_000,
    });
    await openView(page, "Example overview");
    await expect(page.getByRole("heading", { level: 1, name: "Example overview" })).toBeVisible();
    await expect(page.getByText("This page comes from the example add-on.")).toBeVisible();
    await visit(page);

    // It is on, and its menu offers Remove all the same (S-0362: Remove was hidden until the add-on was off). Remove turns it off
    // and removes it in one step, and asks first, saying so, because Undo can't bring it back; Cancel leaves it on.
    await openView(page, "Add-ons");
    const installed = page.locator("[data-row-list] > li", { hasText: "Example panel" });
    await expect(installed.getByRole("button", { name: "Turn off Example panel" })).toBeVisible();
    await installed.getByRole("button", { name: "More actions for Example panel" }).click();
    await page.getByRole("menuitem", { name: "Remove" }).click();
    const ask = page.getByRole("dialog", { name: "Remove Example panel?" });
    await expect(ask).toContainText("turns it off");
    await expect(ask).toContainText("can't be undone");
    await ask.getByRole("button", { name: "Cancel" }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await expect(installed.getByRole("button", { name: "Turn off Example panel" })).toBeVisible();
    await installed.getByRole("button", { name: "More actions for Example panel" }).click();
    // Removing is taken in by itself too: the add-on stops, with no restart to choose.
    const removed = page.waitForResponse((r) => r.url().endsWith("/uninstall") && r.request().method() === "POST");
    await page.getByRole("menuitem", { name: "Remove" }).click();
    // Removing asks first; the backup is made and the removal goes ahead when the person says so.
    await page.getByRole("dialog").getByRole("button", { name: "Remove it" }).click();
    expect((await removed).ok()).toBe(true);
    await expect(installed.getByRole("alert")).toHaveCount(0);
    // Taken in when its screen leaves the sidebar, below; the swap on its way asks nothing of the person meanwhile.
    await expect(page.getByRole("button", { name: "Restart now" })).toHaveCount(0, { timeout: 90_000 });
    await connectedAgain(page);
    await expect(page.getByRole("navigation", { name: "Views" }).getByRole("link", { name: "Example overview" })).toHaveCount(0);
    await openView(page, "Add-ons");

    // Removed: it is no longer marked Installed, the files are gone from the place the app installs into, and the
    // catalog offers it again.
    await expect(page.locator("[data-row-list] > li", { hasText: "Example panel" }).getByText(/^Installed/)).toHaveCount(0);
    expect(existsSync(join(String(info.install_target), "journey_panel"))).toBe(false);
    await page.reload();
    await expect(page.locator("[data-row-list] > li", { hasText: "Example panel" }).getByText(/^Installed/)).toHaveCount(0);
    await expect(
      page.locator("[data-row-list] > li", { hasText: "Example panel" }).getByRole("button", { name: "Add Example panel" }),
    ).toBeVisible();
    await visit(page);

    // The project's own environment never held the add-on: nothing in it was installed from the screen.
    const site = String(info.project_site);
    const marked = readdirSync(site).filter(
      (name) =>
        name.endsWith(".dist-info") &&
        existsSync(join(site, name, "INSTALLER")) &&
        readFileSync(join(site, name, "INSTALLER"), "utf8").trim() === "thimbleby",
    );
    expect(marked).toEqual([]);
    expect(existsSync(join(site, "journey_panel"))).toBe(false);
  });
});
