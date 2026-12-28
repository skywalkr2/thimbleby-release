// The People section of a work side's page and each side on a person's own page (S-0913, design 6.34, 7.9): one saved person is a
// peer consultant on the job and a beta reader and a beta tester in the person's own business, with one identity and one set of
// contact details; each side shows only its own roles. Adding, editing and taking off each work, with Undo, from the keyboard too,
// at a desktop and a phone width with no sideways scroll. The server (`--sides --plain-stages`) has a job and a business; names typed
// here are made-up ones.
import { expect, type APIRequestContext, type Locator, type Page } from "@playwright/test";
import { test } from "./test";
import { openAddPerson } from "./journey-helpers";

const LOADED = { timeout: 20_000 };
const AUTH = { Authorization: "Bearer e2e-token" };

interface Seeded {
  sides: Record<"personal" | "job" | "business", { id: string; name: string }>;
}

const go = (page: Page, hash: string) =>
  page.evaluate((to) => {
    window.location.hash = to;
  }, hash);
const heading = (page: Page, name: string | RegExp) => expect(page.getByRole("heading", { level: 1, name }).first()).toBeVisible(LOADED);
const wider = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
/** A person's own page, by address (a narrow window opens a preview from a name in the list). */
async function openPageOf(page: Page, request: APIRequestContext, name: string) {
  const found = (await (await request.get("api/people", { headers: AUTH })).json()) as { id: string; name: string }[];
  const id = found.find((x) => x.name === name)?.id;
  expect(id).toBeTruthy();
  await go(page, `records/person/${id}`);
  await heading(page, name);
}
const section = (page: Page) => page.locator("[data-side-people]");

const widths = [
  { label: "1280", width: 1280, height: 900 },
  { label: "390", width: 390, height: 844 },
];

for (const size of widths) {
  test.describe(`People on a side, at ${size.label} wide`, () => {
    test.use({ viewport: { width: size.width, height: size.height } });

    test("one person is a peer consultant on the job and a beta reader and tester in the business, each side shows only its own, and Remove and Undo work", async ({ page, request }) => {
      test.setTimeout(180_000);
      const seeded = (await (await request.get("__e2e/sides")).json()) as Seeded;
      const { job, business } = seeded.sides;
      const stamp = `${size.label}${Date.now().toString(36)}`;
      const name = `Gig Consultant ${stamp}`;
      const other = `Second Saved ${stamp}`;
      const make = async (full_name: string, email: string) => {
        const made = await request.post("api/people", { headers: AUTH, data: { full_name, how_to_reach: { email: [email] } } });
        expect(made.ok()).toBeTruthy();
        return ((await made.json()) as { id: string }).id;
      };
      const id = await make(name, `gig.${stamp}@example.com`);
      await make(other, `second.${stamp}@example.com`);

      await page.goto("?token=e2e-token#today");
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);

      // The job: pick the saved person from the list; the form for what they are here opens with the cursor in it.
      await go(page, `records/project/${encodeURIComponent(job.id)}`);
      await heading(page, job.name);
      await expect(section(page).getByRole("heading", { name: "People" })).toBeVisible(LOADED);
      await section(page).getByRole("combobox", { name: "Add someone" }).click();
      await page.getByRole("option", { name, exact: true }).click();
      const form = page.getByRole("form", { name: `What ${name} is here` });
      await expect(form.getByRole("textbox", { name: "Role 1" })).toBeFocused(LOADED);
      // The form stands inside its card with room at both edges, so no label, box or focus ring touches the border.
      const room = await form.evaluate((el) => {
        const card = el.closest("ul")!.getBoundingClientRect();
        const parts = [...el.querySelectorAll("h3, label, input, textarea, button")].map((part) => part.getBoundingClientRect());
        return { left: Math.min(...parts.map((b) => b.left)) - card.left, right: card.right - Math.max(...parts.map((b) => b.right)) };
      });
      expect(room.left).toBeGreaterThanOrEqual(12);
      expect(room.right).toBeGreaterThanOrEqual(12);
      await form.getByRole("textbox", { name: "Role 1" }).fill("peer consultant");
      await form.getByRole("button", { name: "Save" }).click();
      await expect(form).toHaveCount(0, LOADED);
      const jobRow = section(page).locator("li", { hasText: name });
      await expect(jobRow).toContainText("peer consultant", LOADED);
      expect(await wider(page)).toBeLessThanOrEqual(0);

      // The business: both beta roles, picked and written the same way.
      await go(page, `records/project/${encodeURIComponent(business.id)}`);
      await heading(page, business.name);
      await section(page).getByRole("combobox", { name: "Add someone" }).click();
      await page.getByRole("option", { name, exact: true }).click();
      const bform = page.getByRole("form", { name: `What ${name} is here` });
      await expect(bform.getByRole("textbox", { name: "Role 1" })).toBeFocused(LOADED);
      await bform.getByRole("textbox", { name: "Role 1" }).fill("beta reader");
      await bform.getByRole("button", { name: "Add a role" }).click();
      await bform.getByRole("textbox", { name: "Role 2" }).fill("beta tester");
      await bform.getByRole("button", { name: "Save" }).click();
      await expect(bform).toHaveCount(0, LOADED);
      const bizRow = section(page).locator("li", { hasText: name });
      await expect(bizRow).toContainText("beta reader, beta tester", LOADED);
      await expect(bizRow).not.toContainText("peer consultant");
      expect(await wider(page)).toBeLessThanOrEqual(0);

      // The job still shows only its own role.
      await go(page, `records/project/${encodeURIComponent(job.id)}`);
      await heading(page, job.name);
      await expect(section(page).locator("li", { hasText: name })).toContainText("peer consultant", LOADED);
      await expect(section(page)).not.toContainText("beta reader");
      await expect(section(page)).not.toContainText("beta tester");

      // The person's own page shows both sides, each with its own roles, and one set of contact details.
      await go(page, `records/person/${encodeURIComponent(id)}`);
      await heading(page, name);
      const onJob = page.getByRole("region", { name: `On ${job.name}` });
      const onBusiness = page.getByRole("region", { name: `On ${business.name}` });
      await expect(onJob).toContainText("peer consultant", LOADED);
      await expect(onJob).not.toContainText("beta");
      await expect(onBusiness).toContainText("beta reader, beta tester", LOADED);
      await expect(onBusiness).not.toContainText("peer consultant");
      await expect(page.getByText(`gig.${stamp}@example.com`).first()).toBeVisible(LOADED);
      expect(await wider(page)).toBeLessThanOrEqual(0);

      // Remove from the business acts at once; Undo brings the person back with their roles.
      await go(page, `records/project/${encodeURIComponent(business.id)}`);
      await heading(page, business.name);
      await expect(bizRow).toBeVisible(LOADED);
      await page.getByRole("button", { name: `More actions for ${name}` }).click();
      await page.getByRole("menuitem", { name: "Remove from this side" }).click();
      await expect(bizRow).toHaveCount(0, LOADED);
      await page.getByRole("button", { name: "Undo" }).click();
      await expect(bizRow).toContainText("beta reader, beta tester", LOADED);

      // The keyboard reaches Edit and Cancel, and Add.
      const more = page.getByRole("button", { name: `More actions for ${name}` });
      await more.focus();
      await page.keyboard.press("Enter");
      await expect(page.getByRole("menuitem", { name: "Edit" })).toBeFocused(LOADED);
      await page.keyboard.press("Enter");
      const again = page.getByRole("form", { name: `What ${name} is here` });
      await expect(again.getByRole("textbox", { name: "Role 1" })).toBeFocused(LOADED);
      await again.getByRole("button", { name: "Cancel" }).focus();
      await page.keyboard.press("Enter");
      await expect(again).toHaveCount(0, LOADED);
      const add: Locator = section(page).getByRole("combobox", { name: "Add someone" });
      await add.focus();
      await page.keyboard.press("Enter");
      await expect(page.getByRole("listbox")).toBeVisible(LOADED);
      // Arrow down the list (it also holds people left by other runs) until the cursor is on the one wanted, then pick it.
      for (let i = 0; i < 60; i++) {
        // The list keeps the cursor on itself and names the chosen option by `aria-activedescendant`.
        const now = await page.evaluate(() => {
          const at = document.activeElement;
          const chosen = at?.getAttribute("aria-activedescendant");
          return (chosen ? document.getElementById(chosen) : at)?.textContent ?? "";
        });
        if (now.trim() === other) break;
        await page.keyboard.press("ArrowDown");
      }
      await page.keyboard.press("Enter");
      await expect(page.getByRole("form", { name: `What ${other} is here` })).toBeVisible(LOADED);
      expect(await wider(page)).toBeLessThanOrEqual(0);
    });
  });
}

for (const size of widths) {
  test.describe(`Important dates from the Personal people list, at ${size.label} wide`, () => {
    test.use({ viewport: { width: size.width, height: size.height } });

    test("S-1007. a date is added from a friend's row on the Personal people list, shows its next day there, is edited and removed with Undo, and never shows on a work side", async ({ page, request }) => {
      test.setTimeout(180_000);
      const seeded = (await (await request.get("__e2e/sides")).json()) as Seeded;
      const { personal, job } = seeded.sides;
      const stamp = `${size.label}${Date.now().toString(36)}`;
      const name = `Dated Friend ${stamp}`;
      const made = await request.post("api/people", { headers: AUTH, data: { full_name: name, how_to_reach: { email: [`dated.${stamp}@example.com`] } } });
      expect(made.ok()).toBeTruthy();
      const id = ((await made.json()) as { id: string }).id;
      // The same person is on the job too, so the work side has a row to leak a date onto.
      expect((await request.post(`api/sides/${encodeURIComponent(job.id)}/people`, { headers: AUTH, data: { person: id, fields: {} } })).ok()).toBeTruthy();

      await page.goto("?token=e2e-token#today");
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
      await go(page, `records/project/${encodeURIComponent(personal.id)}`);
      await heading(page, personal.name);

      // Personal: pick the saved person from the list, then Add a date from the row opens the form with the cursor in its name.
      await section(page).getByRole("combobox", { name: "Add someone" }).click();
      await page.getByRole("option", { name, exact: true }).click();
      const form = page.getByRole("form", { name: `What ${name} is here` });
      await expect(form).toBeVisible(LOADED);
      await form.getByRole("button", { name: "Cancel" }).click();
      const row = section(page).locator("li", { hasText: name });
      await row.getByRole("button", { name: `Add a date for ${name}` }).click();
      const dates = page.getByRole("form", { name: `What ${name} is here` });
      await expect(dates.getByRole("combobox", { name: "Date 1", exact: true })).toBeFocused(LOADED);
      await dates.getByRole("combobox", { name: "Month of date 1" }).click();
      await page.getByRole("option", { name: "December", exact: true }).click();
      await dates.getByRole("combobox", { name: "Day of date 1" }).click();
      await page.getByRole("option", { name: "12", exact: true }).click();
      await dates.getByRole("button", { name: "Save" }).click();
      await expect(dates).toHaveCount(0, LOADED);
      await expect(row).toContainText("Birthday · every year, next on", LOADED);
      expect(await wider(page)).toBeLessThanOrEqual(0);

      // Edit changes the name of the date; Undo brings the birthday back.
      await row.getByRole("button", { name: `More actions for ${name}` }).click();
      await page.getByRole("menuitem", { name: "Edit" }).click();
      const edit = page.getByRole("form", { name: `What ${name} is here` });
      await edit.getByRole("combobox", { name: "Date 1", exact: true }).click();
      await page.getByRole("option", { name: "Anniversary", exact: true }).click();
      await edit.getByRole("button", { name: "Save" }).click();
      await expect(row).toContainText("Anniversary · every year, next on", LOADED);
      await page.getByRole("button", { name: "Undo" }).click();
      await expect(row).toContainText("Birthday · every year, next on", LOADED);

      // The work side shows the same person with no date at all.
      await go(page, `records/project/${encodeURIComponent(job.id)}`);
      await heading(page, job.name);
      const jobRow = section(page).locator("li", { hasText: name });
      await expect(jobRow).toBeVisible(LOADED);
      await expect(jobRow).not.toContainText("Birthday");
      await expect(jobRow.getByRole("button", { name: /Add a date/ })).toHaveCount(0);
      expect(await wider(page)).toBeLessThanOrEqual(0);

      // Back on Personal, remove the date: the row says nothing about dates, and Undo restores it.
      await go(page, `records/project/${encodeURIComponent(personal.id)}`);
      await heading(page, personal.name);
      await row.getByRole("button", { name: `More actions for ${name}` }).click();
      await page.getByRole("menuitem", { name: "Edit" }).click();
      const rm = page.getByRole("form", { name: `What ${name} is here` });
      await rm.getByRole("button", { name: "Remove this date" }).click();
      await rm.getByRole("button", { name: "Save" }).click();
      await expect(row).not.toContainText("Birthday", LOADED);
      await page.getByRole("button", { name: "Undo" }).click();
      await expect(row).toContainText("Birthday · every year, next on", LOADED);
    });
  });
}

// S-1011: a work side's Holidays section, and the Timeline following it. The same day is a day off on the job and a working day in
// the business; Undo and "As the calendar has it" bring it back. The Timeline's lanes show at a wide window only (a narrow one lists
// by week), so the lanes are read at 1280 and the section is used at both widths with no sideways scroll.
for (const size of widths) {
  test.describe(`Holidays of a work side, at ${size.label} wide`, () => {
    test.use({ viewport: { width: size.width, height: size.height } });

    test("S-1011. the business works a holiday the job takes off, from the keyboard, with Undo and the Timeline following", async ({ page, request }) => {
      test.setTimeout(180_000);
      const seeded = (await (await request.get("__e2e/sides")).json()) as Seeded;
      const { job, business } = seeded.sides;
      const stamp = `${size.label}${Date.now().toString(36)}`;

      // A holiday inside the next ten weeks (the range a 1280 window draws as lanes), and a to-do on that day in each side
      // so each has a lane.
      const weeks = (await (await request.get("api/schedule/timeline?range=ten_weeks", { headers: AUTH })).json()) as { off_days: { day: string; kind: string; reason: string }[] };
      const holiday = weeks.off_days.find((o) => o.kind === "holiday");
      expect(holiday, "the workspace's calendar has a holiday in the next ten weeks").toBeTruthy();
      type Calendar = { holidays: { name: string; label: string; chosen: boolean }[]; read_version: number };
      const calendarOf = async () => (await (await request.get(`api/sides/${encodeURIComponent(business.id)}/holidays`, { headers: AUTH })).json()) as Calendar;
      // Each run starts from the calendar as it is: a choice a run at another width left behind is taken back first.
      for (let calendar = await calendarOf(), left = calendar.holidays.find((h) => h.chosen); left; calendar = await calendarOf(), left = calendar.holidays.find((h) => h.chosen)) {
        const reset = await request.post(`api/sides/${encodeURIComponent(business.id)}/holidays/${encodeURIComponent(left.name)}`, { headers: AUTH, data: { observed: null, read_version: calendar.read_version } });
        expect(reset.ok(), await reset.text()).toBe(true);
      }
      const calendar = await calendarOf();
      const label = calendar.holidays.find((h) => h.label.toLowerCase() === holiday!.reason.toLowerCase())?.label ?? holiday!.reason;
      const me = ((await (await request.get("api/people", { headers: AUTH })).json()) as Array<{ id: string; is_pm: boolean }>).find((p) => p.is_pm)!.id;
      for (const [side, what] of [[job.id, "Job"], [business.id, "Business"]] as const) {
        const made = await request.post("api/todos", { headers: AUTH, data: { text: `${what} paperwork ${stamp}`, when: holiday!.day, owners: [me], project: side } });
        expect(made.ok(), await made.text()).toBe(true);
      }

      await page.goto("?token=e2e-token#today");
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
      await go(page, `records/project/${encodeURIComponent(business.id)}`);
      await heading(page, business.name);
      const holidays = page.locator("[data-side-holidays]");
      await expect(holidays.getByRole("heading", { name: "Holidays" })).toBeVisible(LOADED);
      await holidays.getByRole("button", { name: "Change" }).click();
      const row = holidays.locator("li", { hasText: label }).first();
      await expect(row).toContainText("From your holiday calendar", LOADED);
      const pick = row.getByRole("combobox", { name: new RegExp(label) });
      await expect(pick).toContainText("Day off");

      // From the keyboard: the list opens with Enter, and the choice is made with the arrow keys and Enter. Undo takes it back.
      await pick.focus();
      await page.keyboard.press("Enter");
      await expect(page.getByRole("option", { name: "Working day" })).toBeVisible();
      // The list keeps the cursor and marks the choice it is on; the arrow key moves from Day off to Working day.
      await page.keyboard.press("ArrowDown");
      await page.keyboard.press("Enter");
      await expect(row).toContainText("Your choice", LOADED);
      await expect(pick).toContainText("Working day");
      expect(await wider(page)).toBeLessThanOrEqual(0);
      await page.getByRole("button", { name: "Undo" }).click();
      await expect(row).toContainText("From your holiday calendar", LOADED);
      await expect(pick).toContainText("Day off");

      // Chosen again: the business works the day.
      await pick.click();
      await page.getByRole("option", { name: "Working day" }).click();
      await expect(row).toContainText("Your choice", LOADED);

      if (size.width >= 1000) {
        const lanes = async () => {
          await go(page, "schedule");
          await expect(page.getByRole("main").getByRole("heading", { level: 1, name: "Schedule" })).toBeVisible(LOADED);
          await page.getByRole("tab", { name: "Timeline" }).click();
          await page.getByRole("main").getByRole("heading", { level: 2 }).getByRole("button").click();
          await page.getByRole("menuitemradio", { name: "10 weeks" }).click();
          await expect(page.locator('main [data-timeline][data-mode="wide"]')).toBeVisible(LOADED);
          const marks = (id: string) => page.locator(`[data-lane="${id}"] [data-off="holiday"]`).count();
          await expect(page.locator(`[data-lane="${job.id}"]`)).toBeVisible(LOADED);
          await expect(page.locator(`[data-lane="${business.id}"]`)).toBeVisible(LOADED);
          return { job: await marks(job.id), business: await marks(business.id) };
        };
        const worked = await lanes();
        expect(worked.job, "the job's lane keeps the holiday").toBeGreaterThan(0);
        expect(worked.business, "the business's lane no longer draws it").toBe(worked.job - 1);
        await expect(page.locator(`[data-lane="${business.id}"]`).getByText(new RegExp(`Works on .*${label}`, "i"))).toHaveCount(1);
        await expect(page.locator(`[data-lane="${job.id}"]`).getByText(/Works on/)).toHaveCount(0);
        expect(await wider(page)).toBeLessThanOrEqual(0);
      }

      // As the calendar has it: the business takes the day off again, and the Timeline follows.
      await go(page, `records/project/${encodeURIComponent(business.id)}`);
      await heading(page, business.name);
      // The page was reloaded where the Timeline was visited, so the list is closed again there.
      if (size.width >= 1000) await holidays.getByRole("button", { name: "Change" }).click();
      await pick.click();
      await page.getByRole("option", { name: "As the calendar has it" }).click();
      await expect(row).toContainText("From your holiday calendar", LOADED);
      await expect(pick).toContainText("Day off");
      expect(await wider(page)).toBeLessThanOrEqual(0);
      if (size.width >= 1000) {
        await go(page, "schedule");
        await page.getByRole("tab", { name: "Timeline" }).click();
        await page.getByRole("main").getByRole("heading", { level: 2 }).getByRole("button").click();
        await page.getByRole("menuitemradio", { name: "10 weeks" }).click();
        await expect(page.locator('main [data-timeline][data-mode="wide"]')).toBeVisible(LOADED);
        await expect
          .poll(async () => (await page.locator(`[data-lane="${business.id}"] [data-off="holiday"]`).count()) - (await page.locator(`[data-lane="${job.id}"] [data-off="holiday"]`).count()), LOADED)
          .toBe(0);
      }
    });
  });
}

// S-1102 and S-1103: the add and edit person panel. A person added on Personal gets a birthday from lists and a relation from a list, and
// their own page says when the birthday next comes; a role is typed, with the roles already used on the side offered to pick from.
for (const size of widths) {
  test.describe(`The person panel, at ${size.label} wide`, () => {
    test.use({ viewport: { width: size.width, height: size.height } });

    test("S-1102. a person is added on Personal with a birthday and a relation picked from lists, and their page shows the next birthday; Undo takes it off", async ({ page, request }) => {
      test.setTimeout(180_000);
      const name = `Panel Friend ${size.label}${Date.now().toString(36)}`;
      await page.goto("?token=e2e-token#today");
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
      await go(page, "records/people");
      await heading(page, "People");
      // A new person is asked the name only; their birthday and who they are to you are added on their own form afterwards.
      await openAddPerson(page);
      const adding = page.getByRole("dialog", { name: "Add a person" });
      await expect(adding.getByRole("textbox", { name: "Full name" })).toBeFocused(LOADED);
      await adding.getByLabel("Full name").fill(name);
      await expect(adding.getByRole("group", { name: "Which sides do you know them from?" }).getByRole("checkbox", { name: "Personal" })).toBeChecked();
      await expect(adding.getByText("Important dates")).toHaveCount(0);
      await expect(adding.getByText("More details")).toHaveCount(0);
      expect(await wider(page)).toBeLessThanOrEqual(0);
      await adding.getByRole("button", { name: "Add a person" }).click();
      await expect(adding).toHaveCount(0, LOADED);
      await openPageOf(page, request, name);
      await page.getByRole("button", { name: "Edit", exact: true }).first().click();
      const dialog = page.getByRole("dialog", { name: "Edit person" });
      // Important dates is in the panel itself, not behind More details.
      await expect(dialog.getByText("Important dates")).toBeVisible(LOADED);
      await dialog.getByRole("button", { name: "Add a date" }).click();
      await dialog.getByRole("combobox", { name: "Month of date 1" }).click();
      await page.getByRole("option", { name: "December", exact: true }).click();
      await dialog.getByRole("combobox", { name: "Day of date 1" }).click();
      await page.getByRole("option", { name: "12", exact: true }).click();
      await dialog.getByText("More details").click();
      await dialog.getByRole("combobox", { name: /^Who they are to you/ }).click();
      await page.getByRole("option", { name: "Friend", exact: true }).click();
      expect(await wider(page)).toBeLessThanOrEqual(0);
      await dialog.getByRole("button", { name: "Save" }).click();
      await expect(dialog).toHaveCount(0, LOADED);

      // A narrow window opens a preview from a name in the list, so the person's own page is opened by its address.
      const found = (await (await request.get("api/people", { headers: AUTH })).json()) as { id: string; name: string }[];
      const id = found.find((x) => x.name === name)?.id;
      expect(id).toBeTruthy();
      await go(page, `records/person/${id}`);
      await heading(page, name);
      await expect(page.getByText("Birthday · every year, next on").first()).toBeVisible(LOADED);
      await expect(page.getByText("friend", { exact: true }).first()).toBeVisible(LOADED);
      expect(await wider(page)).toBeLessThanOrEqual(0);

      // Edit opens with the date held; removing it is saved, and Undo brings it back.
      await page.getByRole("button", { name: "Edit", exact: true }).first().click();
      const edit = page.getByRole("dialog", { name: "Edit person" });
      await edit.getByRole("button", { name: "Remove this date" }).click({ timeout: 20_000 });
      await edit.getByRole("button", { name: "Save" }).click();
      await expect(edit).toHaveCount(0, LOADED);
      await expect(page.getByText("Birthday · every year, next on")).toHaveCount(0, LOADED);
      await page.getByRole("button", { name: "Undo" }).click();
      await expect(page.getByText("Birthday · every year, next on").first()).toBeVisible(LOADED);
    });

    test("S-1103. a role is typed and the roles already used on that side are offered to pick from", async ({ page, request }) => {
      test.setTimeout(180_000);
      const seeded = (await (await request.get("__e2e/sides")).json()) as Seeded;
      const stamp = `${size.label}${Date.now().toString(36)}`;
      const used = `Proofreader ${stamp}`;
      const made = await request.post("api/people", { headers: AUTH, data: { full_name: `Role Holder ${stamp}`, role: used, sides: [seeded.sides.job.id], how_to_reach: { email: [`role.${stamp}@example.com`] } } });
      expect(made.ok()).toBeTruthy();
      await page.goto("?token=e2e-token#today");
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
      await go(page, "records/people");
      await heading(page, "People");
      await openAddPerson(page);
      const adding = page.getByRole("dialog", { name: "Add a person" });
      await adding.getByLabel("Full name").fill(`Role Taker ${stamp}`);
      const group = adding.getByRole("group", { name: "Which sides do you know them from?" });
      await group.getByRole("checkbox", { name: "Personal" }).uncheck();
      await group.getByRole("checkbox", { name: seeded.sides.job.name }).check();
      await adding.getByRole("button", { name: "Add a person" }).click();
      await expect(adding).toHaveCount(0, LOADED);
      await openPageOf(page, request, `Role Taker ${stamp}`);
      await page.getByRole("button", { name: "Edit", exact: true }).first().click();
      const dialog = page.getByRole("dialog", { name: "Edit person" });
      await dialog.getByText("More details").click();
      await dialog.getByRole("combobox", { name: "Pick from roles already used" }).click();
      await page.getByRole("option", { name: used, exact: true }).click();
      await expect(dialog.getByRole("textbox", { name: /^Role/ })).toHaveValue(used);
      expect(await wider(page)).toBeLessThanOrEqual(0);
    });

    test("S-1125. a person is added, then given a first name changed from their full name and two other names in a box each", async ({ page, request }) => {
      test.setTimeout(180_000);
      const stamp = `${size.label}${Date.now().toString(36)}`;
      const name = `Fay Marie Names${stamp}`;
      await page.goto("?token=e2e-token#today");
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
      await go(page, "records/people");
      await heading(page, "People");
      await openAddPerson(page);
      const adding = page.getByRole("dialog", { name: "Add a person" });
      await adding.getByLabel("Full name").fill(name);
      await adding.getByRole("button", { name: "Add a person" }).click();
      await expect(adding).toHaveCount(0, LOADED);
      await openPageOf(page, request, name);
      await page.getByRole("button", { name: "Edit", exact: true }).first().click();
      const dialog = page.getByRole("dialog", { name: "Edit person" });
      await dialog.getByText("More details").click();
      // The first name starts as the first word of the full name, in a box.
      await expect(dialog.getByRole("textbox", { name: "First name" })).toHaveValue("Fay");
      await dialog.getByRole("textbox", { name: "First name" }).fill("Marie");
      await dialog.getByRole("textbox", { name: "Other names" }).fill(`Fifi${stamp}`);
      await dialog.getByRole("button", { name: "Add another name" }).click();
      await dialog.getByRole("textbox", { name: "Other name 2" }).fill(`F Names${stamp}`);
      expect(await wider(page)).toBeLessThanOrEqual(0);
      await dialog.getByRole("button", { name: "Save" }).click();
      await expect(dialog).toHaveCount(0, LOADED);
      const found = (await (await request.get("api/people", { headers: AUTH })).json()) as { name: string; first_name: string | null; aliases: string[] }[];
      const saved = found.find((x) => x.name === name);
      expect(saved?.first_name).toBe("Marie");
      expect(saved?.aliases).toEqual([`Fifi${stamp}`, `F Names${stamp}`]);
    });

    test("S-1126. a personal person's page has a Personal side with the dates editor, a birthday added there shows in the panel, and no work question is asked", async ({ page, request }) => {
      test.setTimeout(180_000);
      const seeded = (await (await request.get("__e2e/sides")).json()) as Seeded;
      const name = `Page Friend ${size.label}${Date.now().toString(36)}`;
      const made = await request.post("api/people", { headers: AUTH, data: { full_name: name, sides: [seeded.sides.personal.id] } });
      expect(made.ok()).toBeTruthy();
      const id = ((await made.json()) as { id: string }).id;
      await page.goto("?token=e2e-token#today");
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
      await go(page, `records/person/${id}`);
      await heading(page, name);
      const side = page.getByRole("region", { name: `On ${seeded.sides.personal.name}` });
      await expect(side).toBeVisible(LOADED);
      await expect(page.getByText("How you work with them")).toHaveCount(0);
      await side.getByRole("button", { name: "Edit" }).click();
      await side.getByRole("button", { name: "Add a date" }).click();
      await side.getByRole("combobox", { name: "Month of date 1" }).click();
      await page.getByRole("option", { name: "December", exact: true }).click();
      await side.getByRole("combobox", { name: "Day of date 1" }).click();
      await page.getByRole("option", { name: "12", exact: true }).click();
      expect(await wider(page)).toBeLessThanOrEqual(0);
      await side.getByRole("button", { name: "Save" }).click();
      await expect(page.getByText("every year, next on").first()).toBeVisible(LOADED);
      // The same date is in the panel; personal dates are on no work side's list.
      await page.getByRole("button", { name: "Edit", exact: true }).first().click();
      const edit = page.getByRole("dialog", { name: "Edit person" });
      await expect(edit.getByRole("button", { name: "Remove this date" })).toBeVisible(LOADED);
      await edit.getByRole("button", { name: "Cancel" }).click();
      const job = (await (await request.get(`api/sides/${seeded.sides.job.id}/people`, { headers: AUTH })).json()) as { people: { name: string; dates: unknown[] }[] };
      expect(job.people.filter((x) => x.name === name).every((x) => x.dates.length === 0)).toBe(true);
    });
  });
}

// S-1272: a person on Personal is described as family or a friend. The form asks how you know them first, then the dates on one line
// each and one note, with the work fields behind a closed More details; a work side keeps its fields as they were. Fields are as wide
// as what they hold, labels share one style, and no window scrolls sideways.
const formSizes = [
  { label: "1440", width: 1440, height: 900 },
  { label: "390", width: 390, height: 844 },
];
for (const size of formSizes) {
  test.describe(`A person on Personal and on a work side, at ${size.label} wide`, () => {
    test.use({ viewport: { width: size.width, height: size.height } });

    test("S-1272. Personal asks how you know them, dates and one note with the work fields under More details; the relation and a one-line date are saved and shown on the person's page; a work side keeps its fields", async ({ page, request }) => {
      test.setTimeout(240_000);
      const seeded = (await (await request.get("__e2e/sides")).json()) as Seeded;
      const { personal, job } = seeded.sides;
      const stamp = `${size.label}${Date.now().toString(36)}`;
      const name = `Family Friend ${stamp}`;
      const made = await request.post("api/people", { headers: AUTH, data: { full_name: name, how_to_reach: { email: [`family.${stamp}@example.com`] } } });
      expect(made.ok()).toBeTruthy();
      const id = ((await made.json()) as { id: string }).id;
      expect((await request.post(`api/sides/${encodeURIComponent(job.id)}/people`, { headers: AUTH, data: { person: id, fields: {} } })).ok()).toBeTruthy();
      expect((await request.post(`api/sides/${encodeURIComponent(personal.id)}/people`, { headers: AUTH, data: { person: id, fields: {} } })).ok()).toBeTruthy();

      await page.goto("?token=e2e-token#today");
      await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible(LOADED);
      await go(page, `records/project/${encodeURIComponent(personal.id)}`);
      await heading(page, personal.name);
      const row = section(page).locator("li", { hasText: name });
      await row.getByRole("button", { name: `More actions for ${name}` }).click();
      await page.getByRole("menuitem", { name: "Edit" }).click();
      const form = page.getByRole("form", { name: `What ${name} is here` });
      await expect(form).toBeVisible(LOADED);

      // Which fields show: the personal ones open, the work ones behind a closed More details.
      await expect(form.getByRole("combobox", { name: "How you know them" })).toBeVisible();
      await expect(form.getByText("Important dates")).toBeVisible();
      await expect(form.getByRole("textbox", { name: "Anything to remember" })).toBeVisible();
      await expect(form.locator("details")).toHaveJSProperty("open", false);
      await expect(form.getByRole("textbox", { name: "Role 1" })).toBeHidden();
      await expect(form.getByText("Organization here")).toBeHidden();

      // Add a date: one line, and no second Add a date while it is being added.
      await form.getByRole("button", { name: "Add a date" }).click();
      await expect(form.getByRole("button", { name: "Add a date" })).toHaveCount(0);
      await expect(page.getByRole("button", { name: /Add a date for/ })).toHaveCount(0);
      const kind = form.getByRole("combobox", { name: "Date 1", exact: true });
      const month = form.getByRole("combobox", { name: "Month of date 1" });
      const dayList = form.getByRole("combobox", { name: "Day of date 1" });
      const year = form.getByRole("combobox", { name: "Year of date 1" });
      const remove = form.getByRole("button", { name: "Remove this date" });
      await month.click();
      await page.getByRole("option", { name: "April", exact: true }).click();
      await dayList.click();
      await expect(page.getByRole("option", { name: "30", exact: true })).toBeVisible();
      await expect(page.getByRole("option", { name: "31", exact: true })).toHaveCount(0);
      await page.getByRole("option", { name: "9", exact: true }).click();
      const top = async (l: Locator) => {
        const box = (await l.boundingBox())!;
        return Math.round((box.y + box.height / 2) / 4);
      };
      if (size.width >= 1000) {
        const tops = [await top(kind), await top(month), await top(dayList), await top(year), await top(remove)];
        expect(new Set(tops).size, `the date's controls share a line (centers in 4px steps): ${tops}`).toBe(1);
      }

      // Family asks which relative.
      await form.getByRole("combobox", { name: "How you know them" }).click();
      await page.getByRole("option", { name: "Family", exact: true }).click();
      await form.getByRole("combobox", { name: "Which relative" }).click();
      await page.getByRole("option", { name: "Daughter", exact: true }).click();

      // Measured: a list is no wider than 24 characters of the form's own text, a short box no wider than 60, one label style.
      const m = await form.evaluate((f) => {
        const probe = (ch: number) => {
          const p = document.createElement("span");
          p.style.cssText = `position:absolute;visibility:hidden;width:${ch}ch;font:inherit`;
          f.appendChild(p);
          const w = p.getBoundingClientRect().width;
          p.remove();
          return w;
        };
        const widest = (sel: string) => Math.max(0, ...Array.from(f.querySelectorAll<HTMLElement>(sel)).map((n) => n.getBoundingClientRect().width));
        const labels = Array.from(f.querySelectorAll<HTMLElement>("[data-field] > label, [data-field-group] > span")).map((n) => {
          const c = getComputedStyle(n);
          return `${c.fontSize}/${c.fontWeight}/${c.textTransform}`;
        });
        return { list: probe(24), box: probe(60), listWidest: widest("[data-field] button[aria-haspopup]"), boxWidest: widest("[data-field] > input[type=text]"), labels, form: f.getBoundingClientRect().width };
      });
      expect(m.listWidest, `a list is at most 24ch (${m.list}px)`).toBeLessThanOrEqual(m.list + 1);
      expect(m.boxWidest, `a short box is at most 60ch (${m.box}px)`).toBeLessThanOrEqual(m.box + 1);
      expect(new Set(m.labels).size, `one label style: ${[...new Set(m.labels)]}`).toBe(1);
      expect(await wider(page)).toBeLessThanOrEqual(0);

      await form.getByRole("textbox", { name: "Anything to remember" }).fill("Likes the garden");
      await form.getByRole("button", { name: "Save" }).click();
      await expect(form).toHaveCount(0, LOADED);
      await expect(row).toContainText("Birthday · every year, next on", LOADED);

      // The person's own page shows the relation, and the work side shows neither it nor the date.
      await go(page, `records/person/${id}`);
      await heading(page, name);
      await expect(page.getByText(/your daughter/).first()).toBeVisible(LOADED);
      await page.screenshot({ path: test.info().outputPath(`your-daughter-${size.width}.png`) });
      await expect(page.getByText("Birthday · every year, next on").first()).toBeVisible(LOADED);
      expect(await wider(page)).toBeLessThanOrEqual(0);

      await go(page, `records/project/${encodeURIComponent(job.id)}`);
      await heading(page, job.name);
      const jobRow = section(page).locator("li", { hasText: name });
      await expect(jobRow).not.toContainText("daughter");
      await jobRow.getByRole("button", { name: `More actions for ${name}` }).click();
      await page.getByRole("menuitem", { name: "Edit" }).click();
      const work = page.getByRole("form", { name: `What ${name} is here` });
      await expect(work.getByRole("textbox", { name: "Role 1" })).toBeVisible(LOADED);
      await expect(work.getByText("Organization here")).toBeVisible();
      await expect(work.getByText("How you know them")).toHaveCount(0);
      await expect(work.getByText("Important dates")).toHaveCount(0);
      await expect(work.locator("details")).toHaveCount(0);
      expect(await wider(page)).toBeLessThanOrEqual(0);
    });
  });
}
