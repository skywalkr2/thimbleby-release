"""A reference marked as not blocking removal (`RefTo(blocks_delete=False)`) never blocks it, for the core's kinds as
for an add-on's (S-1772, records#4): one blocking table, the declared references less the soft ones, read by
`referrers` and by the plugin host. A person a calendar entry only guessed as a guest can be removed, and the refusal
that remains says "1 ... still uses it" in the singular."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.records import REFERENCES, REGISTRY, blocking_references, referrers, soft_ref_paths, values_at
from engine.storage import WriteContext

_PM = WriteContext(actor="pm", trust="trusted", op="test.soft")
TARGET = "X-1"

#: The kinds that keep why they were filed where they are.
FILED = ("action", "question", "fact", "note")

#: Every core path marked as not blocking removal, with the kind it points at and a record that holds TARGET there.
SOFT = [
    ("view", "side", "project", {"side": TARGET}),
    ("view", "projects[]", "project", {"projects": [TARGET]}),
    ("person", "sides[]", "project", {"sides": [TARGET]}),
    ("person", "memberships[].side", "project", {"memberships": [{"side": TARGET}]}),
    ("person", "alias_sides[].side", "project", {"alias_sides": [{"side": TARGET}]}),
    ("action", "proposed_event", "event", {"proposed_event": TARGET}),
    ("action", "draft_offer.act", "act", {"draft_offer": {"act": TARGET}}),
    ("event", "proposed_guests[]", "person", {"proposed_guests": [TARGET]}),
    ("person", "same_as", "person", {"same_as": TARGET}),
    ("organization", "same_as", "organization", {"same_as": TARGET}),
    ("person", "not_same_as[]", "person", {"not_same_as": [TARGET]}),
    ("person", "stands_for", "organization", {"stands_for": TARGET}),
    ("person_offer", "may_be", "person", {"may_be": TARGET}),
    ("person_offer", "person", "person", {"person": TARGET}),
    ("action", "told{}", "person", {"told": {TARGET: "2030-01-01"}}),
    ("action", "followed_up{}", "person", {"followed_up": {TARGET: ["2030-01-01"]}}),
    ("action", "by_kind.owners_before[]", "person", {"by_kind": {"owners_before": [TARGET]}}),
    *[(kind, "filed_by.person", "person", {"filed_by": {"person": TARGET}}) for kind in FILED],
    *[(kind, "filed_by.suggested", "project", {"filed_by": {"suggested": TARGET}}) for kind in FILED],
    ("action", "reply_from[]", "fact", {"reply_from": [TARGET]}),
    ("action", "cant_wait.by", "person", {"cant_wait": {"by": TARGET}}),
    ("fact", "about", "person", {"about": TARGET}),
    ("source", "from_person", "person", {"from_person": TARGET}),
    ("source", "watched.credited_to", "person", {"watched": {"credited_to": TARGET}}),
    ("source", "watched.credited_to", "team", {"watched": {"credited_to": TARGET}}),
    ("source", "audience.people[]", "person", {"audience": {"people": [TARGET, "someone@example.com"]}}),
    ("source", "audience.widened_by", "person", {"audience": {"widened_by": TARGET}}),
    ("style_note", "audience", "person", {"audience": TARGET}),
    ("rule", "side", "project", {"side": TARGET}),
    # What the person said is a password outlives what it was picked in.
    *[("kept_secret", "stands_in", kind, {"stands_in": TARGET}) for kind in ("fact", "note", "action")],
]


def test_the_list_covers_every_core_soft_path():
    declared = {(kind, path) for kind, model in REGISTRY.items() for path in soft_ref_paths(model)}
    assert declared == {(kind, path) for kind, path, _, _ in SOFT}


def _view_holding(kind: str, data: dict) -> SimpleNamespace:
    held = [SimpleNamespace(id="R-1", data=data)]
    return SimpleNamespace(list=lambda k: held if k == kind else [])


@pytest.mark.parametrize(("kind", "path", "target", "data"), SOFT, ids=[f"{k}.{p}" for k, p, _, _ in SOFT])
def test_a_soft_reference_is_declared_but_never_blocks_removal(store, kind, path, target, data):
    assert (path, target) in REFERENCES[kind], "it is still a reference: checked on write and shown as a name"
    assert TARGET in values_at(data, path)
    assert (path, target) not in blocking_references().get(kind, [])
    assert referrers(_view_holding(kind, data), target, TARGET) == []
    assert (path, target) not in store.plugins.references(blocking=True).get(kind, [])
    assert (path, target) in store.plugins.references().get(kind, [])


def test_a_hard_reference_still_blocks_removal():
    data = {"project": TARGET}
    assert referrers(_view_holding("note", data), "project", TARGET) == [("note", "R-1")]


def test_a_person_only_guessed_as_a_guest_can_be_removed(store):
    from api.routes import _remove

    with store.transaction() as tx:
        guest = tx.create("person", {"full_name": "Guessed Guest"}, _PM)
        guest = guest.id if hasattr(guest, "id") else guest
        tx.create("event", {"title": "Lunch", "start": "2030-03-05T12:00:00+00:00", "proposed_guests": [guest]}, _PM)
    _remove(store, "person", guest)
    assert store.read().get("person", guest) is None


def test_one_record_still_using_it_is_said_in_the_singular(store):
    from api.routes import _remove

    with store.transaction() as tx:
        made = tx.create("person", {"full_name": "Named Owner"}, _PM)
        made = made.id if hasattr(made, "id") else made
        tx.create("action", {"text": "Call back", "owners": [{"person": made}]}, _PM)
    with pytest.raises(ValueError) as refused:
        _remove(store, "person", made)
    assert "while 1 action still uses it." in str(refused.value)
