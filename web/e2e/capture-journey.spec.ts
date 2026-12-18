import { writeFileSync } from "node:fs";
import {
  expect,
  type Page,
  type Request,
  type TestInfo,
} from "@playwright/test";
import { test, wallClockStamp } from "./test";
import { openScreen } from "./open-screen";
import { collectProblems, openFold, openView } from "./journey-helpers";

interface CaptureFixture {
  label: string;
}

interface CapturedNote {
  text: string;
}

async function fixture(page: Page): Promise<CaptureFixture> {
  const response = await page.request.get("/__e2e/capture");
  expect(response.ok()).toBe(true);
  return response.json();
}

async function putNote(page: Page, text: string) {
  const response = await page.request.post("/__e2e/capture", {
    data: { text },
  });
  expect(response.status()).toBe(201);
}

async function noteCount(page: Page, text: string) {
  const notes = (await (
    await page.request.get("api/notes")
  ).json()) as CapturedNote[];
  return notes.filter((note) => note.text === text).length;
}

interface ChangeLine {
  state: string;
  title: { topic: string | null } | null;
  changeset?: { ops?: { status: string }[] } | null;
}

async function runAnswered(page: Page, text: string) {
  const changes = (await (
    await page.request.get("api/changes")
  ).json()) as ChangeLine[];
  return changes.some(
    (change) =>
      (change.title?.topic ?? "") === text &&
      (change.state === "review" || change.state === "done"),
  );
}

/** Records, with times, what the page was given and did around the note, so a failed attempt shows what happened rather than what
 * a later read finds: every answer from the changes list (whether it held the note, its state and its filings' statuses); every
 * write the page sent (Undo among them), with when it left and its answer, failure or no answer; each message that appeared or
 * cleared in the notifications; the steps the journey marks; and, at the end, how many notes on the server hold the note's text.
 * The function returned writes them into the attempt's own results folder, where they travel with the gate's kept evidence. */
async function recordChangesReceived(page: Page, text: string) {
  const lines: string[] = [];
  const pending: Promise<void>[] = [];
  const now = wallClockStamp;
  const path = (url: string) => new URL(url).pathname;
  const sent = new Map<Request, string>();
  page.on("request", (request) => {
    if (request.method() !== "GET" && path(request.url()).includes("/api/"))
      sent.set(request, now());
  });
  page.on("requestfailed", (request) => {
    const left = sent.get(request);
    if (left === undefined) return;
    sent.delete(request);
    lines.push(
      `${left} ${request.method()} ${path(request.url())} -> failed at ${now()}: ${request.failure()?.errorText ?? "no reason given"}`,
    );
  });
  page.on("response", (response) => {
    const request = response.request();
    const left = sent.get(request);
    if (left !== undefined) {
      sent.delete(request);
      lines.push(
        `${left} ${request.method()} ${path(response.url())} -> ${response.status()} at ${now()}`,
      );
      return;
    }
    if (
      request.method() !== "GET" ||
      !/\/api\/changes$/.test(path(response.url()))
    )
      return;
    const at = now();
    pending.push(
      (async () => {
        let held = "body unreadable";
        try {
          const changes = (await response.json()) as ChangeLine[];
          const own = changes.find(
            (change) => (change.title?.topic ?? "") === text,
          );
          const filings = (own?.changeset?.ops ?? [])
            .map((op) => op.status)
            .join(", ");
          held = own
            ? `holds the note (state ${own.state}; filings ${filings || "none listed"})`
            : `does not hold the note (${changes.length} changes)`;
        } catch {
          // The page may have gone before the body could be read; the line says so.
        }
        lines.push(
          `${at} GET ${path(response.url())} -> ${response.status()}: ${held}`,
        );
      })(),
    );
  });
  // Each message in the notifications, as it appears and as it clears, seen from inside the page.
  await page.exposeFunction("__journeyToast", (what: string, words: string) => {
    lines.push(`${now()} message ${what}: ${words}`);
  });
  await page.addInitScript(() => {
    const report = (
      window as unknown as {
        __journeyToast: (what: string, words: string) => void;
      }
    ).__journeyToast;
    const shown = new Map<Element, string>();
    const look = () => {
      const present = new Set(document.querySelectorAll("[data-toast]"));
      for (const toast of present)
        if (!shown.has(toast)) {
          const words = (toast.textContent ?? "").trim();
          shown.set(toast, words);
          report("appeared", words);
        }
      for (const [toast, words] of shown)
        if (!present.has(toast)) {
          shown.delete(toast);
          report("cleared", words);
        }
    };
    new MutationObserver(look).observe(document, {
      childList: true,
      subtree: true,
      characterData: true,
    });
  });
  const write = async (testInfo: TestInfo) => {
    await Promise.allSettled(pending);
    for (const [request, left] of sent)
      lines.push(
        `${left} ${request.method()} ${path(request.url())} -> no answer by the end of the test`,
      );
    try {
      lines.push(
        `${now()} notes on the server holding the note: ${await noteCount(page, text)}`,
      );
    } catch (err) {
      lines.push(`${now()} notes on the server: not read (${String(err)})`);
    }
    const body = lines.length
      ? lines.sort().join("\n")
      : "the page received no answer from api/changes";
    writeFileSync(
      testInfo.outputPath("api-changes-the-page-received.txt"),
      `note: ${text}\n${body}\n`,
      "utf-8",
    );
  };
  const mark = (step: string) => lines.push(`${now()} step: ${step}`);
  return { write, mark };
}

async function readCapture(page: Page, label: string) {
  const sourceMenu = page.getByRole("button", {
    name: `More actions for ${label}`,
  });
  await sourceMenu.click();
  // The read answers when it has filed what it found, so the notes are looked for after its answer, not after the click.
  const answered = page.waitForResponse(
    (r) =>
      r.request().method() === "POST" &&
      /\/watch\/[^/]+\/read$/.test(new URL(r.url()).pathname),
    { timeout: 30_000 },
  );
  await page.getByRole("menuitem", { name: "Read now", exact: true }).click();
  expect((await answered).ok()).toBe(true);
}

/** Reads the folder until the note is filed. A read asked for while the app's own read of the same source is under way does
 * nothing and says so (a source is never read twice at once), and that read may have listed the folder before the note was
 * put in it; so a read that found nothing is asked for again, and a note is still filed once. */
async function readUntilFiled(page: Page, label: string, text: string) {
  await expect(async () => {
    await readCapture(page, label);
    expect(await noteCount(page, text)).toBe(1);
  }).toPass({ timeout: 30_000 });
}

// The journey files notes on its server; a re-run would start from that used server, where the note is there twice, and prove
// nothing: it takes none and shows its failure as it is (S-0560).
test.describe.configure({ retries: 0 });

// Written after every attempt, passed or failed, into that attempt's own results folder.
let received: Awaited<ReturnType<typeof recordChangesReceived>> | null = null;
test.afterEach(async ({}, testInfo) => {
  await received?.write(testInfo);
  received = null;
});

test("a capture folder files notes once and offers Undo", async ({
  page,
}, testInfo) => {
  const problems: string[] = [];
  collectProblems(page, problems);
  const seeded = await fixture(page);
  const first = `Capture journey: remember the silver heron marker ${testInfo.repeatEachIndex}.`;
  const second = `Capture journey: remember the amber thimble marker ${testInfo.repeatEachIndex}.`;

  const record = await recordChangesReceived(page, first);
  received = record;

  await openScreen(page);
  await openView(page, "Connections");

  const sourceMenu = page.getByRole("button", {
    name: `More actions for ${seeded.label}`,
  });
  await sourceMenu.click();
  const turnOff = page.getByRole("menuitem", { name: "Turn off", exact: true });
  if (await turnOff.isVisible()) {
    await turnOff.click();
    await sourceMenu.click();
  }
  await page.getByRole("menuitem", { name: "Turn on", exact: true }).click();
  await expect(sourceMenu).toBeVisible();

  await putNote(page, first);
  await readUntilFiled(page, seeded.label, first);

  await openView(page, "Notes");
  await expect(
    page.getByRole("link", { name: first, exact: true }),
  ).toBeVisible();

  // What changed reads the changes once when it opens; filing the note can come before its run's change, so the run is waited for.
  await expect
    .poll(() => runAnswered(page, first), { timeout: 30_000 })
    .toBe(true);
  await openView(page, "What changed");
  // The list opens on its newest change, which on a server shared with other journeys need not be this note: its own row is
  // opened by its exact name, and the pane that opens is then this note's.
  await page
    .getByRole("listitem", { name: first, exact: true })
    .getByRole("button", { name: first, exact: true })
    .click();
  const change = page.getByRole("complementary", {
    name: `Your note · ${first}`,
  });
  await expect(change).toBeVisible();
  // The card leads with the assistant's sentence; what it did is under its fold.
  await openFold(change);
  await change
    .getByRole("button", { name: `More actions for ${first}` })
    .click();
  record.mark("Undo this pressed");
  await page.getByRole("menuitem", { name: "Undo this", exact: true }).click();
  await expect(page.getByText("Undone.")).toBeVisible();
  record.mark("Undone. seen");
  await expect.poll(() => noteCount(page, first)).toBe(0);

  await openView(page, "Notes");
  await expect(
    page.getByRole("link", { name: first, exact: true }),
  ).toHaveCount(0);
  await openView(page, "Connections");
  await putNote(page, second);
  await readUntilFiled(page, seeded.label, second);

  await openView(page, "Notes");
  await expect(
    page.getByRole("link", { name: second, exact: true }),
  ).toBeVisible();
  await openView(page, "Connections");
  await readCapture(page, seeded.label);
  await expect
    .poll(async () => ({
      first: await noteCount(page, first),
      second: await noteCount(page, second),
    }))
    .toEqual({
      first: 0,
      second: 1,
    });

  expect(problems).toEqual([]);
});
