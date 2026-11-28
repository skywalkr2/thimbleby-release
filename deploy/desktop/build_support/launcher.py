"""The frozen app's entry. Opened with nothing typed (a double click, the Start menu, the Applications folder), it
starts the person's workspace in the app-data folder behind the tray or menu-bar item (`engine/desktop.py`). Started at
sign-in (`--at-login`) it opens quietly. `--find-program` is the same entry's program lookup, and it exits before a
workspace starts. Given other arguments (a command run from a terminal), it is the `thimbleby` command."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    args = sys.argv[1:]
    if not args or args == ["--at-login"] or args[:1] == ["--find-program"]:
        from engine.desktop import main
    else:
        from engine.cli import main

    raise SystemExit(main())
