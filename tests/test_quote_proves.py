"""A quote that is part of a word, or only the plainest words, justifies nothing; a short real one still does (design
6.7; S-1439)."""

from __future__ import annotations

import pytest

from engine.applier import Context, Inputs, check
from engine.language_words import shipped
from engine.names import People
from engine.ops import CHANGESET
from engine.quoted_words import brief_answer, in_whole_words, proves, shares_nothing
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B

PLAIN = frozenset(w.casefold() for w in shipped("quote_skip_words"))
MAIL = (
    "Hi, the starter kit isn’t here. We can't open on Friday, and it is $1,240 in all.\n"
    "Will do, thanks. Sam's list has 3 lamps at 10am. Yes, go.\n部屋は金曜日に開きます。"
)


@pytest.mark.parametrize(
    "quote",
    ["Friday", "friday", "Yes, go", "Yes, go.", "$1,240", "Sam", "Sam’s list", "3 lamps", "10am", "kit isn't here"]
    + ["Will do", "Will do, thanks.", "金曜日", "it is $1,240"],
)
def test_a_short_real_quote_counts(quote):
    assert proves(quote, MAIL, PLAIN)


@pytest.mark.parametrize(
    "quote", ["art", "start", "tarter kit", "Frida", "24", "$1,24", "We can", "the starter kit is", "Sam's li", "amps"]
)
def test_a_quote_that_cuts_a_word_or_a_number_does_not(quote):
    assert not in_whole_words(quote, MAIL)
    assert not proves(quote, MAIL, PLAIN)


@pytest.mark.parametrize("quote", ["the", "it is", "Hi, the", "and it is", "in all, and the", "not said anywhere", ""])
def test_the_plainest_words_or_words_not_there_do_not(quote):
    assert not proves(quote, MAIL.replace("in all", "in full"), PLAIN)


@pytest.mark.parametrize("answer", ["ok", "no", "No", "k", "5"])
def test_an_answer_of_a_letter_or_two_counts_only_where_it_is_all_that_was_said(answer):
    """S-3272"""
    for whole in (answer, f"{answer}.", f"Hi,\n{answer}\nMaud", f"{answer}, thanks"):
        assert proves(answer, whole, PLAIN), whole
    for longer in (f"It is {answer} with us to wait", f"We said {answer} to them", "Nothing of the kind, okay"):
        assert not proves(answer, longer, PLAIN), longer


def test_a_word_cut_in_one_place_counts_where_it_stands_whole():
    assert proves("art", "We started late. The art arrives Monday.", PLAIN)


LINK = "https" + "://carrier.example.com/t?a=1"
PAGE = (
    f"Your package is scheduled for delivery ({LINK}) today.\nTracking number: 1Z999 ({LINK})\n"
    f"*Out for delivery*: the lamp <{LINK}> you ordered\nAr\u00adriving\u200c \u200c Friday. Pay 5*3*2."
)


@pytest.mark.parametrize(
    "quote",
    ["scheduled for delivery today", "delivery today.", "Out for delivery: the lamp you ordered", "Arriving Friday"]
    + [f"delivery ({LINK}) today", "Tracking number: 1Z999", "5*3*2"],
)
def test_the_words_as_a_reader_sees_them_count_whatever_the_mail_puts_between_them(quote):
    assert proves(quote, PAGE, PLAIN)


@pytest.mark.parametrize(
    "quote",
    ["scheduled for delivery tomorrow", "scheduled delivery today", "532", "Friday. Pay 6", "Riving Friday"]
    + [f"delivery ({LINK.replace('carrier', 'other')}) today"],
)
def test_words_or_an_address_that_are_not_in_the_mail_never_count(quote):
    assert not proves(quote, PAGE, PLAIN)


def test_a_quote_and_a_text_share_a_word_a_number_or_a_stem():
    for quote, text in [
        ("the lamps were delivered", "Delivery of the lamps is done"),
        ("by the 9th", "Due on November 9"),
        ("la reunión pasa al jueves", "The meeting moves to Thursday"),
        ("部屋は金曜日に開きます", "The room opens on Friday"),
        ("it is", "Anything"),
    ]:
        assert not shares_nothing(quote, text, PLAIN), quote
    assert shares_nothing("the lamps were delivered", "Rent goes up in March", PLAIN)


def test_a_brief_answer_is_all_that_was_said_there():
    assert brief_answer("Yes, go", MAIL) and brief_answer("Will do", MAIL)
    assert not brief_answer("starter kit", MAIL)
    assert not brief_answer("the starter kit isn't here", "the starter kit isn't here")


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    store = Store(ws.db_path, cfg=ws.config(env={}))
    yield ws.config(env={}), store
    store.close()


def found(env, op, raw=MAIL):
    cfg, store = env
    cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), Inputs("", None, "", raw, "untrusted"))
    return {(p.check, p.severity): p.message for p in check(cs, ctx) if p.check in ("evidence", "evidence-fit")}


def fact(text, quote):
    return {"op": "fact", "text": text, "evidence": {"quote": quote}}


def test_the_applier_refuses_a_claim_whose_quote_proves_nothing_and_says_which_way(env):
    cut = found(env, fact("The kit has come", "tarter kit"))
    assert "whole words only" in cut[("evidence", "refuse")]
    plain = found(env, fact("The kit has come", "the"))
    assert "only everyday words" in plain[("evidence", "refuse")]
    assert found(env, fact("The starter kit hasn't come", "the starter kit isn't here")) == {}


def test_a_fact_whose_quote_shares_nothing_with_it_is_sent_back(env):
    assert list(found(env, fact("The rent goes up in March", "the starter kit isn't here"))) == [
        ("evidence-fit", "return")
    ]


def test_a_short_answer_is_not_judged_by_the_words_of_the_fact(env):
    assert found(env, fact("The opening is approved", "Yes, go")) == {}
