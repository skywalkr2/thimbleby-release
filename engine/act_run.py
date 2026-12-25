"""Several acts carried out one after another on the person's one yes (design 6.12): the change they made to many mails,
or taking such a change back.

The yes, or the take-back, is recorded on every act first, each marked to be carried out in its turn (`Act.in_turn`).
This then works through them in the background, one at a time through the publisher, so nobody waits on a request that
may take minutes: the page follows how many are done. What is left is read from the acts themselves, so closing the
page changes nothing, and what the app didn't get to is carried out when it next runs (`carry_on` at start). An act is
never sent twice: only one still approved is sent, and one cut short is asked about first, like any other."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any

from engine import route_words
from engine.publisher import Publisher
from engine.storage import StoreError

log = logging.getLogger(__name__)


def waiting(data: dict[str, Any]) -> bool:
    """Whether an act's turn is still to come or going on: approved and not sent, on its way, or sent and asked back.
    One whose service gave no clear answer has had its turn (`unclear`): it waits for the service, not for the line."""
    if not data.get("in_turn"):
        return False
    return data["status"] in ("approved", "sending") or (
        data["status"] == "sent" and bool(data.get("undo_requested_at"))
    )


def unclear(data: dict[str, Any]) -> bool:
    """Whether nobody knows if an act that had its turn went out, or, for one asked back, came back: its service gave no
    clear answer. It is never counted with those that didn't go."""
    if data["status"] == "sent":
        return not data.get("undo_requested_at") and bool((data.get("undo_failure") or {}).get("unclear"))
    return data["status"] in ("sending", "uncertain") and not waiting(data)


def reason_of(data: dict[str, Any]) -> str | None:
    """Why an act isn't where the person asked for it to be, in the words kept on it."""
    if data["status"] == "sent":
        kept = data.get("undo_failure")
    elif data["status"] in ("failed", "approved"):
        kept = data.get("failure")
    else:
        return data.get("uncertain_reason")
    return kept["reason"] if kept else None


class ActRun:
    """Works through the acts waiting for their turn. `told` is called after each one, so the open screens follow."""

    def __init__(self, store: Any, cfg: Any, *, now: Callable[[], datetime], told: Callable[[], None]):
        self.store, self.cfg, self.now, self.told = store, cfg, now, told
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._again = False
        self.thread: threading.Thread | None = None

    def carry_on(self) -> None:
        """Start working through what waits, unless it is being worked through already."""
        with self._lock:
            self._again = True
            if self._stop.is_set() or self.thread is not None:
                return
            self.thread = threading.Thread(target=self._work, name="cockpit-act-run", daemon=True)
            self.thread.start()

    def stop(self) -> None:
        """Start no other act. The one going on finishes; the rest wait on their records for the next start."""
        self._stop.set()

    def go_on(self) -> None:
        """Take the work up again after a `stop` the app outlived."""
        self._stop.clear()
        self.carry_on()

    def wait(self, seconds: float) -> None:
        """Wait at most this long for the work to be finished."""
        thread = self.thread
        if thread is not None:
            thread.join(seconds)

    def _left(self) -> list[Any]:
        found = [a for a in self.store.read().find("act", {"in_turn": True}) if waiting(a.data)]
        return sorted((a for a in found if a.data["status"] != "sending"), key=lambda a: int(a.id.rpartition("-")[2]))

    def _work(self) -> None:
        while True:
            with self._lock:
                if self._stop.is_set() or not self._again:
                    self.thread = None
                    return
                self._again = False
            try:
                publisher = Publisher(self.store, self.cfg, now=self.now)
                with publisher.together():
                    for one in self._left():
                        if self._stop.is_set():
                            break
                        self._one(publisher, one.id)
                        self.told()
            except Exception:
                log.exception("Couldn't work through the acts waiting for their turn")

    def _one(self, publisher: Publisher, act_id: str) -> None:
        """One act's turn. One that can't be carried out says why on its record and leaves the line, so it is never
        tried again by itself, and the others go on: whatever stopped it, a refusal or a fault nobody foresaw. One
        whose service gave no clear answer leaves the line too, and is asked about like any other: it is sent when the
        service says so, and otherwise stays with the reason, for the person to send again."""
        found = self.store.read().get("act", act_id)
        if found is None or found.data["status"] == "sending" or not waiting(found.data):
            return  # taken back, or carried out another way, since the list was read
        back = found.data["status"] == "sent"
        why, unsure = None, False
        try:
            came = (publisher.undo if back else publisher.send)(act_id)
            if came.status == "sending":
                why = route_words.said("routes.act_turn_no_answer")
        except StoreError as err:
            why = str(err)
        except Exception:
            log.exception("An act couldn't have its turn: %s", act_id)
            unsure = back
            why = route_words.said("routes.act_turn_back_failed" if back else "routes.act_turn_failed")
        now = self.store.read().get("act", act_id)
        if now is not None and now.data["status"] == "sending":
            why = route_words.said("routes.act_turn_no_answer")
        if why is not None:
            publisher.pass_over(act_id, why, unclear=unsure)
