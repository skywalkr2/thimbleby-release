"""The one switch for made-up things: the sandbox command (a source checkout's only) and the stand-in AI account
(adapter `stub`).

Off by default, so a source checkout (development, tests, the sandbox) has both. The installed app's entry turns it on
before anything runs; from then on the command list has no sandbox command, and the provider layer never runs work
on the stand-in, whatever a settings file names: the person is told to add an AI account instead."""

_hidden = False


def hide_made_up(on: bool = True) -> None:
    """Turn the switch on (or off again, for tests)."""
    global _hidden
    _hidden = on


def made_up_hidden() -> bool:
    """True when the sandbox command and the stand-in AI account are not available."""
    return _hidden
