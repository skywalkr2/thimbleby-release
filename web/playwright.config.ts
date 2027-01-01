// Browser tests: the acceptance scenario at the root path and under a nested base path, with accessibility checks, and
// the layout check (no screen wider than the window).
// Build the UI first (npm run build); each project starts its own server from the repository root.
import { readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig, devices } from "@playwright/test";
import { daytimeAt, momentAt, mondayAt, weekdayAt, workdayAt } from "./e2e/clock";
import { lowSpace } from "./free-space";
import { namedProjects, projectsOfSpecs, selectServers, startsRun, wholeRefused } from "./playwright.select";

// PW_PORT_OFFSET moves every port the tests use by that much, so two runs (two checkouts) can share a computer.
const offset = Number(process.env.PW_PORT_OFFSET) || 0;
const servers = [
  { name: "root", port: 8781 + offset, base: "/" },
  { name: "nested", port: 8782 + offset, base: "/admin" },
];
// The layout check has a server of its own, because it holds long made-up text that the other scenarios must not see. The
// check that no screen shows an internal reads the same server, with the demo's history and the work added to it.
const layout = { port: 8786 + offset };
// So does the check of the yes to an AI account reading work mail and notes: its server has a second stand-in account whose
// person said Not now, which the other scenarios must not see on Today.
const access = { port: 8787 + offset };
// An account with a real price on a service that takes its time, so a test of its model is watched and stopped (S-2301).
const modelCheck = { port: 8876 + offset };
// And Today's capacity, measured on a fresh demo that no other scenario has added lines to.
const capacity = { port: 8788 + offset };
// And the timeline: a fresh demo of its own, because the schedule's tests leave so many meetings on today on the root server that a
// lane would show as its list by week, with no dated axis left to check.
const timeline = { port: 8777 + offset };
// And the late-evening check: its server's clock starts just after midnight UTC, the evening before in the demo's time zone
// (which is behind UTC), so a day written or counted in the wrong zone shows as a wait below zero.
const late = { port: 8789 + offset, clockAt: "2026-10-21T00:30:00Z" };
// The last days of December, where a day with no year is as often the coming year's: what the add box reads and how a day in another
// year is shown (words-and-days.spec.ts).
const OWN_NOTE = "Invoice INV-2041 is still unpaid, see scan-2024-11-02.pdf";
const yearEnd = { port: 8811 + offset, clockAt: "2026-12-23T15:00:00Z" };

// And the way out: its server has the core's stand-in channel and one message waiting for the person's yes.
const outgoing = { port: 8796 + offset };
// The passwords and codes the person keeps have the same kind of server on its own port, so the two never change each other's list.
const passwords = { port: 8732 + offset };

// And Report a problem: its server plays the website's form on this computer, so the test sees what a report holds and that
// nothing is sent before Send.
const reportForm = { port: 8751 + offset };

// And the acts on mail and calendar: its server's stand-in channel serves a plain mailbox with acting on, and seeds two saved
// messages and an invitation to reply to, file away and answer.
const acts = { port: 8797 + offset };
// The reply to everyone has the same server on its own port, so the two never change each other's list.
const replyAll = { port: 8729 + offset };
// What the app says is what happened: a reminder that comes due on an open Today, and forty mails changed at once on a slow channel.
const trueAnswers = { port: 8731 + offset };
// Late morning in the workspace's own time zone: at noon UTC its quiet hours still hold a reminder back.
const afterQuietHoursAt = `${workdayAt.slice(0, 10)}T16:00:00Z`;

// And the delivery tracking journey: its server seeds a delivery with an order number and no tracking number.
const delivery = { port: 8738 + offset };

// And the meetings: its server seeds an entry about to start with another person on it, one that has ended with nothing
// written down, and a promise of theirs gone quiet.
const meetings = { port: 8798 + offset };

// And the "Just me" check: its server is made as a person with no work makes one (nothing besides Personal), with an area, a
// person, a to-do and a question seeded, so no screen is read with work words on it.
const justMe = { port: 8799 + offset };
const capture = { port: 8800 + offset };
// The question on one of two sides hands something in, which becomes a note: its server is its own, since a capture journey counts
// every note on its server.
const sideQuestion = { port: 8813 + offset };

// And the Schedule as the review of the fb08fa7a build used it (clashes, Month with details open, Move this date, calling off): a
// fresh demo, so the clashes the other scenarios add are not counted.
const scheduleReview = { port: 8743 + offset };
// And the count of requests one click makes on Today: a fresh demo of its own, because the click keeps a review for good.
const oneClick = { port: 8745 + offset };
const answerIsKept = { port: 8757 + offset };
// And the copy-attestation check: a fresh demo of its own, because it copies a message and leaves it unsent.
const copyAttest = { port: 8746 + offset };
// And the put-off check: a fresh demo with a to-do told and a question sent long enough ago that a follow-up is due.
// Its clock starts on an ordinary Tuesday: on a person's day off no follow-up to them is due.
const followupsDefer = { port: 8748 + offset, clockAt: "2026-10-20T12:00:00Z" };
// And the drop-and-note journey: a fresh demo with the stand-in channel for a plain mailbox, a person told about three to-dos and a
// held drop of two of them.
const dropNote = { port: 8733 + offset };

// And the check that a business is a group and not a project: a workspace made like the "Just me" one, to which the test adds a
// business and a project before it looks at their pages.
const sides = { port: 8763 + offset };

// And the question of whom something is from: a workspace like that one, to which the test adds a job, then hands in messages.
const askFirst = { port: 8804 + offset };

// And Today's rows with a wide button: the drop-and-note journey's workspace, which this one only reads.
const rowWords = { port: 8815 + offset };

// And two entries for one person: a workspace like that one, to which the test adds people and their to-dos.
const samePerson = { port: 8809 + offset };
// And the lists with a link that can't be read: a workspace like that one, to which the test adds a feed it serves itself.
const safeLists = { port: 8812 + offset };

// And the side filter: a workspace made like the "Just me" one with a job and a business added as setup adds them, a to-do, a
// question and a promise on each side, one to-do on none and two calendars each serving a side, so each screen is read under
// every choice of the filter.
const sideFilter = { port: 8765 + offset };

// And the briefing's side scope: a job beside Personal, three watched sources (the job's mail, a calendar for Personal and a spare
// one for no side) and a meeting moved overnight on each side, the job's overlapping a Personal entry, on a Tuesday morning (the
// morning brief is the only form due), so the briefing is read under each side and under All.
const briefScope = { port: 8752 + offset };
// And a Monday (`--acts --monday`): a job with someone the person reports to, an account that can send on the stand-in channel, and a
// stand-in that drafts the week's message, so the briefing is walked from its goals to a message that went out.
const monday = { port: 8814 + offset };
// And the repeating meetings: two calendars that are real calendar files, read on four mornings in a row, on the same Tuesday
// morning, so the briefing and Today are read as a person with a weekly meeting on two calendars reads them.
const repeating = { port: 8810 + offset };
// And an appointment read from a mail: the same seed on a server of its own, because the test calls the appointment off and removes it,
// which would redraw Today under the repeating meetings' test.
const mailAppointment = { port: 8816 + offset };
// And one first name in two messages: a business beside Personal, a mail on each side that asks something of "Osric", who may be two
// people on file, and mails from senders nobody knows, whose questions stand under one row.
const oneName = { port: 8817 + offset };
// The companies the person deals with, and work on no side: a workspace with a business and a company they wrote to.
const companies = { port: 8877 + offset };
// One schedule in four views: a week with nothing at a set time, an empty one and a full one, in a workspace nothing else adds to.
const oneSchedule = { port: 8878 + offset };
// And the person's own to-dos for today, which the test puts there itself: none, one, three and more than stand on their own.
const forToday = { port: 8846 + offset };
// A workspace the app was just updated under, which shows what's new once.
const upgraded = { port: 8879 + offset };
// The same workspace on a server of its own for what a finished setup leaves on screen, and for the two ways a to-do leaves the list: the
// test settles every step of setup, and marks, drops and adds what the to-dos' own test counts.
const noWayBack = { port: 8847 + offset };
const tuesdayMorningAt = weekdayAt(2).replace("T12:00:00Z", "T09:00:00Z");

// And people and record pages: a workspace like the side filter's, but a server of its own, because the tests add people, a business and
// a job to it, which the side filter's counts must not see.
const peopleRecords = { port: 8767 + offset };

// The evidence links' replay of the ways a person is sent to a line of Today: a workspace like the side filter's with three clashes on
// one side (so two fold) and the evidence, on a server of its own, because it switches sides and changes the stored pick, and the
// people and record tests add to the data it reads.
const evidenceLinks = { port: 8802 + offset };

// And the Friday evening of a person with no work side: its server's clock starts at 7 PM on a Friday (outside the working
// hours, before the quiet hours), with one decision that came in minutes before, which Today must show at once.
const personalEvening = { port: 8803 + offset, clockAt: "2026-12-11T19:00:00Z" };

// And the first day: a workspace made as a person with no work makes it, with a business set up through the setup route and
// nothing else in it but one run waiting for the first go, read as it stands (the check on rows of empty parts, and the
// captures when CAPTURE_DIR is set).
const firstDay = { port: 8764 + offset };
// And quick edits in a row: a server of its own, so a save refused as "changed since you opened it" can only be the
// screen's own race and never another scenario writing Settings at the same moment.
// It also has the rows a person acts on in To-dos and Follow-ups: those tests add to-dos and take them back, which would change the counts
// another project's tests read at the same time. The settings tests here read none.
const quickEdits = { port: 8766 + offset };
const assistantBusy = { port: 8776 + offset };
const draftOffer = { port: 8801 + offset };
// The data-and-trust checks edit records (several quick edits, a follow-on), so they have a server of their own.
const dataTrust = { port: 8775 + offset };

// And a person with several businesses whose names are long: Personal beside a job and three businesses (the many-sides seed),
// read at a phone, a tablet and a desktop width.
const manySides = { port: 8771 + offset };
// And the same-name check: the many-sides seed on a server of its own, because it adds projects the long-names checks would count.
const sameName = { port: 8747 + offset };

// The journeys start the app as a person does (a new workspace, then the serve command) beside a process that plays the
// outside services; each pair works in one state folder that the start-up script clears. Two pairs: one for the
// journeys that share a workspace (a new workspace, a folder, an add-on installed from the list), and one for the
// mail journey, whose workspace has the mail add-on on and has not yet pressed Go, and one for the new-start journey,
// whose workspace has nothing and whose catalog offers the mail add-on. The services answer over HTTPS
// as well, with a certificate from a throwaway authority that the app trusts through its environment.
const pair = (port: number, fakePort: number, httpsPort: number) => ({
  port: port + offset,
  fakePort: fakePort + offset,
  httpsPort: httpsPort + offset,
  state: join(tmpdir(), `cockpit-journeys-${port + offset}`),
});
const journeys = pair(8783, 8790, 8791);
const mail = pair(8784, 8792, 8793);
const newStart = pair(8785, 8794, 8795);
const evening = pair(8760, 8761, 8762);
// A brand-new workspace whose first paint is recorded (S-1233), with the made-up services a fresh start reaches.
const firstPaint = pair(8805, 8806, 8807);
// The copy checks in WebKit, the engine of the Mac app's window (S-1423): the demo with a message waiting to go out.
const copyWebkit = { port: 8808 + offset };
// The setup and Settings fixes of the re-sweep (X94 to X104): the app with the add-ons on, beside the fake services, in a
// workspace the journey makes as a person does (AI step, folder chooser, backup folder, Add connection, Esc).
const settingsFixes = pair(8772, 8773, 8774);
// The frame's own checks (H5-06, H5-11): a fresh install, walked as far as a message (taking a business back out, with Undo) shows
// on a setup step, then Today, so the message's place and the page's height are measured on a real step and a real screen.
const frame = pair(8709, 8710, 8711);
// The people the assistant offers after setup (batch PO1, H5-78 and H5-79): a fresh install whose People step is skipped, then a look's
// people arrive; they are a line on Today, taken in one change each, and the walkthrough stays shut.
const peopleOffers = pair(8715, 8716, 8717);
// The mail step's screening words after the AI step was left out (S-0916): a fresh install walked past Your AI account by
// choosing to do it later.
const aiSkippedMail = pair(8820, 8821, 8822);
// The backup key at setup (S-1110): a fresh install whose home folder holds a cloud drive's folder, walked to the Backups step.
const backupKey = pair(8830, 8831, 8832);
// The setup screens as a person walks them (S-2401 to S-2405): a fresh install beside an AI service whose list gives the app no
// model to suggest, and an in-memory mail server that takes any app password.
const setupScreens = pair(8819, 8823, 8824);
// The mail step after a sign-in (S-1109, S-1117): a fresh install with the mail add-on on, walked to Mail and calendar, where what is
// read is recorded from the return until it settles, and a second account is connected.
const setupMail = pair(8840, 8841, 8842);
// Every step of setup, looked at in every size on one walk with two sides, two mail accounts and long names (S-3106 and the stories
// beside it): its server starts fresh with the mail add-on on.
const setupTidy = pair(8833, 8834, 8835);
const peopleOneList = pair(8850, 8851, 8852);
// The time zone chosen in setup (S-2284): a fresh install and nothing else, because the test needs no service: London is picked and
// its bank holidays are read from the job's page.
const setupZone = { port: 8818 + offset };
// The live first run (S-1796 to S-1805): a fresh install with no AI account, the catalog's mail add-on made by the app's own
// maintainers, walked through every setup screen the way the reviewer walked it, then Today.
const firstRun = pair(8860, 8861, 8862);
// A person with three accounts of one mail and calendar service: the app with the mail add-on on, beside fake services that play
// three people (`--accounts 3`), signed in one after the other through the service's own page.
const accounts = pair(8768, 8769, 8770);
// The rough paths (U4-0b): a fresh install with the mail add-on on, where a person presses only Continue and skip, then does
// the things that go wrong on the screens after it (Today, Settings, the pick-lists).
const rough = pair(8740, 8741, 8742);
// A command-line AI account added in setup, then read on every screen that says whether the assistant is ready (S-1136), and a hand-in
// stopped for want of access to its material, put right from Today (S-1137): a fresh install with a stand-in agent program to name.
const agentAccount = pair(8609, 8610, 8611);

// The review's setup and Settings fixes (batch R2): a workspace made as a person makes it, with the mail add-on on, beside fake
// services that play three people, so setup is walked from its first screen and Settings is read on the same workspace.
const reviewR2 = pair(8734, 8735, 8736);

// One sent message held by three mailboxes (batch R4b, S-0356): setup is walked with three accounts signed in, each of whose
// sent folder holds the same message, and the first Start makes one to-do from it.
const threeMailboxes = pair(8720, 8721, 8722);
// A whole day in which the person presses nothing once setup is over (S-1975): a mailbox with work mail, sent mail, a booking, a
// bill, a code, a notice and mailings, and more mail that arrives while nobody is looking.
const nothingPressed = pair(8870, 8871, 8872);
// A whole week of the same (S-1795): it starts on a Monday, and the test moves the server's clock on to each next morning.
const nothingWeek = pair(8873, 8874, 8875);

// What each connected account is for, and what Handled for you shows of what was set aside (batch RE3, S-0642 and S-0641): setup is walked
// with a job beside Personal and two accounts, each with a set-aside mailing whose link names its account.
const re3 = pair(8712, 8713, 8714);

// A setup journey on a real-sized mailbox (batch RE4, S-0643): the fake mail service holds hundreds of messages over two months and
// slows a read of older mail down partway; setup is walked from a fresh install through a sign-out and a sign-in again.
const re4 = pair(8600, 8601, 8602);

// Two accounts on a real-sized mailbox each, under a rate limit that refuses like a real mail service (batch G6, S-0668): setup is
// walked from a fresh install with both signed in and a month read in full, and what the service was asked is checked against its
// own penalty windows.
const re5 = pair(8603, 8604, 8605);

// A check while the inbox and calendar are both held (S-0930): one account signed in through the service's own page, then the
// made-up service asks to wait on its reads; what Check now says is read on Today.
const outage = pair(8606, 8607, 8608);
/** Seconds the made-up mail service refuses an account's every request after a refusal; the journey reads it to check the windows. */
const QUOTA_PENALTY = 6;
process.env.JOURNEY_RE5_QUOTA_PENALTY = String(QUOTA_PENALTY);

// The closing tests of batch R3 (Today, notes and to-dos): the many-sides workspace with notes, long and many to-dos, today's
// entries past and to come, and four items that share a word, so each is read as the reviewer read it.
const reviewR3 = { port: 8730 + offset };
// Batch R4's closing tests: the many-sides workspace with a business's called-off meeting, overdue to-dos on two sides and repeating solo entries.
const reviewR4 = { port: 8728 + offset };
// The bug hunt's worst-case workspace (five sides, 50+ to-dos, a week of clashes, reviews held under several sides, three accounts):
// the fixes of hunt H1 are proved on it, in order, because they close, undo and add.
const worstCase = { port: 8726 + offset };
// The walk of the main screens in the engine of the Mac app's window: the worst case, with paused to-dos, a side's projects and a week
// of deliveries.
const macScreens = { port: 8844 + offset };

// The browser tests ask the fake services for what they were asked; they read where from here.
process.env.JOURNEY_FAKE_PORT = String(journeys.fakePort);
process.env.JOURNEY_MAIL_FAKE_PORT = String(mail.fakePort);
process.env.JOURNEY_NEW_START_FAKE_PORT = String(newStart.fakePort);
process.env.JOURNEY_EVENING_FAKE_PORT = String(evening.fakePort);
process.env.JOURNEY_SETTINGS_FAKE_PORT = String(settingsFixes.fakePort);
process.env.JOURNEY_BACKUP_KEY_FAKE_PORT = String(backupKey.fakePort);
process.env.JOURNEY_SETUP_SCREENS_FAKE_PORT = String(setupScreens.fakePort);
process.env.JOURNEY_SETUP_MAIL_FAKE_PORT = String(setupMail.fakePort);
process.env.JOURNEY_SETUP_TIDY_FAKE_PORT = String(setupTidy.fakePort);
process.env.JOURNEY_FIRST_RUN_FAKE_PORT = String(firstRun.fakePort);
process.env.JOURNEY_FRAME_FAKE_PORT = String(frame.fakePort);
process.env.JOURNEY_ACCOUNTS_FAKE_PORT = String(accounts.fakePort);
process.env.JOURNEY_OUTAGE_FAKE_PORT = String(outage.fakePort);
process.env.JOURNEY_ROUGH_FAKE_PORT = String(rough.fakePort);
process.env.JOURNEY_R2_FAKE_PORT = String(reviewR2.fakePort);
process.env.JOURNEY_THREE_FAKE_PORT = String(threeMailboxes.fakePort);
process.env.JOURNEY_NOTHING_FAKE_PORT = String(nothingPressed.fakePort);
process.env.JOURNEY_WEEK_FAKE_PORT = String(nothingWeek.fakePort);
process.env.JOURNEY_RE3_FAKE_PORT = String(re3.fakePort);
process.env.JOURNEY_RE4_FAKE_PORT = String(re4.fakePort);
process.env.JOURNEY_RE5_FAKE_PORT = String(re5.fakePort);

const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined;

const on = <T,>(group: number, server: T) => ({ group, server });

// Every app and made-up service starts at the run's moment (PW_CLOCK_AT, see e2e/clock.ts), and every page is set to it, so the two agree.
// A project that runs at another moment starts its server there; its pages follow the server, so nothing else names it.
const clockFlag = ` --clock-at ${momentAt}`;
const atMoment = { env: { E2E_CLOCK_AT: momentAt } };

// The app is told where the made-up services' helpers are: its stall watcher (tests/e2e_stall_watch.py, on only when
// E2E_STALL_DIR names a folder) asks them what they were asked.
const freshServer = (p: ReturnType<typeof pair>, flags: string, env: Record<string, string> = {}) =>
  on(p.port, {
    env: { ...atMoment.env, E2E_FAKE_ADDRESS: `http://127.0.0.1:${p.fakePort}`, ...env },
    command: `uv run python -m tests.e2e_fresh_server --port ${p.port} --state "${p.state}" --https-port ${p.httpsPort} ${flags}`,
    cwd: "..",
    url: `http://127.0.0.1:${p.port}/api/health`,
    reuseExistingServer: false,
    timeout: 60_000,
  });

// Started after the app, which clears the state folder first.
const fakeServices = (p: ReturnType<typeof pair>, flags = "", at: string = momentAt) =>
  on(p.port, {
    env: { E2E_CLOCK_AT: at },
    command: `uv run python -m tests.fake_services --port ${p.fakePort} --https-port ${p.httpsPort} --state "${p.state}" ${flags}`,
    cwd: "..",
    url: `http://127.0.0.1:${p.fakePort}/__e2e/info`,
    reuseExistingServer: false,
    timeout: 60_000,
  });

// Every project; a run that names some starts only the servers they reach (see playwright.select.ts).
export const allProjects = [
  // The acceptance scenario and the shell checks share a server, so the shell checks wait for the scenario to finish.
  ...servers.flatMap((s) => {
    const use = { baseURL: `http://127.0.0.1:${s.port}${s.base === "/" ? "/" : `${s.base}/`}` };
    return [
      { name: s.name, testMatch: /acceptance\.spec\.ts/, use },
      { name: `${s.name}-shell`, testMatch: /(shell|brand)\.spec\.ts/, use, dependencies: [s.name] },
      // The panes the shell opens (drawer, Ask pane, the stages board, review mode), and every main screen's accessibility
      // checks in light and dark at four widths (once, at the root; the nested path changes no screen).
      { name: `${s.name}-panes`, testMatch: /panes\.spec\.ts/, use, dependencies: [s.name] },
      ...(s.base === "/" ? [{ name: `${s.name}-settings`, testMatch: /settings-walk\.spec\.ts/, use, dependencies: [s.name] }] : []),
      ...(s.base === "/" ? [{ name: `${s.name}-a11y`, testMatch: /a11y\.spec\.ts/, use, dependencies: [s.name] }] : []),
      // The schedule at a phone, a tablet and a desktop width, and moving through its days (once, at the root).
      ...(s.base === "/" ? [{ name: `${s.name}-schedule`, testMatch: /(?:^|[\\/])schedule\.spec\.ts/, use, dependencies: [s.name] }] : []),
      // The tables beside the detail pane at 1440px (once, at the root).
      ...(s.base === "/" ? [{ name: `${s.name}-tables`, testMatch: /tables\.spec\.ts/, use, dependencies: [s.name] }] : []),
    ];
  }),
  // Every long list walked page by page, on the layout project's server.
  { name: "lists-in-pages", testMatch: /lists-in-pages\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${layout.port}/` } },
  { name: "layout", testMatch: /(?:^|[\\/])(layout|sh1-shell|handled|hold-actions|held-person-details|guards|internals|changed-rows|changed-widths|changed-outcomes|today-work|shared-rules|today-todos-46|counts-status|qf1-forms-and-todos|guess-and-ai-defaults|hand-over-one-door|states-phone|states-reads-once|w1-today-lines|learned-review|learned-on-its-own|read-back|u5-changed|read-now-busy|picture-faults|handin-kept|u6-[a-z]+)\.spec\.ts$/, use: { baseURL: `http://127.0.0.1:${layout.port}/` } },
  { name: "model-check", testMatch: /model-check\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${modelCheck.port}/` } },
  { name: "access", testMatch: /(work-access|ai-costs)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${access.port}/` } },
  { name: "one-click", testMatch: /today-one-click\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${oneClick.port}/` } },
  { name: "answer-is-kept", testMatch: /answer-is-kept\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${answerIsKept.port}/` } },
  { name: "drop-note", testMatch: /drop-note\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${dropNote.port}/` } },
  { name: "followups-defer", testMatch: /followups-defer\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${followupsDefer.port}/` } },
  { name: "copy-attestation", testMatch: /copy-attestation\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${copyAttest.port}/` } },
  // WebKit takes no clipboard permission: it allows a write only during the click, as the Mac app's window does.
  {
    name: "copy-webkit",
    testMatch: /copy-webkit\.spec\.ts/,
    use: { ...devices["Desktop Safari"], baseURL: `http://127.0.0.1:${copyWebkit.port}/`, permissions: [], launchOptions: {} },
  },
  // The same measurements of layout in Chromium, which a machine without WebKit can run.
  { name: "layout-chromium", testMatch: /layout-copy-webkit\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${copyWebkit.port}/` } },
  { name: "first-paint", testMatch: /first-paint\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${firstPaint.port}/` } },
  { name: "schedule-review", testMatch: /schedule-review\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${scheduleReview.port}/` } },
  { name: "root-timeline", testMatch: /timeline\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${timeline.port}/` } },
  { name: "capacity", testMatch: /(today-(capacity|review|rail|columns|layout|steady|filters|brief)|review-shell|review-outcomes|density|u5-today)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${capacity.port}/` } },
  { name: "outgoing", testMatch: /outgoing\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${outgoing.port}/` } },
  { name: "passwords-and-codes", testMatch: /passwords-and-codes\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${passwords.port}/` } },
  { name: "report-problem", testMatch: /report-problem\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${reportForm.port}/` } },
  { name: "acts", testMatch: /acts-journey\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${acts.port}/` } },
  { name: "reply-to-everyone", testMatch: /reply-to-everyone\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${replyAll.port}/` } },
  { name: "true-answers", testMatch: /true-answers\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${trueAnswers.port}/` } },
  { name: "delivery", testMatch: /delivery-tracking\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${delivery.port}/` } },
  { name: "meetings", testMatch: /(meetings-journey|briefing-page)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${meetings.port}/` } },
  { name: "capture", testMatch: /capture-(journey|continuity)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${capture.port}/` } },
  { name: "side-question", testMatch: /side-question\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${sideQuestion.port}/` } },
  { name: "just-me", testMatch: /(just-me|ai-data-path)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${justMe.port}/` } },
  { name: "sides", testMatch: /side-is-a-group\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${sides.port}/` } },
  { name: "row-words", testMatch: /row-words\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${rowWords.port}/` } },
  { name: "ask-first", testMatch: /ask-first\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${askFirst.port}/` } },
  { name: "safe-lists", testMatch: /safe-lists\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${safeLists.port}/` } },
  { name: "same-person", testMatch: /same-person\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${samePerson.port}/` } },
  { name: "side-filter", testMatch: /(side-filter|pointed-parts|seen-on-screen)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${sideFilter.port}/` } },
  { name: "briefing-scope", testMatch: /briefing-scope\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${briefScope.port}/` } },
  { name: "monday", testMatch: /monday-briefing\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${monday.port}/` } },
  { name: "for-today", testMatch: /for-today\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${forToday.port}/` } },
  { name: "whats-new", testMatch: /whats-new\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${upgraded.port}/` } },
  { name: "no-way-back", testMatch: /no-way-back\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${noWayBack.port}/` } },
  { name: "repeating-meetings", testMatch: /repeating-meetings\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${repeating.port}/` } },
  { name: "mail-appointment", testMatch: /mail-appointment\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${mailAppointment.port}/` } },
  { name: "one-schedule", testMatch: /one-schedule\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${oneSchedule.port}/` } },
  { name: "companies", testMatch: /companies-and-no-side\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${companies.port}/` } },
  { name: "one-name", testMatch: /one-name\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${oneName.port}/` } },
  { name: "people-records", testMatch: /(people-records|project-changed-meanwhile|person-quality-setup-46|canonical-navigation|side-people)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${peopleRecords.port}/` } },
  { name: "evidence-links", testMatch: /evidence-links\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${evidenceLinks.port}/` } },
  { name: "personal-evening", testMatch: /personal-evening\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${personalEvening.port}/` } },
  { name: "first-day", testMatch: /first-day.*\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${firstDay.port}/` } },
  { name: "quick-edits", testMatch: /(quick-edits|row-cursor)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${quickEdits.port}/` } },
  { name: "draft-offer", testMatch: /draft-offer\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${draftOffer.port}/` } },
  { name: "assistant-busy", testMatch: /assistant-busy\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${assistantBusy.port}/` } },
  { name: "data-and-trust", testMatch: /(data-and-trust|what-was-done)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${dataTrust.port}/` } },
  { name: "year-end", testMatch: /words-and-days\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${yearEnd.port}/` } },
  { name: "late", testMatch: /late-evening\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${late.port}/` } },
  {
    name: "journeys",
    testMatch: /journeys\.spec\.ts/,
    // The made-up services' sign-in page is served with the throwaway authority's certificate, which this browser
    // doesn't know; the app itself is told to trust it (see the start-up script), and the real one is never touched.
    use: { baseURL: `http://127.0.0.1:${journeys.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "journeys-mail",
    testMatch: /journeys-mail\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${mail.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "journeys-new-start",
    testMatch: /journeys-new-start\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${newStart.port}/`, ignoreHTTPSErrors: true },
  },
  { name: "same-name-sides", testMatch: /(same-name-sides|two-linked-calendars)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${sameName.port}/` } },
  { name: "long-names", testMatch: /(long-names|navigation-rail|menu-counts)\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${manySides.port}/` } },
  {
    name: "accounts",
    testMatch: /(^|\/)accounts\.spec\.ts$/,
    use: { baseURL: `http://127.0.0.1:${accounts.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "check-outage",
    testMatch: /check-outage\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${outage.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "journeys-rough",
    testMatch: /journeys-rough\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${rough.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "settings-fixes",
    testMatch: /settings-setup-fixes\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${settingsFixes.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "frame",
    testMatch: /toast-and-scroll\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${frame.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "people-offers",
    testMatch: /people-offers\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${peopleOffers.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "people-one-list",
    testMatch: /people-one-list\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${peopleOneList.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "backup-key-setup",
    testMatch: /backup-key-setup\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${backupKey.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "setup-mail",
    testMatch: /setup-mail\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${setupMail.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "setup-tidy",
    testMatch: /setup-tidy\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${setupTidy.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "setup-time-zone",
    testMatch: /setup-time-zone\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${setupZone.port}/` },
  },
  {
    name: "first-run",
    testMatch: /first-run\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${firstRun.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "agent-account",
    testMatch: /agent-account\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${agentAccount.port}/` },
  },
  {
    name: "setup-screens",
    testMatch: /setup-screens\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${setupScreens.port}/` },
  },
  {
    name: "ai-skipped-mail",
    testMatch: /ai-skipped-mail\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${aiSkippedMail.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "journeys-nothing-pressed",
    testMatch: /journeys-nothing-pressed\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${nothingPressed.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "journeys-week-nothing-pressed",
    testMatch: /journeys-week-nothing-pressed\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${nothingWeek.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "journeys-three-mailboxes",
    testMatch: /journeys-three-mailboxes\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${threeMailboxes.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "journeys-real-size",
    testMatch: /journeys-real-size\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${re4.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "journeys-two-accounts",
    testMatch: /journeys-two-accounts\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${re5.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "review-re3",
    testMatch: /review-re3\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${re3.port}/`, ignoreHTTPSErrors: true },
  },
  {
    name: "review-r2",
    testMatch: /review-r2\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${reviewR2.port}/`, ignoreHTTPSErrors: true },
  },
  // The screens of the same review that need the demo data (follow-ups, to-dos): the layout server.
  { name: "review-r2-data", testMatch: /review-r2-data\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${layout.port}/` } },
  // And the long-name sides: the side picker and the menu's names.
  { name: "review-r2-sides", testMatch: /review-r2-sides\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${manySides.port}/` } },
  { name: "review-r3", testMatch: /review-r3\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${reviewR3.port}/` } },
  { name: "review-r4", testMatch: /review-r4\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${reviewR4.port}/` } },
  // Both files read and change the one server's records in order, so the second starts only after the first has finished.
  { name: "worst-case", testMatch: /h1-worst-case\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${worstCase.port}/` } },
  {
    name: "worst-case-t3",
    testMatch: /t3-worst-case\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${worstCase.port}/` },
    dependencies: ["worst-case"],
  },
  // The walk of every main screen and the layouts it guards, in the engine of the Mac app's window and in Chromium. WebKit takes no
  // clipboard permission and no Chromium flag; Chromium shows its scroll bars, which a test run hides otherwise. The walk itself runs
  // first, on the workspace as it was seeded.
  { name: "mac-walk", testMatch: /mac-walk\.spec\.ts/, use: { ...devices["Desktop Safari"], baseURL: `http://127.0.0.1:${macScreens.port}/`, permissions: [], launchOptions: {} } },
  { name: "mac-walk-chromium", testMatch: /mac-walk\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${macScreens.port}/`, launchOptions: { executablePath, ignoreDefaultArgs: ["--hide-scrollbars"] } } },
  { name: "mac-screens", testMatch: /mac-screens-.*\.spec\.ts/, use: { ...devices["Desktop Safari"], baseURL: `http://127.0.0.1:${macScreens.port}/`, permissions: [], launchOptions: {} } },
  { name: "mac-screens-chromium", testMatch: /mac-screens-.*\.spec\.ts/, use: { baseURL: `http://127.0.0.1:${macScreens.port}/`, launchOptions: { executablePath, ignoreDefaultArgs: ["--hide-scrollbars"] } } },
  {
    name: "journeys-first-evening",
    testMatch: /journeys-first-evening\.spec\.ts/,
    use: { baseURL: `http://127.0.0.1:${evening.port}/`, ignoreHTTPSErrors: true },
  },
];

// Every web server, tagged with the port of the project group it serves.
export const allServers = [
    ...servers.map((s) => on(s.port, {
      command: `uv run python -m tests.e2e_server --port ${s.port} --base-path ${s.base}${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${s.port}${s.base === "/" ? "" : s.base}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    })),
    on(layout.port, {
      command: `uv run python -m tests.e2e_server --port ${layout.port} --base-path / --layout-stress${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${layout.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(modelCheck.port, {
      command: `uv run python -m tests.e2e_server --port ${modelCheck.port} --base-path / --priced-account${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${modelCheck.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(access.port, {
      command: `uv run python -m tests.e2e_server --port ${access.port} --base-path / --standin-account${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${access.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(copyWebkit.port, {
      command: `uv run python -m tests.e2e_server --port ${copyWebkit.port} --base-path / --fake-channel${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${copyWebkit.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    freshServer(firstPaint, ""),
    fakeServices(firstPaint),
    on(copyAttest.port, {
      command: `uv run python -m tests.e2e_server --port ${copyAttest.port} --base-path /${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${copyAttest.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(dropNote.port, {
      command: `uv run python -m tests.e2e_server --port ${dropNote.port} --base-path / --drop-note${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${dropNote.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(followupsDefer.port, {
      command: `uv run python -m tests.e2e_server --port ${followupsDefer.port} --base-path / --waiting --clock-at ${followupsDefer.clockAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${followupsDefer.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(oneClick.port, {
      command: `uv run python -m tests.e2e_server --port ${oneClick.port} --base-path /${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${oneClick.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(answerIsKept.port, {
      command: `uv run python -m tests.e2e_server --port ${answerIsKept.port} --base-path /${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${answerIsKept.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(scheduleReview.port, {
      command: `uv run python -m tests.e2e_server --port ${scheduleReview.port} --base-path /${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${scheduleReview.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(timeline.port, {
      command: `uv run python -m tests.e2e_server --port ${timeline.port} --base-path /${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${timeline.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(capacity.port, {
      command: `uv run python -m tests.e2e_server --port ${capacity.port} --base-path /${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${capacity.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(reportForm.port, {
      command: `uv run python -m tests.e2e_server --port ${reportForm.port} --base-path / --fake-report${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${reportForm.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(outgoing.port, {
      command: `uv run python -m tests.e2e_server --port ${outgoing.port} --base-path / --fake-channel${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${outgoing.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(passwords.port, {
      command: `uv run python -m tests.e2e_server --port ${passwords.port} --base-path / --fake-channel${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${passwords.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(acts.port, {
      command: `uv run python -m tests.e2e_server --port ${acts.port} --base-path / --acts${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${acts.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(replyAll.port, {
      command: `uv run python -m tests.e2e_server --port ${replyAll.port} --base-path / --acts${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${replyAll.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(trueAnswers.port, {
      command: `uv run python -m tests.e2e_server --port ${trueAnswers.port} --base-path / --acts --many-mails 40 --clock-at ${afterQuietHoursAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${trueAnswers.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(delivery.port, {
      command: `uv run python -m tests.e2e_server --port ${delivery.port} --base-path / --delivery`,
      cwd: "..",
      url: `http://127.0.0.1:${delivery.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(meetings.port, {
      command: `uv run python -m tests.e2e_server --port ${meetings.port} --base-path / --meetings --clock-at ${momentAt ?? daytimeAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${meetings.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(capture.port, {
      command: `uv run python -m tests.e2e_server --port ${capture.port} --base-path / --capture --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${capture.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(sideQuestion.port, {
      command: `uv run python -m tests.e2e_server --port ${sideQuestion.port} --base-path / --capture --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${sideQuestion.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(sides.port, {
      command: `uv run python -m tests.e2e_server --port ${sides.port} --base-path / --just-me --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${sides.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(rowWords.port, {
      command: `uv run python -m tests.e2e_server --port ${rowWords.port} --base-path / --drop-note${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${rowWords.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(askFirst.port, {
      command: `uv run python -m tests.e2e_server --port ${askFirst.port} --base-path / --just-me --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${askFirst.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(safeLists.port, {
      command: `uv run python -m tests.e2e_server --port ${safeLists.port} --base-path / --just-me --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${safeLists.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(samePerson.port, {
      command: `uv run python -m tests.e2e_server --port ${samePerson.port} --base-path / --just-me --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${samePerson.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(sideFilter.port, {
      command: `uv run python -m tests.e2e_server --port ${sideFilter.port} --base-path / --sides --plain-stages --clock-at ${mondayAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${sideFilter.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(briefScope.port, {
      command: `uv run python -m tests.e2e_server --port ${briefScope.port} --base-path / --brief-scope --plain-stages --clock-at ${tuesdayMorningAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${briefScope.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(monday.port, {
      command: `uv run python -m tests.e2e_server --port ${monday.port} --base-path / --acts --monday --plain-stages --clock-at ${mondayAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${monday.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(oneSchedule.port, {
      command: `uv run python -m tests.e2e_server --port ${oneSchedule.port} --base-path / --one-schedule --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${oneSchedule.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(companies.port, {
      command: `uv run python -m tests.e2e_server --port ${companies.port} --base-path / --companies --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${companies.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(oneName.port, {
      command: `uv run python -m tests.e2e_server --port ${oneName.port} --base-path / --one-name --plain-stages --clock-at ${afterQuietHoursAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${oneName.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(repeating.port, {
      command: `uv run python -m tests.e2e_server --port ${repeating.port} --base-path / --repeating --plain-stages --clock-at ${tuesdayMorningAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${repeating.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(upgraded.port, {
      command: `uv run python -m tests.e2e_server --port ${upgraded.port} --base-path / --upgraded --plain-stages --clock-at ${tuesdayMorningAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${upgraded.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(forToday.port, {
      command: `uv run python -m tests.e2e_server --port ${forToday.port} --base-path / --for-today --plain-stages --clock-at ${tuesdayMorningAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${forToday.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(noWayBack.port, {
      command: `uv run python -m tests.e2e_server --port ${noWayBack.port} --base-path / --for-today --plain-stages --clock-at ${tuesdayMorningAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${noWayBack.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(mailAppointment.port, {
      command: `uv run python -m tests.e2e_server --port ${mailAppointment.port} --base-path / --repeating --plain-stages --clock-at ${tuesdayMorningAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${mailAppointment.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(peopleRecords.port, {
      command: `uv run python -m tests.e2e_server --port ${peopleRecords.port} --base-path / --sides --assistant-found --evidence --plain-stages --clock-at ${mondayAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${peopleRecords.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(evidenceLinks.port, {
      command: `uv run python -m tests.e2e_server --port ${evidenceLinks.port} --base-path / --sides --fold-clashes --assistant-found --evidence --plain-stages --clock-at ${tuesdayMorningAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${evidenceLinks.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(quickEdits.port, {
      command: `uv run python -m tests.e2e_server --port ${quickEdits.port} --base-path /${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${quickEdits.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(draftOffer.port, {
      command: `uv run python -m tests.e2e_server --port ${draftOffer.port} --base-path / --draft-offer${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${draftOffer.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(assistantBusy.port, {
      command: `uv run python -m tests.e2e_server --port ${assistantBusy.port} --base-path / --assistant-ready${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${assistantBusy.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(dataTrust.port, {
      command: `uv run python -m tests.e2e_server --port ${dataTrust.port} --base-path /${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${dataTrust.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(firstDay.port, {
      command: `uv run python -m tests.e2e_server --port ${firstDay.port} --base-path / --first-day --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${firstDay.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(personalEvening.port, {
      command: `uv run python -m tests.e2e_server --port ${personalEvening.port} --base-path / --personal-evening --plain-stages --clock-at ${personalEvening.clockAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${personalEvening.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(justMe.port, {
      command: `uv run python -m tests.e2e_server --port ${justMe.port} --base-path / --just-me --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${justMe.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(yearEnd.port, {
      command: `uv run python -m tests.e2e_server --port ${yearEnd.port} --base-path / --just-me --plain-stages --own-note "${OWN_NOTE}" --clock-at ${yearEnd.clockAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${yearEnd.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(late.port, {
      command: `uv run python -m tests.e2e_server --port ${late.port} --base-path / --clock-at ${late.clockAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${late.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(manySides.port, {
      command: `uv run python -m tests.e2e_server --port ${manySides.port} --base-path / --many-sides --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${manySides.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(sameName.port, {
      command: `uv run python -m tests.e2e_server --port ${sameName.port} --base-path / --many-sides --plain-stages${clockFlag}`,
      cwd: "..",
      url: `http://127.0.0.1:${sameName.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(reviewR3.port, {
      command: `uv run python -m tests.e2e_server --port ${reviewR3.port} --base-path / --review-r3 --plain-stages --clock-at ${mondayAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${reviewR3.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(reviewR4.port, {
      command: `uv run python -m tests.e2e_server --port ${reviewR4.port} --base-path / --review-r4 --plain-stages --clock-at ${mondayAt}`,
      cwd: "..",
      url: `http://127.0.0.1:${reviewR4.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    on(worstCase.port, {
      command: `uv run python -m tests.e2e_server --port ${worstCase.port} --base-path / --worst-case --clock-at ${daytimeAt}`,
      cwd: "..",
      // Ready when the seed's own background work (the stand-in sign-ins and what is read from them) is over.
      url: `http://127.0.0.1:${worstCase.port}/__e2e/worst-case-ready`,
      reuseExistingServer: false,
      timeout: 90_000,
    }),
    on(macScreens.port, {
      command: `uv run python -m tests.e2e_server --port ${macScreens.port} --base-path / --worst-case --mac-screens --clock-at ${daytimeAt}`,
      cwd: "..",
      // Ready when the seed's own background work (the stand-in sign-ins and what is read from them) is over.
      url: `http://127.0.0.1:${macScreens.port}/__e2e/worst-case-ready`,
      reuseExistingServer: false,
      timeout: 90_000,
    }),
    freshServer(threeMailboxes, "--mail"),
    fakeServices(threeMailboxes, "--accounts 3 --sent-mail"),
    freshServer(nothingPressed, "--mail"),
    fakeServices(nothingPressed, "--evening --notice-mail --sent-mail"),
    freshServer(nothingWeek, "--mail", { E2E_CLOCK_AT: mondayAt }),
    fakeServices(nothingWeek, "--notice-mail --sent-mail", mondayAt),
    // A month read in full is also the go for what it brings (the person's pick), so a real-sized mailbox's month is worked by
    // the made-up assistant at its made-up prices: about two dollars, the default daily limit. The limit is raised here so the
    // journey tests the walk, not the default limit's edge (a limit reached is shown by test_first_reading_waits.py and test_silent_stops.py).
    // The real-sized journey reads Today's lines, and the since-yesterday line waits for the person's hours (`steward.hold_outside_hours`),
    // so it runs in the daytime whatever moment the run is pinned to.
    freshServer(re4, "--mail --small-pages", { COCKPIT__AI__BUDGETS__PER_DAY_USD: "10", COCKPIT__AI__BUDGETS__PER_MONTH_USD: "30", E2E_CLOCK_AT: workdayAt }),
    fakeServices(re4, "--accounts 1 --big-mailbox", workdayAt),
    // Two real-sized accounts read a month each: the same limit as above, raised for the same reason.
    freshServer(re5, "--mail --small-pages", { COCKPIT__AI__BUDGETS__PER_DAY_USD: "10", COCKPIT__AI__BUDGETS__PER_MONTH_USD: "30" }),
    fakeServices(re5, `--accounts 2 --big-mailbox --quota-rate 1 --quota-penalty ${QUOTA_PENALTY}`),
    freshServer(re3, "--mail --no-sent-mail"),
    fakeServices(re3, "--accounts 2 --account-links"),
    freshServer(reviewR2, "--mail --no-sent-mail"),
    fakeServices(reviewR2, "--accounts 3"),
    freshServer(outage, "--mail --no-sent-mail"),
    fakeServices(outage, "--accounts 1"),
    freshServer(accounts, "--mail --no-sent-mail --test-routes"),
    fakeServices(accounts, "--accounts 3"),
    freshServer(journeys, "--add-ons"),
    fakeServices(journeys),
    freshServer(mail, "--mail --no-sent-mail"),
    fakeServices(mail),
    // The new-start journey changes nothing by hand: the catalog is named through the environment, and what the app
    // prints is kept so the restarts can be counted.
    freshServer(newStart, "--add-ons --catalog-by-environment --log"),
    fakeServices(newStart, "--catalog journey_mail --sent-mail --notice-mail"),
    // The same start as the new-start journey: the mail add-on is installed from the catalog, which restarts the app once.
    freshServer(rough, "--add-ons --catalog-by-environment --log"),
    fakeServices(rough, "--catalog journey_mail --sent-mail"),
    freshServer(settingsFixes, "--add-ons"),
    fakeServices(settingsFixes),
    freshServer(frame, ""),
    fakeServices(frame),
    freshServer(peopleOffers, ""),
    fakeServices(peopleOffers),
    freshServer(peopleOneList, ""),
    fakeServices(peopleOneList),
    freshServer(agentAccount, "--agent --log"),
    fakeServices(agentAccount),
    freshServer(aiSkippedMail, "--mail"),
    fakeServices(aiSkippedMail),
    // Its list of add-ons is the made-up one: the mail step's cards never depend on the real list being there.
    freshServer(setupScreens, "--stand-in-mailbox --add-ons --catalog-by-environment"),
    fakeServices(setupScreens, "--no-prices --catalog journey_mail"),
    freshServer(backupKey, ""),
    fakeServices(backupKey),
    freshServer(setupMail, "--mail"),
    fakeServices(setupMail, "--accounts 2"),
    freshServer(setupTidy, "--mail"),
    fakeServices(setupTidy, "--accounts 2"),
    on(setupZone.port, {
      env: atMoment.env,
      command: `uv run python -m tests.e2e_fresh_server --port ${setupZone.port} --state "${join(tmpdir(), `cockpit-journeys-${setupZone.port}`)}"`,
      cwd: "..",
      url: `http://127.0.0.1:${setupZone.port}/api/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    }),
    freshServer(firstRun, "--add-ons --catalog-by-environment"),
    fakeServices(firstRun, "--catalog journey_mail --maintainers"),
    // A first evening: the same start as the new-start journey, with the fake services' evening mail and model list.
    freshServer(evening, "--add-ons --catalog-by-environment --log --no-sent-mail"),
    fakeServices(evening, "--catalog journey_mail --evening"),
];

const specs = readdirSync(join(import.meta.dirname, "e2e")).filter((f) => f.endsWith(".spec.ts"));
const named = namedProjects(process.argv, process.env);
const wanted = named.length ? named : projectsOfSpecs(process.argv, allProjects, specs);
const refused = wholeRefused(process.argv, process.env, wanted) ?? (startsRun(process.argv) ? lowSpace("The browser tests") : null);
if (refused) throw new Error(refused);

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  // One lane per server: each project has its own server and workspace, so projects run side by side, while the tests
  // inside a project (and the two that share a server, below) run in order. PW_WORKERS lowers it on a small machine.
  fullyParallel: false,
  workers: Number(process.env.PW_WORKERS) || 5,
  // One automatic re-run of a failed test The list reporter prints, under "flaky", every test that
  // passed only on its re-run, so nothing is hidden; a test on that list three times gets a story. PW_RETRIES=0 turns it
  // off for a debugging run.
  retries: process.env.PW_RETRIES === undefined ? 1 : Number(process.env.PW_RETRIES),
  reporter: [["list"]],
  use: {
    ...devices["Desktop Chrome"],
    // The same on every computer: setup takes the person's time zone from the browser, and what waits for working hours follows it.
    timezoneId: "UTC",
    launchOptions: { executablePath },
    // Opt-in only: PW_CHANNEL=chrome runs the tests in the installed Google Chrome instead of the bundled browser.
    ...(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {}),
    permissions: ["clipboard-read", "clipboard-write"],
    // The tests' own calls (`page.request`, `request`) carry no page storage, so they send the harness's token, which the
    // test servers keep as a session value. The page signs itself in from the link as a person's page does.
    extraHTTPHeaders: { Authorization: "Bearer e2e-token" },
    // No entry animations, so accessibility checks never catch a toast half faded in.
    contextOptions: { reducedMotion: "reduce" },
  },
  projects: allProjects,
  webServer: selectServers(allServers, allProjects, wanted),
});
