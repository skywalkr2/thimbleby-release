# Changelog

Each version has one section, headed `## <version> (<date>)`. A release's notes are its section. Until the version is
tagged its heading says `(unreleased)`; the date is set to the tag's day in the commit that is tagged.

## 0.1.0 (2026-12-25)

The first alpha. It is for people who want to try it and say what is wrong: expect rough edges, and keep your own copies of
anything you cannot lose. The installers are not signed yet, so macOS and Windows will show a warning the first time you
open the app.

What you can do now:

- **Install it and start working in minutes.** Install the package file (or the unsigned Windows or macOS installer), run
  `thimbleby`, and a workspace is made in your home folder and opened in your browser. A setup walkthrough asks for your
  name and time zone, what the assistant is for (your own life, a job, a business), your AI account, your mail and
  calendar, backups and the people you work with. Every step can be skipped and finished later.
- **Bring your own AI account.** Use a key from your AI service, any compatible endpoint, an aggregator, or a program on
  your computer that is already signed in. Adding an account tests it first and shows what the test costs. Nothing is spent
  on your own material until you press Start, and you see an estimate before it.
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

### What this alpha doesn't do yet

These gaps are known, so there is no need to report them.

- **English only.** The screens, the drafts and the words the app looks for in what it reads (a promise, a request, a
  date) are English. Mail in another language is read, but the app may miss what matters in it.
- **It needs an AI account of yours.** None comes with the app, and nothing is read for you until one works. Two ways cost
  nothing: a free key from a service with a free tier (up to a limit each day, and the service may keep what you send and
  learn from it), or a free program that runs the AI on your computer (nothing leaves it; it is slower and makes more
  mistakes). Setup shows both under **No key yet?**.
- **Only on the computer it is installed on.** There is no phone app, no address to open it at from anywhere else, and no
  hosted version.
- **It tells you only while its window is open.** Close the window and the app goes on working, but nothing on your computer
  says that a promise fell due or that something needs you. Reminders can go to your own calendar or mailbox instead:
  choose where in Settings, **Your day**. A reminder by mail goes at its time while the app runs, early as you quit the app,
  and late, when the app next runs, if the computer was asleep or off at the time.
- **No copy of your data to read elsewhere.** The app makes full backups, which are for restoring it. The installed app has
  no way to write your to-dos, people and notes out as files for another program.
- **Search doesn't cover everything.** It looks through your people, projects, open to-dos, file names, settings, the
  sections of this guide and what the assistant has noted. It doesn't look through mail, notes, the schedule, finished
  to-dos or people's email addresses.
- **No import of a to-do list or contacts.** You can paste or drop a list into **Hand something in**: your AI account reads
  it, which costs what any reading costs, and proposes to-dos and people from it, so check them against your list. A list
  of people can be pasted in setup, on the People step, with no AI and at no cost.
- **Disconnecting an account keeps what was read from it.** The only way to delete all of that is **Delete everything** in
  Settings, Advanced, which deletes the whole workspace.
- **A Mac needs an Apple chip and macOS 15 or later.** There is no installer for a Mac with an Intel chip;
  the install page says how to tell which one a Mac has.
- **The installers aren't signed.** macOS and Windows warn you the first time you open the app; the install page says what
  to press.
- **A new version is never installed unasked.** It is offered on Today and from the app's menu. After a
  command-line install, run the install step again with the newer file.
- **The app's own window has no right-click menu, no find on the page and no printing.**

Found something wrong? In the app, open Help, **Send feedback**, or open an issue here with the bug form.
