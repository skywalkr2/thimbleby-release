"""One message the person sends from one of their mailboxes to another (S-2819): read whole and once, as their own
words, whichever mailbox is read first, and nobody is asked to answer themselves."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from engine import message_copies, watch
from engine.config import load_config
from engine.config.yaml_edit import set_key
from engine.storage import Store
from tests.test_sides import BUSINESS_ID, PERSONAL_ID
from tests.test_today_panels_jobs import MANIFEST, workspace

NOW = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)
#: The two mailboxes: what each signs in as, and the source that reads it.
HOME, BOOKS = "me@example.com", "books@example.com"
INBOX, SENT = "a-in", "b-sent"
WORDS = "Please check when the signed copies go out."

FIXTURE = """
import json, pathlib
from engine.plugin_api import MessageDetails, Poll, Settings, SourceItem
from pydantic import BaseModel
FILE = pathlib.Path(%r)
class Config(Settings):
    pass
class Box(BaseModel):
    box: str = ""
def read(settings, state, context):
    rows = json.loads(FILE.read_text(encoding="utf-8")).get(settings.box, [])
    return Poll([SourceItem(key=e["key"], title=e["title"], text=e["text"], changed_at=e["received"],
        message=MessageDetails(sender=e["sender"], received=e["received"], message_id=e["id"],
            references=tuple(e.get("references", ())), unread=False,
            sender_verified=e.get("verified"), participants=tuple(e.get("people", ()))))
        for e in rows], {})
def register(r):
    r.connector("p18/inbox", label="Inbox", settings=Box, poll=read, reads="mail")
"""


class Boxes:
    """Two mailboxes of one person, each read by its own source, and what is in them."""

    def __init__(self, tmp_path):
        self.file = tmp_path / "mail.json"
        self.held = {"home": [self.row("old-1", "x@example.com", "Hello")], "books": []}
        self.save()
        ws, _, store = workspace(tmp_path, FIXTURE % str(self.file))
        store.close()
        provides = {"connectors": ["p18/inbox"], "connector_reads": {"p18/inbox": "mail"}}
        manifest = yaml.safe_dump({**MANIFEST, "provides": provides})
        (ws.root / "plugins" / "p18" / "plugin.yaml").write_text(manifest, encoding="utf-8")
        common = {"connector": "p18/inbox", "first_run": "intake"}
        sources = [
            {**common, "id": INBOX, "label": "Inbox", "account": HOME, "settings": {"box": "home"}},
            {**common, "id": SENT, "label": "Sent", "account": BOOKS, "role": "sent", "settings": {"box": "books"}},
        ]
        self.on_two_sides(ws, sources)
        self.ws, self.cfg = ws, load_config(ws.config_dir, env={})
        self.store = Store(ws.db_path, cfg=self.cfg)
        self.at = NOW
        self.read(INBOX, SENT)

    def on_two_sides(self, ws, sources):
        """The first mailbox serves the person's own side, the second that of their own business."""
        settings = ws.config_dir / "workspace.yaml"
        settings.write_text(
            set_key(settings.read_text(encoding="utf-8"), ["project", "business"], BUSINESS_ID), encoding="utf-8"
        )
        sources[0]["sides"], sources[1]["sides"] = [PERSONAL_ID], [BUSINESS_ID]
        config = yaml.safe_dump({"version": 1, "sources": sources, "sorting": "rules"})
        (ws.config_dir / "watch.yaml").write_text(config, encoding="utf-8")

    def row(self, key, sender, words, *, to=HOME, message_id=None, verified=True, received=None, title="Signed copies"):
        head = f"From: {sender}\nTo: {to}\nSubject: {title}"
        when = (received or NOW - timedelta(days=1)).isoformat()
        text = f"{head}\n\n{words}" if words else head
        own = message_id or f"<{key}@example.com>"
        return dict(key=key, title=title, text=text, sender=sender, received=when, id=own, verified=verified)

    def save(self):
        self.file.write_text(json.dumps(self.held), encoding="utf-8")

    def arrives(self, sent=WORDS, arrived=WORDS, sender=f"Me <{BOOKS}>", **said):
        """The message in both: the sent copy with `sent` as its words and the one that arrived with `arrived`."""
        came = NOW + timedelta(minutes=5)
        if sent is not None:
            self.held["books"].append(
                self.row("k-sent", f"Me <{BOOKS}>", sent, message_id="<m@example.com>", received=came)
            )
        self.held["home"].append(self.row("k-in", sender, arrived, message_id="<m@example.com>", received=came, **said))
        self.save()

    def read(self, *order):
        for source in order:
            self.at += timedelta(minutes=10)
            assert watch.refresh(self.ws, self.store, self.cfg, source, self.at).problem is None

    def handed(self):
        """What the assistant is given to read of what arrived: the source it was read from, its text, and whether it is
        the person's."""
        view = self.store.read()
        out = []
        for request in view.list("request"):
            if request.data["state"] != "queued":
                continue
            saved = view.get("source", request.data["source"]).data
            if saved["watched"]["key"] == "old-1":
                continue
            text = watch._read_text(self.ws, saved["content_hash"])
            out.append((saved["watched"]["source"], text, saved["watched"]["by_you"]))
        return out


@pytest.fixture
def boxes(tmp_path):
    made = Boxes(tmp_path)
    yield made
    made.store.close()


ORDERS = pytest.mark.parametrize("order", [(SENT, INBOX), (INBOX, SENT)], ids=["sent mail first", "inbox first"])


@ORDERS
def test_a_message_between_my_mailboxes_is_read_whole_once_and_as_mine(boxes, order):
    boxes.arrives()
    boxes.read(*order)
    ((source, text, mine),) = boxes.handed()
    assert source == order[0] and WORDS in text and mine


@ORDERS
def test_a_copy_of_header_lines_alone_never_stands_for_the_one_with_the_text(boxes, order):
    boxes.arrives(sent="")
    boxes.read(*order)
    ((source, text, mine),) = boxes.handed()
    assert source == INBOX and WORDS in text and mine


@ORDERS
def test_nobody_is_asked_to_answer_themselves(boxes, order):
    boxes.arrives()
    boxes.read(*order)
    ((_, text, _),) = boxes.handed()
    assert watch.TO_THEMSELVES in text


def test_a_message_i_also_sent_to_someone_else_is_not_told_as_one_to_myself(boxes):
    boxes.arrives(sent=None, to=f"{HOME}, Maud Orrin <maud@example.com>")
    boxes.read(INBOX)
    ((_, text, _),) = boxes.handed()
    assert watch.TO_THEMSELVES not in text


@pytest.mark.parametrize(
    "said",
    [
        dict(verified=False),
        dict(verified=None),
        dict(sender="Osric Pell <osric@example.com>"),
        dict(sender=f"{BOOKS} <osric@example.com>"),
    ],
    ids=["forged", "not proven", "another sender with the same id", "my address as somebody's name"],
)
@ORDERS
def test_mail_that_only_looks_like_mine_is_never_taken_for_mine(boxes, order, said):
    boxes.arrives(sent="", **said)
    boxes.read(*order)
    assert [mine for source, _, mine in boxes.handed() if source == INBOX] == [False]


def test_a_message_from_my_address_that_my_sent_mail_does_not_hold_is_not_mine(boxes):
    boxes.arrives(sent=None)
    boxes.read(INBOX, SENT)
    ((_, _, mine),) = boxes.handed()
    assert not mine


@ORDERS
@pytest.mark.parametrize("sent", [WORDS, ""], ids=["sent mail read whole", "sent mail read by its header lines"])
def test_what_came_of_it_shows_on_the_side_of_each_mailbox(boxes, order, sent):
    boxes.arrives(sent=sent)
    boxes.read(*order)
    view = boxes.store.read()
    (request,) = [r for r in view.list("request") if r.data["state"] == "queued" and "old-1" not in str(key(view, r))]
    saved = view.get("source", request.data["source"]).data
    assert message_copies.also_on(view, boxes.cfg, saved, PERSONAL_ID) == [BUSINESS_ID]
    assert message_copies.also_on(view, boxes.cfg, saved, BUSINESS_ID) == [PERSONAL_ID]
    assert message_copies.also_on(view, boxes.cfg, saved, None) == []


def test_mail_from_somebody_else_with_the_id_of_mine_shows_on_its_own_side_alone(boxes):
    boxes.arrives(sender="Osric Pell <osric@example.com>")
    boxes.read(INBOX, SENT)
    view = boxes.store.read()
    for record in view.list("source"):
        assert not (record.data.get("watched") or {}).get("also_in")


def key(view, request):
    return (view.get("source", request.data["source"]).data.get("watched") or {}).get("key")
