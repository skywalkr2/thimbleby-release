# Changelog

Each version has one section, headed `## <version> (<date>)`. A release's notes are its section. Until the version is
tagged its heading says `(unreleased)`; the date is set to the tag's day in the commit that is tagged.

From 0.1.1 on, a section starts with `### What's new`, the highlights the app shows once after an upgrade: a list of
`- **Title.** One or two sentences.` in plain words, 240 characters at most, each true of that version and promising nothing. An
indented line under one may name a picture: `  ![What it shows](web/public/whats-new/<file>.png)`. Run
`uv run python -m engine.whats_new` after changing them; the self-check refuses a file that is stale.

## 0.1.1 (2027-01-02)

### What's new

- **Today answers in place.** Done finishes a to-do on its own line. Got it puts a payment reminder away, and the payment
  stays on your Timeline. Undo takes either back.
- **A line for each to-do due today.** What is due today stands on Today in its own words, with Done beside it. When there
  are more than three, one line opens the rest.
- **The same fact is kept once.** When a second message says what is already on file, it becomes one more source of that
  fact. Repeats from before are brought together, and Undo splits them again.
- **Only words of your own are learned.** Big shops, state codes and everyday abbreviations no longer fill the list of
  words the assistant learned, and a word that never comes up again leaves it by itself, with Undo.
- **Notices leave nothing behind.** An invitation to a tool you already use, a reward or a failed automatic check saves no
  fact. A day, an amount or a number to quote in one still does.
- **Companies have a list of their own.** Companies you write to stand beside your people, each with what is open and when
  you were last in touch. Two entries for one company can be joined.
- **A week always looks like a week.** Week and the work week show their days side by side, also when nothing has a set
  time. In a narrow window they are a list by day.
- **A question can wait.** Answer "not yet", or say what has to happen first, and it is asked again in a few days or when
  there is news.
- **Projects show the days they really have.** When your mail or notes say that a project began, was published or was
  finished, that day stands on its page and on the Timeline.
- **Long lists come in pages.** Previous and Next stand at the foot of a long list, and the way back from a row opens the page
  you left. How many rows a page holds is under Settings, Appearance.
- **A busy side stays readable on the Timeline.** It keeps its lane, with a count for each week that opens that week there.
  Details show beside the lanes, and a payment in two calendars shows once.
- **Pasted words ask before they drop anything.** When words you paste into a hand-in would drop a to-do or end a project,
  it waits for your yes. What you type yourself still counts at once.
- **An offer you made is the seller's to answer.** It no longer stands on Today as a deadline to meet. When a mail says that it was
  declined, accepted or ran out, the app knows that it is over.
- **A bill with an uncertain day stays in sight.** When a bill you had before comes again without its day, last month's day
  is shown to check, on Today and on the Schedule, until you keep or change it.
- **An add-on's button can do less.** It can't change a permission, a spending limit or a message that is ready to go, and
  you still see each change before you press Apply.
- **You choose whether to get early versions.** You are offered finished versions only, unless you turn on Get early versions
  in Settings, You.

### Good to know

- **It is in English.** The screens, the drafts and the words the app looks for in what it reads are English. Mail in
  another language is read, but the app may miss what matters in it.
- **It runs on the computer it is installed on,** and opens only there, so not from a phone.
- **It tells you things while its window is open.** Close the window and the app goes on working without saying that a
  promise fell due. Reminders can go to your own calendar or mailbox: choose where in Settings, **Your day**.
- **Search looks through** your people, projects, open to-dos, file names, settings, the user guide and what the assistant
  has noted. Mail, notes, the schedule, finished to-dos and email addresses are not searched.
- **A bill that also thanks you for an earlier payment** can be taken as paid, and then its due date is missing. Check bills like that
  yourself.
- **Disconnecting an account keeps what was read from it.** **Delete everything** in Settings, Advanced, deletes the whole
  workspace.
- **Windows and macOS ask you to confirm the first open,** because the installers are unsigned; the install page says what to
  press. A Mac needs an Apple chip and macOS 15 or later.
- **The app's own window** has no right-click menu, no find on the page and no printing.

## 0.1.0 (2026-12-31)

The first alpha. It is for people who want to try it and say what is wrong: expect rough edges, and keep your own copies of
anything you cannot lose. The installers are unsigned, so macOS and Windows show a warning the first time you open the app.

What you can do now:

- **Install it and start working in minutes.** Install the package file (or the unsigned Windows or macOS installer), run
  `thimbleby`, and a workspace is made in your home folder and opened in your browser. A setup walkthrough asks for your
  name and time zone, what the assistant is for (your own life, a job, a business), your AI account, your mail and
  calendar, backups and the people you work with. Every step can be skipped and finished later.
- **Bring your own AI account.** Use a key from your AI service, any compatible endpoint, an aggregator, or a program on
  your computer that is already signed in. Adding an account tests it first and shows what the test costs. Nothing is spent
  on your own material until you press Start, and you see an estimate before it. With no key there are two ways that
  cost nothing, a free key from a service with a free tier or a free program that runs the AI on your computer: setup
  shows both under **No key yet?**.
- **See what needs you on Today.** Each line starts with what to do. The assistant reads what you hand in (notes,
  minutes, messages, files, and mail and calendar through an add-on) and proposes actions with owners and dates,
  questions for people, facts and notes.
- **Review the assistant's work.** Change what it did, send it back with a note, or undo it. The assistant learns from
  each correction, and what it learned is listed so you can take out anything that's wrong.
- **Send nothing by accident.** Messages, pages and files wait under Follow-ups until you approve exactly what will go. By
  default you copy a message and send it from your own mail or chat.
- **Keep a schedule.** The Schedule shows meetings and what is due by day, week, month or on a timeline, with days off and
  time away taken into account.
- **Keep your life and your work apart.** Your own life, a job and a business are separate sides, each with its own
  to-dos, questions, notes and people.
- **Ask the assistant.** Ask in your own words how to do something in the app or about your work; it answers from the user
  guide, your settings and your records, and shows the words its answer rests on.
- **Keep your records safe.** Back up to a folder you choose, with an optional key to encrypt them, and restore a whole workspace from
  a backup. Two computers can share a workspace through a synced folder.
- **Add what it needs.** Add-ons (mail, calendar and others) can be installed from the Add-ons screen with their
  checksums checked. You can define your own with the plugin kit, documented in `docs/plugin-guide.md`.
- **Tell the makers from inside the app.** Under Help, **Send feedback**, a problem or an idea goes to the makers when you
  press Send, and so do the numbers of your first week if you choose to share them. You see everything that will be sent
  first.
- **Use it by keyboard, in a narrow window, with a screen reader.** No screen scrolls sideways, and status is never shown
  by color alone.

### Good to know

- **It is in English.** The screens, the drafts and the words the app looks for in what it reads are English. Mail in
  another language is read, but the app may miss what matters in it.
- **It runs on the computer it is installed on,** and opens only there, so not from a phone.
- **It tells you things while its window is open.** Close the window and the app goes on working without saying that a
  promise fell due. Reminders can go to your own calendar or mailbox: choose where in Settings, **Your day**.
- **Search looks through** your people, projects, open to-dos, file names, settings, the user guide and what the assistant
  has noted. Mail, notes, the schedule, finished to-dos and email addresses are not searched.
- **Disconnecting an account keeps what was read from it.** **Delete everything** in Settings, Advanced, deletes the whole
  workspace.
- **Windows and macOS ask you to confirm the first open,** because the installers are unsigned; the install page says what to
  press. A Mac needs an Apple chip and macOS 15 or later.
- **The app's own window** has no right-click menu, no find on the page and no printing.

Found something wrong? In the app, open Help, **Send feedback**, or open an issue here with the bug form.
