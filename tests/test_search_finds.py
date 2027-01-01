"""What the assistant's own search finds and what it says about it (S-2424, S-2450): words of any script from two
characters on, a name however it is typed, the text around what matched, how each thing stands, and never "nothing
matches" when part of what the person holds was not looked through."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from engine import conversation, fold
from engine import packet as packets
from engine import search as workspace_search
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records, without_first_go

NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
PM = WriteContext("pm", "trusted", "test")
ACTION = next(a for a in fixture_records(DEMO_B, "action") if a.get("status", "open") == "open")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg, clock=lambda: NOW.isoformat())
    yield ws, cfg, store
    store.close()


def make(store, record_kind, **data) -> str:
    with store.transaction() as tx:
        return tx.create(record_kind, data, PM).id


def change(store, record_kind, record_id, **data) -> None:
    with store.transaction() as tx:
        tx.update(record_kind, record_id, data, PM, read_version=tx.get(record_kind, record_id).version)


def saved(ws, store, text, *, title="Supplier mail", received=NOW, **more) -> str:
    digest = hashlib.sha256(text.encode()).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
    more = {"trust": "untrusted", "sensitivity": "internal", **more}
    return make(
        store,
        "source",
        received_at=received.isoformat(),
        kind="watched:mailbox",
        title=title,
        content_hash=digest,
        **more,
    )


def find(env, words, *kinds, limit=5, **more):
    ws, _, store = env
    query = workspace_search.Query(words=words, kinds=kinds or workspace_search.KINDS)
    return workspace_search.search(ws, store, query, limit=limit, sides=None, **more)


def todo(env, text, **more) -> str:
    me = env[1].workspace.user.person
    return make(env[2], "action", text=text, owners=[{"person": me}], **more)


# ---- the words -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("held", "asked"),
    [
        ("The VAT is paid each quarter", "Did we pay VAT?"),
        ("Q3 numbers are with the board", "Where are the Q3 numbers?"),
        ("Встреча с юристом перенесена", "когда встреча с юристом"),
        ("契約の更新は十月です", "契約の更新"),
        ("अनुबंध शुक्रवार तक चाहिए", "अनुबंध"),
        ("Dinner with José Núñez", "jose nunez dinner"),
        ("Siobhan O’Brien signs the lease", "obrien lease"),
        ("Siobhan O'Brien signs the lease", "O’Brien lease"),
        ("The client's list is short", "client list"),
        ("Cafe\u0301 opening night", "Café opening"),
        ("Søren keeps the keys", "soren keys"),
    ],
)
def test_words_of_any_script_and_any_spelling_of_a_name_are_found(env, held, asked):
    fact = make(env[2], "fact", text=held)
    assert [h.id for h in find(env, asked, "facts")] == [fact]


def test_a_vowel_sign_or_a_tone_that_changes_a_word_is_not_an_accent_to_drop(env):
    make(env[2], "fact", text="कल की बैठक")  # "kal", tomorrow
    assert not find(env, "काल", "facts")  # "kaal", an age: another word


def test_the_plain_words_of_a_question_are_not_what_it_is_matched_on(env):
    ws, cfg, store = env
    make(store, "fact", text="What about the day they should have been there")
    glacier = make(store, "fact", text="The glacier order")
    hits = find(env, "What about the glacier that should have been there?", "facts")
    assert [h.id for h in hits] == [glacier] and hits[0].matched == 1
    assert list(workspace_search.terms_of("What did the client say about the client's VAT?", cfg)) == [
        "client", "say", "vat",
    ]  # fmt: skip


def test_a_short_word_and_one_more_are_enough_to_bring_something_into_a_conversation(env):
    ws, cfg, store = env
    fact = make(store, "fact", text="VAT for Q3 went out on the ninth")
    asked = conversation.say(store, "action", ACTION["id"], "Did the Q3 VAT go out?")
    assert f"- {fact} (fact" in packets.build(ws, store, cfg, asked, NOW.date()).task.request


# ---- the text that is shown ---------------------------------------------------------------------------------------


def test_a_long_message_shows_the_words_that_matched_and_not_only_its_beginning(env):
    ws, _, store = env
    filler = "The usual notes on parking, lunch and the lift. " * 60
    saved(ws, store, f"{filler}The glacier lantern costs 480 pounds. {filler}")
    (hit,) = find(env, "glacier lantern", "inputs")
    assert "The glacier lantern costs 480 pounds" in hit.text
    assert len(hit.text) <= workspace_search.PASSAGE_CHARS + 20 and hit.text.endswith("…")


def test_words_far_apart_in_one_message_are_each_shown_in_their_place(env):
    ws, _, store = env
    filler = "The usual notes on parking, lunch and the lift. " * 60
    saved(ws, store, f"{filler}The glacier trip is on. {filler}The lantern is broken. {filler}")
    (hit,) = find(env, "glacier lantern", "inputs")
    assert "glacier trip is on" in hit.text and "lantern is broken" in hit.text
    assert hit.text.index("glacier") < hit.text.index("…", hit.text.index("glacier")) < hit.text.index("lantern")


def test_a_match_in_a_to_dos_notes_is_shown_with_what_the_to_do_is(env):
    text = "Order the glasses for the harbor party"
    todo(env, text, notes="Nothing to add here. " * 40 + "The glacier lantern shop closes at five.")
    (hit,) = find(env, "glacier lantern", "records")
    assert hit.text.startswith(text) and "glacier lantern shop closes at five" in hit.text


@pytest.mark.parametrize("limit", [80, 200, 400])
def test_a_cut_text_is_never_much_longer_than_its_room_and_a_text_that_fits_is_whole(limit):
    text = " ".join(f"word{n}" for n in range(500))
    wanted = [frozenset({"word3"}), frozenset({"word250"}), frozenset({"word499"})]
    shown = workspace_search.around(text, wanted, max(limit, 200))
    assert len(shown) <= max(limit, 200) + 40
    assert all(word in shown for form in wanted for word in form)
    assert workspace_search.around("Short  text", wanted, limit) == "Short text"
    assert workspace_search.around("x" * 1000, [frozenset({"y"})], limit) == "x" * (limit - 1) + "…"


# ---- how it stands -------------------------------------------------------------------------------------------------


def line(env, words, kind="records"):
    query = workspace_search.Query(words=words, kinds=(kind,))
    return workspace_search.render(find(env, words, kind), query, 1, 1).splitlines()[2]


def test_each_to_do_says_whether_it_is_done_dropped_or_on_hold_with_its_owner_and_day(env):
    ws, cfg, store = env
    me = store.read().get("person", cfg.workspace.user.person).data["full_name"]
    todo(env, "Buy the glacier lantern", due="2026-11-02")
    assert "; open; owner " in line(env, "glacier lantern") and me in line(env, "glacier lantern")
    assert "; due 2026-11-02)" in line(env, "glacier lantern")
    done = todo(env, "Paint the harbor fence")
    change(store, "action", done, status="done")
    assert "; done on 2026-10-20; owner " in line(env, "harbor fence")
    dropped = todo(env, "Rent the meadow tent")
    change(store, "action", dropped, status="dropped", dropped_reason="Too dear")
    assert "; dropped on 2026-10-20; owner " in line(env, "meadow tent")
    hold = {"waiting_for": "the thaw", "since": "2026-10-20", "until": "2099-03-01T18:00:00+00:00"}
    todo(env, "Dig the orchard pond", on_hold=hold)
    assert "; on hold until 2099-03-01; owner " in line(env, "orchard pond")


def test_the_day_a_hold_ends_is_the_day_where_the_person_is(env, monkeypatch):
    monkeypatch.setattr(workspace_search, "zone_of", lambda cfg: ZoneInfo("Asia/Tokyo"))
    hold = {"waiting_for": "the thaw", "since": "2026-10-20", "until": "2099-02-28T20:00:00+00:00"}
    todo(env, "Dig the orchard pond", on_hold=hold)
    assert "; on hold until 2099-03-01; owner " in line(env, "orchard pond")


def test_a_question_for_someone_else_is_not_asked_of_them_until_it_is_sent(env):
    _ws, cfg, store = env
    other = next(p.id for p in store.read().list("person") if p.id != cfg.workspace.user.person)
    written = make(store, "question", to=other, title="Who keeps the glacier lantern?", status="open")
    assert "; not sent yet; for " in line(env, "glacier lantern") and "asked" not in line(env, "glacier lantern")
    change(store, "question", written, status="sent", sent_at="2026-10-20T09:00:00+00:00")
    assert "; asked, no answer yet; asked of " in line(env, "glacier lantern")


def test_a_question_says_it_was_answered_and_a_meeting_says_it_was_called_off(env):
    ws, cfg, store = env
    asked = make(store, "question", to=cfg.workspace.user.person, title="Who keeps the glacier lantern?", status="sent")
    assert "; asked, no answer yet; asked of " in line(env, "glacier lantern")
    change(store, "question", asked, status="answered", answer="The harbor office")
    assert "; answered on 2026-10-20; asked of " in line(env, "glacier lantern")
    assert "The harbor office" in line(env, "glacier lantern")
    make(store, "event", title="Meadow walk", start="2026-11-05T10:00:00+00:00", cancelled=True)
    assert "; called off)" in line(env, "meadow walk")


def test_a_conversation_is_told_that_the_to_do_it_found_is_done(env):
    ws, cfg, store = env
    done = todo(env, "Buy the glacier lantern")
    change(store, "action", done, status="done")
    asked = conversation.say(store, "action", ACTION["id"], "What about the glacier lantern?")
    request = packets.build(ws, store, cfg, asked, NOW.date()).task.request
    assert f"- {done} (action" in request and "done on 2026-10-20" in request.split(f"- {done} (action")[1][:120]


def test_a_fact_replaced_by_one_this_work_may_not_see_says_only_that_it_is_out_of_date(env):
    ws, cfg, store = env
    old = make(store, "fact", text="The glacier lantern is in the shed")
    private = saved(ws, store, "It went to the clinic.", sensitivity="restricted")
    new = make(store, "fact", text="The glacier lantern is at the clinic", supersedes=old, source=private)
    (hit,) = find(env, "glacier lantern", "facts", level="internal")
    assert hit.id == old and hit.replaced_by is None and hit.replaced_text is None
    said = workspace_search.line_of(hit)
    assert "no longer current" in said and "clinic" not in said and new not in said


# ---- when not everything was looked through ------------------------------------------------------------------------


def rendered(env, words, *kinds):
    query = workspace_search.Query(words=words, kinds=kinds or workspace_search.KINDS)
    return workspace_search.render(find(env, words, *kinds), query, 1, 1)


def test_a_question_of_only_plain_words_says_nothing_was_searched(env):
    text = rendered(env, "What about it, please?")
    assert "Nothing was searched" in text and "Nothing in the workspace matches" not in text
    assert "Nothing in the workspace matches." in rendered(env, "zzyzx quuxbert")


def test_older_messages_that_were_not_looked_through_are_said_so(env, monkeypatch):
    ws, cfg, store = env
    monkeypatch.setattr(workspace_search, "MAX_INPUTS", 3)
    saved(ws, store, "The glacier lantern is paid.", received=NOW - timedelta(days=90))
    for n in range(3):
        saved(ws, store, f"Parking note number {n}.", received=NOW - timedelta(days=n))
    before = len(store.read().list("source")) - 3
    text = rendered(env, "glacier lantern", "inputs")
    assert "Not everything was searched" in text and f"{before} older message" in text
    assert "Nothing in the workspace matches" not in text
    # Nothing answered, so it is said, and in words the person uses: never "inputs" (S-3227).
    assert "say in plain words that older messages weren't looked through" in text.lower()
    assert "inputs" not in text and "past input" not in text
    asked = conversation.say(store, "action", ACTION["id"], "What about the glacier lantern?")
    assert "Not everything was searched" in packets.build(ws, store, cfg, asked, NOW.date()).task.request


def test_what_was_not_looked_through_is_only_said_when_what_was_found_does_not_answer(env, monkeypatch):
    """S-3227: with something newer found, the reader is asked to leave the older messages out of the answer."""
    ws, _, store = env
    monkeypatch.setattr(workspace_search, "MAX_INPUTS", 3)
    saved(ws, store, "The glacier lantern was quoted.", received=NOW - timedelta(days=90))
    saved(ws, store, "The glacier lantern is paid.", received=NOW)
    for n in range(1, 3):
        saved(ws, store, f"Parking note number {n}.", received=NOW - timedelta(days=n))
    text = rendered(env, "glacier lantern", "inputs")
    assert "The glacier lantern is paid." in text and "message or note" in text
    assert "When what was found answers the question, don't mention this." in text
    assert "inputs" not in text and "past input" not in text


def test_the_count_of_older_messages_never_tells_of_ones_the_work_may_not_see(env, monkeypatch):
    ws, _, store = env
    monkeypatch.setattr(workspace_search, "MAX_INPUTS", 3)
    own = saved(ws, store, "The glacier lantern is paid.", received=NOW - timedelta(days=90))
    kept = len([s for s in store.read().list("source") if s.data.get("sensitivity", "internal") != "restricted"])
    for n in range(6):
        saved(ws, store, f"Clinic note number {n}.", received=NOW - timedelta(days=n), sensitivity="restricted")
    hits = find(env, "glacier lantern", "inputs", level="internal")
    if kept <= 3:
        assert [h.id for h in hits] == [own]  # the private notes took none of its room
    assert hits.unsearched == max(kept - 3, 0)


def test_the_folding_of_a_name_is_the_same_both_ways():
    for a, b in (
        ("José", "JOSE"),
        ("O’Brien", "o'brien"),
        ("O`Brien", "OBrien"),
        ("Łukasz", "lukasz"),
        ("Straße", "strasse"),
    ):
        assert fold.folded(a) == fold.folded(b)
    assert fold.folded("カード") != fold.folded("カート")  # a voiced letter is another letter
