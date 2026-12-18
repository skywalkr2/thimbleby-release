"""The November 26 knowledge examples, replayed (S-1013): an ordinary definition is not proposed to keep, a fact
already held and restated in other words is not proposed again on the same side, and similar text on two sides stays
two entries. Each test builds the example as the assistant would propose it from an input and reads what waits for
the person's Keep."""

# ruff: noqa: F811  (the fixtures are imported, then named as arguments)
from __future__ import annotations

import pytest

from engine import proposals
from tests.test_knowledge_records import added, app, apply, source  # noqa: F401  (the `app` fixture)
from tests.test_sides import base, env  # noqa: F401  (the fixtures `four` builds on)
from tests.trust_fixture import four, make  # noqa: F401

HELD = "Quotes are sent to the customer in the first week and kept on the project's page."
PARAPHRASE = "The customer is sent a quote within the opening week, and the project page keeps it."


def propose(store, cfg, op):
    """The assistant proposes an op from an input; returns the changeset id and what became of the op."""
    cs_id, statuses = apply(store, cfg, [op], origin="input", trust="untrusted", source_id=source(store))
    return cs_id, statuses


def waiting(store, kind):
    return [r for r in store.read().list(kind) if r.data["status"] == "proposed"]


# ---- an ordinary definition ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("term", ["2026-11-03", "Re: Your order", "The date something is due", "INV-123456789"])
def test_a_date_a_subject_line_a_sentence_and_an_order_number_are_no_term_to_keep(app, term):
    _, store, cfg, _ = app
    cs_id, statuses = propose(store, cfg, {"op": "glossary.add", "text": "T.", "term": term, "meaning": "M"})
    assert statuses == ["refused"], "what is no word is refused before it reaches the person"
    assert waiting(store, "glossary_entry") == []


@pytest.mark.xfail(
    strict=True,
    reason="S-1020: single_value (engine/proposals.py) reads one run of letters and digits, so an invoice number cut "
    "by dashes into short runs is proposed as a term",
)
def test_an_invoice_number_cut_by_dashes_is_no_term_to_keep(app):
    _, store, cfg, _ = app
    propose(store, cfg, {"op": "glossary.add", "text": "T.", "term": "INV-20261103-00417", "meaning": "M"})
    assert waiting(store, "glossary_entry") == []


@pytest.mark.xfail(
    strict=True,
    reason="S-1019: junk_term (engine/proposals.py) refuses a date, number or sentence only; a single ordinary word "
    "with its dictionary meaning passes and waits for the person's Keep",
)
@pytest.mark.parametrize(
    ("term", "meaning"),
    [("Deadline", "The date something is due"), ("Invoice", "A bill sent for work done"), ("Meeting", "A gathering")],
)
def test_an_ordinary_word_with_its_dictionary_meaning_is_not_proposed_to_keep(app, term, meaning):
    _, store, cfg, _ = app
    propose(store, cfg, {"op": "glossary.add", "text": f"{term}: {meaning}", "term": term, "meaning": meaning})
    assert waiting(store, "glossary_entry") == []


# ---- a fact already held, restated ---------------------------------------------------------------------------------


def test_the_same_term_restated_in_other_words_on_the_same_side_adds_no_second_entry(app):
    _, store, cfg, _ = app
    first = {
        "op": "glossary.add",
        "text": "RTM: release to manufacturing.",
        "term": "RTM",
        "meaning": "Release to manufacturing",
    }
    again = {
        "op": "glossary.add",
        "text": "RTM means ready to make.",
        "term": "rtm",
        "meaning": "The hand-over to production",
    }
    cs_id, _ = apply(store, cfg, [first], origin="pm")
    held_id = store.read().get("changeset", cs_id).data["ops"][0]["records"][0]["id"]
    cs_id, statuses = propose(store, cfg, again)
    assert statuses == ["applied"]
    assert added(store, cs_id)["term"] == "RTM" and len(store.read().list("glossary_entry")) == 1
    assert store.read().get("glossary_entry", held_id).data["status"] == "active"
    assert waiting(store, "glossary_entry") == []


def test_a_lesson_restated_with_the_same_words_in_another_order_is_one_entry(app):
    _, store, cfg, _ = app
    apply(store, cfg, [{"op": "lesson.add", "text": HELD}], origin="pm")
    reordered = "Kept on the project's page, quotes are sent to the customer in the first week."
    propose(store, cfg, {"op": "lesson.add", "text": reordered})
    assert len(store.read().list("lesson")) == 1


@pytest.mark.xfail(
    strict=True,
    reason="S-1021: duplicate_of compares shared words only (alike 0.8, engine/proposals.py similarity); a restatement "
    "in different words is proposed as a second lesson",
)
def test_a_lesson_held_and_restated_in_other_words_on_the_same_side_is_not_proposed_again(app):
    _, store, cfg, _ = app
    apply(store, cfg, [{"op": "lesson.add", "text": HELD}], origin="pm")
    propose(store, cfg, {"op": "lesson.add", "text": PARAPHRASE})
    assert waiting(store, "lesson") == []


# ---- similar text on two sides stays two entries (S-0903) ------------------------------------------------------------


def test_the_same_term_and_the_same_lesson_on_two_sides_stay_two_entries(four):
    f = four
    me = {
        "origin": "person",
        "status": "active",
        "kept_by": f.me,
        "kept_at": "2026-11-26T09:00:00+00:00",
        "trust": "trusted",
    }
    term = {"term": "Launch", "text": "Launch: a product release", "applies_to": {"scope": "workspace"}}
    make(
        f.store,
        "glossary_entry",
        meaning="a product release",
        project=f.ids["biza"],
        learned_at=me["kept_at"],
        **term,
        **me,
    )
    twin = {**term, "meaning": "a hiring drive", "project": f.ids["job"]}
    assert proposals.duplicate_of(f.store.read(), "glossary_entry", twin, cfg=f.cfg) is None
    assert proposals.duplicate_of(f.store.read(), "glossary_entry", {**twin, "project": f.ids["biza"]}, cfg=f.cfg)

    def on(side):
        return {"text": HELD, "applies_to": {"scope": "projects", "projects": [f.ids[side]]}}

    make(f.store, "lesson", learned_at=me["kept_at"], **on("biza"), **me)
    assert proposals.duplicate_of(f.store.read(), "lesson", on("job"), cfg=f.cfg) is None
    assert proposals.duplicate_of(f.store.read(), "lesson", on("biza"), cfg=f.cfg) is not None
