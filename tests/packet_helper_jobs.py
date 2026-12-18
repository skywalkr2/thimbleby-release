"""Small jobs for the helper pool's tests: each runs in a helper process and says something about it."""

from __future__ import annotations

import os
import threading


def who(state, *args):
    """The helper's process, how many times it dropped its settings, and the stamp it holds."""
    return os.getpid(), state.reloads, state.stamp


def die(state, *args):
    os._exit(3)


def hang(state, *args):
    threading.Event().wait()


def fail(state, *args):
    raise ValueError("this job fails")


def refuse(state, *args):
    from engine.packet import PacketRefused

    raise PacketRefused("not for this one")


def build_and_report(state, request_id, today, sent=None, off=None):
    """The packet job as the pool runs it, then what the helper's own copy of the add-on `p05` is: on (True) or off."""
    from engine.packet import PacketRefused
    from engine.packet_helpers import build_job

    try:
        outcome = ("built", build_job(state, request_id, today, sent, off) is not None)
    except PacketRefused as err:
        outcome = ("refused", str(err))
    except Exception as err:  # a packet of an add-on that is off is not built at all
        outcome = ("raised", type(err).__name__)
    return outcome, state.parts()[1].plugins.active("p05")
