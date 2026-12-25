import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { besidePane, fakeApi, renderApp, snapshotOf } from "../test-utils";
import { FollowUps } from "./FollowUps";

// Put off, and a reply that didn't settle (S-0966): the Waiting row's Put off follow-up, Later listing what was sent, and the
// words "Still waiting" with the quoted reply and its source, from the server's own fields.
beforeEach(() => {
  besidePane();
  window.localStorage.clear();
});
afterEach(() => vi.unstubAllGlobals());

const base = { person: "PER-2", person_name: "Robin Sample", links: [], kind: "question", about: null, options: [], chases: 0, chase_due: false };
const question = (extra: Partial<S["FollowupQuestion"]>): S["FollowupQuestion"] => ({
  ...base, id: "Q-1", title: "Is the index final?", text: "", status: "sent", sent: "2026-10-01", waiting_days: 6, waiting_since: "2026-10-01", waiting_since_days: 6, ...extra,
});
const days: S["SnoozeDayView"][] = [
  { days: 1, on: "2099-01-02" },
  { days: 3, on: "2099-01-04" },
];
const person = (extra: Partial<S["FollowupSection"]>): S["FollowupSection"] => ({
  person: "PER-2", name: "Robin Sample", is_pm: false, questions: [], actions: [], message: "", to_send: 0, defer_days: days, ...extra,
});
const other: S["FollowupSection"] = person({ person: "PER-9", name: "Tess Example", questions: [question({ id: "Q-9", title: "Is the cover final?" })] });

test("Put off follow-up on a Waiting row offers the days to pick from and a day of the person's own, acts at once and has Undo", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET followups": () => [person({ questions: [question({})] }), other],
    "GET people": () => [],
    "POST questions/Q-1/defer": () => ({ signal: "SIG-4", until: "2099-01-04" }),
    "POST suggestions/not-now/SIG-4/undo": () => ({ ok: "SIG-4" }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  await user.click(await screen.findByRole("button", { name: "More actions for Is the index final?" }));
  await user.click(await screen.findByRole("menuitem", { name: "Put off follow-up…" }));
  const choice = screen.getByRole("combobox", { name: "Follow up again" });
  expect(choice).toHaveFocus();
  const options = within(await snapshotOf(choice)).getAllByRole("option").map((o) => o.textContent);
  expect(options).toEqual([expect.stringMatching(/^In 1 day, /), expect.stringMatching(/^In 3 days, /), "On a day I choose"]);
  await user.selectOptions(choice, "2099-01-04");
  await user.click(screen.getByRole("button", { name: "Put off" }));
  await waitFor(() => expect(calls.find((c) => c.route === "POST questions/Q-1/defer")?.body).toEqual({ until: "2099-01-04" }));
  expect(await screen.findByText(/^Put off until /)).toBeInTheDocument();
  await user.click(await screen.findByRole("button", { name: "Undo" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST suggestions/not-now/SIG-4/undo")).toBe(true));
});

test("Later lists what was sent and put off, with its first wait kept and a way to follow up now", async () => {
  const user = userEvent.setup();
  const calls = fakeApi({
    "GET followups": () => [
      person({
        later: [question({ held_until: "2099-01-04", deferral_signal: "SIG-4" })],
        later_actions: [
          { id: "ACT-2", text: "Send the index", due: null, project_name: "Book", told: "2026-10-01", to_send: false, told_days: 6, followed_up: null, chase_due: false, chases: 0, held_until: "2099-01-04", deferral_signal: "SIG-5", person: "PER-2", person_name: "Robin Sample", waiting_since: "2026-10-01", waiting_since_days: 6 },
        ],
      }),
      other,
    ],
    "GET people": () => [],
    "POST suggestions/not-now/SIG-5/undo": () => ({ ok: "SIG-5" }),
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Put off/ }));
  expect(await screen.findByText("Is the index final?")).toBeInTheDocument();
  expect(screen.getByText("Send the index")).toBeInTheDocument();
  expect(screen.getAllByText(/^Put off until /)).toHaveLength(2);
  expect(screen.getAllByText(/waiting 6 days|6 days/i).length).toBeGreaterThan(0);
  await user.click(await screen.findByRole("button", { name: "More actions for Send the index" }));
  await user.click(await screen.findByRole("menuitem", { name: "Follow up now" }));
  await waitFor(() => expect(calls.some((c) => c.route === "POST suggestions/not-now/SIG-5/undo")).toBe(true));
});

test("a reply that did not settle it says Still waiting, with the quoted words and the source, and the next touch says why", async () => {
  const user = userEvent.setup();
  fakeApi({
    "GET followups": () => [
      person({
        questions: [
          question({
            still_waiting: { on: "2026-10-05", quote: "Thanks, will look", source: "SRC-3", source_title: "Re: the index" },
            next_step: "Follow up on Oct 9.",
            next_touch: "2026-10-09",
            next_touch_why: "No word since Oct 1; a question is followed up after 3 days.",
          }),
        ],
      }),
      other,
    ],
    "GET people": () => [],
  });
  renderApp(<FollowUps />);
  await user.click(await screen.findByRole("button", { name: /^Waiting on them/ }));
  const heard = await screen.findByText(/^Still waiting: they replied on /);
  expect(heard).toHaveTextContent("They said: “Thanks, will look”");
  expect(within(heard).getByRole("link", { name: "Re: the index" })).toBeInTheDocument();
  expect(screen.getByText("Why: No word since Oct 1; a question is followed up after 3 days.")).toBeInTheDocument();
});
