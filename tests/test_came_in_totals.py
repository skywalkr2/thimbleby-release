"""Came in says how much came in (S-2273, design 7.7): the list is cut at the most Today lists, and the count of every
message comes with it, for the side asked for and for each mailbox; the side is applied before the cut; and the time the
person was away is read whole, however long ago it began. The mailboxes and messages are made up."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
import yaml
from fastapi.testclient import TestClient

from engine.config import load_config
from engine.storage import WriteContext
from engine.today import arrived
from tests import test_sides as shared
from tests.test_sides import BUSINESS_ID, PERSONAL_ID

base, env = shared.base, shared.env

NOW = datetime.fromisoformat("2026-10-26T09:30:00+00:00")  # a Monday
FRIDAY = datetime.fromisoformat("2026-10-23T19:00:00+00:00")
OPENS = datetime.fromisoformat("2026-10-26T08:30:00+00:00")
WATCH = WriteContext(actor="watcher", trust="untrusted", op="test.mail")


@pytest.fixture
def mailboxes(env):
    """A busy mailbox of the business side, a quiet personal one, and one that serves no side."""
    ws, cfg, store = env
    source = {"connector": "fake", "settings": {"items": []}}
    served = {"shop": [BUSINESS_ID], "home": [PERSONAL_ID], "list": []}
    sources = [{**source, "id": key, "label": key.title(), "sides": sides} for key, sides in served.items()]
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump({"version": 1, "sources": sources}), encoding="utf-8")
    cfg.files["watch"] = load_config(ws.config_dir, env={}).files["watch"]
    return ws, cfg, store


def came(store, source: str, *times: datetime, **message) -> None:
    with store.transaction() as tx:
        for at in times:
            key = f"{source}-{at.isoformat()}"
            seen = {"source": source, "key": key, "title": key, "seen_at": at.isoformat(), "content_hash": "0" * 64}
            tx.create("snapshot", {**seen, "message": {"received": at.isoformat(), **message}}, WATCH)


def minutes_ago(first: int, how_many: int) -> list[datetime]:
    return [NOW - timedelta(minutes=first + n) for n in range(how_many)]


def test_the_count_is_every_message_and_a_side_is_applied_before_the_list_is_cut(mailboxes):
    _, cfg, store = mailboxes
    most = cfg.ui.today.mail_max
    came(store, "shop", *minutes_ago(1, most + 28))
    came(store, "home", *minutes_ago(600, 2))
    came(store, "list", *minutes_ago(700, 1))
    everything = arrived(store, cfg, NOW)
    assert len(everything.items) == most and everything.total == most + 31
    assert everything.mailboxes == {"shop": most + 28, "home": 2, "list": 1}
    personal = arrived(store, cfg, NOW, side=PERSONAL_ID)
    assert [a.source for a in personal.items] == ["home", "home", "list"] and personal.total == 3
    assert personal.mailboxes == {"home": 2, "list": 1}
    assert arrived(store, cfg, NOW, side=BUSINESS_ID).total == most + 29


def test_a_message_two_mailboxes_hold_is_counted_once(mailboxes):
    _, cfg, store = mailboxes
    came(store, "shop", *minutes_ago(5, 1), message_id="<one@example.com>")
    came(store, "home", *minutes_ago(5, 1), message_id="<ONE@example.com>")
    inbox = arrived(store, cfg, NOW)
    assert inbox.total == sum(inbox.mailboxes.values()) == 1 and len(inbox.items[0].also_in) == 1
    assert arrived(store, cfg, NOW, side=PERSONAL_ID).mailboxes == {"home": 1}


def test_the_time_away_is_read_from_its_first_moment_to_its_last(mailboxes):
    ws, cfg, store = mailboxes
    away = [FRIDAY, FRIDAY + timedelta(hours=16), OPENS - timedelta(hours=11), OPENS]
    came(store, "shop", FRIDAY - timedelta(minutes=1), *away, OPENS + timedelta(minutes=5))
    inbox = arrived(store, cfg, NOW, since=FRIDAY, until=OPENS)
    assert [a.received for a in inbox.items] == [at.isoformat() for at in reversed(away)]
    assert inbox.total == 4 and arrived(store, cfg, NOW).total == 3


def test_the_route_takes_the_span_and_the_side_and_refuses_what_it_cant_read(mailboxes):
    from api.app import create_app

    ws, cfg, store = mailboxes
    came(store, "shop", FRIDAY, OPENS)
    came(store, "home", FRIDAY + timedelta(hours=1))
    with TestClient(create_app(ws, cfg, "t", start_worker=False)) as client:
        client.headers["Authorization"] = "Bearer t"
        address = f"{cfg.server.base_path.rstrip('/')}/api/today/arrived"
        span = {"from": FRIDAY.isoformat(), "to": OPENS.isoformat()}
        found = client.get(address, params=span).json()
        assert found["total"] == 3 and {m["source"]: m["count"] for m in found["mailboxes"]} == {"shop": 2, "home": 1}
        one_side = client.get(address, params={**span, "side": PERSONAL_ID}).json()
        assert [m["source"] for m in one_side["items"]] == ["home"] and one_side["total"] == 1
        assert client.get(address, params={"side": "nobody"}).status_code == 422
        assert client.get(address, params={"from": "last week"}).status_code == 422


def test_a_weekends_away_row_on_monday_opens_all_of_what_it_speaks_of(tmp_path):
    """The row says since when; the list asked for with the row's own times holds the message that caused it and every
    one after it, though most are older than the hours the card usually shows."""
    from tests import test_release_hours as hours

    ws, cfg, store = hours.build(tmp_path)
    try:
        evening, monday = hours.at(hours.FRIDAY, 18), hours.at(hours.FRIDAY + timedelta(days=3), 9, 5)
        hours.asks_go(store, evening)
        came(store, "shop", evening, *(evening + timedelta(hours=9 * n) for n in range(1, 7)))
        (away,) = hours.lines((ws, cfg, store), monday, kinds={"away"})
        since, until = (datetime.fromisoformat(moment) for moment in (away.at, away.since))
        inbox = arrived(store, cfg, monday, since=since, until=until)
        assert inbox.total == 7 and inbox.items[-1].received == evening.isoformat()
        assert arrived(store, cfg, monday).total < 7, "the usual hours hold only some of them"
    finally:
        store.close()


def test_mail_i_sent_never_came_in(mailboxes):
    """S-2820: a message the person sent is no row and is not counted, and a conversation they wrote in last stands by
    the newest message from somebody else."""
    ws, cfg, store = mailboxes
    data = yaml.safe_load((ws.config_dir / "watch.yaml").read_text(encoding="utf-8"))
    data["sources"].append({**data["sources"][0], "id": "shop-sent", "label": "Shop sent", "role": "sent"})
    (ws.config_dir / "watch.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    cfg.files["watch"] = load_config(ws.config_dir, env={}).files["watch"]
    first, answer, later = NOW - timedelta(hours=3), NOW - timedelta(hours=2), NOW - timedelta(hours=1)
    came(store, "shop", first, sender="Ana <ana@example.com>", message_id="<q@example.com>")
    came(
        store,
        "shop-sent",
        answer,
        sender="me@example.com",
        message_id="<a@example.com>",
        references=["<q@example.com>"],
    )
    found = arrived(store, cfg, NOW)
    assert ([r.source for r in found.items], found.total) == (["shop"], 1)
    assert dict(found.mailboxes) == {"shop": 1}
    # One that only says it was sent, from somebody else, still came in: reusing an id hides nothing.
    came(store, "home", later, sender="Osric Pell <osric@example.com>", message_id="<a@example.com>", in_sent=True)
    assert arrived(store, cfg, NOW).total == 2
