# Installing Thimbleby

Thimbleby runs on your own computer (Windows, macOS or Linux). The installed app opens in its own window; the command-line
version opens in your browser. Neither needs Node or a copy of the source code: one package file holds the app and its
screens.

## Before you install

- **A computer it runs on:** a Mac with an Apple chip and macOS 15 or later, or Windows. The table below says which
  download is yours.
- **On Windows, the Microsoft Edge WebView2 Runtime**, which draws the window. Windows 11 has it, and so do most Windows
  10 computers. If yours doesn't, the setup says so and opens the page to install it from:
  <https://developer.microsoft.com/microsoft-edge/webview2/>.
- **An AI account of your own.** Thimbleby comes with none, and nothing is read for you until one works. Any one of these
  will do:
  - a key for an AI service, paid by what you use (the setup steps show where to make the account, add credit and make the key);
  - an AI program on your computer that you are already signed in to;
  - **no key, and nothing to pay:** a free key from a service with a free tier (up to a limit each day, and the service may
    keep what you send and learn from it), or a free program that runs the AI on your computer (nothing leaves it; it is
    slower, minutes for a long message, and makes more mistakes). Setup offers both under **No key yet?**.
- **Your mail and calendar, if you want them read.** You can skip them and hand things in by pasting instead.
- **What this alpha doesn't do yet** is one list, in the notes on the download page and in the app under Help. Read it first.

## The installers

Each version's two installers, for a Mac with an Apple chip and for Windows, are downloads on its release, on the repository's Releases page. A build started by
hand from that repository's Actions tab keeps them with the run instead. They are unsigned, so the system asks you to
confirm the first open:

- **Mac:** opening it says Apple could not verify it. Open **System Settings › Privacy & Security**, scroll to the line
  about Thimbleby, and click **Open Anyway**, then **Open**. You do this once.
- **Windows:** the setup says "Windows protected your PC". Click **More info**, then **Run anyway**. You do this once.

| Download | For |
| --- | --- |
| `Thimbleby-<version>-macos-arm64.dmg` | a Mac with an Apple chip, macOS 15 or later |
| `Thimbleby-<version>-windows-x64-setup.exe` | Windows, installed for you alone, with no administrator password |

If your Mac has an Intel chip, this alpha has no installer for it: use Thimbleby on a Mac with an Apple chip or on
a Windows computer. To see which chip a Mac has, open the Apple menu › **About This Mac**: a line **Chip** naming Apple
M1 or later is an Apple chip; a line **Processor** naming Intel is an Intel chip.

Each comes with a file of its checksum: on the release it is `SHA256SUMS-Thimbleby-<version>-macos-arm64-unsigned.txt` or
`SHA256SUMS-Thimbleby-<version>-windows-x64-unsigned.txt`, and in a download from the Actions tab it is `SHA256SUMS.txt`. Open the app: it opens in its own window (no browser), with a menu-bar or tray item to open,
restart and quit it. Closing the window leaves it running; the first time it makes your workspace in the system's app-data folder. No Python, uv or
terminal is needed. To remove it, delete the app (Mac) or use Windows' app list, which quits it first if it is open; your workspace stays in the app-data folder
(`~/Library/Application Support/thimbleby` or `%LOCALAPPDATA%\thimbleby`) until you delete it inside the app. How they are
built is in `deploy/desktop/README.md`. The steps below are for the command-line install.

## What you need

- **uv**, the Python package tool. Install it from its documentation; it fetches the right Python for you.
- **A computer with a case-insensitive disk (macOS, Windows) is fine for the source too:** the repository holds no two
  file names that differ only in capitals, so a checkout never has one file overwrite another there. Keep it that way
  when adding files.
- **The package file**, `thimbleby-<version>-py3-none-any.whl`, the `constraints.txt` from the same release (the exact
  library versions the release was tested with), and the install script for your computer: `install.sh` (macOS, Linux) or
  `install.ps1` (Windows). Save them in one folder; the script finds `constraints.txt` beside the package file.

## Install or update

In a terminal, in the folder where you saved the files:

```sh
sh install.sh thimbleby-<version>-py3-none-any.whl                                  # macOS, Linux
powershell -ExecutionPolicy Bypass -File install.ps1 thimbleby-<version>-py3-none-any.whl   # Windows
```

Updating is the same command with the newer file. Your workspaces are separate folders. An update first copies the
records of the workspace you used last (close the app first; it refuses while the app is open), installs, and opens the
workspace once with the new version. If any of that fails, it puts the version you had back and the copy of your records,
and says so. It looks first that it can: when the kept package of the version you have, or its constraints file, is gone, it changes
nothing and says which files to download. A plain install touches no workspace.

## Claude Code: the tested versions

If you use Claude Code as your AI account, Thimbleby was tested with versions **2.1.326 to 2.1.332** (the range is in
`catalog/ai-endpoints.yaml`). An older program still works but can be several times slower: 2.1.285 answered a meeting
note about five times slower than 2.1.326. When setup's check or an account's Test finds an older version, it says so,
for example "Claude Code 2.1.285 is older than the tested 2.1.326: update it with brew upgrade --cask claude-code, or
claude update for a native install."

- **Homebrew** (most Mac users) follows the `stable` channel, which was 2.1.326 when this was written. Update with
  `brew upgrade --cask claude-code`.
- **The native installer** follows the `latest` channel, which was 2.1.332. Update with `claude update`.
- A newer version than the range is not flagged; it is only untested.

## Start your own workspace

```sh
thimbleby
```

The first time, this makes your workspace in a `Thimbleby` folder in your home folder (a workspace an earlier version made in a `Cockpit` folder is kept in use) and
opens it; after that it reopens the workspace you used last. If your browser loses its sign-in while the app runs, `thimbleby open`
opens it signed in again; a browser stays signed in for `server.cookie_max_age_days` (30) days. `thimbleby erase` lists exactly what
a workspace holds and deletes the workspace, its history and its backups after you confirm. For a workspace elsewhere: `thimbleby init <folder>`, then `thimbleby serve -w <folder>`.

The workspace starts empty, and nothing in it needs a file edited. The first screen is the setup walkthrough: your name,
what you will use it for (your own life, a job, a business), your AI account (with a check, and **Turn on**, which is when
the AI may start reading), your mail and calendar, the people in your life and a backup folder (six steps in all, with a short
wait for the first reading after your mail), then Done. Each step can be skipped and done later from Settings. Keep workspaces in your home folder, not in a temporary folder.
[`getting-started.md`](getting-started.md) follows the same path step by step, with what each step costs.

## What leaves your computer

- **The AI service you chose** gets the text the assistant reads for each job: the item, what goes with it and your rules. It goes to the address you set for that account.
- **Mail and calendar:** you sign in on that service's own page, and the app then reads from that service only. It reaches only the hosts it was given.
- **The version check** fetches the list of releases from the configured address with an ordinary request. The request carries no workspace data and not even your version number; your version is compared with the list on your computer.
- **The add-on list** is fetched the same way, from the configured address, with no workspace data.
- **What you set up or send yourself** goes where you set it: a notification to the target you named, and a problem report to the address it names, which you see in full before you press Send.

Everything you keep is in your workspace folder on this computer.

## Update

- **A package install:** run the install step above again with the newer package file and its `constraints.txt`.
- **A source checkout:** run `thimbleby update` (with `uv run` in front when you run from the checkout; add `-w` for a
  workspace other than the one you used last). It copies the workspace's records first, pulls the newest version, brings
  the Python environment up to date from the lock without removing add-ons you installed from the screen, installs the
  web tools and rebuilds the screens, then opens the workspace once, printing each step. It stops at the first step that
  fails and names it with its exit code, goes back to the version you had and puts the copy back, and it refuses when you
  have changes of your own in the checkout or the app is open. It ends with the old and new
  version, or "Already up to date", and tells you that a running app shows **Restart now**. If Node isn't installed it
  skips the web steps and says the screens weren't rebuilt. On a package install it prints the install step instead.

## Add an add-on from its file

When an add-on's publisher gives you a package file (a `.whl`) instead of a listing with an Install button, run:

```
thimbleby install <the file>
```

From a source copy, use `uv run thimbleby install <the file>` in its folder. It installs the same way as the Add-ons
screen's Install button: only add-ons of pure Python whose needs the app already has. `thimbleby update` keeps it. Then
turn it on in the app (Add-ons, or the walkthrough's Mail and calendar step); it starts after a restart.

## Restore from a backup

Backups are dated folders in the backup folder you chose. **To go back to one in the app:** Settings, Backups, then
**Restore this copy** on the copy you want (a copy that is encrypted asks for its key). The app checks the copy and
stages it; nothing changes until you choose **Restart now**. At the next start the workspace as it is now is set aside in
`.thimbleby/before-restore/<time>/` (nothing is deleted; the last few of these are kept) and the copy takes its place. A
settings file in the copy that this version can't use is kept beside the others as `<file>.yaml.set-aside`, its settings
start at their defaults, and the app says so.

**To make a new workspace from one instead,** on the command line:

```sh
thimbleby restore --backup ~/Backups/cockpit-20261009-140000 ~/cockpit-restored
thimbleby serve -w ~/cockpit-restored
```

Add `--files-only` to only open an encrypted backup's files into the folder, without making a workspace of them.

The command checks the backup's database first, then copies it, with the settings, sources, files and texts the backup
holds, into the new folder. It refuses a folder that already has files and never changes the backup or the workspace
you are running. The restored workspace is free to open on this computer even if the backup was made while another
computer had it open. It carries the id of the workspace that made the backup, so the first time it opens it asks whether
it was moved or copied (Today says so) and makes no backup until you answer: Moved keeps the backup history, Copy starts
its own and never touches the original's copies. A backup holds the workspace's own add-ons and prompts but not your
sign-ins, so enter those again. From an unlocked copy another workspace made, add-ons are left out; add them again in
Settings, Add-ons.

**On a new or reinstalled computer, without the command line:** choose the same backup folder in setup (or Settings,
Backups). The copies another workspace made there are listed as **Copies made by another copy of the app**, each with **Restore this
copy** (an encrypted one asks for its key); the restore is staged and finishes when you choose Restart now.

## Uninstall

```sh
uv tool uninstall thimbleby
```

Your workspace folders stay where they are.
