"""Which requests What changed lists as rows, and its menu count: results and what needs the person, never work in
progress, never an attempt a later one retired, never the assistant's own jobs. One place (`hidden`), so the page and
the counts agree (design 7.3)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from engine.titles import title_for

#: Task kinds of a scheduled job whose result is something the person reads, so it stays a row.
_RESULT_TASKS = frozenset({"follow-on", "guess-fit", "notes", "tidy-facts"})


def in_progress(request: dict[str, Any]) -> bool:
    """Work the assistant has not finished: queued or running, whatever it waits for. It shows in the status, and in
    a line on Today when it needs the person to unblock it, never as a row. Work that waits on the person is
    `needs_you` or `failed`, and stays a row."""
    return not request.get("dismissed") and request["state"] in ("queued", "running")


def retired(request: dict[str, Any]) -> bool:
    """An attempt a later attempt at the same request replaced: it is history of the later one, not a row of its own."""
    return bool(request.get("superseded_by"))


def window_start(cfg: Any, now: datetime) -> str:
    """The first day (yyyy-mm-dd, in the person's day) of the window finished work is listed in
    (`ui.changes_recent_days`)."""
    from engine.today import zone

    return (now.astimezone(zone(cfg)).date() - timedelta(days=cfg.ui.changes_recent_days)).isoformat()


def outside_window(request: dict[str, Any], since: str | None) -> bool:
    """Finished work made before the window's first day. Work still open (any state but done) is always inside. The
    stamp is compared whole with the day, as the store's own `since` read compares it, so the list and the counts
    agree."""
    return since is not None and request["state"] == "done" and str(request.get("created_at") or "") < since


def needs_the_person(request: dict[str, Any]) -> bool:
    return request["state"] in ("needs_you", "failed") and not request.get("dismissed")


def added_people(changeset: dict[str, Any] | None) -> bool:
    """Whether a change put somebody among the person's people by itself."""
    return changeset is not None and any(
        o.get("status") == "applied"
        and o["op"].get("op") == "person.offer"
        and any(r["kind"] == "person" for r in o.get("records") or [])
        for o in changeset["ops"]
    )


def own_job(request: dict[str, Any], changeset: dict[str, Any] | None = None) -> bool:
    """A job the assistant started on its own schedule from no input (learning from a correction, reading what a side's
    items are about, a filing pass): nothing the person handed in. One that stopped and needs the person stays, and so
    does a look at who they deal with that added somebody."""
    if added_people(changeset):
        return False
    if request.get("source") or request.get("origin") not in ("schedule", "assistant"):
        return False
    if (request.get("task") or "") in _RESULT_TASKS:
        return False
    return not needs_the_person(request)


def without_subject(request: dict[str, Any], changeset: dict[str, Any] | None, cfg: Any) -> bool:
    """A change the person's own screen made whose title has no words of its own (a bare "Your change")."""
    if request.get("source") or request.get("origin") != "pm" or request.get("task") == "action-work":
        return False
    if needs_the_person(request):
        return False
    title = title_for(
        request,
        None,
        changeset,
        people=None,  # type: ignore[arg-type]  # a request with no input never names a person
        skip=[],
        min_words=cfg.language.title_min_words,
    )
    return title.kind == "screen" and not title.topic


def read_nothing(request: dict[str, Any], changeset: dict[str, Any] | None) -> bool:
    """A finished read of an outside input that recorded no op: nothing changed, so it is not a row of What changed
    (results only). Handled for you lists it, as mail read with nothing to do; the page, the count and that list use
    this one rule."""
    d = request
    if d["state"] != "done" or d.get("origin") != "input" or d.get("set_aside") or d.get("auto_closed"):
        return False
    if d.get("folded_into") or not d.get("changeset") or changeset is None:
        return False
    return not changeset["ops"] and changeset["status"] == "applied"


def never_done(request: dict[str, Any], changeset: dict[str, Any] | None) -> bool:
    """A save the person made on a screen that was refused: its change was rejected whole, or none was ever recorded.
    The screen said so at the time, and nothing changed, so it is not a row. A note they handed in has its input or its
    parts, and the assistant's own refused work keeps its row ("Not done")."""
    if request.get("source") or request.get("origin") != "pm" or request["state"] != "done":
        return False
    if any(request.get(f) for f in ("parts", "about", "stage_start", "dismissed", "folded_into", "run")):
        return False
    if changeset is None:
        return bool(request.get("note")) and not request.get("changeset")
    return changeset["status"] == "rejected" and changeset.get("reviewed_by") == "person"


def nothing_to_show(request: dict[str, Any], changeset: dict[str, Any] | None) -> bool:
    """A finished change the person's own screen made that lists no op to read: opening it would say nothing, so it is
    not a row. Everything else keeps its row, a held, undone or stopped change among it."""
    if request.get("source") or request.get("origin") != "pm" or request["state"] != "done" or changeset is None:
        return False
    ops = changeset["ops"]
    return changeset["status"] == "applied" and not any(not bookkeeping_op(o, ops) for o in ops)


def bookkeeping_op(o: dict[str, Any], ops: list[dict[str, Any]]) -> bool:
    """Whether an op of a change is no news to the person: their own organization set to the one the same change just
    made (they work for the business they added), which a record's Activity leaves out as well."""
    op = o["op"]
    if (
        o.get("status") != "applied"
        or op.get("op") != "record.set"
        or op.get("kind") != "person"
        or op.get("field") != "org"
    ):
        return False
    return any(
        other.get("status") == "applied"
        and other["op"].get("op") == "project.add"
        and op.get("value") in (other["op"].get("organization"), other["op"].get("name"))
        for other in ops
    )


def hidden(request: dict[str, Any], changeset: dict[str, Any] | None, cfg: Any, since: str | None = None) -> bool:
    """Whether What changed leaves the request out. The list, the menu badge and the count of new changes
    all ask this, so they cannot disagree. `since` is the window's first day (`window_start`); none lists any age."""
    from engine import catch_up, facts_tidy, follow_on, guess_fit, source_intake

    if request.get("set_aside") or catch_up.waits_on_go(request) or source_intake.waits_on_go(request):
        return True  # mail set aside as not work, and learning or intake held for the person's go, are other lines
    if any(work.closed_quietly(request) for work in (follow_on, guess_fit, facts_tidy)):
        return True  # a follow-on, a guess check or a look at repeated facts that found nothing changed nothing
    return (
        in_progress(request)
        or retired(request)
        or outside_window(request, since)
        or own_job(request, changeset)
        or without_subject(request, changeset, cfg)
        or read_nothing(request, changeset)
        or never_done(request, changeset)
        or nothing_to_show(request, changeset)
    )


def views_of(request: dict[str, Any], changeset: dict[str, Any] | None) -> list[str]:
    """Which of What changed's views a listed row belongs to, read from the records by the same rules the counts use:
    `decision` (it stopped or holds something only the person can answer), and `new` (no
    list the person opened has shown it, `review_batches.is_new`). A row can be in both (a new change that holds a
    question); any other is in neither and shows under All only."""
    from engine import review_batches

    found: list[str] = []
    held = changeset is not None and any(o.get("status") == "held" for o in changeset["ops"])
    if needs_the_person(request) or (held and not request.get("dismissed")):
        found.append("decision")
    if changeset is not None and review_batches.is_new(request, changeset):
        found.append("new")
    return found
