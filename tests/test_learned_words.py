"""The words learned from messages are kept to those that earn their place (design 6.22): what an earlier version
learned is gone through once, and a word that never comes up again leaves by itself. Each is one change with Undo, and
nothing the person wrote, kept, corrected or brought back is ever touched."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from engine import intake, knowledge_use, learned_words
from engine.new_terms import KNOWN_TERMS_FILE
from engine.storage import WriteContext, words_met
from engine.watch import refresh
from engine.workspace import Workspace
from engine.yaml_load import load_yaml
from tests.test_handled import COLLEAGUE
from tests.test_knowledge_records import person_adds
from tests.test_learning_on_its_own import app  # noqa: F401
from tests.test_set_aside import mail, make

_READ_IN = WriteContext(actor="assistant", trust="untrusted", op="test")
NOW = datetime.now(UTC).replace(microsecond=0)
#: Names the shipped list says everybody knows.
SHOP, OTHER, THIRD, FOURTH = [
    n.title() for n in load_yaml(KNOWN_TERMS_FILE.read_text(encoding="utf-8"))["everyone_knows"] if n.isalpha()
][:4]


def word(store, term, meaning, at=None, **fields):
    """A word learned from one message, `at` a day or now."""
    when = (at or NOW).isoformat()
    with store.transaction() as tx:
        source = tx.create(
            "source",
            {"received_at": when, "kind": "pasted", "title": term, "content_hash": "0" * 64, "trust": "untrusted"},
            _READ_IN,
        ).id
        made = tx.create(
            "glossary_entry",
            {
                "term": term,
                "meaning": meaning,
                "text": f"{term}: {meaning}",
                "origin": "input",
                "trust": "untrusted",
                "status": "active",
                "activated": "input",
                "learned_at": when,
                "kept_at": when,
                "evidence": {"source": source, "quote": term},
                **fields,
            },
            _READ_IN,
        )
    return made.id


def said(store, entry):
    data = store.read().get("glossary_entry", entry).data
    return data["status"], data["meaning"]


def status(store, *entries):
    return [said(store, e)[0] for e in entries]


# ---- what an earlier version learned ---------------------------------------------------------------------------------


def test_what_is_on_file_is_gone_through_once_with_one_line_and_undo(app):  # noqa: F811
    client, store, cfg = app
    shop = word(store, SHOP, "a warehouse store")
    state = word(store, "NY", "New York")
    parcel = word(store, "Fastline", "the carrier that marked the order as delivered")
    press = word(store, "Harbor Row Press", "a small press that prints art books")
    short = word(store, "HRP", "the small press in town")
    theirs = word(store, "PR", "the Priory Road house")
    own = person_adds(store, cfg, {"op": "glossary.add", "text": f"{OTHER}: x", "term": OTHER, "meaning": "a store"})
    kept = word(store, THIRD, "a store", kept_by=cfg.workspace.user.person)
    slot = word(store, FOURTH, "a slot", routine={"days": ["monday"], "start": "18:00", "end": "19:00"})
    change = learned_words.tidy(store, cfg, NOW)
    assert status(store, shop, state, short) == ["retired"] * 3
    assert said(store, parcel) == ("active", "the carrier")
    assert said(store, press)[0] == "active" and "HRP" in said(store, press)[1]
    assert said(store, theirs) == ("active", "the Priory Road house")
    assert status(store, own, kept, slot) == ["active"] * 3
    row = store.read().get("changeset", change).data
    assert row["reviewed"] and len(row["ops"]) == 5
    lines = [i for d in client.get("/api/handled/work").json()["days"] for i in d["items"]]
    assert [i["title"] for i in lines if "words I had learned" in i["title"]] == [lines[0]["title"]], "one line"
    assert learned_words.tidy(store, cfg, NOW) is None, "once"
    assert client.post(f"/api/changesets/{change}/undo", json={}).status_code == 200
    assert status(store, shop, state, short) == ["active"] * 3
    assert said(store, parcel)[1].endswith("as delivered")
    assert learned_words.tidy(store, cfg, NOW + timedelta(days=1)) is None, "what the person put back stays"


def test_a_workspace_with_nothing_to_tidy_gets_no_line_and_is_not_gone_through_again(app):  # noqa: F811
    _, store, cfg = app
    learned_words.tidy(store, cfg, NOW)
    changes = len(store.read().list("changeset"))
    shop = word(store, SHOP, "a warehouse store")
    assert learned_words.tidy(store, cfg, NOW) is None
    assert status(store, shop) == ["active"] and len(store.read().list("changeset")) == changes


# ---- a word that never comes up again --------------------------------------------------------------------------------


def looked_daily(store, cfg, days, start=NOW):
    """The app's daily look over this many days: the changes it made."""
    return [c for d in range(1, days + 1) if (c := learned_words.unused(store, cfg, start + timedelta(days=d)))]


def test_a_word_that_never_comes_up_leaves_after_the_days_with_one_line_and_undo(app):  # noqa: F811
    client, store, cfg = app
    days = cfg.dispatch.knowledge.unused_days
    learned_words.tidy(store, cfg, NOW)
    lone = word(store, "Brindle", "a paint shop")
    own = person_adds(
        store, cfg, {"op": "glossary.add", "text": "Corvel: x", "term": "Corvel", "meaning": "the archive room"}
    )
    later = word(store, "Dunmore", "a paint shop", at=NOW + timedelta(days=2))
    assert looked_daily(store, cfg, days - 1) == [], "not a day early"
    (change,) = looked_daily(store, cfg, 1, NOW + timedelta(days=days))
    assert status(store, lone, own, later) == ["retired", "active", "active"]
    assert "Brindle" in store.read().get("changeset", change).data["summary"]
    assert client.post(f"/api/changesets/{change}/undo", json={}).status_code == 200
    again = learned_words.unused(store, cfg, NOW + timedelta(days=days + 2))
    assert status(store, lone) == ["active"], "one brought back is not taken again"
    assert again is None or "Brindle" not in store.read().get("changeset", again).data["summary"]


def test_a_word_a_later_message_says_stays_by_either_of_its_names_however_it_came_in(app, tmp_path):  # noqa: F811
    _, store, cfg = app
    ws = Workspace(tmp_path / "ws")
    learned_words.tidy(store, cfg, NOW)
    pasted = word(store, "Brindle", "a paint shop")
    initials = word(store, "Harbor Row Press", "a small press, also called HRP")
    inside = word(store, "Ardent", "a lamp shop")
    intake.hand_in(ws, store, pasted="From: a@example.com\n\nThe brindle samples and HRP are ardently late.", cfg=cfg)
    assert {pasted, initials} <= set(words_met.met(store.read())) and inside not in words_met.met(store.read())
    looked_daily(store, cfg, cfg.dispatch.knowledge.unused_days + 1)
    assert status(store, pasted, initials, inside) == ["active", "active", "retired"]


def test_a_word_said_in_a_mail_the_app_reads_is_met_and_the_mail_is_read_for_nothing_more(tmp_path):
    ws, cfg, store = make(tmp_path, [mail("first", COLLEAGUE, subject="The Brindle order")])
    try:
        met, unmet = word(store, "Brindle", "a paint shop"), word(store, "Corvel", "a paint shop")
        refresh(ws, store, cfg, "m", NOW)
        assert met in words_met.met(store.read()) and unmet not in words_met.met(store.read())
        row = store.read().sql("SELECT * FROM words_met WHERE entry=?", (met,)).fetchone()
        assert set(row.keys()) == {"entry", "met_at"}, "no word of the message is kept there"
    finally:
        store.close()


def test_a_word_a_run_used_or_that_two_messages_taught_stays(app, monkeypatch):  # noqa: F811
    _, store, cfg = app
    learned_words.tidy(store, cfg, NOW)
    used, lone = word(store, "Brindle", "a paint shop"), word(store, "Ardent", "a lamp shop")
    other = word(store, "Corvel", "a paint shop")
    twice = word(
        store,
        "Dunmore",
        "a paint shop",
        more_evidence=[store.read().get("glossary_entry", other).data["evidence"]],
    )
    monkeypatch.setattr(knowledge_use, "use_of", lambda view: {used: knowledge_use.Use(used=1)})
    looked_daily(store, cfg, cfg.dispatch.knowledge.unused_days + 1)
    assert status(store, used, twice, lone) == ["active", "active", "retired"]


def test_a_long_break_starts_the_count_again_and_zero_days_takes_none(app):  # noqa: F811
    _, store, cfg = app
    days = cfg.dispatch.knowledge.unused_days
    learned_words.tidy(store, cfg, NOW)
    lone = word(store, "Brindle", "a paint shop")
    back = NOW + timedelta(days=days + 30)
    assert learned_words.unused(store, cfg, back) is None, "nothing could come in while the app was off"
    assert looked_daily(store, cfg, days - 1, back) == [] and status(store, lone) == ["active"]
    cfg.dispatch.knowledge.unused_days = 0
    assert looked_daily(store, cfg, 5, back + timedelta(days=days)) == [] and status(store, lone) == ["active"]


def test_a_learned_word_the_person_types_has_come_up(app):  # noqa: F811
    """It was only looked for in what was pasted or came by mail, so a word they used was taken out as never used."""
    from engine.intake import hand_in
    from engine.workspace import Workspace

    _, store, cfg = app
    learned_words.tidy(store, cfg, NOW)
    said, unsaid = word(store, "Brindle", "a paint shop"), word(store, "Dunmore", "a paint shop")
    hand_in(Workspace(store.path.parent), store, note="Ask Brindle about the blue", now=NOW, cfg=cfg)
    looked_daily(store, cfg, cfg.dispatch.knowledge.unused_days + 1)
    assert status(store, said, unsaid) == ["active", "retired"]
