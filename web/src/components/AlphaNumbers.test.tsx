import "@testing-library/jest-dom/vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import type { S } from "../lib/api";
import { fakeApi, renderApp } from "../test-utils";
import { AlphaNumbers } from "./AlphaNumbers";
import { ReportProblem } from "./ReportProblem";

const NUMBERS: S["AlphaNumbers"] = {
  since: "2026-11-02",
  until: "2026-11-08",
  days_so_far: 7,
  complete: true,
  days_used: 5,
  cost_per_day: 0.1234,
  corrections_per_day: 0.43,
  sent_as_written: 3,
  sent_edited: 2,
  first_result_minutes: 45,
};
const FACTS = { enabled: true, version: "9.8.7", system: "Example OS 1", reply_to: "" };

function routes(numbers: Partial<S["AlphaNumbers"]> = {}) {
  return fakeApi({
    "GET alpha-measures": () => ({ ...NUMBERS, ...numbers }),
    "GET report/facts": () => FACTS,
    "GET feedback/problems": () => {
      throw new Error("sharing the numbers never looks for problems");
    },
    "POST report/send": () => ({ ok: true, why: null }),
  });
}

/** The two dialogs as the app joins them: sharing closes the numbers and opens the form to the makers with the same lines. */
function Joined() {
  const [words, setWords] = useState<string | null>(null);
  return words === null ? <AlphaNumbers onClose={() => undefined} onShare={setWords} /> : <ReportProblem kind="numbers" onClose={() => undefined} initialWords={words} />;
}

test("the five numbers are shown in plain words with their dates, and nothing is sent", async () => {
  const calls = routes();
  renderApp(<AlphaNumbers onClose={() => undefined} />);
  const dialog = await screen.findByRole("dialog", { name: "How the test version is doing for you" });
  await within(dialog).findByText("Days used: 5 of 7");
  expect(within(dialog).getByText(/^Your first week: .+ to .+$/)).toBeInTheDocument();
  expect(within(dialog).getByText("Cost per day: $0.1234")).toBeInTheDocument();
  expect(within(dialog).getByText("Corrections per day: 0.43")).toBeInTheDocument();
  expect(within(dialog).getByText("Drafts sent as written: 3. Edited first: 2.")).toBeInTheDocument();
  expect(within(dialog).getByText("Time from install to a first result: 45 minutes")).toBeInTheDocument();
  // Without a report address there is nowhere to share, and nothing was posted.
  expect(within(dialog).queryByRole("button", { name: "Share these with the makers" })).toBeNull();
  expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
});

test("a week not yet over says the days so far, no AI use costs nothing and no result says so", async () => {
  routes({ complete: false, days_so_far: 3, until: "2026-11-04", cost_per_day: 0, first_result_minutes: null, days_used: 2 });
  renderApp(<AlphaNumbers onClose={() => undefined} />);
  const dialog = await screen.findByRole("dialog", { name: "How the test version is doing for you" });
  await within(dialog).findByText("Days used: 2 of 3");
  expect(within(dialog).getByText(/^So far, 3 days of your first week/)).toBeInTheDocument();
  expect(within(dialog).getByText("Cost per day: nothing, no AI used")).toBeInTheDocument();
  expect(within(dialog).getByText("Time from install to a first result: no result yet")).toBeInTheDocument();
});

test("a workspace with nothing recorded has no numbers to share", async () => {
  routes({ days_so_far: 0, since: null, until: null, days_used: 0 });
  renderApp(<AlphaNumbers onClose={() => undefined} onShare={() => undefined} />);
  const dialog = await screen.findByRole("dialog", { name: "How the test version is doing for you" });
  await within(dialog).findByText("Nothing has been recorded yet, so there are no numbers.");
  expect(within(dialog).getByRole("button", { name: "Share these with the makers" })).toBeDisabled();
});

test("sharing opens the form with the numbers in it, and they are sent as numbers, exactly as the preview showed, with no problem or log lines (S-1993)", async () => {
  const user = userEvent.setup();
  const calls = routes();
  renderApp(<Joined />);
  await user.click(await screen.findByRole("button", { name: "Share these with the makers" }));
  expect(await screen.findByRole("dialog", { name: "Share your numbers with the makers" })).toBeInTheDocument();
  expect((screen.getByLabelText("Your numbers, and anything you want to add") as HTMLTextAreaElement).value).toContain("Days used: 5 of 7");
  const preview = (await screen.findByLabelText("What will be sent", { selector: "textarea" })) as HTMLTextAreaElement;
  await waitFor(() => expect(preview.value).toContain("App version: 9.8.7"));
  const shown = preview.value;
  expect(shown).toContain("Days used: 5 of 7");
  expect(shown).toContain("Drafts sent as written: 3. Edited first: 2.");
  // Nothing has been sent before Send.
  expect(calls.filter((c) => c.route === "POST report/send")).toHaveLength(0);
  await user.click(screen.getByRole("button", { name: "Send to the makers" }));
  await waitFor(() => expect(calls.filter((c) => c.route === "POST report/send")).toHaveLength(1));
  const sent = calls.find((c) => c.route === "POST report/send");
  const words = (sent?.body as { words: string }).words;
  expect(sent?.body).toMatchObject({ kind: "numbers", problems: "", details: "", include_details: false, answer_block: "", include_answer: false, slow: [] });
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(calls.map((c) => c.route)).not.toContain("GET feedback/problems");
  expect(await screen.findByText("Sent. Thank you: the makers have your numbers.")).toBeInTheDocument();
  // The preview is the words, then the reply, version and system lines the server adds.
  expect(shown.startsWith(words)).toBe(true);
  expect(words).toBe(words.trim());
});
