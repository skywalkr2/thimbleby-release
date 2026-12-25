"""Removing a folder with everything in it, the same on every system.

Some systems refuse to delete a file that is marked read-only, and a workspace's own history is full of them (git marks
what it stores read-only), so a plain removal would leave most of a copy behind. Every removal of a folder goes through
`remove`, which takes the mark off what is refused and tries it again."""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable
from pathlib import Path

Failed = Callable[[Callable[..., object], str, BaseException], object]


def remove(path: Path | str, *, ignore_errors: bool = False, onexc: Failed | None = None) -> None:
    """Remove a folder. What can't be removed is raised, left without a word (`ignore_errors`), or told to `onexc`, as
    `shutil.rmtree` does."""

    def refused(function: Callable[..., object], name: str, error: BaseException) -> None:
        if isinstance(error, PermissionError) and function in (os.unlink, os.rmdir) and not os.path.islink(name):
            try:
                os.chmod(name, stat.S_IWRITE | stat.S_IREAD | (stat.S_IEXEC if os.path.isdir(name) else 0))
                function(name)
                return
            except OSError as again:
                error = again
        if onexc is not None:
            onexc(function, name, error)
        elif not ignore_errors:
            raise error

    shutil.rmtree(path, onexc=refused)
