// One first name in two messages (S-2270, design 6.7 and 7.7). A mail on each side asks something of "Osric", and two people on file
// have that first name: each message has its own question, answering one leaves the other's to-do and question as they were, and one
// Undo takes the whole answer back. In the same visit the group of questions about people is opened and closed in place (7.7).
// A first and a last name both sides' mails give is one question, on both sides, and a last name behind a title is one on each (S-2584,
// S-2585). The server is `tests/e2e_server.py --one-name` (`tests/e2e_one_name.py`).
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";
import { test } from "./test";
import { openScreen } from "./open-screen";
import { pickSide } from "./side-pick";
import { collectProblems, widerThanWindow } from "./journey-helpers";

const LOADED = { timeout: 20_000 };
const AUTH = { Authorization: "Bearer e2e-token" };

interface Seeded {
  first: string;
  people: Record<string, string>;
  asked: { business: string; personal: string };
  strangers: string[];
  business: string;
  full: { name: string; business: string; personal: string };
  titled: { name: string; business: string; personal: string };
}
interface Item {
  text: string;
  owners: { person: string }[];
}

/** Whom a to-do is for: nobody while the question about its name is open. */
const ownersOf = async (page: Page, text: string): Promise<string[] | null> => {
  const { actions } = (await (await page.request.get("api/open-items", { headers: AUTH })).json()) as { actions: Item[] };
  return actions.find((a) => a.text === text)?.owners.map((o) => o.person) ?? null;
};

for (const width of [1440, 390]) {
  test(`an answer about a first name settles its own message only, and the questions about people open and close in place, at ${width}px`, async ({ page }, info) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const seeded = (await (await page.request.get("/__e2e/one-name")).json()) as Seeded;
    const [someone] = Object.keys(seeded.people);
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page);
    const names = page.locator('[data-queue-line="who_is"]').filter({ hasText: seeded.first });
    const about = (what: string) => names.filter({ hasText: what });
    const clean = async (state: string) => {
      expect(await widerThanWindow(page, state)).toEqual([]);
      expect((await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id)).toEqual([]);
      await page.screenshot({ path: info.outputPath(`${state.replaceAll(" ", "-")}-${width}.png`), fullPage: true });
    };

    // Two messages, two questions, and each to-do is there with nobody on it.
    await expect(names).toHaveCount(2, LOADED);
    await expect(about(seeded.asked.business)).toHaveCount(1);
    await expect(about(seeded.asked.personal)).toHaveCount(1);
    for (const text of Object.values(seeded.asked)) expect(await ownersOf(page, text)).toEqual([]);

    // The questions about people are one row, opened and closed in place.
    const group = page.locator('[data-row-fold="questions"]');
    const people = page.locator('[data-queue-line="whose"]');
    await expect(group).toContainText(`${seeded.strangers.length} questions about who people are`);
    await expect(people).toHaveCount(0);
    await clean("the group closed");
    await group.getByRole("button", { name: "Show all", exact: true }).click();
    await expect(people).toHaveCount(seeded.strangers.length);
    await expect(group.getByRole("button", { name: "Hide", exact: true })).toBeFocused();
    await clean("the group open");
    await group.getByRole("button", { name: "Hide", exact: true }).click();
    await expect(people).toHaveCount(0);
    await expect(group.getByRole("button", { name: "Show all", exact: true })).toBeFocused();

    // The shop's message is answered: its to-do is theirs, and the family's message still asks and its to-do is nobody's.
    await about(seeded.asked.business).getByRole("button", { name: "Pick", exact: true }).click();
    await page.getByRole("combobox", { name: `Who is “${seeded.first}”?` }).click();
    await page.getByRole("option", { name: someone }).click();
    await page.getByRole("button", { name: "Use this person", exact: true }).click();
    await expect(about(seeded.asked.business)).toHaveCount(0, LOADED);
    await expect.poll(() => ownersOf(page, seeded.asked.business)).toEqual([seeded.people[someone]]);
    await expect(about(seeded.asked.personal)).toHaveCount(1);
    expect(await ownersOf(page, seeded.asked.personal)).toEqual([]);
    // A toast waits while the pointer is on it: the checks of the page can take longer than it stays.
    await page.getByRole("button", { name: "Undo", exact: true }).hover();
    await clean("one answered");

    // One Undo: both ask again, and the to-do is nobody's again.
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(names).toHaveCount(2, LOADED);
    await expect.poll(() => ownersOf(page, seeded.asked.business)).toEqual([]);
    expect(problems).toEqual([]);
  });
}

for (const width of [1440, 390]) {
  test(`a full name both sides give is one question on both, and a titled one is a question on each, at ${width}px`, async ({ page }, info) => {
    const problems: string[] = [];
    collectProblems(page, problems);
    const seeded = (await (await page.request.get("/__e2e/one-name")).json()) as Seeded;
    const { business } = seeded;
    await page.setViewportSize({ width, height: 900 });
    await openScreen(page);
    const lines = (name: string) => page.locator('[data-queue-line="who_is"]').filter({ hasText: name });
    const shared = lines(seeded.full.name);
    const titled = lines(seeded.titled.name);
    const picture = (state: string) => page.screenshot({ path: info.outputPath(`${state}-${width}.png`), fullPage: true });

    // Every side together: one question for the full name, with a mark for each side, and two for the titled one.
    await expect(shared).toHaveCount(1, LOADED);
    await expect(shared.locator("[data-side-mark]")).toHaveCount(2);
    await expect(titled).toHaveCount(2);
    expect(await widerThanWindow(page, "a shared question")).toEqual([]);
    expect((await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id)).toEqual([]);
    await picture("every-side");

    // Under each side alone the shared question is there, and only that side's own titled one.
    for (const [side, own, other] of [
      ["Personal", seeded.titled.personal, seeded.titled.business],
      [business, seeded.titled.business, seeded.titled.personal],
    ]) {
      await pickSide(page, side);
      await expect(titled).toHaveCount(1, LOADED);
      await expect(titled).toContainText(own);
      await expect(page.getByText(other)).toHaveCount(0);
      await expect(shared).toHaveCount(1);
      await picture(side === business ? "the-business" : "personal");
    }
    await pickSide(page, "All");

    // The titled name answered for the business: the family's question still stands and its to-do is nobody's.
    const [someone] = Object.keys(seeded.people);
    await titled.filter({ hasText: seeded.titled.business }).getByRole("button", { name: "Pick", exact: true }).click();
    await page.getByRole("combobox", { name: `Who is “${seeded.titled.name}”?` }).click();
    await page.getByRole("option", { name: someone }).click();
    await page.getByRole("button", { name: "Use this person", exact: true }).click();
    await expect(titled).toHaveCount(1, LOADED);
    await expect(titled).toContainText(seeded.titled.personal);
    await expect.poll(() => ownersOf(page, seeded.titled.business)).toEqual([seeded.people[someone]]);
    expect(await ownersOf(page, seeded.titled.personal)).toEqual([]);
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(titled).toHaveCount(2, LOADED);
    expect(problems).toEqual([]);
  });
}
