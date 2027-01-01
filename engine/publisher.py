"""The publisher: the only code that calls a channel (design 6.12).

An act goes out only when the person approved it and what the approval covered is the same now. `send` refuses an act
that isn't approved, recomputes the fingerprint (a difference makes the act stale and stops), runs the name check on
every part, and then, in one transaction, moves the act to `sending` with a fresh attempt key. Only after that is the
channel called, with that key, and a context built for the act's own account (the plugin's declared hosts, and the
account's token and scopes; a channel written without a context parameter is called without it). A clear answer makes
the act `sent` (with the service's id) or `failed` (with the reason the channel gave, classified by the channel). A
timeout, a lost connection or a closed lid leaves it `sending`. A channel that began the act and could not finish it
says so (`ChannelUnknown` with how far it got): the act is `uncertain` at once with that kept, never `failed`. What a
channel reports having done is kept on the act and handed back to it on a later attempt and on undo.

`resume` asks the channel what happened to every act left `sending`: sent becomes `sent`; the service has nothing
for the key, so the act is `approved` again and is never sent by itself; a channel that can't say, or isn't there,
makes it `uncertain`. It runs at start and before any send, so nothing is sent twice. An `auth` failure never
retries: the act is `failed` and waits for the person. Every change of state is an op through the applier, so each is
in the ledger; nothing here writes a record any other way.

`undo` takes a sent act back where its channel can (a mailbox act, an event it created), only after the person asked
(`act.undo`), by calling the channel once and recording `undone`, or the reason it could not, with the act left sent.
"""

from __future__ import annotations

import contextlib
import json
import logging
import secrets
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError

from engine import act_codes, act_sides, acts, channels_mailbox, outward, reply_sent
from engine.applier import apply_for_publisher
from engine.channels import ChannelFailed, ChannelNotSent, ChannelSent, ChannelUndone, ChannelUnknown, call_channel
from engine.config import Config
from engine.storage import Store, StoreError

log = logging.getLogger(__name__)


def log_place(*args: Any, **kwargs: Any) -> None:
    """Where a channel's call failed (its type and frames, never its message), through the app's log."""
    from engine.app_log import log_place as write

    write(*args, **kwargs)


# Acts being carried out right now in this process, by workspace database. A send claims its act before the first
# state change and releases it when the call ends (however it ends), so a later send never settles, reopens or repeats
# an act whose delivery is still going on. After a restart nothing is claimed, so what an earlier run left is asked
# about the service as before.
_LIVE: dict[str, set[str]] = {}
_LIVE_LOCK = threading.Lock()


@dataclass(frozen=True)
class SendResult:
    """What `Publisher.send` did: the act's state afterwards (`sent`, `failed`, `stale`, `sending` when the answer
    hasn't come, or whatever `resume` found) and, for a failure, the channel's reason."""

    id: str
    status: str
    reason: str | None = None
    #: For one taken back: its service gave no clear answer, so it may or may not have come back.
    unclear: bool = False


def _plain(did: Any) -> dict[str, Any] | None:
    """What a channel reported doing, as plain values the act can keep; None when it reported nothing usable."""
    if did is None:
        return None
    try:
        return json.loads(json.dumps(dict(did)))
    except (TypeError, ValueError):
        return None


def _sent(act_id: str, key: str, answer: ChannelSent, at: str) -> dict[str, Any]:
    return {"id": act_id, "attempt_key": key, "service_id": answer.service_id, "at": at, "did": _plain(answer.did)}


class Publisher:
    """Sends approved acts through their channels, and settles what an earlier attempt left open. `now` and `new_key`
    are passed in (the clock and the attempt-key source) so tests never wait and never depend on randomness."""

    def __init__(
        self,
        store: Store,
        cfg: Config,
        *,
        now: Callable[[], datetime] | None = None,
        new_key: Callable[[], str] | None = None,
    ):
        self.store, self.cfg = store, cfg
        self.now = now or (lambda: datetime.now(UTC))
        self.new_key = new_key or (lambda: secrets.token_hex(16))
        #: The contexts kept from one act to the next while several go out (`together`), by channel and account.
        self._kept: dict[tuple[str, str | None], Any] | None = None

    @contextlib.contextmanager
    def _claim(self, act_id: str) -> Iterator[bool]:
        """Mark one act as going out for the length of the block; False (and no mark) when it already is."""
        mine = str(self.store.path)
        with _LIVE_LOCK:
            live = _LIVE.setdefault(mine, set())
            got = act_id not in live
            if got:
                live.add(act_id)
        try:
            yield got
        finally:
            if got:
                with _LIVE_LOCK:
                    _LIVE[mine].discard(act_id)

    # ---- the ops, each its own changeset in the ledger ---------------------------------------------------------------

    def _op(self, op: dict[str, Any], summary: str) -> None:
        apply_for_publisher(self.store, self.cfg, op, summary)

    def _status(self, act_id: str) -> str:
        found = self.store.read().get("act", act_id)
        return found.data["status"] if found is not None else "gone"

    def _stale(self, act_id: str, why: list[str]) -> None:
        self._op({"op": "act.stale", "id": act_id, "why": why}, "A yes no longer covers what goes out")

    @contextlib.contextmanager
    def _context(self, channel: Any, account: str | None) -> Iterator[Any]:
        """The context for one call to a channel: built for the act's own account, and its web client closed after, or
        kept for the next act on that account while several are carried out (`together`)."""
        if self._kept is not None:
            key = (channel.name, account)
            if key not in self._kept:
                self._kept[key] = self.store.plugins.channel_context(channel.name, account, self.store.path.parent)
            yield self._kept[key]
            return
        context = self.store.plugins.channel_context(channel.name, account, self.store.path.parent)
        try:
            yield context
        finally:
            if context.web is not None:
                context.web.close()

    @contextlib.contextmanager
    def together(self) -> Iterator[None]:
        """Carry out several acts, one after another on this thread, over one connection per account: each account's
        context, and a plain mailbox's signed-in connection, is kept until the block ends."""
        self._kept = {}
        try:
            with channels_mailbox.kept_open():
                yield
        finally:
            kept, self._kept = self._kept, None
            for context in kept.values():
                if context.web is not None:
                    context.web.close()

    def pass_over(self, act_id: str, reason: str, *, unclear: bool = False) -> None:
        """An act whose turn came couldn't be carried out: say why on it and take it out of the line. `unclear` says
        that one asked back may have come back all the same. One another click carried out, or took back, meanwhile is
        left as it is."""
        with contextlib.suppress(StoreError):
            self._op(
                {
                    "op": "act.passed_over",
                    "id": act_id,
                    "reason": reason,
                    "unclear": unclear,
                    "at": self.now().isoformat(),
                },
                "An act couldn't be carried out",
            )

    # ---- sending -----------------------------------------------------------------------------------------------------

    def send(self, act_id: str) -> SendResult:
        """Carry out one approved act. Raises StoreError for an act that isn't approved, or whose content still names
        the assistant or is limited away from a recipient; the act is left as it was."""
        self._settle_attempts()
        with self._claim(act_id) as got:
            if not got:
                raise StoreError("this act is already going out")
            return self._send_claimed(act_id)

    def _send_claimed(self, act_id: str) -> SendResult:
        view = self.store.read()
        found = view.get("act", act_id)
        if found is None:
            raise StoreError(f"act {act_id} doesn't exist", code="missing_record")
        data = found.data
        if data["status"] != "approved" or data["approved"] is None:
            raise StoreError(f"this act can't be sent: it is {data['status']}, not approved", code="act_cant_go_out")
        channel = acts.channel_of(self.store.plugins, data["channel"])
        if channel is None:
            raise StoreError(f"there is no channel {data['channel']} to send it with")
        if channel.manual or channel.send is None:
            raise StoreError("this one is carried out by you: copy it, then say it was sent")
        covered = data["approved"]
        now_print, now_parts = acts.current_fingerprint(view, self.store.plugins, data)
        if now_print != covered["fingerprint"]:
            self._stale(act_id, acts.what_changed(covered["covers"], now_parts))
            return SendResult(act_id, "stale")
        # A password or a code the person didn't tick, stored since their yes, asks for a new one.
        if act_codes.unseen(self.store, self.cfg, data):
            self._stale(act_id, [act_codes.CHANGED])
            return SendResult(act_id, "stale")
        # The sides the act uses are checked again before anything is called: each added side must still be allowed.
        if (why := act_sides.problem(view, self.cfg, data, now_parts)) is not None:
            raise StoreError(why)
        # What goes out is fixed here, right after the yes was checked, and nothing resolves a recipient again: a change
        # landing before the claim fails `act.sending`'s own check of the fingerprint, and one landing after it never
        # reaches the channel.
        outgoing = acts.outgoing(view, act_id, data)
        if (why := acts.acting_problem(self.cfg, self.store.plugins, data)) is not None:
            raise StoreError(why)
        if (why := acts.saved_content_problem(self.store.plugins, data)) is not None:
            raise StoreError(why)
        outward.check_outgoing(view, self.cfg, acts.part_labels(view, self.cfg, data), acts.recipient_names(view, data))
        from engine.names import People

        people = People(self.store, self.cfg)
        why = acts.audience_problem(view, people, data["sources"], acts.act_recipients(view, data))
        # A limit found since the yes is one the person has not passed.
        if (why := why or acts.limit_unseen(view, people, data)) is not None:
            raise StoreError(why)
        key = self.new_key()
        self._op(
            {
                "op": "act.sending",
                "id": act_id,
                "attempt_key": key,
                "fingerprint": now_print,
                "at": self.now().isoformat(),
            },
            "An act is being sent",
        )

        try:
            with self._context(channel, data.get("account")) as context:
                answer = call_channel(channel.send, (outgoing, key), context)
        except Exception as err:  # a timeout or a lost connection: the act stays `sending` until the service is asked
            log_place(log, f"the channel {channel.name} gave no answer for act {act_id}", err)
            return SendResult(act_id, "sending")
        return self._answered(act_id, key, answer)

    def _answered(self, act_id: str, key: str, answer: Any) -> SendResult:
        at = self.now().isoformat()
        if isinstance(answer, ChannelSent):
            self._op(
                {"op": "act.sent", **_sent(act_id, key, answer, at)},
                "An act went out",
            )
            reply_sent.went_out(self.store, self.cfg, act_id)
            return SendResult(act_id, "sent")
        if isinstance(answer, ChannelUnknown) and (answer.reason or answer.did):
            # Begun and not finished: said at once, with how far it got, rather than asked about as a lost answer.
            self._op(
                {
                    "op": "act.uncertain",
                    "id": act_id,
                    "why": "part_done",
                    "at": at,
                    "reason": answer.reason,
                    "did": _plain(answer.did),
                },
                "An act was begun and not finished",
            )
            return SendResult(act_id, "uncertain", answer.reason)
        if isinstance(answer, ChannelFailed):
            self._op(
                {
                    "op": "act.failed",
                    "id": act_id,
                    "attempt_key": key,
                    "kind": answer.kind,
                    "reason": answer.reason,
                    "at": at,
                },
                "An act did not go out",
            )
            return SendResult(act_id, "failed", answer.reason)
        return SendResult(act_id, "sending")  # no clear answer: it stays `sending`, and the service is asked next

    # ---- taking back -------------------------------------------------------------------------------------------------

    def undo(self, act_id: str) -> SendResult:
        """Take back a sent act the person asked to take back: the channel is called once. `undone` when it did; when it
        could not (a refusal, or no clear answer), the act stays sent and says why. Raises StoreError for an act the
        person hasn't asked to take back, or whose channel can't."""
        view = self.store.read()
        found = view.get("act", act_id)
        if found is None:
            raise StoreError(f"act {act_id} doesn't exist", code="missing_record")
        data = found.data
        if data["status"] != "sent" or not data.get("undo_requested_at"):
            raise StoreError(
                f"this act can't be taken back: it is {data['status']}, and taking it back wasn't asked for",
                code="act_cant_be_taken_back",
            )
        channel = acts.channel_of(self.store.plugins, data["channel"])
        if channel is None or channel.undo is None:
            raise StoreError("the channel that carried it out can't take it back")
        outgoing = acts.outgoing(view, act_id, data)
        at = self.now().isoformat()
        try:
            with self._context(channel, data.get("account")) as context:
                answer = call_channel(channel.undo, (outgoing, data["service_id"]), context)
        except Exception as err:  # no clear answer: the act stays sent and the person looks in the service
            log_place(log, f"the channel {channel.name} gave no answer to undoing act {act_id}", err)
            answer = None
        if isinstance(answer, ChannelUndone):
            self._op({"op": "act.undone", "id": act_id, "at": at}, "A sent act was taken back")
            return SendResult(act_id, "undone")
        unclear = not isinstance(answer, ChannelFailed)
        failure = (
            answer
            if isinstance(answer, ChannelFailed)
            else ChannelFailed("outage", self.cfg.language.messages.undo_no_answer)
        )
        self._op(
            {
                "op": "act.undo_failed",
                "id": act_id,
                "kind": failure.kind,
                "reason": failure.reason,
                "unclear": unclear,
                "at": at,
            },
            "A sent act could not be taken back",
        )
        return SendResult(act_id, "failed", failure.reason, unclear=unclear)

    # ---- settling what an earlier attempt left open ------------------------------------------------------------------

    def _settle_attempts(self) -> list[SendResult]:
        """Ask the channel about every act left `sending` by an earlier attempt, so what it did is known before a send.
        An act this process is sending right now is left alone."""
        settled = []
        for f in self.store.read().find("act", {"status": "sending"}):
            with self._claim(f.id) as got:  # an act whose delivery is still going on isn't settled
                if got and (result := self._settle(f.id, f.data)) is not None:
                    settled.append(result)
        return settled

    def resume(self) -> list[SendResult]:
        """Ask each channel what happened to every act left `sending`, and mark an approved act stale when what its
        yes covered changed (a restart that re-resolved an address, a template updated since). Called at start. An act
        is never sent again here."""
        return [*self._settle_attempts(), *self.stale_check()]

    def stale_check(self) -> list[SendResult]:
        """Mark every approved act stale whose yes no longer covers it (an address that moved, a template updated).
        Read before an act is shown, so the screen never offers a yes that was given on something else."""
        marked: list[SendResult] = []
        for found in self.store.read().find("act", {"status": "approved"}):
            if found.data["approved"] is None:
                continue
            view = self.store.read()
            now_print, now_parts = acts.current_fingerprint(view, self.store.plugins, found.data)
            changed = None
            if now_print != found.data["approved"]["fingerprint"]:
                changed = acts.what_changed(found.data["approved"]["covers"], now_parts)
            elif act_codes.unseen(self.store, self.cfg, found.data):
                changed = [act_codes.CHANGED]
            if changed is not None:
                try:
                    self._stale(found.id, changed)
                except StoreError:
                    # Another read (or a send) changed the act first: when it is no longer approved there is nothing
                    # left to mark, and a read never fails over it. Any other refusal is raised.
                    if self._status(found.id) == "approved":
                        raise
                    continue
                marked.append(SendResult(found.id, "stale"))
        return marked

    def settle_open(
        self, waiting: dict[str, tuple[int, datetime]], *, after_seconds: int, tries: int
    ) -> list[SendResult]:
        """One pass over the acts left `sending` with no answer: each is asked about once its wait is over, and never
        sent again. What the channel says settles it (sent, or never went out and reopened); no answer waits twice as
        long as the last wait, and after `tries` asks with none the act becomes `uncertain`. `waiting` is kept by the
        caller from pass to pass: how many times each act was asked and when it is next asked. An act first seen here
        is asked after `after_seconds`, so a delivery still going on is not asked about early."""
        now = self.now()
        done: list[SendResult] = []
        open_ids = set()
        for f in self.store.read().find("act", {"status": "sending"}):
            open_ids.add(f.id)
            asked, due = waiting.get(f.id, (0, now + timedelta(seconds=after_seconds)))
            waiting.setdefault(f.id, (asked, due))
            if now < due:
                continue
            with self._claim(f.id) as got:  # an act whose delivery is still going on isn't asked about
                if not got:
                    continue
                result = self._settle(f.id, f.data, final=asked + 1 >= tries)
            if result is None:
                waiting[f.id] = (asked + 1, now + timedelta(seconds=after_seconds * 2 ** (asked + 1)))
            else:
                done.append(result)
                waiting.pop(f.id, None)
        for gone in set(waiting) - open_ids:
            del waiting[gone]
        return done

    def _settle(self, act_id: str, data: dict[str, Any], *, final: bool = True) -> SendResult | None:
        """What the channel says happened to an act left `sending`. With no answer it becomes `uncertain` when `final`,
        and otherwise nothing is changed and None is returned, so it can be asked again."""
        key = data["attempt_key"]
        at = self.now().isoformat()
        channel = acts.channel_of(self.store.plugins, data["channel"])
        if channel is None or channel.status is None:
            why = "no_channel" if channel is None else "no_status"
            self._op({"op": "act.uncertain", "id": act_id, "why": why, "at": at}, "An act may or may not have gone out")
            return SendResult(act_id, "uncertain")
        try:
            with self._context(channel, data.get("account")) as context:
                answer = call_channel(channel.status, (key,), context)
        except Exception as err:
            log_place(log, f"the channel {channel.name} couldn't say what happened to act {act_id}", err)
            answer = None
        if isinstance(answer, ChannelSent):
            try:
                self._op({"op": "act.sent", **_sent(act_id, key, answer, at)}, "An act went out")
                reply_sent.went_out(self.store, self.cfg, act_id)
                return SendResult(act_id, "sent")
            except ValidationError as err:  # an answer that can't be read is no answer, and holds up no other act
                log_place(log, f"the channel {channel.name} answered act {act_id} with what can't be read", err)
                answer = None
        if not final and not isinstance(answer, ChannelNotSent):
            return None
        if isinstance(answer, ChannelNotSent):
            self._op({"op": "act.reopen", "id": act_id, "attempt_key": key, "at": at}, "An act never went out")
            return SendResult(act_id, "approved")
        self._op(
            {"op": "act.uncertain", "id": act_id, "why": "lost_answer", "at": at}, "An act may or may not have gone out"
        )
        return SendResult(act_id, "uncertain")
