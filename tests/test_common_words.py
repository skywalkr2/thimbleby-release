"""What a message may teach (design 6.22): never a name everybody knows, the usual meaning of an everyday abbreviation,
or something that happened once; and a name and its initials are one word. Each rule has beside it what it must leave
alone: a word of the person's own keeps its place whatever a list says."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from api.app import create_app
from engine import common_words, learning_effects, plain_wording, term_names
from engine.new_terms import KNOWN_TERMS_FILE
from engine.ops import CHANGESET
from engine.workspace import init_workspace
from engine.yaml_load import load_yaml
from tests.conftest import DEMO_B
from tests.test_knowledge_records import person_adds
from tests.test_learning_on_its_own import app, from_mail  # noqa: F401

#: The shipped lists themselves: every name, and every usual meaning, is held to the rules below.
SHIPPED = load_yaml(KNOWN_TERMS_FILE.read_text(encoding="utf-8"))
NAMES = [n for n in SHIPPED["everyone_knows"] if common_words.key(n) not in SHIPPED["usual_meanings"]]
SHOP = next(n for n in NAMES if n.isalpha()).title()

#: How ordinary mail says what an abbreviation everybody knows stands for.
USUAL = [
    ("NY", "the state of New York"),
    ("N.Y.", "New York"),
    ("CA", "California, a state in the US"),
    ("ON", "Ontario, a Canadian province"),
    ("VP", "Vice President of sales"),
    ("LP", "limited partnership"),
    ("LLC", "stands for limited liability company"),
    ("PBC", "public benefit corporation"),
    ("PR", "public relations"),
    ("HR", "human resources department"),
    ("HVAC", "heating, ventilation, and air conditioning"),
    ("API", "application programming interface, which programs use to reach a service"),
    ("California", "a US state"),
    ("UPS", "the parcel carrier"),
]
#: The same names and abbreviations where they are something of the person's own.
THEIR_OWN = [
    ("PR", "the Priory Road house"),
    ("PR", "print run, the copies made at once"),
    ("LP", "layout proof"),
    ("NY", "New York Deli, the caterer"),
    ("ST", "the street team"),
    ("HR", "the heart rate monitor"),
    ("Target", "the sales figure for the spring list"),
    ("Box", "the storage unit by the canal"),
    (SHOP, "where your sister works"),
    ("Georgia", "the cover designer"),
    ("Phoenix", "the plan to move the warehouse"),
    ("Merrow Books", "a shop that sells secondhand books"),
]


@pytest.fixture(scope="module")
def known(tmp_path_factory):
    """The made-up workspace's records and settings, read only."""
    ws = init_workspace(tmp_path_factory.mktemp("words") / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    store = create_app(ws, cfg, "own-token", ui_dist=ws.root / "no-ui", start_worker=False).state.store
    yield store.read(), cfg
    store.close()


def _entry(term, meaning, **fields):
    return {"term": term, "meaning": meaning, "text": f"{term}: {meaning}", "confidence": "assumed", **fields}


def test_no_shipped_name_teaches_anything_however_a_message_writes_it(known):
    for name in NAMES:
        for written in (name, name.title(), f"The {name.title()}", f"{name}, Inc."):
            assert common_words.teaches_nothing(*known, _entry(written, "an online store for lamps")), written


def test_no_abbreviation_teaches_its_usual_meaning(known):
    for term, meanings in SHIPPED["usual_meanings"].items():
        for meaning in meanings:
            for said in (meaning, f"the {meaning}", f"short for {meaning}", f"{meaning}, as the message says"):
                assert common_words.teaches_nothing(*known, _entry(term.upper(), said)), (term, said)


@pytest.mark.parametrize(("term", "meaning"), USUAL)
def test_what_everybody_knows_teaches_nothing(known, term, meaning):
    assert common_words.teaches_nothing(*known, _entry(term, meaning))


@pytest.mark.parametrize(("term", "meaning"), THEIR_OWN)
def test_a_word_of_the_persons_own_is_kept_whatever_a_list_says(known, term, meaning):
    assert not common_words.teaches_nothing(*known, _entry(term, meaning))


def test_a_known_name_said_of_somebody_or_a_project_on_file_is_kept(known):
    view, cfg = known
    person = next(p for p in view.list("person") if " " in p.data["full_name"]).data["full_name"]
    project = next(p for p in view.list("project") if " " in p.data["name"]).data["name"]
    for meaning in (f"the shop {person} runs", f"the printer of {project}", "your bank", "the user's bank"):
        assert not common_words.teaches_nothing(view, cfg, _entry(SHOP, meaning)), meaning
    assert common_words.teaches_nothing(view, cfg, _entry(SHOP, "the shop somebody runs"))


def test_an_abbreviation_nobody_explained_teaches_nothing_and_another_word_nobody_explained_still_does(known):
    said = "used in the message; it does not say what it is"
    assert common_words.teaches_nothing(*known, _entry("LP", said, confidence="unknown"))
    assert common_words.teaches_nothing(*known, _entry("LP", "LP"))
    assert not common_words.teaches_nothing(*known, _entry("QRT", said, confidence="unknown"))


def test_with_the_shipped_lists_off_every_name_is_kept(known, tmp_path):
    view, _ = known
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    off = ws.config(env={}, flags={"language.known_terms_shipped": False})
    assert not any(common_words.teaches_nothing(view, off, _entry(t, m)) for t, m in [*USUAL, (SHOP, "a store")])


def test_a_weekly_slot_is_never_judged(known):
    slot = {"days": ["monday"], "start": "18:00", "end": "19:00"}
    assert not common_words.teaches_nothing(*known, _entry(SHOP, "the store", routine=slot))


@pytest.mark.parametrize(
    ("meaning", "left"),
    [
        ("the carrier that marked the undelivered order as delivered", "the carrier"),
        ("the carrier that has already marked the order as delivered", "the carrier"),
        ("the courier, which delivered the lamp on Monday", "the courier"),
        ("the lamp shop where you bought the desk lamp", "the lamp shop"),
        ("the print shop for the press, which was paid in May", "the print shop for the press"),
        ("der Zusteller, der das Paket als zugestellt gemeldet hat", "der Zusteller"),
    ],
)
def test_what_happened_once_is_cut_to_what_the_thing_is(meaning, left):
    assert learning_effects.what_it_is(_entry("Fastline", meaning)) == left


@pytest.mark.parametrize(
    "meaning",
    [
        "a studio that made the lamps",
        "the clinic that is called Harbor House",
        "a building that has two floors",
        "a building that has limited parking",
        "the person who was the cover designer",
        "the team that handles returns",
        "the library branch where the book club meets",
    ],
)
def test_what_a_thing_is_for_good_is_left_whole(meaning):
    assert plain_wording.without_what_happened(meaning) == meaning
    assert learning_effects.what_it_is(_entry("Fastline", meaning)) is None


def test_a_meaning_that_is_only_what_happened_teaches_nothing(known):
    assert common_words.teaches_nothing(*known, _entry("Delmar", "the thing that arrived on Monday"))
    assert common_words.teaches_nothing(*known, _entry("Lamp Parcel", "the lamp parcel that was returned"))
    assert not common_words.teaches_nothing(*known, _entry("Delmar", "the carrier that lost the parcel"))


# ---- left out of an answer -------------------------------------------------------------------------------------------


def _left(known, ops, **who):
    said = {"origin": "input", "person": False, "corrected": False} | who
    changeset = CHANGESET.validate_python({"summary": "Read it.", "ops": ops})
    return common_words.without(changeset, *known, lambda op: SimpleNamespace(**said))


def _add(term, meaning, **fields):
    return {"op": "glossary.add", **_entry(term, meaning), **fields}


def test_a_known_word_is_left_out_with_its_question_and_the_rest_stays_in_order(known):
    left = _left(
        known,
        [
            _add(SHOP, "the warehouse store"),
            {"op": "fact", "text": "The proofs are blue", "evidence": {"quote": "the proofs are blue"}},
            _add("LP", "not explained", confidence="unknown"),
            {"op": "question.add", "title": "What does LP mean here?", "term": "LP"},
            _add("Marrow", "the print shop for the press"),
            {
                "op": "question.add",
                "to": "me",
                "title": "Which one?",
                "would_change": {"what": "owner", "record": "$new:4"},
            },
        ],
    )
    assert [op.op for op in left.ops] == ["fact", "glossary.add", "question.add"]
    assert left.ops[1].term == "Marrow"
    assert '"$new:1"' in left.ops[2].model_dump_json(), "a step names the one it named before"


def test_a_step_another_one_names_is_kept(known):
    ops = [
        _add(SHOP, "the warehouse store"),
        {
            "op": "question.add",
            "to": "me",
            "title": "Which one?",
            "would_change": {"what": "owner", "record": "$new:0"},
        },
    ]
    assert len(_left(known, ops).ops) == 2


def test_an_answer_of_known_words_alone_holds_nothing_and_says_so(known):
    left = _left(known, [_add(SHOP, "the warehouse store")])
    assert left.ops == [] and SHOP not in left.summary and left.summary != "Read it."


@pytest.mark.parametrize("who", [{"origin": "person"}, {"person": True}, {"corrected": True, "origin": "assistant"}])
def test_the_persons_own_words_and_a_correction_are_never_left_out(known, who):
    assert len(_left(known, [_add(SHOP, "the warehouse store")], **who).ops) == 1


# ---- a name and its initials -----------------------------------------------------------------------------------------


def _in_use(store):
    return {g.id: (g.data["term"], g.data["meaning"]) for g in store.read().list("glossary_entry") if _active(g)}


def _active(entry):
    return entry.data["status"] == "active"


LONG = {"op": "glossary.add", **_entry("Harbor Row Press", "a small press that prints art books")}
SHORT = {"op": "glossary.add", **_entry("HRP", "the small press in town")}


@pytest.mark.parametrize("order", [(LONG, SHORT), (SHORT, LONG)], ids=["name first", "initials first"])
def test_a_name_and_its_initials_are_one_entry_under_the_longer_name(app, order):  # noqa: F811
    _, store, cfg = app
    before = set(_in_use(store))
    first, second = (from_mail(store, cfg, op) for op in order)
    assert first.id == second.id
    (made,) = set(_in_use(store)) - before
    term, meaning = _in_use(store)[made]
    assert term == "Harbor Row Press" and "HRP" in meaning
    assert len(second.data["more_evidence"]) == 1, "both messages stand behind it"
    # Either name finds it, and a word with the same letters inside another doesn't.
    assert term_names.used_in(second.data, "HRP sent the proofs")
    assert term_names.used_in(second.data, "the proofs of harbor row press")
    assert not term_names.used_in(second.data, "the SHRPA file")
    # A third message that says the initials again makes no entry of its own.
    from_mail(store, cfg, SHORT)
    assert set(_in_use(store)) - before == {made}


def test_a_name_that_says_what_it_is_agrees_with_what_its_initials_say():
    """The kind of thing is often in the name itself, so the words of the name count as said of it."""
    full = _entry("Harrow Valley Credit Union", "the credit union with the joint account")
    assert term_names.agree(full, _entry("HVCU", "a credit union in town"))
    assert not term_names.agree(full, _entry("HVCU", "the unit that heats the shop"))


@pytest.mark.parametrize(
    "other",
    [
        _entry("HRP", "heart rate pulse, a number on the watch"),
        _entry("HRP", "used in the message; nobody says what it is", confidence="unknown"),
        _entry("HR", "the small press"),
    ],
    ids=["another meaning", "nobody explained it", "not its initials"],
)
def test_two_words_that_only_share_letters_stay_two(app, other):  # noqa: F811
    _, store, cfg = app
    first = from_mail(store, cfg, LONG)
    second = from_mail(store, cfg, {"op": "glossary.add", **other})
    assert first.id != second.id and store.read().get("glossary_entry", first.id).data["term"] == LONG["term"]


def test_the_persons_own_entry_is_never_changed_by_initials_in_a_message(app):  # noqa: F811
    _, store, cfg = app
    own = person_adds(store, cfg, LONG)
    was = store.read().get("glossary_entry", own).data
    made = from_mail(store, cfg, SHORT)
    assert made.id != own and store.read().get("glossary_entry", own).data == was


def test_what_happened_is_cut_when_a_message_teaches_it_and_not_from_the_persons_own_words(app):  # noqa: F811
    _, store, cfg = app
    op = {"op": "glossary.add", **_entry("Fastline", "the carrier that marked the order as delivered")}
    assert from_mail(store, cfg, op).data["meaning"] == "the carrier"
    typed = person_adds(store, cfg, {**op, "term": "Fastlane", "text": f"Fastlane: {op['meaning']}"})
    assert store.read().get("glossary_entry", typed).data["meaning"] == op["meaning"]
