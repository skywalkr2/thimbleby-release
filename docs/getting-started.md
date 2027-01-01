# Getting started

This page takes you from a computer with nothing on it to your first result: the assistant has read your mail and
turned it into to-dos and questions you can look over. It takes about 10 to 20 minutes of your time. The assistant is called
Reginald until you rename it. Nothing is read by the AI until you press **Turn on** in setup's AI step; the only thing before
that which costs anything is the check of your AI account, normally a fraction of a cent.

You do three things in order: install the app, open it (which starts your own workspace), and follow the setup
walkthrough that opens by itself.

## 1. Install

You need an AI account of your own with your AI service (a key for it, or a program on your computer that is already
signed in). The app does not come with one, and no AI service is chosen for you. With no key yet, two ways cost nothing: a
service's free tier, or a program that runs the AI on your own computer. Setup offers both, each with its limits
([`docs/install.md`](install.md), "Before you install").

**The installer** (no terminal, no Python, no Node). Download the one for your computer from the Releases page:

- a Mac with an Apple chip: `Thimbleby-<version>-macos-arm64.dmg` (macOS 15 or later);
- Windows: `Thimbleby-<version>-windows-x64-setup.exe` (installed for you alone, no administrator password).

This alpha has no installer for a Mac with an Intel chip; `docs/install.md` says how to tell which chip a Mac has.

The installers are unsigned, so the system asks you to confirm the first open, once. On a Mac, opening it says Apple could
not verify it: open **System Settings › Privacy & Security**, scroll to the line about Thimbleby, and click **Open Anyway**,
then **Open**. On Windows, the setup says "Windows protected your PC": click **More info**, then **Run anyway**.
`docs/install.md` has the same steps and the details. Then open the app. It opens in its own window, not in a browser, and
the setup walkthrough starts in it. Installing costs nothing and changes nothing outside the app's own folders.

### Install from the command line instead

For people who prefer a terminal, or use Linux. You need **uv**, the Python package tool; its own documentation shows how,
and it fetches the right Python for you. Then, in a terminal, in the folder where you saved the package file and the
install script for your computer:

```sh
sh install.sh thimbleby-<version>-py3-none-any.whl                                  # macOS, Linux
powershell -ExecutionPolicy Bypass -File install.ps1 thimbleby-<version>-py3-none-any.whl   # Windows
```

Or, from a checkout of the source, with Python 3.12 or newer with uv, and Node 22.12 or newer with npm:

```sh
uv sync
npm --prefix web ci && npm --prefix web run build
```

(`docs/install.md` has the details, updating, and restoring from a backup.)

## 2. Open it and start your own workspace

A workspace is one folder that holds your work. The first time you open the installed app, it makes your workspace in the
system's app-data folder and opens the setup walkthrough in its window. Nothing else is needed. Closing the window leaves the
app running; its menu-bar item (Mac) or tray item (Windows) opens it again, restarts it or quits it.

**If you installed from the command line**, keep the workspace in your home folder, not in a temporary folder: the system
empties temporary folders when the computer restarts, and your setup would go with them.

```sh
thimbleby
```

That's the only command to remember. From a checkout, run `uv run thimbleby` in its folder the first time; on macOS and
Linux that also makes `thimbleby` work in any folder from then on. The first time, it makes your
workspace in a folder called `Thimbleby` in your home folder (a workspace an earlier version made in `Cockpit` is kept in use) and opens it in your browser, where the walkthrough starts.
Every time after, the same command reopens the workspace you used last. It runs on your own computer, reachable only
from it. If the browser doesn't open, copy the link it prints. Leave the terminal window open while you work: closing it
stops the app.

To keep a workspace somewhere else, or have more than one (command line): `thimbleby init <folder>`, then
`thimbleby serve -w <folder>`. After that, `thimbleby` alone reopens whichever you used last.

**Updating.** The installed app looks for a newer version once a day and offers it as a line on Today; **Check for a new
version** in its menu-bar or tray item looks at once. Choosing the update copies your work first, installs, and opens the new
version. A command-line install updates with `thimbleby update` (a checkout) or by running the install step again with the
newer package file (a package install).

Nothing is spent so far, and nothing of yours has left your computer.

## 3. The setup walkthrough

The first time you open a new workspace, the walkthrough opens by itself: *About 10–20 minutes. You can stop and come back.*
The steps are You, What it's for, Your AI account, Mail and calendar, First reading, People, Backups and Done, one screen at a
time. **Continue** saves what is on the screen and goes on; **Back** goes back. **Skip for now** leaves a step out, after
saying what that gives up; you can do it later. Setup remembers where you were, also after a restart.

### You

Your full name and your time zone. You can rename the assistant here too. Your name makes your own record in People, so the
assistant knows who "me" is.

*Cost: nothing.* *If it fails:* a message under the form says what was refused; fix that field and press **Continue** again.
What you typed stays in the form.

### What it's for

Tick **A job** or **My own business** if you use the assistant for either as well. Your own life is always included. A
job asks what your employer is called; a business asks its name and, if you like, its projects, one on each line. Each
one becomes a side of your work, so bills, to-dos and people land on the right side. Leave both empty to go on without
either; you can add one later in Settings, under Your business. Reading work mail may need your employer's permission.

*Cost: nothing.*

### Your AI account

Pick your AI service by name, make a key on that service's own page and paste it here. The app checks it at once with a small
request. The models are chosen for you, and you can choose them yourself. Then answer whether the AI service may read your
private mail, notes and calendar. The assistant needs **Yes** to find what you promised; with **No** it reads only open
material until you change that in Settings.

**What it may spend** is on the same screen: the amount above which the assistant asks you first (it starts at $0.10) and
where it stops for the day (it starts at $2.00). You can change both here or later in Settings.

**Continue** saves the account, checks it for each kind of work, and stays on this screen for one last choice:
**Turn Reginald on**, with about what sorting a day of mail costs (reading what matters and working on it costs
more, up to your limit for the day). Press **Turn on**. This is your go for the
assistant's work: from here on it reads what you connect or hand in, and work estimated below your amount starts without
asking. **Continue** goes on only once it is on.

Your key stays on this computer, in a private folder only you can read. The settings refer to it and never hold it.

*Cost:* each check uses a little of the service, even when it fails, and the screen says so beside the result. None of your
own material is in it. Turning the assistant on costs nothing until it has something to read.
*If it fails:* the check says in plain words what went wrong. The usual causes are a key copied only in part, a key that has
been switched off, an account with no credit, or a service that is busy. Press **Check again** after you change something.

### Mail and calendar

The assistant reads your mail and calendar so you do not have to hand things in one by one. It only reads: it never sends,
moves or deletes anything.

The screen lists the services you can connect; **What it can access** says who made each one and what it can reach.

- **Press Connect <the service>.** If the service is not on this computer yet, the app installs it and turns it on, and
  restarts for a few seconds if it has to; the button's line says so first. The walkthrough comes back at this screen.
  **How to get it** shows its instructions when it can't be fetched for you.
- **If the screen shows Restart to finish connecting,** press it. The app never restarts without your press.
- **Then sign in.** The service's own page opens in its own window or tab; you sign in there and allow reading. This screen
  waits and goes on by itself.

After you sign in, the screen lists the accounts (your inbox and your main calendar). If you named a job or a business, it
asks **What is this account for?** for each; **I'll say later** leaves it open. Newsletters, sales and mailing lists are
set aside by default; **Change how mail is sorted** turns that off. New mail is read from then on. Mail
from before you signed in, your last 7 days too, waits until you choose how far back to read: each choice shows how many
messages it is and what they cost (when the price isn't known the app says so; it never counts it as free). After **Not
now** the choice stays in Settings, under Connections, and **From now on** reads nothing older. That read may start only once the app restarts; the screen says so, and that can
wait until setup is done. The app's daily and monthly limits are its own limits on what it starts, from its estimates;
they are not limits on what a service bills. **Connect another account** adds a second one. You can choose other folders
or calendars later in Settings, under Connections.

If your mail service is not in the list, choose **Use a mailbox with an app password instead**, or press **Add mail,
calendar or folder**. That adds a mail folder from any mail server or a calendar's private address.

*Cost:* reading the first window is AI work and costs something; the connection itself costs nothing.
*If it fails:*
- If the install is refused, the row shows the app's own words (a release that does not match its checksum, or one that
  cannot be reached). Try again, or press **How to get it** for the add-on's instructions.
- If the app says it cannot restart itself, or does not come back within a minute: in the installed app, choose **Quit** in
  its menu-bar or tray item, then open the app again. On a command-line install, stop the app in the terminal with Ctrl+C
  and run the same command again. The walkthrough opens at this screen.
- If signing in is refused, the screen says so; sign in again from there.

### First reading

A short wait while the assistant sorts your mail and calendar and sees who you write to. It usually takes a few minutes,
longer for a big mailbox, and setup moves on by itself when it is done. **Go on while it works** doesn't stop it. With no mail or
no AI account there is nothing to wait for, and this screen is passed by.

*Cost:* the sorting and reading you turned on, within your limits. If a limit is reached, the screen says when it carries on.

### People

Optional. If your mail is read, the assistant adds the people you write to; take out anyone who doesn't belong, and say how the others relate to
you and, if you named a job or a business, which side each belongs to. You can add someone by hand or paste a list. Skipping is fine: the assistant asks about names it doesn't recognize.

*Cost: nothing* to add people yourself.

### Backups

Choose a cloud drive the app found, or **Choose another folder…** for any folder in a cloud drive, on a USB drive or on a network drive. The app checks the
folder first: it must be there, outside the workspace, and writable. It then shows a backup key, once: save it in a password
manager, because without it the backups can't be opened. The first backup is made when you press **I've saved it**.

*Cost: nothing.* *If it fails:* the message says why the folder will not do. Choose another folder.

### Done

The last screen lists what was set up and what you skipped, each skipped item with a **Set up** button that takes you back
to it. Optional extras are in Settings.

Press **Go to Today**.

## Your first result

The assistant has been reading since you connected your mail, so there is nothing more to start. It files what it finds:
to-dos with owners and dates, questions, facts and notes, each with the words from your mail that justify it. Today shows what
needs you. Open **What Reginald did** in the side menu to look over the rest: what it did stands without your say, and you can
undo it or press **Correct** and say what to do differently. Nothing goes to another person until you approve the exact words.

**It asks instead of guessing.** When nothing says where something belongs, Today asks which side the sender is on, or who
they are first. Several questions stand in one row that opens them all. Your answer files what waits from them and what they
send next.

**If you left setup before pressing Turn on,** what came in waits on one line on Today once there is an AI account: **Start the
assistant**, with how many items there are and about what they would cost together. Nothing is spent until you press **Start**.

**What it costs:** a run estimated above the amount you set under *What it may spend* asks you first, and a run below it
starts on its own. A model whose price the app doesn't know is never counted as free: apart from a source's first window, a
run with no known price waits for your go every time, unless you say its account costs nothing more per run. The daily limit
stops the app starting new runs for the day.

You can also press **Hand something in** (or the `n` key) at any time to paste an email, minutes or a note.

## If you closed the walkthrough, or want to change something

- On Today, the **Setup** line shows how far you are and has **Continue setup**.
- While a step is left, **Help** has **Setup guide**, and **Settings**, under You, has **Run setup again (keeps what you have)**.
  Once setup is finished both are gone: nothing is left to set up.
- Everything the walkthrough sets is also in **Settings** (You, Your business, AI and spending, Connections, Backups and Add-ons) and in **People** and **Projects** in the side menu.

## If something does not work

- **The page does not open (command-line install):** copy the link `thimbleby` printed into your browser. It only works on this computer. The installed app opens in its own window; choose **Open Thimbleby** in its menu-bar or tray item.
- **On a command-line install, the terminal says the workspace folder is not empty:** `thimbleby init` makes a new folder; give it a path that does not
  exist yet.
- **Setup has a step that stays "Not set up yet":** open that screen. It says what is missing, and the step is done once the
  workspace shows it.
- **You want to start over:** from the command line, make a new workspace with `thimbleby init` in another folder. The old one is untouched.
- **The page says you're not signed in (a browser on a command-line install):** with the app running, `thimbleby open` opens it again, signed in.
- **You want everything gone:** on the command line, `thimbleby erase` lists exactly what a workspace holds (its records, history and backups) and deletes it after you confirm.
