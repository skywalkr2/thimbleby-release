"""The frozen app's entry. Opened with nothing typed (a double click, the Start menu, the Applications folder), it
starts the person's workspace in the app-data folder behind the tray or menu-bar item (`engine/desktop.py`). Started at
sign-in (`--at-login`) it opens quietly. `--find-program` is the same entry's program lookup, and it exits before a
workspace starts; `--quit` asks the copy that is running to quit, for Setup and the uninstaller. Given other arguments
(a command run from a terminal), it is the `thimbleby` command. Either way the sandbox command and the stand-in
assistant are switched off (`engine/made_up.py`)."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from engine.made_up import hide_made_up

    hide_made_up()  # the installed app has no sandbox command and never runs work on the stand-in assistant
    args = sys.argv[1:]
    if not args or args == ["--at-login"] or args == ["--quit"] or args[:1] == ["--find-program"]:
        from engine.desktop import main
    else:
        from engine.cli import main

    raise SystemExit(main())
