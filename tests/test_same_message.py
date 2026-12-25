"""What counts as one message or thread when the person moves "all from this message" (S-2292): the mail's own ids,
and a reply's sender and subject only when its ids say nothing and it came within a few days. It is found through
indexes from the item's own mail, so what it reads doesn't grow with what is kept, and nothing is worked out for a
count."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from engine import filing, since_yesterday
from engine.names import People
from engine.storage import WriteContext
from engine.storage import store as store_module
from tests import test_sides as shared
from tests.test_sides import BUSINESS_ID, NOW

base, env = shared.base, shared.env
ASSISTANT = WriteContext(actor="assistant", trust="untrusted", op="test.same_message")
SHOP = "The Shop <shop@example.com>"


def mail(store, key, *, title="Weekly summary", sender=SHOP, refs=(), days=0, box="box", own_id=None):
    """A made-up mail as a read of a mailbox keeps it, and the input made of it."""
    when = (NOW + timedelta(days=days)).isoformat()
    message = {
        "sender": sender,
        "received": when,
        "message_id": own_id or f"<{key}@example.com>",
        "references": list(refs),
    }
    with store.transaction() as tx:
        snap = {"source": box, "key": key, "title": title, "content_hash": key, "seen_at": when, "message": message}
        tx.create("snapshot", snap, ASSISTANT)
        source = {
            "received_at": when,
            "kind": "watched:mail",
            "title": title,
            "content_hash": key,
            "trust": "untrusted",
            "watched": {"source": box, "key": key, "change": "new"},
        }
        return tx.create("source", source, ASSISTANT).id


def todo(store, source, text="Look at it", kind="action"):
    data = {"text": text, "project": BUSINESS_ID, "source": source}
    if kind == "action":
        data["owners"] = [{"person": shared.ME}]
    with store.transaction() as tx:
        return tx.create(kind, data, ASSISTANT).id


def with_it(env, item):
    _, cfg, store = env
    return {i for _, i, _ in filing.siblings(store.read(), cfg, "action", item)}


def test_mails_under_one_fixed_subject_are_not_one_message(env):
    """The finding: four weekly summaries, a to-do from each, and "All 4 from this message" moved them all."""
    _, _, store = env
    items = [todo(store, mail(store, f"w{n}", days=-n * 7)) for n in range(4)]
    items += [todo(store, mail(store, "again", days=0))]  # two on the same day are still two mails
    assert [with_it(env, i) for i in items] == [set()] * 5


def test_a_thread_is_found_by_its_ids_whatever_its_subject_and_however_old(env):
    _, _, store = env
    first = todo(store, mail(store, "a", title="The hall", days=-90))
    reply = todo(
        store,
        mail(store, "b", title="Re: The hall", refs=["<a@example.com>"], days=-40, sender="Kit <kit@example.com>"),
    )
    later = todo(store, mail(store, "c", title="New subject", refs=["<a@example.com>", "<b@example.com>"]))
    # This one names only the mail it answers, which itself names what began the thread.
    last = todo(store, mail(store, "d", title="Re: New subject", refs=["<c@example.com>"], days=1))
    other = todo(store, mail(store, "e", title="The hall"))
    everything = {first, reply, later, last}
    for item in everything:
        assert with_it(env, item) == everything - {item}
    assert with_it(env, other) == set()


def test_two_mailboxes_that_hold_the_same_mail_hold_one_message(env):
    _, _, store = env
    one = todo(store, mail(store, "a"))
    two = todo(store, mail(store, "b", box="other-box", own_id="<a@example.com>"))
    assert with_it(env, one) == {two}


@pytest.mark.parametrize(
    ("title", "days", "refs", "together"),
    [
        ("Re: The hall", 2, (), True),
        ("AW: The hall", 2, (), True),
        ("Re: The hall", 2, ("<nobody-kept-this@example.com>",), True),
        ("Re: The hall", 30, (), False),
        ("The hall", 1, (), False),
        ("Re: Another hall", 1, (), False),
    ],
)
def test_sender_and_subject_count_only_for_a_reply_within_a_few_days(env, title, days, refs, together):
    _, _, store = env
    first = todo(store, mail(store, "a", title="The hall"))
    second = todo(store, mail(store, "b", title=title, days=days, refs=refs))
    assert with_it(env, first) == ({second} if together else set())
    assert with_it(env, second) == ({first} if together else set())


def test_a_reply_whose_ids_name_another_kept_thread_is_never_joined_by_its_subject(env):
    _, _, store = env
    first = todo(store, mail(store, "a", title="The hall"))
    mail(store, "z", title="The hall", days=-1)
    elsewhere = todo(store, mail(store, "b", title="Re: The hall", days=1, refs=["<z@example.com>"]))
    assert with_it(env, first) == set() and with_it(env, elsewhere) == set()


def test_what_was_handed_in_goes_with_what_came_from_the_same_input(env):
    _, _, store = env
    with store.transaction() as tx:
        pasted = tx.create(
            "source",
            {"received_at": NOW.isoformat(), "kind": "pasted", "title": "x", "content_hash": "x", "trust": "untrusted"},
            ASSISTANT,
        ).id
    one, two, note = todo(store, pasted), todo(store, pasted), todo(store, pasted, kind="note")
    assert with_it(env, one) == {two, note}


def rows_parsed(monkeypatch, work):
    """How many records are read out of the database and parsed while `work` runs."""
    count = [0]
    before = store_module._stored

    def counted(row):
        count[0] += 1
        return before(row)

    with monkeypatch.context() as patched:
        patched.setattr(store_module, "_stored", counted)
        work()
    return count[0]


def test_what_it_reads_does_not_grow_with_what_is_kept(env, monkeypatch):
    _, cfg, store = env
    item = todo(store, mail(store, "a", title="The hall"))
    todo(store, mail(store, "b", title="Re: The hall", refs=["<a@example.com>"]))

    def look():
        with store.read_scope():
            assert len(filing.siblings(store.read(), cfg, "action", item)) == 1

    few = rows_parsed(monkeypatch, look)
    for n in range(60):
        source = mail(store, f"more-{n}", title=f"Thing {n}", sender=f"Someone {n} <s{n}@example.com>")
        todo(store, source, kind="fact" if n % 2 else "note")
        todo(store, source)
    assert rows_parsed(monkeypatch, look) == few


def added(env, count):
    """`count` to-dos the assistant added in one change an hour ago, each from a mail of its own."""
    _, _, store = env
    sources = [mail(store, f"n{n}", title=f"Thing {n}") for n in range(count)]
    with store.transaction() as tx:
        asked = {"task": "notes", "origin": "input", "state": "done", "created_at": NOW.isoformat()}
        change = {
            "request": tx.create("request", asked, ASSISTANT).id,
            "status": "applied",
            "trust": "untrusted",
            "created_at": (NOW - timedelta(hours=1)).isoformat(),
        }
        made = tx.create("changeset", change, ASSISTANT)
        within = replace(ASSISTANT, changeset=made.id)
        ops = []
        for n, source in enumerate(sources):
            data = {
                "text": f"Look at {n}",
                "project": BUSINESS_ID,
                "source": source,
                "owners": [{"person": shared.ME}],
            }
            records = [{"kind": "action", "id": tx.create("action", data, within).id}]
            op = {"op": "action.add", "text": data["text"]}
            ops.append({"index": n, "status": "applied", "op": op, "records": records})
        tx.update("changeset", made.id, {"ops": ops}, ASSISTANT, read_version=made.version)


def test_a_count_of_what_is_new_works_out_no_message(env, monkeypatch):
    """Today counts the list; only the list itself says what came with what."""
    ws, cfg, store = env
    added(env, 3)
    asked = []
    real = filing.siblings
    monkeypatch.setattr(filing, "siblings", lambda *a, **k: asked.append(a) or real(*a, **k))
    people = People(store, cfg)
    counted = since_yesterday.listed(ws, store.read(), cfg, people, NOW, with_names=False)
    assert len(counted.unseen) == 3 and asked == []
    since_yesterday.build(ws, store.read(), cfg, people, NOW, named_acts=frozenset({"closed"}))
    assert asked == []
    shown = since_yesterday.listed(ws, store.read(), cfg, people, NOW)
    assert len(asked) == 3 and all(e.filed and e.filed["same_message"] == 0 for e in shown.entries)
