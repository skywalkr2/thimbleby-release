import "@testing-library/jest-dom/vitest";
import { vi } from "vitest";
import type { S } from "../lib/api";
import { heldVerb } from "../lib/line-verb";
import { RestartProvider } from "../lib/restart";
import { fakeApi, renderApp, statusFixture } from "../test-utils";
import words from "../wording/en.json";
import { Today } from "./Today";

// Every line of Today starts with one verb (design 7.7, S-3174): a title with a verb of its own has none before it, and every other
// has one. Every kind the engine can send is drawn here, in each state that changes its title.

type Line = S["QueueLineView"];
type Held = S["HeldAsk"];

/** The verbs lines start with. A test may read words; the app settles it by the kind of line (`lib/line-verb.ts`). */
const VERBS = new Set(
  ("Add Answer Ask Back Capture Change Chase Check Choose Clear Close Confirm Decide Delete Do Drop File Finish Fix Follow Give Identify Keep Learn Let Lock Look Make Mark Meet Move Pause Pay Pick " +
    "Prepare Put Read Reconnect Remember Remind Rename Renew Repeat Replace Reply Report Restart Review Rebook Save Say See Send Set Show Sign Start Stop Switch Take Tell Tie Update Use Wait Write Bring Join Carry").split(" "),
);
const first = (text: string) => text.trim().split(/[\s:,]/)[0];

const TODO = "Send the seating plan";
const held = (ask: Held["ask"], over: Partial<Held> = {}): Held => ({ ask, item: "Seating plan", owners: [], told: [], ...over });

/** Each kind in the states that word its title another way. */
const CASES: Record<Line["kind"], Array<Partial<Line>>> = {
  decision: [{ text: "Matte or soft-touch?" }, { state: "unread", text: "Look for the 1 item in Your inbox that couldn't be read" }, { state: "unread", text: "Look at the 1 item in Your inbox that couldn't be read" }],
  question: [{ text: "Which hall is it?" }],
  who_is: [{ text: "Ana" }],
  owner: [{ text: "Book the hall" }],
  held: [{ held: held("drop"), changeset: "CS-1", op: 1 }, { held: held("effort", { value: "60" }), changeset: "CS-2", op: 1 }, { text: "Something else", changeset: "CS-3", op: 1 }],
  endings: [{ count: 4 }],
  draft_offer: [{ state: "offered", text: "the hall" }, { state: "drafting", text: "the hall", person_name: "Ana" }, { state: "drafted", text: "the hall", person_name: "Ana" }],
  same_person: [{ subject: "Ana", other: "Ana Orrin" }, { subject: "Ana", other: "Ana" }, { subject: "Ana", sender_address: "ana@example.com" }],
  whose: [{ state: "who", subject: "Ana" }, { state: "item", text: "The hall" }],
  side_needed: [{ text: "Write to the printer", choices: [], names: [] }],
  person_side: [{ subject: "Ana", choices: [], names: [] }],
  tie: [{ text: "Bring the plan", other: "Hall visit", due: "2026-12-31" }],
  same: [{ text: "Hall visit", other: "Visit", due: "2026-12-31" }],
  guests: [{ text: "Hall visit", names: ["Ana"], due: "2026-12-31" }],
  attention: [{ text: "stale", state: "quiet" }],
  sent_check: [{ person_name: "Ana" }],
  invitation: [{ text: "Hall visit" }],
  called_off: [{ text: "Hall visit" }, { text: "Hall visit", state: "mail", at: "2026-12-31T09:00:00Z" }],
  called_off_todos: [{ text: "Hall visit" }],
  project_ending: [{ subject: "Harbor", count: 0 }, { subject: "Harbor", count: 2 }],
  no_effect: [{ subject: "Hall visit" }],
  terms: [{ count: 2 }],
  answer: [{ text: "When is it?" }, { state: "none", text: "When is it?" }],
  go: [{ title: { kind: "note" } as Line["title"] }],
  first_go: [{ count: 2 }],
  catch_up_go: [{ count: 2 }],
  intake_go: [{ count: 2, subject: "Your inbox", source: "mail" }],
  older_read: [{ count: 2, subject: "Your inbox", source: "mail" }],
  review: [{ count: 3, outcome: { actions_added: 3 } }, { count: 2, outcome: { held: 2 } }, { count: 1, outcome: { refused: 1 } }, { subject: "Filed the plan", outcome: { notes: 1 } }],
  intake_review: [{ count: 2, subject: "Your sent mail", source: "mail", outcome: { notes: 2 } }, { count: 2, subject: "Your sent mail", source: "mail", outcome: { held: 2 } }],
  batches: [{ count: 3 }],
  batch_item: [],
  since_yesterday: [{ outcome: { closed: 1 } }],
  rule_review: [{ count: 2, days: 30 }],
  people_offers: [{ count: 2 }],
  unfiled: [{ count: 2 }, { count: 2, state: "which_side", subject: "Harborview" }],
  area: [{ text: "Garden", subject: "ARE-1", names: [], mail: [] }],
  work_draft: [{ subject: TODO }],
  moved: [{ count: 2, after_move: { title: "Hall visit", to: "2026-12-31" } as Line["after_move"] }],
  needs_date: [{ count: 6 }, { count: 1, subject: TODO }],
  pattern: [{ state: "moved", text: TODO, count: 3 }, { state: "replies", person_name: "Ana", count: 2 }],
  stale: [{ subject: TODO, waiting_days: 30, choices: ["keep", "drop"] }, { count: 3, waiting_days: 30 }],
  meeting_prep: [{ text: "Hall visit", at: "2026-12-31T09:00:00Z" }],
  meeting_capture: [{ text: "Hall visit", at: "2026-12-31T09:00:00Z" }],
  overdue: [{ count: 2 }, { count: 1, subject: TODO }],
  todo_now: [{ state: "due", text: TODO, subject: TODO }, { state: "urgent", text: TODO, subject: TODO }],
  reminder: [{ text: TODO, actions: ["ACT-1"], at: "2026-12-31T09:00:00Z" }],
  reminder_digest: [{ reminders: [] }],
  date_reminder: ["", "deadline", "renewal", "expiry", "warranty", "bill"].flatMap((state) => ([undefined, "act", "use"] as const).map((asks) => ({ state: state as Line["state"], asks, text: "the lease", due: "2026-12-31" }))),
  promise: [{ text: TODO, due: "2026-12-31" }, { text: "the plan", due: "2026-12-31", person: "PER-1", person_name: "Ana" }, { text: "the plan", due: "2026-12-31", person: "PER-1", person_name: "Ana", stance: "report_to" }, { text: "the plan", person: "PER-1", person_name: "Ana", replies: 2 }],
  quiet_promise: [{ person: "PER-1", person_name: "Ana", text: "the plan", waiting_days: 4 }],
  capacity: [{ count: 2, minutes: 60 }, { count: 0, minutes: 60 }],
  clash: [{ text: "Hall visit", other: "Standup", count: 2, due: "2026-12-31" }],
  send: [{ person_name: "Ana", questions: ["Q-1", "Q-2"] }],
  sends: [{ count: 3, parts: [] }],
  nudge: [{ person_name: "Ana" }],
  escalate: [{ text: "Which hall is it?" }],
  reply: [{ person_name: "Ana", subject: "The hall", actions: ["ACT-1"] }],
  refused: [{ count: 1 }, { count: 2 }, { count: 2, state: "no_person" }],
  failed: [{ count: 1 }, { count: 2 }],
  restart: [{ count: 2 }],
  stuck: [{ waiting_since: "2026-12-31T09:00:00Z" }],
  handover: ["diverged", "chosen", "unreadable", "elsewhere", "taken"].map((state) => ({ state: state as Line["state"] })),
  offline: [{ count: 2, waiting_since: "2026-12-31T09:00:00Z" }],
  limit: [{ count: 2, text: "day", until: "2026-12-31T09:00:00Z" }],
  paused: [{ account: "main", count: 2, until: "2026-12-31T09:00:00Z" }, { account: "main", count: 2, until: "9999-12-31T00:00:00Z" }],
  borrow: [{ account: "main", text: "other", until: "2026-12-31T09:00:00Z" }],
  failing_step: [{ names: ["backup"] }],
  slow_work: [{}],
  ended: [{}],
  forget_unfinished: [{}],
  extractor: [{ file_kind: "pdf", text: "no reader" }, { subject: "plan.pdf", unread: ["F-1"], text: "it has a password" }, { count: 3, unread: ["F-1"] }],
  source_unread: ["auth", "no_access", "not_found", "outage", "offline", "throttled", "quiet"].map((problem_kind) => ({ problem_kind, source: "mail", waiting_since: "2026-12-31T09:00:00Z" })).concat([{ problem_kind: "old_data", source: "mail", days_old: 3 } as never]),
  source_older_copy: [{ subject: "The feed", at: "2026-12-30T09:00:00Z" }],
  source_gone: [{ subject: "The folder", count: 3 }],
  no_account: [{ group: "risk", names: [] }],
  account_check: [{ account: "main", tier: "routine" }],
  account_move: [{ account: "main", subject: "Service" }],
  switch_failed: [{ account: "main", tier: "routine" }],
  model_watch: [{ state: "newer", names: ["routine"], account: "main" }, { state: "price", names: ["routine"], account: "main" }],
  model_moved: [{ account: "main", tier: "routine" }],
  pack_tier: [{ subject: "Garden", text: "routine" }],
  credential: [{ credential_kind: "account", credential_name: "main", due: "2026-12-31", waiting_days: 3 }, { credential_kind: "sign_in", credential_name: "mail", due: "2026-12-31", waiting_days: -1 }],
  identity: [{ account: "main", state: "changed", text: "me" }, { account: "main", state: "level", names: ["internal"] }],
  work_access: [{ account: "main" }],
  cost_gap: [{ account: "main" }],
  cost_read_failed: [{ account: "main" }],
  sent_folder: [{ source: "mail", account: "main" }],
  folder_rename: [{ subject: "Old", text: "New" }],
  backup: ["unset", "folder_missing", "unlocked", "key_pending", "place_asked", "overdue"].map((state) => ({ state: state as Line["state"] })),
  restore: ["pending", "restored", "failed"].map((state) => ({ state: state as Line["state"], at: "2026-12-31T09:00:00Z" })),
  update: [{ version: "0.2.0" }],
  updated: [{ version: "0.2.0" }],
  addon_off: [{ subject: "Garden" }],
  addon_update: [{ subject: "Garden", names: ["Garden"], version: "0.2.0" }],
};

function show(line: Line) {
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }));
  fakeApi({
    "GET today/queue": () => [line],
    "GET changes": () => [],
    "GET followups": () => [],
    "GET plugin-today": () => [],
    "GET stages/records": () => [],
    "GET stages/ready": () => [],
    "GET stages/requests": () => [],
    "GET today/agenda": () => [],
    "GET today/todo": () => [],
    "GET today/arrived": () => ({ items: [], left_out: 0, set_aside: 0 }),
    "GET watch": () => [],
    "GET projects": () => [],
    "GET people": () => [],
    "GET status": () => statusFixture({}, { assistant: { last_run_at: "2026-10-20T08:00:00Z" } }),
    "GET runtime-config": () => ({ instance: null }),
  });
  renderApp(
    <RestartProvider hellos={1}>
      <Today workspace="Workspace" onView={vi.fn()} onAddSource={vi.fn()} onOpenGuide={vi.fn()} onOpenRecord={vi.fn()} />
    </RestartProvider>,
  );
}

const lineOf = (kind: Line["kind"], over: Partial<Line>): Line => ({ key: kind, group: "review", kind, count: 1, untrusted: false, unpriced: 0, actions: [], questions: [], outcome: {}, ...over });

/** The verb before a line's title, and the title. */
async function read(kind: Line["kind"], over: Partial<Line>): Promise<{ label: string | null; title: string }> {
  show(lineOf(kind, over));
  const title = await vi.waitFor(() => {
    const found = document.querySelector<HTMLElement>(`[data-queue-line="${kind}"] [data-row-title], [data-queue-line="${kind}"][data-row-title]`);
    if (!found) throw new Error(`no line of kind ${kind}`);
    return found;
  });
  const label = title.querySelector("[data-row-type]")?.textContent ?? null;
  return { label, title: (title.textContent ?? "").slice(label?.length ?? 0).trim() };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

test.each(Object.entries(CASES).flatMap(([kind, states]) => states.map((over, n) => [kind, n, over] as const)))("a %s line (%i) starts with one verb", async (kind, _n, over) => {
  const { label, title } = await read(kind as Line["kind"], over);
  const own = VERBS.has(first(title));
  expect(label === null ? own : VERBS.has(first(label)) && !own, `${label ?? "(no verb)"} | ${title}`).toBe(true);
});

test("the lines the owner read twice over say their verb once (S-3174)", async () => {
  const said = async (kind: Line["kind"], over: Partial<Line>) => {
    const { label, title } = await read(kind, over);
    document.body.innerHTML = "";
    return [label, title].filter(Boolean).join(" ");
  };
  expect(await said("decision", CASES.decision[2])).toBe("Look at the 1 item in Your inbox that couldn't be read");
  expect(await said("answer", CASES.answer[1])).toBe("Ask again: When is it?");
  expect(await said("needs_date", CASES.needs_date[0])).toBe("Give 6 new to-dos a date");
  expect(await said("intake_review", CASES.intake_review[0])).toBe("Look over 2 items found in your sent mail");
});

test("a held question has a verb before it only when it asks whether something is so, whatever step it is about", () => {
  const asks = Object.entries(words).filter(([key]) => /^queue\.held\.q\./.test(key) && !key.endsWith(".unnamed"));
  expect(asks.length).toBeGreaterThan(80);
  for (const [key, text] of asks) {
    const [, step, ask] = key.match(/^queue\.held\.q\.(?:step\.([a-z_]+)|([a-z_]+))/) ?? [];
    const verb = heldVerb(held((step ? "step" : ask) as Held["ask"], step ? { step } : {}));
    // The fuller form of a step may start with its own verb where the short one asks; what counts is that no question says two.
    expect(verb === null || !VERBS.has(first(text)), key).toBe(true);
    if (verb === null) expect(VERBS.has(first(text)), `${key}: ${text}`).toBe(true);
  }
});
