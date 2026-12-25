"""Very long inputs (design 6.6): a huge paste is refused at once, before any slow work on its words; a watched item
past the largest input is read in part and its line says so (which part: `tests/test_long_mail_parts.py`); an input's
words are never kept in the packet's word cache; an Ask on a long record made from outside keeps every outside-content
mark closed; and work whose build runs over the helpers' time in the app is stopped with a reason. Everything here is
made up."""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import UTC, date, datetime

import pytest

from engine import conversation, handled, handled_work, packet, packet_bound
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import process
from engine.intake import hand_in, note_as_input, own_words_in
from engine.knowledge_section import _said_as_names
from engine.packet import PacketRefused
from engine.packet_helpers import PacketPool
from engine.sides import words_sheet
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, without_first_go
from tests.test_handled_work import make_result, make_source

NOW = datetime(2026, 10, 9, 14, 0, tzinfo=UTC)
TODAY = date(2026, 10, 9)
_MAIL = WriteContext(actor="engine", trust="untrusted", op="test.mail")
_MINE = WriteContext(actor="pm", trust="trusted", op="test.setup")
LINE = "The Harbor Gala is late. our exhibit moved to Room 4. Move the meeting to Friday.\n"
MIDDLE = "A line in the middle, past what one call reads, names the Fennimore account.\n"
TAIL = "The last line, past what one call reads, names the Quillfeather proofs."


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()
    set_responder(None)


def _run(ws, cfg, store, request_id: str) -> list:
    asked: list = []
    set_responder(lambda task: asked.append(task) or json.dumps({"summary": "Read it.", "ops": []}))
    try:
        process(ws, store, cfg, Router(cfg, store, env={}), request_id, now=NOW)
    finally:
        set_responder(None)
    return asked


# ---- S-1716: one huge paste is refused at once -------------------------------------------------------------------


def test_a_two_megabyte_paste_is_refused_for_its_size_in_well_under_a_second(env):
    ws, cfg, store = env
    text = LINE * (2_000_000 // len(LINE) + 1)
    assert len(text) >= 2_000_000
    handed = hand_in(ws, store, pasted=text, now=NOW)
    started = time.perf_counter()
    built = packet.build(ws, store, cfg, handed.request, TODAY)
    took = time.perf_counter() - started
    assert built.too_long
    assert took < 1.0, f"the build took {took:.2f}s on a 2 MB paste"
    # Nothing of its words reached a packet: no knowledge was chosen for it.
    assert built.task.request == "" and built.task.stable == ""


def test_the_name_matcher_reads_a_long_text_in_time_that_grows_with_its_length():
    # The look-back from each word copied the whole text before it: a megabyte took about ten seconds. Now well under.
    # Its own processor time, so that other work on the machine doesn't count.
    text = LINE * (1_000_000 // len(LINE) + 1)
    started = time.process_time()
    found = _said_as_names(text, {"the", "our"}, {"the", "a"}, {"move"})
    took = time.process_time() - started
    assert found
    assert took < 4.0, f"matching names in 1 MB took {took:.2f}s"


def test_a_sentence_start_after_spaces_and_a_capital_mid_sentence_still_read_as_names():
    found = _said_as_names("Fine.   Gala tickets sold out at the Harbor Gala", {"the"}, set(), set())
    words = [w for place, _beside, _need in found for w in place]
    assert "gala" in words and "harbor" in words


# ---- S-1719: a long watched mail is read in part; a long paste is worded as a paste ------------------------------


def _watched_request(ws, store, text: str) -> str:
    source = make_source(ws, store, text=text, title="Season programme")
    with store.transaction() as tx:
        return tx.create(
            "request",
            {"task": "notes", "source": source, "origin": "input", "state": "queued", "created_at": NOW.isoformat()},
            _MINE,
        ).id


def test_a_long_watched_mail_is_read_up_to_the_limit_and_the_run_is_told_the_rest_was_not(env):
    ws, cfg, store = env
    limit = cfg.dispatch.max_input_chars
    text = LINE * (limit // len(LINE)) + MIDDLE + LINE * (limit // len(LINE)) + TAIL
    request_id = _watched_request(ws, store, text)
    asked = _run(ws, cfg, store, request_id)
    request = store.read().get("request", request_id).data
    assert request["state"] != "needs_you", request.get("waiting")
    assert asked, "the mail was read"
    sent = asked[0].request
    assert MIDDLE not in sent, "only part of it is read"
    assert TAIL in sent, "the end of a text whose newest words can't be told apart is part of it"
    assert "Harbor Gala" in sent
    assert request["read_part"]["of"] > limit >= request["read_part"]["read"] > limit // 2
    assert f"{request['read_part']['read']:,}" in sent and "the rest" in sent


def test_a_long_watched_mails_line_on_handled_for_you_says_the_rest_was_not_read(env):
    ws, cfg, store = env
    source = make_source(ws, store, text="Hello.")
    request_id, _cs = make_result(store, source, read_part={"read": 59_990, "of": 152_400})
    rows = handled_work.results(ws, store, cfg, NOW)
    (row,) = [r for r in rows if r["id"] == request_id]
    said = words_sheet()["input.read_part"].format(read="59,990", total="152,400")
    assert row["sentence"].endswith(said), row["sentence"]
    assert handled_work.detail(ws, store, cfg, request_id)["sentence"].endswith(said)
    # Read in full: the line is the summary alone.
    other, _ = make_result(store, make_source(ws, store, key="k2", text="Hi."))
    assert handled_work.detail(ws, store, cfg, other)["sentence"] == "Added the back-cover task."


def test_the_read_part_line_is_empty_for_a_request_read_whole(env):
    ws, cfg, store = env
    assert handled.read_part_line(cfg, {}) == ""
    assert handled.read_part_line(cfg, {"read_part": {"read": 10, "of": 20}}).startswith("Only its first 10 of 20")


def test_a_long_paste_is_worded_as_a_paste_and_never_asks_to_split_a_mail(env):
    ws, cfg, store = env
    text = LINE * (cfg.dispatch.max_input_chars // len(LINE) + 20)
    handed = hand_in(ws, store, pasted=text, now=NOW)
    asked = _run(ws, cfg, store, handed.request)
    request = store.read().get("request", handed.request).data
    assert not asked, "nothing was sent"
    assert request["state"] == "needs_you"
    assert request["waiting"].startswith("This pasted text is too long to read in one go")
    assert "Split it" not in request["waiting"]


# ---- S-1718: the word cache keeps no input's words ----------------------------------------------------------------


def test_four_hundred_long_inputs_leave_the_word_cache_small():
    before = packet_bound.kept_chars()
    for n in range(400):
        packet_bound.Focus.of((), (), f"input {n} " + ("word salad lorem notes " * 540))
    assert packet_bound.kept_chars() - before < 2_000 * 10
    # A short record text is still kept for the next packet.
    packet_bound.words_of("Book the venue for the gala")
    assert packet_bound.words_of("Book the venue for the gala") is packet_bound.words_of("Book the venue for the gala")


def test_the_word_cache_is_bounded_by_size_whatever_it_is_given(monkeypatch):
    monkeypatch.setattr(packet_bound, "KEPT_CHARS", 10_000)
    for n in range(200):
        packet_bound.words_of(f"record {n} " + "short text " * 150)
    assert packet_bound.kept_chars() <= 10_000


# ---- S-1717: an Ask on a long record from outside keeps every mark closed ----------------------------------------


def test_every_outside_mark_in_an_ask_on_a_long_fact_from_mail_is_closed_before_the_question(env):
    ws, cfg, store = env
    words = ("The supplier wrote that the print run moves to the spring catalogue and the proofs follow. " * 50)[:4139]
    assert len(words) == 4139
    with store.transaction() as tx:
        fact = tx.create("fact", {"text": words}, _MAIL)
    request_id = conversation.say(store, "fact", fact.id, "Is this still true?", cfg=cfg)
    built = packet.build(ws, store, cfg, request_id, TODAY)
    for part in (built.task.stable, built.task.request):
        opened = len(re.findall(r"<untrusted\b", part))
        closed = part.count("</untrusted>")
        assert opened == closed, (opened, closed)
    request = built.task.request
    block = request[request.index("# The record this conversation is about") : request.index("<question>")]
    assert block.count("<untrusted") == block.count("</untrusted>") >= 1
    assert request.rstrip().endswith("<question>\nIs this still true?\n</question>")


def test_a_records_lines_are_never_cut_through_and_the_head_fits_the_room(env):
    ws, cfg, store = env
    with store.transaction() as tx:
        fact = tx.create("fact", {"text": "x " * 5000}, _MAIL)
    text = conversation.record_text(store, cfg, "fact", fact.id)
    assert len(text) <= cfg.steward.conversation.record_chars + len("\n(cut: the rest isn't shown)")
    assert text.count("<untrusted") == text.count("</untrusted>") == 1


# ---- S-1716: the in-app fallback is held to the helpers' time ----------------------------------------------------


def test_a_build_in_the_app_that_runs_over_the_helpers_time_is_stopped_with_a_reason(tmp_path):
    pool = PacketPool(tmp_path, 0, 0.2)
    release = threading.Event()
    try:
        with pytest.raises(PacketRefused) as refused:
            pool.in_app(lambda: release.wait(10))
        assert str(refused.value) == words_sheet()["input.too_slow"].format(seconds="0.2")
    finally:
        release.set()
    assert pool.in_app(lambda: "built") == "built"
    with pytest.raises(ValueError, match="fails here too"):
        pool.in_app(lambda: (_ for _ in ()).throw(ValueError("fails here too")))


# ---- S-1919: an odd long note is read or refused at once ----------------------------------------------------------

LONG = 40_000
ODD = {
    "empty lines": "Start" + "\n" * (LONG - 8) + "end",
    "one long run": ("a.b-c'd." * LONG)[:LONG],
    "opening quotes": "\u201c" + ("words \u201c" * LONG)[: LONG - 1],
}


@pytest.mark.parametrize("way", ["a note on an item", "a note dropped in a folder"])
@pytest.mark.parametrize("shape", ODD)
def test_a_long_odd_note_is_taken_in_at_once(env, shape, way):
    ws, cfg, store = env
    text = ODD[shape]
    item = next(("action", a.id) for a in store.read().list("action"))
    started = time.process_time()
    if way == "a note on an item":
        note_as_input(ws, store, cfg, item=item, text=text, route="notes_edited", now=NOW)
    else:
        own_words_in(ws, store, cfg, text=text, title="A note", kind="note", now=NOW)
    took = time.process_time() - started
    assert took < 0.5, f"{len(text):,} characters took {took:.2f}s of processor time"


def test_only_what_one_call_reads_of_a_note_is_looked_at_for_someone_elses_words(env, monkeypatch):
    from engine import intake

    ws, cfg, store = env
    looked: list[int] = []
    monkeypatch.setattr(intake, "repeats_someone", lambda text, *_: looked.append(len(text)) or False)
    item = next(("action", a.id) for a in store.read().list("action"))
    text = "word " * cfg.dispatch.max_input_chars
    note_as_input(ws, store, cfg, item=item, text=text, route="notes_edited", now=NOW)
    own_words_in(ws, store, cfg, text=text, title="A note", kind="note", now=NOW)
    assert looked == [cfg.dispatch.max_input_chars] * 2


def test_the_words_of_others_are_still_seen_after_long_odd_text(env):
    from engine.intake import repeats_someone

    _, cfg, _ = env
    speech = cfg.language.reported_speech
    gap = "\n" * 5_000
    quoted = " ".join(["word"] * speech.quote_min_words)
    assert repeats_someone(f"Start{gap}\u201c{quoted}\u201d", speech)
    assert repeats_someone(f"\u201c an odd mark \u201c{gap}\u201c{quoted}\u201d", speech)
    chat = [f"  10:{n:02d} Rowan: yes" for n in range(10, 10 + speech.chat_min_lines)]
    assert repeats_someone(gap.join(chat), speech)
    assert not repeats_someone(f"Start{gap}end", speech)
