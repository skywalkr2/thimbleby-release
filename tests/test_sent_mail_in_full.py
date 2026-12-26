"""The mail the person sent is read in full, also where an earlier version of an add-on read only its headers (design
3.3, 6.32): the source takes the settings declared now, and a message of the last days is handed in once more, whole."""

from datetime import UTC, datetime

import pytest
import yaml

from tests.test_sign_in import SIGNING
from tests.test_sign_in import signing as signing  # noqa: F401 - the fixture
from tests.test_sign_in_sources import _app, _reopen, _with_sources, sign_in, sources

OLD = {"folders": ["SENT"], "headers_only": True}
NEW = {"folders": ["SENT"]}
PROMISE = "I'll send you the plan by Friday."


def _add_on(settings, replaces=(), days=1) -> str:
    return SIGNING.replace(
        '        scopes=["read", "offline"], params={"access_type": "offline"},\n',
        '        scopes=["read", "offline"], params={"access_type": "offline"},\n'
        '        sources=[{"connector": "p18/inbox", "label": "Your inbox", "settings": {"folders": ["INBOX"]}},\n'
        '                 {"connector": "p18/inbox", "label": "Your sent mail", "role": "sent",'
        f' "settings": {settings!r}, "replaces": {list(replaces)!r}}}],\n',
    ).replace(
        "def register(registrar):\n",
        "from datetime import UTC, datetime, timedelta\n"
        "from pydantic import BaseModel, Field\n"
        "from engine.plugin_api import MessageDetails, Poll, SourceItem\n\n"
        "class InboxSettings(BaseModel):\n"
        "    folders: list[str] = Field(default_factory=list)\n"
        "    headers_only: bool = False\n\n"
        "def poll_inbox(settings, state, context):\n"
        "    if settings.folders != ['SENT']:\n"
        "        return Poll([], {})\n"
        f"    when = (datetime.now(UTC) - timedelta(days={days})).replace(hour=9, minute=0, second=0, microsecond=0)\n"
        "    when = when.isoformat()\n"
        "    details = MessageDetails(sender='Me <me@example.com>', received=when, unread=False,\n"
        "        participants=('Riley Quinn <riley.quinn@example.com>',), message_id='<one@example.com>')\n"
        "    head = 'From: Me <me@example.com>\\nTo: Riley Quinn <riley.quinn@example.com>\\nSubject: The plan'\n"
        "    more = '' if settings.headers_only else '\\nAttachments: plan.pdf\\n\\n' + " + repr(PROMISE) + "\n"
        "    return Poll([SourceItem(key='one', title='The plan', text=head + more, author='me@example.com',\n"
        "        changed_at=when, message=details)], {})\n\n"
        "def register(registrar):\n"
        "    registrar.connector('p18/inbox', label='Inbox', settings=InboxSettings, poll=poll_inbox, reads='mail')\n",
    )


def _write(ws, text):
    _with_sources(ws, text)
    path = ws.root / "plugins" / "p18" / "plugin.yaml"
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    manifest["provides"]["connector_reads"] = {"p18/inbox": "mail"}
    path.write_text(yaml.safe_dump(manifest), encoding="utf-8")


def _sent(ws):
    return [s for s in sources(ws) if s.get("role") == "sent"]


def _started(signing, days=1):  # noqa: F811
    """A workspace signed in with the earlier version of the add-on, whose sent mail was read by its headers."""
    from engine.watch import refresh

    ws, cfg, store = signing[:3]
    store.close()
    _write(ws, _add_on(OLD, days=days))
    c, api = _app(ws, cfg)
    sign_in(c, api)
    cfg2, store2 = _reopen(ws, cfg)
    try:
        refresh(ws, store2, cfg2, _sent(ws)[0]["id"], datetime.now(UTC))
    finally:
        store2.close()
    return ws, cfg


def _inputs(ws, store):
    """The words of each mail handed in, oldest first."""
    from engine.watch import _read_text

    found = [s for s in store.read().list("source") if (s.data.get("watched") or {}).get("key") == "one"]
    return [_read_text(ws, s.data["content_hash"]) for s in found]


def test_a_sent_source_an_earlier_version_started_takes_todays_settings_and_hands_the_message_in_whole(signing):  # noqa: F811
    from engine.sign_in_sources import start_signed_in
    from engine.watch import refresh

    ws, cfg = _started(signing)
    before = _sent(ws)[0]
    assert before["settings"] == OLD
    _write(ws, _add_on(NEW, [OLD]))
    cfg2, store2 = _reopen(ws, cfg)
    try:
        assert not any(PROMISE in text for text in _inputs(ws, store2))
        assert start_signed_in(ws, cfg2, store2) == []
    finally:
        store2.close()
    assert _sent(ws) == [{**before, "settings": NEW}]
    cfg3, store3 = _reopen(ws, cfg)
    try:
        refresh(ws, store3, cfg3, before["id"], datetime.now(UTC))
        last = _inputs(ws, store3)[-1]
        assert PROMISE in last
        assert last.startswith("New in ") and "What changed" not in last and last.count(PROMISE) == 1
        # What still waited knew the headers alone: the whole message takes its place, never stands under it.
        assert "Then:" not in last and last.count("Subject: The plan") == 1
        states = [r.data["state"] for r in store3.read().list("request") if r.data.get("source")]
        assert states.count("queued") == 1
        refresh(ws, store3, cfg3, before["id"], datetime.now(UTC))
        assert sum(PROMISE in text for text in _inputs(ws, store3)) == 1
    finally:
        store3.close()


def test_signing_in_again_with_the_newer_version_never_reads_the_sent_mail_twice(signing):  # noqa: F811
    ws, cfg = _started(signing)
    _write(ws, _add_on(NEW, [OLD]))
    c, api = _app(ws, cfg)
    sign_in(c, api)
    assert [s["settings"] for s in _sent(ws)] == [NEW]


def test_a_sent_source_the_person_changed_keeps_its_settings(signing):  # noqa: F811
    from engine.sign_in_sources import start_signed_in

    ws, cfg = _started(signing)
    path = ws.config_dir / "watch.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    theirs = {**OLD, "folders": ["SENT", "Old sent"]}
    next(s for s in config["sources"] if s.get("role") == "sent")["settings"] = theirs
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    _write(ws, _add_on(NEW, [OLD]))
    cfg2, store2 = _reopen(ws, cfg)
    try:
        start_signed_in(ws, cfg2, store2)
    finally:
        store2.close()
    assert [s["settings"] for s in _sent(ws)] == [theirs]


def test_only_a_message_saved_by_its_headers_alone_is_handed_in_again_as_new():
    from engine import watch
    from engine.connectors import MessageDetails, SourceItem

    head = "From: Me <me@example.com>\nTo: Riley Quinn <riley.quinn@example.com>\nSubject: The plan"

    def now(text, old, message=True):
        details = MessageDetails(sender="Me <me@example.com>") if message else None
        return watch._now_in_full(SourceItem(key="one", title="The plan", text=text, message=details), old)

    assert now(f"{head}\n\n{PROMISE}", head)
    assert not now(f"{head}\n\n{PROMISE}\n\nA later line.", f"{head}\n\n{PROMISE}")
    assert not now(f"{head}, moved\n\n{PROMISE}", head)
    assert not now(f"{head}\n\n{PROMISE}", None) and not now(f"{head}\n\n{PROMISE}", head, message=False)
    assert not now("A page\nA later line.", "A page")
    listed = f"{head}\nLabels: SENT\nSent as: mailing list\nSent as: automatic reply"
    whole = listed.replace("Sent as: mailing", "Attachments: plan.pdf\nSent as: mailing")
    assert now(f"{whole}\n\n{PROMISE}", listed)


@pytest.mark.parametrize("replaces", [{"folders": ["SENT"]}, ["SENT"]])
def test_what_a_source_replaces_is_a_list_of_settings(signing, replaces):  # noqa: F811
    from tests.test_deleted_mail_role import _declare, _one

    registrar = signing[2].plugins.registrars["p18"]
    with pytest.raises(Exception, match="replaces is a list of settings"):
        _declare(registrar, _one(replaces=replaces), "p18/a")


@pytest.mark.parametrize("by", ["key", "message id"])
def test_a_message_sent_from_here_is_named_as_such_before_it_is_read(signing, by):  # noqa: F811
    from engine import watch
    from engine.connectors import MessageDetails, SourceItem

    ws, cfg = _started(signing)
    cfg2, store = _reopen(ws, cfg)
    try:
        source = next(s for s in cfg2.watch.sources if s.role == "sent")
        item = SourceItem(
            key="g-1", title="The plan", text=PROMISE, message=MessageDetails(sender="", message_id="<x@example.com>")
        )

        class View:
            def find(self, kind, equals):
                assert kind == "act" and equals["status"] == "sent"
                return [1] if equals["service_id"] == ("g-1" if by == "key" else "<x@example.com>") else []

        class Store:
            def read(self):
                return View()

        assert watch._sent_here(Store(), cfg2, source, item) == watch.SENT_HERE
        assert watch._sent_here(store, cfg2, source, item) is None
        inbox = next(s for s in cfg2.watch.sources if s.role is None and s.connector == source.connector)
        assert watch._sent_here(Store(), cfg2, inbox, item) is None
    finally:
        store.close()


def test_a_message_older_than_the_first_import_looks_back_is_only_noted_when_its_text_comes(signing):  # noqa: F811
    from engine.sign_in_sources import start_signed_in
    from engine.watch import refresh

    ws, cfg = _started(signing, days=30)
    _write(ws, _add_on(NEW, [OLD], days=30))
    cfg2, store2 = _reopen(ws, cfg)
    try:
        start_signed_in(ws, cfg2, store2)
    finally:
        store2.close()
    cfg3, store3 = _reopen(ws, cfg)
    try:
        refresh(ws, store3, cfg3, _sent(ws)[0]["id"], datetime.now(UTC))
        (kept,) = [s for s in store3.read().list("snapshot") if s.data["key"] == "one"]
        assert PROMISE in (ws.sources_dir / f"{kept.data['content_hash']}.txt").read_text(encoding="utf-8")
        assert not any(PROMISE in text for text in _inputs(ws, store3))
    finally:
        store3.close()


def test_a_person_who_puts_the_earlier_settings_back_keeps_them(signing):  # noqa: F811
    from engine.sign_in_sources import start_signed_in

    ws, cfg = _started(signing)
    _write(ws, _add_on(NEW, [OLD]))
    path = ws.config_dir / "watch.yaml"
    for settings in (NEW, OLD):
        cfg2, store2 = _reopen(ws, cfg)
        try:
            start_signed_in(ws, cfg2, store2)
        finally:
            store2.close()
        assert [s["settings"] for s in _sent(ws)] == [settings]
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        next(s for s in config["sources"] if s.get("role") == "sent")["settings"] = OLD
        path.write_text(yaml.safe_dump(config), encoding="utf-8")


def test_what_is_said_before_a_message_never_hides_its_header_lines():
    from types import SimpleNamespace

    from engine import watch
    from engine.connectors import SourceItem
    from engine.reply_lines import leading_headers

    item = SourceItem(key="one", title="The plan", text=f"From: Me <me@example.com>\nSubject: The plan\n\n{PROMISE}")
    source = SimpleNamespace(id="sent", label="Your sent mail")
    for change, old in (("new", None), ("changed", "From: Me <me@example.com>\nSubject: The plan")):
        text = watch._input_text(source, item, change, old, note=watch.SENT_HERE)
        assert watch.SENT_HERE in text
        headers, body = leading_headers(text)
        assert headers["from"] == "Me <me@example.com>" and body.strip() == PROMISE
