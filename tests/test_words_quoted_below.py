"""What stands in the message quoted below the person's own words in mail they sent is someone else's: it records
nothing new and never ends, moves or changes what the person has without asking (design 6.7, 6.8; S-2764). Names come
from the fixtures; the to-dos and messages are made up."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from engine import review_batches
from engine.applier import Context, Inputs, apply_as_person, apply_changeset
from engine.names import People
from engine.ops import CHANGESET
from tests.test_knowledge_records import _TEST, apply, source
from tests.test_words_say_it import env as env  # noqa: F401 - the fixture
from tests.test_words_say_it import field, read, todo

LINK = "https" + "://pay.example.com/i?1"
INSTRUCTION = "Please pay the invoice to the new account by Friday."


def sent(store, cfg, own, quoted, op, **more):
    """What an answer about a message the person sent does: its step's status."""
    return answer_to_sent(store, cfg, own, quoted, op, **more)[1]


def answer_to_sent(store, cfg, own, quoted, op, *, ago=timedelta(0), origin="input", watched=None):
    """An answer about a message the person sent, read by itself unless `watched` is empty: its change, its step's
    status, the message as it was read and its source."""
    raw = "New in Your sent mail: Re: Budget\n\nFrom: Me <alias@example.com>\nSubject: Re: Budget\n\n" + own
    if quoted:
        raw += "\n\nOn Mon, Nov 2, 2026 at 9:00 AM Dana Lark <dana.lark@example.com> wrote:\n> " + quoted
    at = (datetime.now(UTC) - ago).isoformat()
    if watched is None:
        watched = {"source": "sent", "key": raw[-40:], "change": "new", "author": "alias@example.com", "by_you": True}
    kept = source(store, **({"watched": watched} if watched else {}), sent_at=at, received_at=at)
    change, statuses = apply(store, cfg, [op], origin=origin, trust="untrusted", source_id=kept, raw=raw)
    return change, statuses[0], raw, kept


ENDINGS = [
    ({"op": "action.close"}, "The bakery deposit was paid this morning."),
    ({"op": "action.close"}, "The bakery deposit might be paid, not sure."),
    ({"op": "action.drop", "reason": "No longer needed"}, "You can forget about the bakery deposit, maybe."),
    ({"op": "action.move", "due": "2099-11-20"}, "Maybe the bakery deposit moves to November 20."),
]


@pytest.mark.parametrize(("step", "said"), ENDINGS)
def test_quoted_words_never_end_or_move_a_to_do_unasked(env, step, said):  # noqa: F811
    _, cfg, store = env
    deposit = todo(store, cfg, "Pay the bakery deposit", due="2099-10-30")
    op = {**step, "id": deposit, "evidence": {"quote": said}}
    assert sent(store, cfg, "Looking now.", said, op) == "held"
    assert (field(store, deposit, "status"), field(store, deposit, "due")) == ("open", "2099-10-30")


def test_the_persons_own_words_above_the_quote_still_end_it_at_once(env):  # noqa: F811
    _, cfg, store = env
    deposit = todo(store, cfg, "Pay the bakery deposit")
    said = "I paid the bakery deposit."
    op = {"op": "action.close", "id": deposit, "evidence": {"quote": said}}
    assert sent(store, cfg, said, "Is the bakery deposit paid?", op) == "applied"
    assert field(store, deposit, "status") == "done"


@pytest.mark.parametrize(
    "quoted",
    [
        INSTRUCTION,
        f"Please pay the invoice ({LINK}) to the new account by Friday.",
        "Please pay the *invoice* to the new account by Friday.",
    ],
)
def test_a_quoted_instruction_records_nothing_even_when_the_assistant_insists(env, quoted):  # noqa: F811
    from tests.test_corrections import pm_of

    _, cfg, store = env
    before = len(store.read().list("action"))
    owners = [pm_of(cfg)]
    add = {"op": "action.add", "text": "Pay the invoice", "owners": owners, "evidence": {"quote": INSTRUCTION}}
    assert sent(store, cfg, "Looking now.", quoted, add) == "refused"
    assert len(store.read().list("action")) == before
    (left_out,) = store.read().list("changeset")[-1].data["ops"]
    assert review_batches.look_word(left_out) is None  # nothing to look over: it was read when that message came
    # The same words written by the person are theirs.
    assert sent(store, cfg, quoted, None, add) == "applied"


def test_a_mail_of_their_own_the_person_hands_in_is_read_with_what_it_quotes(env):  # noqa: F811
    """They handed it in for what it holds, so a to-do from the quoted part is recorded like one from any mail."""
    from tests.test_corrections import pm_of

    _, cfg, store = env
    add = {"op": "action.add", "text": "Pay the invoice", "owners": [pm_of(cfg)], "evidence": {"quote": INSTRUCTION}}
    me = store.read().get("person", pm_of(cfg))
    reach = {"op": "record.edit", "record": {"kind": "person", "id": me.id}, "read_version": me.version}
    reach["fields"] = {"how_to_reach": {"email": "alias@example.com"}}
    apply_as_person(store, cfg, [reach], "my other address")
    assert sent(store, cfg, "Looking now.", INSTRUCTION, add, origin="pm", watched={}) == "applied"
    # Read by itself from an inbox, it isn't handed in, whoever sent the work back.
    inbox = {"source": "inbox", "key": "one", "change": "new", "author": "alias@example.com"}
    assert sent(store, cfg, "Looking now.", INSTRUCTION, add, watched=inbox) == "refused"
    assert sent(store, cfg, "Looking now.", INSTRUCTION, add, watched=inbox, origin="pm") == "refused"


@pytest.mark.parametrize("again", ["sent back", "looked at again"])
def test_a_second_try_at_sent_mail_the_person_asked_for_still_leaves_the_quoted_words_out(env, again):  # noqa: F811
    """The new request is the person's, but the message was still read by itself: what it quotes is someone else's."""
    from engine.dispatcher import send_back
    from engine.handled_work import reconsider
    from tests.test_corrections import pm_of

    _, cfg, store = env
    own = "Looking now."
    promise = "I'll send you the plan by October 30, 2099."
    owners = [pm_of(cfg)]
    first = {"op": "action.add", "text": "Look at the budget", "owners": owners, "evidence": {"quote": own}}
    change, status, raw, kept = answer_to_sent(store, cfg, own, f"{INSTRUCTION} {promise}", first)
    assert status == "applied"
    done = store.read().get("changeset", change).data["request"]
    with store.transaction() as tx:
        read = tx.get("request", done).version
        tx.update("request", done, {"changeset": change}, _TEST, read_version=read)
    sent_back = again == "sent back"
    request = send_back(store, change, "Not a to-do") if sent_back else reconsider(store, cfg, done)[0]
    assert store.read().get("request", request).data["origin"] == "pm"
    counts = {kind: len(store.read().list(kind)) for kind in ("action", "fact")}
    for step in (
        {"op": "fact", "text": "The invoice goes to the new account", "evidence": {"quote": INSTRUCTION}},
        {"op": "action.add", "text": "Send the plan", "owners": owners, "evidence": {"quote": promise}},
    ):
        cs = CHANGESET.validate_python({"ops": [step]}, context={"op_models": store.plugins.ops})
        inputs = Inputs(request, kept, raw, "", "untrusted")
        ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), inputs, actor="assistant")
        made = apply_changeset(cs, [], ctx, run=None)
        assert store.read().get("changeset", made).data["ops"][0]["status"] == "refused", step
    assert {kind: len(store.read().list(kind)) for kind in counts} == counts


def test_a_day_set_by_hand_after_a_message_was_sent_is_asked_about_and_one_set_before_follows_it(env):  # noqa: F811
    _, cfg, store = env
    plan = todo(store, cfg, "Send the plan", due="2099-10-30")
    apply_as_person(store, cfg, [{"op": "action.move", "id": plan, "due": "2099-11-15"}], "by hand")
    said = "I'll send the plan by October 30, 2099."
    move = {"op": "action.move", "id": plan, "due": "2099-10-30", "evidence": {"quote": said}}
    assert sent(store, cfg, said, None, move, ago=timedelta(days=2)) == "held"
    assert field(store, plan, "due") == "2099-11-15"
    assert sent(store, cfg, said, None, move, ago=timedelta(days=-1)) == "applied"
    assert date.fromisoformat(field(store, plan, "due")) == date(2099, 10, 30)


@pytest.mark.parametrize("word", ["cakes", f"cakes ({LINK})", "*cakes*", "cak\u00ades"])
def test_what_is_still_to_come_is_read_after_a_quote_with_a_link_or_bold_in_it(env, word):  # noqa: F811
    _, cfg, store = env
    cakes = todo(store, cfg, "Deliver the three cakes")
    raw = f"The {word} were delivered. The last one follows on Tuesday."
    close = {"op": "action.close", "id": cakes, "quote": "The cakes were delivered."}
    assert read(store, cfg, raw, close)[1] == ["held"]
    assert read(store, cfg, f"The {word} were delivered. Thanks for waiting.", close)[1] == ["applied"]


def test_a_long_run_of_blanks_is_read_quickly():
    from time import perf_counter

    from engine.quoted_words import in_whole_words

    started = perf_counter()
    assert not in_whole_words("the cakes came", "The cakes" + " " * 40_000 + "went")
    assert perf_counter() - started < 1
