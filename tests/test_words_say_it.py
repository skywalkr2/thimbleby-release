"""A step an input's own words plainly say is done at once, with Undo; one that only looks like a match is one question
(design 6.7, "Act, or ask one thing"; S-1975). What the person made is asked about whatever the words say. Names come
from the fixtures; the to-dos and messages are made up."""

from __future__ import annotations

import pytest

from engine.applier import undo
from engine.storage import Store
from engine.workspace import init_workspace
from tests.conftest import DEMO_B
from tests.test_corrections import pm_of
from tests.test_knowledge_records import apply, source
from tests.test_made_record_holds import written

MAIL_SOURCE = "inbox"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


def todo(store, cfg, text, **fields) -> str:
    """A to-do the assistant read from a message."""
    data = {"text": text, "owners": [{"person": pm_of(cfg)}], "status": "open", "source": source(store), **fields}
    return written(store, "action", data)


def read(store, cfg, raw, *ops, **fields):
    """The ops as read from a message of these words: each one's status."""
    ops = [{"evidence": {"quote": op.pop("quote", raw)}, **op} for op in map(dict, ops)]
    cs_id, statuses = apply(
        store, cfg, ops, origin="input", trust="untrusted", source_id=source(store, **fields), raw=raw
    )
    return cs_id, statuses


def field(store, action, name):
    return store.read().get("action", action).data.get(name)


# ---- done, dropped, moved, partly done, taken off hold ------------------------------------------------------


@pytest.mark.parametrize(
    "words",
    [
        "The bakery deposit was paid this morning.",
        "Hello all. The bakery deposit is paid, and the menu comes next week.",
    ],
)
def test_words_that_say_a_to_do_is_done_close_it_and_undo_opens_it_again(env, words):
    ws, cfg, store = env
    deposit = todo(store, cfg, "Pay the bakery deposit")
    cs_id, statuses = read(store, cfg, words, {"op": "action.close", "id": deposit})
    assert statuses == ["applied"]
    assert field(store, deposit, "status") == "done"
    undo(store, cs_id)
    assert field(store, deposit, "status") == "open"


@pytest.mark.parametrize(
    "words",
    [
        "The bakery deposit will be paid on Friday.",
        "If the bakery deposit is paid, tell me.",
        "Is the bakery deposit paid?",
        "The bakery deposit isn't paid yet.",
        "The bakery deposit might be done.",
        "Please get the bakery deposit paid.",
        "The bakery deposit is closed.",
        "The menu is finished, and the bakery deposit comes next.",
        "Payment received.",
    ],
)
def test_words_that_only_look_like_an_ending_are_a_question(env, words):
    _, cfg, store = env
    deposit = todo(store, cfg, "Pay the bakery deposit")
    _, statuses = read(store, cfg, words, {"op": "action.close", "id": deposit})
    assert statuses == ["held"], words
    assert field(store, deposit, "status") == "open"


@pytest.mark.parametrize(
    ("message", "closed"),
    [
        ("The first two illustrations were sent. The last one follows on Tuesday.", False),
        ("The two illustrations were sent.", False),
        ("The illustrations were sent. The last one follows on Tuesday.", False),
        ("Some of the illustrations were sent.", False),
        ("All three illustrations were sent. Thanks for waiting.", True),
        ("The illustrations were sent. Thanks for waiting.", True),
    ],
)
def test_words_that_say_a_part_came_never_close_the_whole(env, message, closed):
    _, cfg, store = env
    pictures = todo(store, cfg, "Send the three illustrations")
    said = message.split(". ")[0].rstrip(".") + "."
    _, statuses = read(store, cfg, message, {"op": "action.close", "id": pictures, "quote": said})
    assert statuses == ["applied" if closed else "held"], message


def test_words_that_fit_two_to_dos_are_a_question_and_the_messages_title_can_tell_which(env):
    _, cfg, store = env
    bakery = todo(store, cfg, "Pay the bakery deposit")
    todo(store, cfg, "Pay the florist deposit")
    close = {"op": "action.close", "id": bakery}
    assert read(store, cfg, "The deposit is paid.", close)[1] == ["held"]
    assert read(store, cfg, "It is paid.", close, title="Florist deposit")[1] == ["held"]
    assert read(store, cfg, "It is paid.", close, title="Re: Bakery deposit")[1] == ["applied"]


def test_words_that_say_it_is_no_longer_needed_drop_it_even_when_someone_was_told(env):
    _, cfg, store = env
    crates = todo(store, cfg, "Collect the crates", told={pm_of(cfg): "2026-10-01"})
    drop = {"op": "action.drop", "id": crates, "reason": "The hall has its own."}
    assert read(store, cfg, "The crates might not be needed.", drop)[1] == ["held"]
    assert read(store, cfg, "The crates are no longer needed.", drop)[1] == ["applied"]
    assert field(store, crates, "status") == "dropped"


def test_a_to_do_someone_else_was_told_about_is_only_dropped_by_itself_when_it_is_they_who_say_so(env):
    _, cfg, store = env
    told, address = someone_with(store, True)
    chairs = todo(store, cfg, "Collect the chairs", told={told.id: "2026-10-01"})
    drop = {"op": "action.drop", "id": chairs, "reason": "The hall has its own."}
    words = "The chairs are no longer needed."
    cs_id, statuses = read(store, cfg, words, drop)
    assert statuses == ["held"], "they would go on collecting the chairs"
    assert [p["check"] for p in store.read().get("changeset", cs_id).data["ops"][0]["problems"]] == ["reached-confirm"]
    assert read(store, cfg, words, drop, **from_sender(address))[1] == ["applied"]


def test_a_day_the_words_give_moves_it_and_a_doubtful_one_asks(env):
    _, cfg, store = env
    proof = todo(store, cfg, "Check the poster proof", due="2026-10-14")
    move = {"op": "action.move", "id": proof, "due": "2026-10-20"}
    assert read(store, cfg, "The poster proof may slip to 2026-10-20, not sure.", move)[1] == ["held"]
    assert read(store, cfg, "The poster proof moved.", move)[1] == ["held"]
    assert read(store, cfg, "The poster proof is now due on 2026-10-20.", move)[1] == ["applied"]
    assert field(store, proof, "due") == "2026-10-20"


def test_part_done_keeps_what_is_left_only_in_the_words_of_the_message_or_the_to_do(env):
    _, cfg, store = env
    both = todo(store, cfg, "Send the menu and the seating plan")
    part = {"op": "action.part", "id": both, "delivered": "The menu", "left": "Wire the balance to the caterer"}
    words = "The menu is sent, and the seating plan comes later."
    assert read(store, cfg, words, part)[1] == ["held"]
    assert read(store, cfg, words, {**part, "left": "Send the seating plan"})[1] == ["applied"]
    assert field(store, both, "text") == "Send the seating plan"


def test_what_a_to_do_waited_for_arriving_takes_it_off_hold(env):
    _, cfg, store = env
    held = todo(store, cfg, "Print the posters", on_hold={"waiting_for": "the signed proof", "since": "2026-10-01"})
    back = {"op": "action.unhold", "id": held}
    assert read(store, cfg, "The signed proof should arrive soon.", back)[1] == ["held"]
    assert read(store, cfg, "The signed proof arrived today.", back)[1] == ["applied"]
    assert field(store, held, "on_hold") is None


def test_words_that_say_who_takes_a_to_do_over_change_its_owner(env):
    _, cfg, store = env
    other = next(p for p in store.read().list("person") if p.id != pm_of(cfg))
    chairs = todo(store, cfg, "Rent the chairs")
    owners = {"op": "action.owners", "id": chairs, "owners": [other.data["full_name"]]}
    assert read(store, cfg, f"Perhaps {other.data['full_name']} could rent the chairs.", owners)[1] == ["held"]
    assert read(store, cfg, f"{other.data['full_name']} rents the chairs instead.", owners)[1] == ["applied"]
    assert field(store, chairs, "owners")[0]["person"] == other.id


def test_words_that_say_how_often_make_a_to_do_repeat(env):
    _, cfg, store = env
    report = todo(store, cfg, "Send the stock report", due="2026-10-16")
    repeat = {"op": "action.repeat", "id": report, "words": "every Friday"}
    assert read(store, cfg, "Maybe we do the stock report every Friday.", repeat)[1] == ["held"]
    assert read(store, cfg, "The stock report goes out every Friday.", repeat)[1] == ["applied"]
    assert field(store, report, "repeat")


# ---- whose record it is, and who says it --------------------------------------------------------------------


def test_a_to_do_the_person_made_is_asked_about_however_plain_the_words(env):
    _, cfg, store = env
    mine = written(
        store,
        "action",
        {"text": "Pay the bakery deposit", "owners": [{"person": pm_of(cfg)}], "status": "open"},
        actor="pm",
        trust="trusted",
    )
    for op in (
        {"op": "action.close", "id": mine},
        {"op": "action.move", "id": mine, "due": "2026-10-20"},
    ):
        assert read(store, cfg, "The bakery deposit is paid, on 2026-10-20.", op)[1] == ["held"]


def test_a_mail_from_a_sender_nobody_knows_never_ends_a_to_do_by_itself(env):
    _, cfg, store = env
    known = next(
        (p, v)
        for p in store.read().list("person")
        for vs in (p.data.get("how_to_reach") or {}).values()
        for v in (vs if isinstance(vs, list) else [vs])
        if "@" in v
    )
    deposit = todo(store, cfg, "Pay the bakery deposit")
    close = {"op": "action.close", "id": deposit}

    def mail(author, verified=None):
        watched = {"source": MAIL_SOURCE, "key": "m", "change": "new", "by_you": False, "author": author}
        return {
            "kind": "watched:mail",
            "sent_at": "2026-10-12T09:00:00+00:00",
            "watched": {**watched, "sender_verified": verified},
        }

    words = "The bakery deposit was paid."
    known_as = f"{known[0].data['full_name']} <{known[1]}>"
    assert read(store, cfg, words, close, **mail("A Stranger <someone@elsewhere.example>"))[1] == ["held"]
    assert read(store, cfg, words, close, **mail(known_as, verified=False))[1] == ["held"]
    # A forged mail that gives no sent time is still a mail, never something the person handed in.
    undated = {**mail(known_as, verified=False), "sent_at": None}
    assert read(store, cfg, words, close, **undated)[1] == ["held"]
    stranger = {**mail("A Stranger <someone@elsewhere.example>"), "sent_at": None}
    assert read(store, cfg, words, close, **stranger)[1] == ["held"]
    assert read(store, cfg, words, close, **mail(known_as))[1] == ["applied"]


# ---- a project ----


def test_a_project_the_words_say_ended_ends_with_its_items_and_one_item_of_the_persons_makes_it_a_question(env):
    from tests.test_project_ending import ending

    _, cfg, store = env
    done = ending(cfg, store)
    names = ("Orchard supper", "Lantern walk")
    for name, item_by in zip(names, ("assistant", "pm"), strict=True):
        project = written(store, "project", {"name": name})
        item = written(
            store,
            "action",
            {"text": "Count the tables", "owners": [{"person": pm_of(cfg)}], "status": "open", "project": project},
            actor=item_by,
            trust="untrusted" if item_by == "assistant" else "trusted",
        )
        end = {"op": "record.set", "kind": "project", "id": project, "field": "status", "value": done}
        assert set(read(store, cfg, f"The {name} will be over on Friday.", end)[1]) == {"held"}
        cs_id, statuses = read(store, cfg, f"The {name} is over.", end)
        wanted = "applied" if item_by == "assistant" else "held"
        assert len(statuses) == 2 and set(statuses) == {wanted}, name
        assert field(store, item, "status") == ("dropped" if wanted == "applied" else "open")
        if wanted == "applied":
            undo(store, cs_id)
            assert field(store, item, "status") == "open"


# ---- what is kept about someone ----


def someone_with(store, has_address):
    """A person whose name nobody else shares, with an email address or with no detail at all, and their address."""
    from engine.contacts import all_values

    people = store.read().list("person")
    for p in people:
        address = next((v for v in all_values(p.data.get("how_to_reach")) if "@" in v), "")
        if bool(address) == has_address and p.data["full_name"].count(" ") == 1:
            return p, address
    raise AssertionError("the workspace has no such person")


def newcomer(store, name="Wren Harrow"):
    return written(store, "person", {"full_name": name}, actor="pm", trust="trusted")


def from_sender(author, verified=True):
    watched = {"source": MAIL_SOURCE, "key": "m", "change": "new", "by_you": False, "author": author}
    return {
        "kind": "watched:mail",
        "sent_at": "2026-10-12T09:00:00+00:00",
        "watched": {**watched, "sender_verified": verified},
    }


def phone(person, value="555 0142"):
    return {"op": "person.contact", "person": person, "kind": "phone", "value": value}


def test_a_way_to_reach_someone_known_is_added_and_undo_takes_it_out(env):
    _, cfg, store = env
    who = newcomer(store)
    sender, address = someone_with(store, True)
    mail = from_sender(f"{sender.data['full_name']} <{address}>")
    cs_id, statuses = read(store, cfg, "You can call Wren Harrow on 555 0142.", phone(who), **mail)
    assert statuses == ["applied"]
    assert "555 0142" in str(store.read().get("person", who).data["how_to_reach"])
    undo(store, cs_id)
    assert not store.read().get("person", who).data.get("how_to_reach")


def test_a_first_phone_number_is_added_beside_an_address_the_person_typed(env):
    _, cfg, store = env
    known, address = someone_with(store, True)
    who = known.data["full_name"]
    words, mail = f"You can call {who} on 555 0142.", from_sender(f"{who} <{address}>")
    assert "phone" not in known.data["how_to_reach"]
    assert read(store, cfg, words, phone(known.id), **mail)[1] == ["applied"]
    reach = store.read().get("person", known.id).data["how_to_reach"]
    assert address in str(reach) and "555 0142" in str(reach)


def test_a_way_to_reach_someone_is_a_question_when_it_is_beside_another_or_not_sure(env):
    _, cfg, store = env
    who = newcomer(store)
    newcomer(store, "Robin Vale")
    sender, address = someone_with(store, True)
    known = f"{sender.data['full_name']} <{address}>"
    plain = "You can call Wren Harrow on 555 0142."
    for words, mail in (
        (plain, from_sender(known, verified=None)),
        (plain, from_sender(known, verified=False)),
        (plain, from_sender("A Stranger <someone@elsewhere.example>")),
        (plain, {}),
        ("Maybe call Wren Harrow on 555 0142.", from_sender(known)),
        ("Wren Harrow or Robin Vale is on 555 0142.", from_sender(known)),
        ("Call Wren on 555 0142.", from_sender(known)),
    ):
        assert read(store, cfg, words, phone(who), **mail)[1] == ["held"], (words, mail)
    assert read(store, cfg, plain, phone(who), **from_sender(known))[1] == ["applied"]
    other = "The new number for Wren Harrow is 555 0199."
    assert read(store, cfg, other, phone(who, "555 0199"), **from_sender(known))[1] == ["held"]
    assert "555 0199" not in str(store.read().get("person", who).data["how_to_reach"])


def test_how_long_a_to_do_takes_is_kept_when_the_words_say_it_and_never_over_what_is_there(env):
    _, cfg, store = env
    speech = todo(store, cfg, "Write the speech")

    def takes(minutes, words):
        op = {"op": "record.set", "kind": "action", "id": speech, "field": "effort_minutes", "value": minutes}
        return read(store, cfg, words, op)

    assert takes(120, "The speech might take two hours.")[1] == ["held"]
    cs_id, statuses = takes(120, "The speech takes two hours.")
    assert statuses == ["applied"] and field(store, speech, "effort_minutes") == 120
    assert takes(60, "The speech takes one hour.")[1] == ["held"]
    undo(store, cs_id)
    assert field(store, speech, "effort_minutes") is None


def test_who_someone_is_to_the_person_is_kept_from_a_sender_who_is_proven(env):
    _, cfg, store = env
    who = newcomer(store)
    sender, address = someone_with(store, True)
    op = {"op": "record.set", "kind": "person", "id": who, "field": "relation", "value": "our florist"}
    words, known = "Wren Harrow is our florist now.", f"{sender.data['full_name']} <{address}>"
    assert read(store, cfg, words, op, **from_sender(known, verified=None))[1] == ["held"]
    assert read(store, cfg, words, op, **from_sender(known))[1] == ["applied"]
    assert store.read().get("person", who).data["relation"] == "our florist"


def test_a_reminder_for_a_day_a_message_gives_is_set_at_once(env):
    _, cfg, store = env
    deposit = todo(store, cfg, "Pay the bakery deposit")
    op = {
        "op": "record.set",
        "kind": "action",
        "id": deposit,
        "field": "remind_at",
        "value": "2026-10-20T09:00:00+00:00",
    }
    assert read(store, cfg, "The bakery deposit is due on 2026-10-21.", op)[1] == ["applied"]
    assert field(store, deposit, "remind_at")
