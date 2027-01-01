"""What the day of a dated fact asks of the person (S-3226): something to do by then, something of theirs they may use
until then, or nothing. It is the assistant's reading, kept with the fact; a fact that doesn't say it claims nothing."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from engine import brief, dated_facts, knowledge_section, today_queue
from engine.applier import Context, Inputs, apply_changeset
from engine.names import People
from engine.ops import CHANGESET
from engine.storage import WriteContext
from tests.test_dated_facts import NOW as READ
from tests.test_dated_facts import apply, env, fact_op  # noqa: F401

QUOTE = "It ends on December 15, 2026."


def _line(env, now=datetime(2026, 12, 14, 12, 0, tzinfo=UTC)):  # noqa: F811
    ws, cfg, store = env
    return next((x for x in today_queue.queue(ws, store, cfg, now) if x.kind == "date_reminder"), None)


@pytest.mark.parametrize("asks", ["act", "use", None])
def test_a_line_on_today_carries_what_its_day_asks(env, asks):  # noqa: F811
    op = fact_op(QUOTE, kind="deadline", text="The 20% voucher ends on December 15, 2026")
    apply(env, [op if asks is None else op | {"on_asks": asks}], raw=QUOTE)
    line = _line(env)
    assert (line.state, line.asks) == ("deadline", asks)


@pytest.mark.parametrize("kind", ["deadline", "expiry", "renewal"])
def test_a_day_that_asks_nothing_is_kept_and_gets_no_reminder_and_no_line(env, kind):  # noqa: F811
    op = fact_op(QUOTE, kind=kind, text="The shop writes again by December 15, 2026") | {"on_asks": "nothing"}
    _, ops = apply(env, [op], raw=QUOTE)
    assert len(ops) == 1, "no reminder is added"
    fact = env[2].read().get("fact", ops[0]["records"][0]["id"])
    assert (fact.data["on"], fact.data["on_asks"], fact.data["remind_at"]) == ("2026-12-15", "nothing", None)
    assert _line(env) is None


def test_a_later_message_that_says_nothing_is_left_to_do_takes_the_line_away(env):  # noqa: F811
    text = "The garden club membership ends on December 15, 2026"
    _, ops = apply(env, [fact_op(QUOTE, kind="expiry", text=text)], raw=QUOTE)
    earlier = ops[0]["records"][0]["id"]
    assert _line(env) is not None
    later = "You cancelled it. It ends on December 15, 2026."
    gone = fact_op(later, kind="expiry", text=text + " and is cancelled") | {
        "on_asks": "nothing",
        "supersedes": earlier,
    }
    apply(env, [gone], raw=later)
    assert _line(env) is None


def test_a_fact_whose_day_is_not_in_its_words_keeps_neither_the_day_nor_what_it_asks(env):  # noqa: F811
    _, ops = apply(
        env, [fact_op("It ends soon.", kind="expiry", text="It ends soon") | {"on_asks": "act"}], raw="It ends soon."
    )
    assert not ops or env[2].read().get("fact", ops[0]["records"][0]["id"]).data["on_asks"] is None


def test_the_brief_calls_an_offer_no_deadline_and_leaves_out_a_day_that_asks_nothing(env):  # noqa: F811
    for n, asks in enumerate(("act", "use", "nothing")):
        quote = f"Number {n} ends on December 15, 2026."
        apply(env, [fact_op(quote, kind="deadline", text=f"Number {n} ends") | {"on_asks": asks}], raw=quote)
    ws, cfg, store = env
    lines = brief._dated(brief._Day(ws, store, cfg, datetime(2026, 12, 14, 12, 0, tzinfo=UTC)))
    assert [(x.text, x.change) for x in lines] == [("Number 0 ends", "deadline"), ("Number 1 ends", "expiry")]


def test_a_mail_is_read_beside_the_day_it_may_be_ending_and_not_beside_another(env):  # noqa: F811
    """A mail that says an offer ran out can only replace what it is shown: the day on file, in no project, that
    shares its item number or most of its words."""
    _, _, store = env
    today = datetime(2026, 12, 15, tzinfo=UTC).date()
    offer = "Your offer on The Lantern Keeper, 1992 signed edition (item 440718225) expires December 15, 2026"
    made, filed = {}, {"project": store.read().list("project")[0].id}
    with store.transaction() as tx:
        for name, on, more in (("here", "2026-12-15", {}), ("gone", "2026-12-10", {}), ("filed", "2026-12-15", filed)):
            data = {"text": offer, "on": on, "on_kind": "expiry", "trust": "untrusted", "basis": "said", **more}
            made[name] = tx.create("fact", data, WriteContext(actor="ai", trust="untrusted", op="test")).id

    def beside(text: str) -> list[str]:
        return knowledge_section._facts_section(store.read(), set(), text, today, 4000)[1]

    assert beside("Your offer has expired. Item 440718225") == [made["here"]]
    assert beside("The Lantern Keeper, signed edition: your offer has expired.") == [made["here"]]
    assert beside("Your offer on Harbor Lights has expired. Item 551200934") == []


OFFER = "You submitted a $90.00 offer on The Lantern Keeper (item 440718225); it ends on December 15, 2026."


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        ("Your $90 offer on The Lantern Keeper ends.", "Your $90 offer on The Lantern Keeper ends"),
        ("Your $95 offer on The Lantern Keeper ends", None),  # another amount
        ("Your offer on Harbor Lights ends", None),  # another name
        ("Your offer ends Tuesday", None),  # a day of its own
        ("Your $90 offer on The Lantern Keeper ends today", None),
        ("Your offer on The Lantern Keeper ends " + "soon " * 20, None),
        (None, None),
    ],
)
def test_a_day_is_told_in_plain_words_only_while_they_say_what_the_fact_says(env, line, shown):  # noqa: F811
    _, ops = apply(env, [fact_op(OFFER, kind="expiry", text=OFFER) | {"on_asks": "use", "on_line": line}], raw=OFFER)
    assert ops and _line(env).plain == shown


def test_plain_words_stop_being_shown_when_the_person_corrects_the_fact():
    line = "Your $90 offer on The Lantern Keeper ends"
    assert dated_facts.plain_line(OFFER, line) == line
    assert dated_facts.plain_line(OFFER.replace("$90.00", "$120.00"), line) is None


@pytest.mark.parametrize(
    ("sender", "asks"),
    [("news@shop.example.com", False), ("alerts@shop.example.com", False), ("who@lookalike.example.net", True)],
)
def test_only_the_sender_of_a_day_ends_it_without_a_question(env, sender, asks):  # noqa: F811
    """S-3273: a stranger's "your offer has expired" never takes the day off Today by itself."""
    _, cfg, store = env
    ctx = WriteContext(actor="ai", trust="untrusted", op="test")
    said = "The garden club offer ends on December 15, 2026"
    over = "The garden club offer has expired"

    def arrived(key, address):
        with store.transaction() as tx:
            kept = {"received_at": "2026-12-10T09:00:00+00:00", "title": key, "content_hash": "c" * 64}
            watched = {"source": "mail", "key": key, "change": "new"}
            made = tx.create("source", {**kept, "kind": "mail", "trust": "untrusted", "watched": watched}, ctx).id
            seen = {
                "source": "mail",
                "key": key,
                "title": key,
                "content_hash": "c" * 64,
                "seen_at": kept["received_at"],
            }
            tx.create("snapshot", {**seen, "message": {"sender": address}}, ctx)
            return made

    def read(source, text, op):
        cs = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
        inputs = Inputs("REQ-1", source, text, "", "untrusted")
        known = tuple(store.plugins.ops)
        return apply_changeset(cs, [], Context(store, cfg, People(store, cfg), known, inputs), run=None, now=READ)

    made = read(arrived("first", "news@shop.example.com"), said, fact_op(said, kind="expiry", text=said))
    older = store.read().get("changeset", made).data["ops"][0]["records"][0]["id"]
    assert _line(env) is not None
    over_op = {"op": "fact", "text": over, "evidence": {"quote": over}, "supersedes": older}
    done = read(arrived("second", sender), over, over_op)
    outcome = store.read().get("changeset", done).data["ops"][0]
    assert outcome["status"] == ("held" if asks else "applied"), outcome
    assert (_line(env) is not None) is asks
